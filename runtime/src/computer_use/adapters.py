"""Which adapter serves each port, from the settings: the one place that knows them all. The ports know none of their
adapters, which import them."""

from pathlib import Path
from typing import NamedTuple

from computer_use.allow import AllowStore
from computer_use.computers import Computer
from computer_use.computers.rdp import RdpComputer
from computer_use.computers.x11 import X11Computer
from computer_use.config import Settings
from computer_use.desktop.control import Control
from computer_use.desktop.decisions import DecisionsJudge
from computer_use.desktop.judge import ScreenJudge
from computer_use.desktop.ocr import TextReader
from computer_use.desktop.paddleocr import PaddleOcrReader
from computer_use.files.local import LocalFileStore
from computer_use.memory import MemoryStore
from computer_use.native.lease import Lease
from computer_use.native.mcp import Connection, McpChannel, https
from computer_use.memory.files import FileMemoryStore
from computer_use.memory.mongo import INDEXES as MEMORY_INDEXES, MongoMemoryStore
from computer_use.sandbox import CodeRunner
from computer_use.sandbox.http import HttpCodeRunner
from computer_use.storage import ProjectStore, RunStore
from computer_use.desktops import Desktops
from computer_use.storage.desktops import DesktopSpec, DesktopStore, Sealer, Secrets, SharedDesktops
from computer_use.storage.files import FileAllowStore, FileDesktopStore, FileProjectStore, FileRunStore
from computer_use.storage.mongo import (
    INDEXES as RUN_INDEXES, MongoAllowStore, MongoDesktopStore, MongoProjectStore, MongoRunStore, connect,
)
from computer_use.vms import VmDesktops, VmPool


def build_computer(spec: DesktopSpec, folder: Path) -> Computer:
    """What drives a connected desktop, from its session folder (desktops.py)."""
    display = (folder / "display").read_text(encoding="utf-8").strip()
    match spec.kind:
        case "rdp":
            return RdpComputer(display, folder / "keyboard")
        case "x11":
            return X11Computer(display)
        case other:
            raise ValueError(f"no computer for {other}")


def build_code_runner(settings: Settings) -> CodeRunner | None:
    """The code runner the settings name, or None: the main agent then has no code tools."""
    return HttpCodeRunner(settings.code_runner_url) if settings.code_runner_url else None


def build_screen_judge(settings: Settings) -> ScreenJudge | None:
    """The screen judge, or None: a key on a screen that changed is then refused."""
    key = settings.openai_api_key
    return DecisionsJudge(key.get_secret_value()) if key else None


def build_text_reader(settings: Settings) -> TextReader | None:
    """The OCR service, or None: the ocr tools are then not offered."""
    return PaddleOcrReader(settings.ocr_url) if settings.ocr_url else None


def build_desktops(settings: Settings, store: DesktopStore) -> Desktops:
    """The user's saved desktops (`store`), connected as tasks need them; a desktop's Windows Tools host, when it has
    one, offers run_command and the browser tools."""

    def tools(secrets: Secrets, control: Control) -> Lease | None:
        if not secrets.tools_url:
            return None
        return Lease(McpChannel(https(Connection.from_url(secrets.tools_url))), control)

    return Desktops(settings.sessions_dir, settings.data_dir / "desktops", store, build_computer, tools,
                    hold_limit=settings.hold_limit_minutes * 60,
                    reset_script=settings.reset_script, vms=build_vms(settings))


def build_vms(settings: Settings) -> VmPool | None:
    """The deployment's pool of virtual machines; None when it has none."""
    if not settings.vm_count:
        return None
    if settings.vm_command is None:
        raise ValueError("CU_VM_COUNT needs CU_VM_COMMAND")
    password = settings.vm_password.get_secret_value() if settings.vm_password else ""
    if bool(settings.vm_username) != bool(password):  # Windows needs both; Linux desktops neither
        raise ValueError("CU_VM_USERNAME and CU_VM_PASSWORD go together")
    sealer = Sealer(settings.secret_key.get_secret_value()) if settings.secret_key else None
    return VmPool(settings.vm_command, settings.vm_count, settings.data_dir / "desktops", settings.vm_username,
                  password, settings.vm_domain, sealer)


class Stores(NamedTuple):
    """The run store owns the shared file store and closes the database after draining pending writes."""

    runs: RunStore
    projects: ProjectStore
    memory: MemoryStore
    desktops: DesktopStore
    allow: AllowStore


def build_stores(settings: Settings) -> Stores:
    """The runs, projects, memories, saved desktops and allow lists, on one database; desktops' secrets sealed with
    CU_SECRET_KEY when it is set."""
    sealer = Sealer(settings.secret_key.get_secret_value()) if settings.secret_key else None
    data_dir = settings.data_dir
    files = LocalFileStore(data_dir)
    pool = build_vms(settings)

    def desktops(store: DesktopStore) -> DesktopStore:
        return SharedDesktops(store if pool is None else VmDesktops(store, pool))

    match settings.database:
        case None:
            return Stores(FileRunStore(data_dir, files), FileProjectStore(data_dir), FileMemoryStore(data_dir),
                          desktops(FileDesktopStore(data_dir, sealer)), FileAllowStore(data_dir))
        case "mongodb":
            database = connect(settings.database_url, RUN_INDEXES | MEMORY_INDEXES)
            return Stores(MongoRunStore(database, files), MongoProjectStore(database), MongoMemoryStore(database),
                          desktops(MongoDesktopStore(database, sealer)), MongoAllowStore(database))
        case other:
            raise ValueError(f"no store for {other}")
