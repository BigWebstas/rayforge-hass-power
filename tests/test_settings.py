import importlib
import stat
import sys
import types

import pytest


@pytest.fixture
def mod(monkeypatch, tmp_path):
    """hass_power.settings, with a stub in place of rayforge.config."""
    config = types.ModuleType("rayforge.config")
    config.get_addon_data_dir = lambda name: tmp_path
    monkeypatch.setitem(
        sys.modules, "rayforge", types.ModuleType("rayforge")
    )
    monkeypatch.setitem(sys.modules, "rayforge.config", config)
    monkeypatch.delitem(sys.modules, "hass_power.settings", raising=False)
    yield importlib.import_module("hass_power.settings")
    sys.modules.pop("hass_power.settings", None)


def valid(mod, **changes):
    values = {"base_url": "http://ha.local:8123", "token": "secret"}
    return mod.HassSettings(**(values | changes))


def test_missing_file_gives_defaults(mod):
    assert mod.load_settings() == mod.HassSettings()


@pytest.mark.parametrize(
    "content", [b"token: [secret", b"- a\n- b\n", b"just text", b"\xff\xfe\x00"]
)
def test_corrupt_file_gives_defaults(mod, caplog, content):
    mod.settings_path().write_bytes(content)
    assert mod.load_settings() == mod.HassSettings()
    assert caplog.records
    assert "secret" not in caplog.text


def test_round_trip(mod):
    settings = valid(
        mod, display_name="Läser", poll_interval=9, verify_tls=False
    )
    mod.save_settings(settings)
    assert mod.load_settings() == settings


def test_invalid_types_are_ignored(mod):
    mod.settings_path().write_text(
        "base_url: 5\npoll_interval: true\nverify_tls: 'false'\n"
        "connect_delay: soon\nauto_off_delay: 60\nunknown: 1\n"
    )
    assert mod.load_settings() == mod.HassSettings(auto_off_delay=60)


def test_save_is_private_and_leaves_no_temp_file(mod, tmp_path):
    stale = tmp_path / "settings.tmp"
    stale.write_text("stale")
    stale.chmod(0o644)
    mod.save_settings(valid(mod))
    path = mod.settings_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert list(tmp_path.iterdir()) == [path]


def test_failed_save_keeps_old_file(mod, monkeypatch):
    mod.save_settings(valid(mod))

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(mod.yaml, "safe_dump", fail)
    with pytest.raises(OSError):
        mod.save_settings(valid(mod, token="new"))
    assert mod.load_settings().token == "secret"


def test_get_settings_is_cached(mod):
    assert mod.get_settings() is mod.get_settings()


def test_repr_hides_token(mod):
    assert "secret" not in repr(valid(mod))


def test_configured(mod):
    assert valid(mod).configured
    for name in ("base_url", "token", "entity_id"):
        assert not valid(mod, **{name: ""}).configured


def test_problem(mod):
    assert valid(mod).problem() is None
    for url in ("", "ha.local:8123", "ftp://ha.local", "http://", "http://["):
        assert "URL" in valid(mod, base_url=url).problem()
    assert "token" in valid(mod, token="").problem()
    for entity in ("", "laser", "switch.", ".laser"):
        assert "entity" in valid(mod, entity_id=entity).problem()
