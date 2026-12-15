import importlib
import sys
import types

import pytest


class FakeSignal:
    def __init__(self):
        self._receivers = []

    def connect(self, receiver):
        self._receivers.append(receiver)

    def send(self, sender):
        for receiver in self._receivers:
            receiver(sender)


@pytest.fixture
def addon_modules(monkeypatch, tmp_path):
    """
    Import function for hass_power modules that need Rayforge or the
    libraries it bundles. Those are stubbed, and every test gets freshly
    imported modules.
    """
    config = types.ModuleType("rayforge.config")
    config.get_addon_data_dir = lambda name: tmp_path
    repository = types.ModuleType("gi.repository")
    repository.GLib = types.SimpleNamespace()
    blinker = types.ModuleType("blinker")
    blinker.Signal = FakeSignal
    stubs = {
        "blinker": blinker,
        "rayforge": types.ModuleType("rayforge"),
        "rayforge.config": config,
        "gi": types.ModuleType("gi"),
        "gi.repository": repository,
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)

    def forget():
        for name in ("settings", "controller"):
            sys.modules.pop(f"hass_power.{name}", None)

    forget()
    yield lambda name: importlib.import_module(f"hass_power.{name}")
    forget()
