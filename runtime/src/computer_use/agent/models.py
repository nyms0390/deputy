"""Build chat models, and resolve model and effort choices."""

from collections.abc import Callable, Iterable
from functools import cached_property, lru_cache

from anthropic import AnthropicFoundry, AsyncAnthropicFoundry
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from computer_use.agent.catalog import MODELS, model_name
from computer_use.config import FOLLOW, Choice, Settings


# Bound provider retries so an unresponsive request cannot hold a run for many minutes.
MODEL_TIMEOUT = 120
MODEL_RETRIES = 2


# Each provider summarizes a conversation on its side, in the call whose request reaches this many tokens, so a long
# conversation goes on past the context window instead of failing there. Anthropic's default trigger, below the 272K
# tokens where OpenAI's long-context prices start (catalog.py). A fixed threshold, against "leave the decisions to the
# model": the owner chose it without an eval A/B, as it changes no text the agents read.
COMPACT_TOKENS = 150_000


def from_latest_compaction(items: list, compacts: Callable[[dict], bool], kept: Callable[[dict], bool]) -> list:
    """The request's items from the latest that `compacts` on, after the earlier ones that are `kept`. A compaction
    stands for everything before it, and the runtime replays the whole conversation each turn."""
    latest = max((index for index, item in enumerate(items) if compacts(item)), default=None)
    if latest is None:
        return items
    return [item for item in items[:latest] if kept(item)] + items[latest:]


def has_summary(message: dict) -> bool:
    """An Anthropic message holding a compaction that wrote a summary; one without is ignored by the API."""
    blocks = message.get("content")
    return isinstance(blocks, list) and any(
        isinstance(block, dict) and block.get("type") == "compaction" and block.get("content") for block in blocks
    )


class FullResolutionChatOpenAI(ChatOpenAI):
    """Sends screenshots with detail="original" to preserve pixel coordinates, and the conversation from its latest
    compaction on."""

    def _get_request_payload(self, input_, *, stop=None, **kwargs) -> dict:
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        if isinstance(payload.get("input"), list):
            payload["input"] = from_latest_compaction(
                payload["input"], lambda item: item.get("type") == "compaction",
                lambda item: item.get("role") in ("system", "developer"),
            )
        for item in payload.get("input", []):
            blocks = item.get("output") if item.get("type") == "function_call_output" else item.get("content")
            for block in blocks if isinstance(blocks, list) else []:
                if block.get("type") == "input_image":
                    block.setdefault("detail", "original")
        return payload


def with_compaction(usage: dict | None, anthropic_usage) -> dict | None:
    """A reply's usage with the tokens of the compaction that ran in its call, which Anthropic bills but leaves out of
    the reply's own counts (they come apart, as iterations)."""
    passes = [each for each in getattr(anthropic_usage, "iterations", None) or [] if each.type == "compaction"]
    if usage is None or not passes:
        return usage
    read = sum(each.cache_read_input_tokens or 0 for each in passes)
    written = sum(each.cache_creation_input_tokens or 0 for each in passes)
    taken = sum(each.input_tokens for each in passes) + read + written
    given = sum(each.output_tokens for each in passes)
    details = dict(usage.get("input_token_details") or {})
    details["cache_read"] = (details.get("cache_read") or 0) + read
    details["cache_creation"] = (details.get("cache_creation") or 0) + written
    return {
        **usage, "input_tokens": usage["input_tokens"] + taken, "output_tokens": usage["output_tokens"] + given,
        "total_tokens": usage["total_tokens"] + taken + given, "input_token_details": details,
    }


class AgentChatAnthropic(ChatAnthropic):
    """Anthropic's chat model with the system prompt cached on its own, failed tool results with screenshots sent
    without the is_error flag, the conversation from its latest compaction on, a streamed compaction kept whole, and
    the compaction's tokens counted with the reply.

    Anthropic reads a cache only where an earlier call marked one. The conversation's mark moves with its newest block,
    and pruned screenshots change the conversation under it; the system prompt's mark survives them. Anthropic error
    results accept only text; the message still explains the failure."""

    def _get_request_payload(self, input_, *, stop=None, **kwargs) -> dict:
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        if system := payload.get("system"):
            blocks = [{"type": "text", "text": system}] if isinstance(system, str) else system
            blocks[-1]["cache_control"] = {"type": "ephemeral"}
            payload["system"] = blocks
        for message in payload.get("messages", []):
            for block in message["content"] if isinstance(message.get("content"), list) else []:
                if block.get("type") == "tool_result" and block.get("is_error") and isinstance(block.get("content"), list):
                    if any(part.get("type") != "text" for part in block["content"]):
                        del block["is_error"]
        payload["messages"] = from_latest_compaction(payload.get("messages", []), has_summary, lambda message: False)
        return payload

    def _make_message_chunk_from_anthropic_event(self, event, **kwargs):
        """LangChain keeps a streamed compaction's summary but not the signature and tool changes its start brings,
        which the block must be sent back with."""
        chunk, start = super()._make_message_chunk_from_anthropic_event(event, **kwargs)
        block = getattr(event, "content_block", None) if event.type == "content_block_start" else None
        if chunk is None and getattr(block, "type", None) == "compaction":
            fields = block.model_dump(exclude={"content"}, exclude_none=True)
            chunk = AIMessageChunk(content=[{**fields, "index": event.index}])
        if chunk is not None and event.type == "message_delta":
            chunk.usage_metadata = with_compaction(chunk.usage_metadata, event.usage)
        return chunk, start

    def _format_output(self, data, **kwargs):
        result = super()._format_output(data, **kwargs)
        message = result.generations[0].message
        message.usage_metadata = with_compaction(message.usage_metadata, data.usage)
        return result


# Microsoft Entra ID scopes: Azure OpenAI's, and Microsoft Foundry's for Claude.
OPENAI_SCOPE = "https://cognitiveservices.azure.com/.default"
FOUNDRY_SCOPE = "https://ai.azure.com/.default"


@lru_cache
def entra_token(scope: str) -> Callable[[], str]:
    """Entra ID access tokens for a scope, asked for on every request. One credential per scope for the whole runtime:
    it caches the token and renews it shortly before it expires. Needs the optional azure-identity package."""
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider

    return get_bearer_token_provider(DefaultAzureCredential(), scope)


class FoundryChatAnthropic(AgentChatAnthropic):
    """AgentChatAnthropic on Azure (Microsoft Foundry): the same requests, sent to an Azure endpoint and signed in with
    its key, else with Microsoft Entra ID (DefaultAzureCredential, from the optional azure-identity package)."""

    azure_endpoint: str
    azure_api_key: SecretStr | None = None

    def _foundry_params(self) -> dict:
        params = {key: value for key, value in self._client_params.items() if key not in ("api_key", "base_url")}
        # The portal shows the endpoint with the route of a call, ".../anthropic/v1/messages"; the client adds that.
        params["base_url"] = self.azure_endpoint.rstrip("/").partition("/v1/")[0].removesuffix("/v1") + "/"
        if self.azure_api_key:
            return params | {"api_key": self.azure_api_key.get_secret_value()}
        # A synchronous provider serves the async client too.
        return params | {"azure_ad_token_provider": entra_token(FOUNDRY_SCOPE)}

    @cached_property
    def _client(self) -> AnthropicFoundry:
        return AnthropicFoundry(**self._foundry_params())

    @cached_property
    def _async_client(self) -> AsyncAnthropicFoundry:
        return AsyncAnthropicFoundry(**self._foundry_params())


# Reasoning effort levels, lowest first, as LangChain names them for every provider.
LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
# The efforts assumed of a model not in the catalog: those every reasoning model of both providers takes.
COMMON_EFFORTS = ("low", "medium", "high")
MAIN_AGENT = "main"

# Screenshot pruning rewrites the prompt prefix, invalidating later thinking signatures.
# Drop mismatched blocks so Claude reasons again; requires the beta below.
THINKING = {"type": "adaptive", "display": "summarized", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
BETAS = ["thinking-binding-controls-2026-08-01", "compact-2026-01-12"]


def listed(settings: Settings) -> dict[str, str]:
    """The deployment's own models (CU_MODELS), each with the name it is shown by: the one after "=", else ""."""
    entries = (entry.partition("=") for entry in settings.models.split(","))
    return {spec.strip(): name.strip() for spec, _, name in entries if spec.strip()}


def offered(settings: Settings) -> tuple[str, ...]:
    """The models users may choose from: the deployment's own list (CU_MODELS), else the built-in one; and the models
    it starts the agents with."""
    models = listed(settings) or MODELS
    return tuple(dict.fromkeys(spec for spec in (*models, settings.main_model, settings.computer_model) if spec))


def named(settings: Settings, spec: str) -> str:
    """What the page calls the model: the name CU_MODELS gives it, else the catalog's."""
    return listed(settings).get(spec) or model_name(spec)


def unavailable(settings: Settings, spec: str) -> str | None:
    """Why the model cannot be used here, as a code the page words; None when it can: its provider needs an API key,
    or an Azure endpoint, which signs in with its own key or Entra ID."""
    signed_in = {
        "openai": settings.openai_api_key or settings.azure_openai_endpoint,
        "anthropic": settings.anthropic_api_key or settings.azure_anthropic_endpoint,
    }
    return None if signed_in.get(spec.partition(":")[0]) else "no_api_key"


def efforts(spec: str) -> tuple[str, ...]:
    return MODELS[spec].efforts if spec in MODELS else COMMON_EFFORTS


def clamp(effort: str, levels: tuple[str, ...]) -> str:
    """The highest supported effort at or below this one, or the lowest available."""
    rank = LEVELS.index(effort) if effort in LEVELS else len(LEVELS)
    below = [level for level in levels if LEVELS.index(level) <= rank]
    return below[-1] if below else levels[0]


def starting(settings: Settings, agents: Iterable[str] = ()) -> dict[str, dict[str, str]]:
    """Each agent's model and effort before the user chooses: the main agent's; the computer agent's own, or FOLLOW
    where unset; FOLLOW for any other of `agents`."""
    start = {
        MAIN_AGENT: {"model": settings.main_model, "effort": settings.main_effort},
        "computer": {"model": settings.computer_model or FOLLOW, "effort": settings.computer_effort or FOLLOW},
    }
    return start | {agent: {"model": FOLLOW, "effort": FOLLOW} for agent in agents if agent not in start}


def chosen(settings: Settings, agent: str, choices: dict[str, dict[str, str]] | None = None) -> Choice:
    """The model and effort an agent works with in a run: what the user chose (`choices`, by agent), else `starting`.
    A subagent's model or effort that follows (FOLLOW) is the main agent's, and so is a model not offered or without
    its API key. The page works these out the same way (clients/web/src/lib/choices.ts)."""
    start = starting(settings, (agent,))
    models = [spec for spec in offered(settings) if unavailable(settings, spec) is None]

    def of(name: str) -> dict[str, str]:
        return start[name] | (choices or {}).get(name, {})

    main = of(MAIN_AGENT)
    model = main["model"] if main["model"] in models else settings.main_model
    effort = main["effort"]
    if agent != MAIN_AGENT:
        own = of(agent)
        model = own["model"] if own["model"] != FOLLOW and own["model"] in models else model
        effort = own["effort"] if own["effort"] != FOLLOW else effort
    return Choice(model, clamp(effort, efforts(model)))


def build_chat_model(
    choice: Choice, settings: Settings, stream: bool = False, *, timeout: float = MODEL_TIMEOUT,
    retries: int = MODEL_RETRIES,
) -> BaseChatModel:
    """The model of a choice. Only the main agent's streams: streaming it would otherwise stream every model call
    under it, the subagents' in the background included. `timeout` seconds a call may take, and `retries` after it
    fails."""
    provider, _, name = choice.model.partition(":")
    if not name:
        raise ValueError(f"Model spec must look like 'provider:model', got {choice.model!r}")

    if provider == "openai":
        kwargs: dict = {
            "model": name,
            "use_responses_api": True,
            "reasoning_effort": choice.effort,
            "context_management": [{"type": "compaction", "compact_threshold": COMPACT_TOKENS}],
            "timeout": timeout,
            "max_retries": retries,
            "disable_streaming": not stream,
        }
        if settings.azure_openai_endpoint:
            kwargs["base_url"] = settings.azure_openai_endpoint.rstrip("/").removesuffix("/openai/v1") + "/openai/v1/"
            kwargs["api_key"] = settings.azure_api_key or entra_token(OPENAI_SCOPE)
        elif settings.openai_api_key:
            kwargs["api_key"] = settings.openai_api_key
        return FullResolutionChatOpenAI(**kwargs)

    if provider == "anthropic":
        kwargs = {
            "model": name,
            "max_tokens": 16000,
            "reasoning_effort": choice.effort,
            "thinking": THINKING,
            "betas": BETAS,
            "context_management": {
                "edits": [{"type": "compact_20260112", "trigger": {"type": "input_tokens", "value": COMPACT_TOKENS}}]
            },
            # Anthropic caches only up to a marked block, so mark the end of the prompt on every call, as OpenAI does
            # unasked. Pruned screenshots change the prompt before the newest messages; the system prompt's own mark
            # (AgentChatAnthropic) outlasts them.
            "model_kwargs": {"cache_control": {"type": "ephemeral"}},
            "timeout": timeout,
            "max_retries": retries,
            "disable_streaming": not stream,
        }
        if settings.azure_anthropic_endpoint:
            return FoundryChatAnthropic(
                **kwargs, azure_endpoint=settings.azure_anthropic_endpoint, azure_api_key=settings.azure_api_key
            )
        if settings.anthropic_api_key:
            kwargs["api_key"] = settings.anthropic_api_key
        return AgentChatAnthropic(**kwargs)

    raise ValueError(f"Unsupported model provider {provider!r}")

