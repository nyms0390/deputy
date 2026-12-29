"""Runtime settings, read from environment variables or `.env`; and the choices a user sends with each run."""

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from computer_use.users import user_id


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CU_", env_file=".env", extra="ignore", validate_by_name=True)

    # Also used for step review. Per-run choices override these.
    main_model: str = "openai:gpt-6.1-terra"
    main_effort: str = "medium"
    # Empty values inherit the main agent.
    computer_model: str = "openai:gpt-6.1-terra"
    computer_effort: str = "medium"
    # Independent title model; empty uses agent.title.MODEL.
    title_model: str = ""
    # The models users may choose from in settings, as comma-separated "provider:model" specs, in place of the built-in
    # list (agent.catalog.MODELS), e.g. a deployment's own model names on Azure OpenAI; "provider:model=Name" shows it
    # as Name. The models above are offered either way.
    models: str = ""
    # Azure: an Azure OpenAI resource, e.g. "https://<name>.openai.azure.com", where openai: models then go, and
    # Claude's endpoint, e.g. "https://<resource>.services.ai.azure.com/anthropic/", where anthropic: models then go;
    # each by its deployment names, signed in with AZURE_OPENAI_API_KEY, else Microsoft Entra ID (DefaultAzureCredential:
    # AZURE_TENANT_ID, AZURE_CLIENT_ID and AZURE_CLIENT_SECRET, or a managed identity; needs the azure-identity package,
    # which this image does not install).
    azure_openai_endpoint: str | None = Field(default=None, validation_alias="AZURE_OPENAI_ENDPOINT")
    azure_anthropic_endpoint: str | None = Field(default=None, validation_alias="AZURE_ANTHROPIC_ENDPOINT")
    azure_api_key: SecretStr | None = Field(default=None, validation_alias="AZURE_OPENAI_API_KEY")

    # Provider keys keep their usual names; `.env` is not exported to os.environ.
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    openai_api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")

    # "none" (only on the loopback address unless set explicitly), "token" (CU_AUTH_TOKEN), or "proxy": a sign-in
    # proxy names the user in auth_header, believed only from auth_proxies.
    auth: Literal["none", "token", "proxy"] = "none"
    auth_token: SecretStr | None = None
    auth_header: str = "X-Forwarded-User"
    auth_proxies: str = "127.0.0.1/32,::1/128"
    # The host address the deployment publishes the page and the live view on (compose.yaml's ports).
    bind: str = "127.0.0.1"

    data_dir: Path = Path("data")
    # Runs, projects, memories and saved computers: empty for files under data_dir, else a database URL whose scheme
    # picks the store.
    database_url: str = ""
    # Shared-volume Unix socket; the main agent has no code tools when unset. While it is unreachable, their calls fail
    # at once.
    code_runner_url: str | None = "unix:///run/code-runner/runner.sock"

    # Seals the passwords and Windows Tools URLs of saved desktops: 32 bytes in URL-safe base64. Without it, desktops
    # can be saved without secrets only.
    secret_key: SecretStr | None = None
    # A folder per connected desktop, shared by the processes of one deployment (desktops.py): local to the
    # container, as the keyboard pipe of an RDP session must be.
    sessions_dir: Path = Path("/tmp/desktops")

    # A PaddleOCR inference server for the ocr tool, of the screen (computer agent) and of scanned files and pictures
    # (main agent), e.g. "http://ocr-host:8080"; not offered when unset.
    ocr_url: str | None = None

    # Offer the main agent a web_search tool: a call to its own model, at its effort, with its
    # provider's built-in web search (OpenAI's Responses API, Azure OpenAI's v1 endpoint, or Anthropic's). Off unless
    # set, as each search is billed by the provider and the questions leave the deployment.
    web_search: bool = False
    # US dollars per 1,000 searches with openai: models, where OpenAI's list price (agent.catalog.SEARCH_PRICES) is not
    # what is billed: on Azure OpenAI, whose models go by openai: too.
    web_search_price: float | None = Field(default=None, ge=0)

    # Every this many seconds, nudge the pointer on each idle Windows desktop that is the agent's, so Windows does not
    # lock its session (desktop.keepawake); 0 turns it off. Shorter than the machine's lock timeout, e.g. 240 for 5 minutes.
    keep_awake_seconds: float = Field(default=0, ge=0)

    # How long one user may keep a computer shared between users, in minutes, however much they use it: then a task of
    # theirs still on it is stopped and the computer released for the next user; 0 for no limit.
    hold_limit_minutes: float = Field(default=0, ge=0)
    # A PowerShell script the runtime runs on each computer shared between users, through its Windows Tools host, when
    # another user takes it after it was released (its user's hold ended or they disconnected it): clean-up for them.
    # The same script for every shared computer; none when unset.
    reset_script: Path | None = None

    # Virtual machines the deployment offers every user as shared computers nobody saved (vms): how many, and the
    # program that starts one afresh, given its number from 1: it puts the machine's clean disk back, starts it, waits
    # until Remote Desktop answers and prints, as its last line, the machine's address and, after a space, its Windows
    # Tools URL if it has one. Run for each machine once and again whenever a user is done with it. 0 for none. For a
    # pool of Linux desktops it prints machine N's X display instead (runtime/start-vm.linux.example.sh).
    vm_count: int = Field(default=0, ge=0)
    vm_command: Path | None = None
    # The Windows account of the clean disk, which every machine signs in with; none for a pool of Linux desktops.
    vm_username: str = ""
    vm_password: SecretStr | None = None
    vm_domain: str = ""

    web_url: str = "http://localhost:5173"
    # A TURN server the browser relays the live view through when it cannot reach the runtime's own addresses,
    # as from the Mac into a Docker container, e.g. "turn:localhost:3478?transport=tcp".
    turn_url: str | None = None
    turn_password: SecretStr | None = None  # for the user "live"; entrypoint.sh makes a new one each start

    @field_validator("database_url")
    @classmethod
    def _known_database(cls, url: str) -> str:
        database_of(url)
        return url

    @property
    def database(self) -> "Database | None":
        return database_of(self.database_url)

    def skills_folder(self, user: str) -> Path:
        """Where `user`'s own skills are (userskills)."""
        return self.data_dir / "users" / user_id(user) / "skills"

    def proposals_folder(self, user: str) -> Path:
        """Where the skill proposals made to `user` are kept."""
        return self.data_dir / "users" / user_id(user) / "skill-proposals"


Database = Literal["mongodb"]
DATABASES: dict[str, Database] = {"mongodb": "mongodb", "mongodb+srv": "mongodb"}


def database_of(url: str) -> Database | None:
    """The URL's database, None for files; ValueError for an unsupported scheme."""
    if not url:
        return None
    scheme = url.partition("://")[0]
    if scheme not in DATABASES:
        raise ValueError(f"no store for {scheme}:// (supported: {', '.join(DATABASES)})")
    return DATABASES[scheme]


# How the steps of a run are approved (middleware.approvals): "ask" the user for each step the agent flags; "auto"
# has auto review look at those first; "report" is for a run nobody watches, where auto review looks at every step
# that could ask for approval, flagged or not, and one it does not let through is not run.
Approvals = Literal["ask", "auto", "report"]
APPROVALS: tuple[Approvals, ...] = ("ask", "auto", "report")


@dataclass(frozen=True)
class Budget:
    """What a run may use in all, its turns and tasks together (agent.spending): model calls and, if set, US dollars at
    list prices. It replaces the limits on a turn's model calls and on hand-overs; each task keeps its own."""

    calls: int
    cost: float | None = None


# A subagent's model or effort that takes the main agent's, whatever it is when the task starts.
FOLLOW = "follow"


@dataclass(frozen=True)
class Choice:
    """An agent's model, as "provider:model", and reasoning effort."""

    model: str
    effort: str


@dataclass(frozen=True)
class RunChoices:
    """Per-message choices held by the browser.

    Missing choices use Settings; FOLLOW inherits the main agent. Model and command changes apply to the next run; approval
    changes apply to its next step. Memory is off unless sent: a run from the command line or an eval neither
    remembers anything nor is told what the page's conversations did."""

    agents: dict[str, dict[str, str]] = field(default_factory=dict)
    approvals: Approvals = "ask"
    timezone: str | None = None  # IANA, e.g. "Asia/Taipei"
    learn: bool = False  # the main agent may keep notes for the user's later conversations
    recall: bool = False  # the run and its tasks are told the notes there are
    commands: bool = True  # the desktop agent may run commands on the computers that take them
    web_search: bool = True  # the main agent may search the web, where the deployment offers it


@lru_cache
def get_settings() -> Settings:
    return Settings()
