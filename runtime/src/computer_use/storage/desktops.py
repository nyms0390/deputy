"""The computers a user saved: how to reach each, and its secrets sealed with the deployment's key.

A user shares a computer to offer it to every user: they use it as their own, while it stays its owner's to change and
its secrets stay sealed to its owner (SharedDesktops).

A secret is sealed with AES-GCM, bound to its user, its desktop and its field, so a sealed value copied anywhere else
does not open. A desktop's secrets go when it is pointed somewhere else, so that a saved password never reaches a host
it was not given for."""

import base64
import os
import re
from dataclasses import asdict, dataclass, fields
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DESKTOP_ID = re.compile(r"[0-9a-z][0-9a-z-]{0,63}")
KINDS = ("rdp", "x11")
MAX_NAME = 80
SECRET_FIELDS = ("password", "tools_url")
# A change to any of these points the desktop elsewhere: its stored secrets are dropped.
WHERE = ("kind", "address", "username", "domain")
NONCE_BYTES = 12


@dataclass(frozen=True)
class DesktopSpec:
    """A computer the user saved. Its secrets are kept apart; `has_password` and `has_tools` say only whether it has
    them."""

    id: str
    name: str
    kind: str  # how it is reached: KINDS
    address: str  # rdp: host[:port]; x11: the display, e.g. ":0"
    username: str = ""
    domain: str = ""
    has_password: bool = False
    has_tools: bool = False  # it has a Windows Tools URL
    shared: bool = False  # every user may use it; only who saved it changes it


@dataclass(frozen=True)
class Secrets:
    """A desktop's secrets. On saving, None keeps what is stored and "" removes it."""

    password: str | None = None
    tools_url: str | None = None  # the Windows Tools host as one URL, with its token


class SealError(ValueError):
    """A stored secret could not be opened: no key, or not the key it was sealed with."""


class DesktopNameTaken(ValueError):
    def __init__(self, name: str):
        super().__init__(f"a computer named {name} is saved already")


class DesktopStore(Protocol):
    async def list(self, user: str) -> list[DesktopSpec]:
        """The user's desktops, in the order saved."""

    async def get(self, user: str, id: str) -> DesktopSpec | None: ...

    async def save(self, user: str, spec: DesktopSpec, secrets: Secrets = Secrets()) -> DesktopSpec:
        """Add the desktop or replace the one with its id. ValueError for a malformed one, or a secret with no key to
        seal it. A display name belongs to at most one desktop per user."""

    async def secrets(self, user: str, id: str) -> Secrets:
        """Its secrets, opened ("" for none); SealError when they cannot be."""

    async def delete(self, user: str, id: str) -> bool: ...

    async def shared(self) -> list[tuple[str, DesktopSpec]]:
        """Every shared desktop with the user who saved it, in the order saved."""

    async def owners(self, id: str) -> list[str]:
        """The users who saved a desktop under this id."""


class SharedDesktops:
    """A store in which each user also has the desktops others shared, after their own: theirs to read and connect,
    their owners' to save and delete. A shared desktop has one id for everyone, so its session, its run lock and who
    has it (desktop.control) are the same whoever uses it."""

    def __init__(self, store: DesktopStore):
        self.store = store

    async def list(self, user: str) -> list[DesktopSpec]:
        own = await self.store.list(user)
        ids = {each.id for each in own}
        return own + [spec for owner, spec in await self.store.shared() if owner != user and spec.id not in ids]

    async def get(self, user: str, id: str) -> DesktopSpec | None:
        return next((each for each in await self.list(user) if each.id == id), None)

    async def save(self, user: str, spec: DesktopSpec, secrets: Secrets = Secrets()) -> DesktopSpec:
        # Two users' desktops under one id would share its session and its lock: a shared one has its id to itself.
        if any(owner != user and each.id == spec.id for owner, each in await self.store.shared()):
            raise ValueError("a computer another user shared has this id: it is theirs to change")
        if spec.shared and any(owner != user for owner in await self.store.owners(spec.id)):
            raise ValueError("another user saved a computer under this id: share this one under another")
        return await self.store.save(user, spec, secrets)

    async def secrets(self, user: str, id: str) -> Secrets:
        if await self.store.get(user, id) is None:
            user = next((owner for owner, each in await self.store.shared() if each.id == id), user)
        return await self.store.secrets(user, id)

    async def delete(self, user: str, id: str) -> bool:
        return await self.store.delete(user, id)

    async def shared(self) -> list[tuple[str, DesktopSpec]]:
        return await self.store.shared()

    async def owners(self, id: str) -> list[str]:
        return await self.store.owners(id)


class Sealer:
    """Seals and opens secrets with one key: CU_SECRET_KEY, 32 bytes in URL-safe base64."""

    def __init__(self, key: str):
        try:
            raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
        except ValueError:
            raw = b""
        if len(raw) != 32:
            raise ValueError("CU_SECRET_KEY must be 32 bytes in URL-safe base64, as "
                             "`python -c \"import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())\"` "
                             "prints")
        self._aead = AESGCM(raw)

    def seal(self, text: str, *bound: str) -> str:
        nonce = os.urandom(NONCE_BYTES)
        sealed = self._aead.encrypt(nonce, text.encode(), "\0".join(bound).encode())
        return base64.urlsafe_b64encode(nonce + sealed).decode()

    def open(self, sealed: str, *bound: str) -> str:
        data = base64.urlsafe_b64decode(sealed)
        try:
            return self._aead.decrypt(data[:NONCE_BYTES], data[NONCE_BYTES:], "\0".join(bound).encode()).decode()
        except InvalidTag:
            raise SealError("a saved secret does not open with this CU_SECRET_KEY: enter it again") from None


def checked(spec: DesktopSpec) -> DesktopSpec:
    """The spec as stored, its name tidied; ValueError for a malformed one."""
    name = " ".join(spec.name.split())[:MAX_NAME].rstrip()
    address, username, domain = spec.address.strip(), spec.username, spec.domain
    if not DESKTOP_ID.fullmatch(spec.id):
        raise ValueError("id must be lowercase letters, digits and dashes")
    if not name:
        raise ValueError("a computer needs a name")
    if spec.kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if not address:
        raise ValueError("a computer needs an address")
    if not all(each.isprintable() for each in (address, username, domain)):  # rdp-session.sh passes one per line
        raise ValueError("address, username and domain must be on one line")
    if not isinstance(spec.shared, bool):
        raise ValueError("shared must be true or false")
    return DesktopSpec(spec.id, name, spec.kind, address, username, domain, shared=spec.shared)


def record(user: str, spec: DesktopSpec, secrets: Secrets, before: dict | None, sealer: Sealer | None) -> dict:
    """What a store keeps for the desktop: its spec and its sealed secrets, kept from `before` unless replaced or the
    desktop now points elsewhere."""
    spec = checked(spec)
    plain = {key: value for key, value in asdict(spec).items() if not key.startswith("has_")}
    moved = before is None or any(before.get(key) != plain[key] for key in WHERE)
    sealed = {key: "" if moved else before.get(key, "") for key in SECRET_FIELDS}
    for key in SECRET_FIELDS:
        value = getattr(secrets, key)
        if value is None:
            continue
        if value and sealer is None:
            raise ValueError("set CU_SECRET_KEY to save a password or a Windows Tools URL")
        sealed[key] = sealer.seal(value, user, spec.id, key) if value else ""
    return {**plain, **sealed}


SPEC_FIELDS = tuple(each.name for each in fields(DesktopSpec) if not each.name.startswith("has_"))


def spec_of(stored: dict) -> DesktopSpec:
    return DesktopSpec(**{key: stored.get(key) for key in SPEC_FIELDS} | {"shared": bool(stored.get("shared"))},
                       has_password=bool(stored.get("password")), has_tools=bool(stored.get("tools_url")))


def secrets_of(stored: dict, user: str, sealer: Sealer | None) -> Secrets:
    opened = {}
    for key in SECRET_FIELDS:
        sealed = stored.get(key, "")
        if sealed and sealer is None:
            raise SealError("CU_SECRET_KEY is not set, so saved secrets cannot be opened")
        opened[key] = sealer.open(sealed, user, stored["id"], key) if sealed else ""
    return Secrets(**opened)
