import asyncio
import base64
import json
import os
from dataclasses import replace

import pytest

from computer_use.adapters import build_stores
from computer_use.config import Settings
from computer_use.storage.desktops import DesktopSpec, SealError, Sealer, Secrets
from computer_use.storage.mongo import MongoDesktopStore

KEY = base64.urlsafe_b64encode(os.urandom(32)).decode()
PC = DesktopSpec("office-pc", "Office PC", "rdp", "pc.example.test", username="sample-user")


@pytest.fixture
async def desktops(store_settings):
    stores = build_stores(replace_key(store_settings, KEY))
    yield stores.desktops
    await stores.runs.close()


def replace_key(settings: Settings, key: str | None) -> Settings:
    return settings.model_copy(update={"secret_key": key and Settings(_env_file=None, secret_key=key).secret_key})


async def test_a_saved_desktop_lists_without_its_secrets_which_open_only_for_connecting(desktops):
    saved = await desktops.save("local", PC, Secrets(password="sample-pass", tools_url="https://pc:8443/?token=t"))

    assert (saved.has_password, saved.has_tools) == (True, True)
    assert await desktops.list("local") == [saved]
    assert "sample-pass" not in repr(saved)
    assert await desktops.secrets("local", "office-pc") == Secrets("sample-pass", "https://pc:8443/?token=t")
    assert await desktops.list("other") == [] and await desktops.secrets("other", "office-pc") == Secrets("", "")


async def test_saving_without_secrets_keeps_them_and_an_empty_one_removes_it(desktops):
    await desktops.save("local", PC, Secrets(password="sample-pass", tools_url="https://pc"))
    renamed = await desktops.save("local", replace(PC, name="Front desk"))
    assert (renamed.name, renamed.has_password) == ("Front desk", True)
    cleared = await desktops.save("local", PC, Secrets(tools_url=""))
    assert (cleared.has_password, cleared.has_tools) == (True, False)


@pytest.mark.parametrize("change", [{"address": "other.example.test"}, {"username": "admin"}, {"kind": "x11"}])
async def test_pointing_a_desktop_elsewhere_drops_its_secrets(desktops, change):
    await desktops.save("local", PC, Secrets(password="sample-pass"))
    moved = await desktops.save("local", replace(PC, **change))
    assert moved.has_password is False
    assert await desktops.secrets("local", "office-pc") == Secrets("", "")


async def test_a_shared_desktop_is_every_users_to_use_and_its_owners_to_change(desktops):
    shared = await desktops.save("alice", replace(PC, shared=True), Secrets(password="sample-pass"))

    assert await desktops.list("bob") == [shared] and await desktops.get("bob", "office-pc") == shared
    assert await desktops.secrets("bob", "office-pc") == Secrets("sample-pass", "")  # sealed to alice, opened as hers
    with pytest.raises(ValueError, match="theirs to change"):
        await desktops.save("bob", replace(PC, name="Mine now"))
    assert await desktops.delete("bob", "office-pc") is False
    assert await desktops.list("alice") == [shared]

    await desktops.save("alice", PC)  # hers alone again
    assert await desktops.list("bob") == [] and await desktops.secrets("bob", "office-pc") == Secrets("", "")


async def test_a_desktop_is_not_shared_under_an_id_another_user_saved(desktops):
    await desktops.save("bob", PC)  # his alone: under one id the two would share a session and a run lock
    with pytest.raises(ValueError, match="under this id"):
        await desktops.save("alice", replace(PC, shared=True))
    assert await desktops.list("alice") == [] and await desktops.owners("office-pc") == ["bob"]

    await desktops.save("alice", PC)  # each their own, neither shared
    assert sorted(await desktops.owners("office-pc")) == ["alice", "bob"]
    with pytest.raises(ValueError, match="under this id"):
        await desktops.save("alice", replace(PC, shared=True))


async def test_a_deleted_desktop_is_gone(desktops):
    await desktops.save("local", PC)
    assert await desktops.delete("local", "office-pc") is True
    assert await desktops.list("local") == [] and await desktops.delete("local", "office-pc") is False


@pytest.mark.parametrize("bad, message", [
    ({"id": "Office PC"}, "id"), ({"name": "  "}, "name"), ({"kind": "vnc"}, "kind"), ({"address": ""}, "address"),
    ({"username": "sample-user\n/admin"}, "one line"),
])
async def test_a_malformed_desktop_is_refused(desktops, bad, message):
    with pytest.raises(ValueError, match=message):
        await desktops.save("local", replace(PC, **bad))


async def test_without_a_key_a_desktop_saves_but_a_secret_does_not(tmp_path):
    store = build_stores(Settings(_env_file=None, data_dir=tmp_path)).desktops
    assert (await store.save("local", PC)).has_password is False
    with pytest.raises(ValueError, match="CU_SECRET_KEY"):
        await store.save("local", PC, Secrets(password="sample-pass"))


async def test_secrets_never_reach_the_file_in_the_clear_and_do_not_open_with_another_key(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, secret_key=KEY)
    await build_stores(settings).desktops.save("local", PC, Secrets(password="sample-pass"))
    assert "sample-pass" not in (tmp_path / "users" / "local" / "desktops.json").read_text()
    other = build_stores(settings.model_copy(update={"secret_key": Settings(
        _env_file=None, secret_key=base64.urlsafe_b64encode(os.urandom(32)).decode()).secret_key})).desktops
    with pytest.raises(SealError):
        await other.secrets("local", "office-pc")


async def test_a_sealed_secret_moved_to_another_desktop_or_user_does_not_open(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, secret_key=KEY)
    store = build_stores(settings).desktops
    await store.save("local", PC, Secrets(password="sample-pass"))
    await store.save("local", replace(PC, id="front-desk", name="Front desk"))
    path = tmp_path / "users" / "local" / "desktops.json"
    stored = json.loads(path.read_text())
    stored[1]["password"] = stored[0]["password"]
    path.write_text(json.dumps(stored))
    with pytest.raises(SealError):
        await store.secrets("local", "front-desk")


def test_a_key_must_be_32_bytes():
    with pytest.raises(ValueError, match="32 bytes"):
        Sealer("short")


async def test_independent_writers_cannot_save_two_desktops_under_the_same_visible_name(store_settings):
    left, right = build_stores(store_settings), build_stores(store_settings)
    label = "桌" * 80
    try:
        results = await asyncio.gather(
            left.desktops.save("alice", replace(PC, id="one", name=label + " A")),
            right.desktops.save("alice", replace(PC, id="two", name=label + " B")),
            return_exceptions=True,
        )
        saved, = [result for result in results if isinstance(result, DesktopSpec)]
        refused, = [result for result in results if isinstance(result, ValueError)]
        assert str(refused) == f"a computer named {label} is saved already"
        assert await left.desktops.list("alice") == [saved]
        assert (await right.desktops.save("bob", replace(PC, name=label))).name == label
        assert (await right.desktops.save("alice", saved)).id == saved.id
        other = await left.desktops.save("alice", replace(PC, id="other", name="Other"))
        with pytest.raises(ValueError, match="is saved already"):
            await right.desktops.save("alice", replace(other, name=label))
        assert await left.desktops.get("alice", "other") == other
        assert await left.desktops.delete("alice", saved.id)
        assert (await right.desktops.save("alice", replace(other, name=label))).name == label
    finally:
        await asyncio.gather(left.runs.close(), right.runs.close())


async def test_concurrent_edits_to_one_desktop_keep_fields_that_each_writer_omitted(desktops, monkeypatch):
    await desktops.save("local", PC)
    if isinstance(desktops, MongoDesktopStore):
        # Both requests have read the initial record before either writes.
        reads = 0
        both_read = asyncio.Event()
        original = desktops.desktops.find_one

        async def synchronized_read(*args, **kwargs):
            nonlocal reads
            result = await original(*args, **kwargs)
            reads += 1
            if reads == 2:
                both_read.set()
            await asyncio.wait_for(both_read.wait(), 3)
            return result

        monkeypatch.setattr(desktops.desktops, "find_one", synchronized_read)
    await asyncio.gather(
        desktops.save("local", PC, Secrets(password="sample-pass")),
        desktops.save("local", PC, Secrets(tools_url="https://pc.test")),
    )
    assert await desktops.secrets("local", PC.id) == Secrets("sample-pass", "https://pc.test")
