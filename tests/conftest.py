import enum
import importlib
import sys
import types

import pytest


class FakeSignal:
    def __init__(self):
        self._receivers = []

    def connect(self, receiver):
        self._receivers.append(receiver)

    def disconnect(self, receiver):
        self._receivers.remove(receiver)

    def send(self, sender):
        for receiver in self._receivers:
            receiver(sender)


MODULES = (
    "settings",
    "controller",
    "safety",
    "header_button",
    "settings_page",
)


def _module(name, **attributes):
    module = types.ModuleType(name)
    vars(module).update(attributes)
    return module


@pytest.fixture
def gtk_modules(monkeypatch, tmp_path):
    """
    Import function for hass_power modules, with Rayforge and blinker
    stubbed but the real GTK. Every test gets freshly imported modules.
    """
    stubs = [
        _module("blinker", Signal=FakeSignal),
        _module("rayforge"),
        _module("rayforge.config", get_addon_data_dir=lambda name: tmp_path),
        _module("rayforge.context", get_context=None),
        _module("rayforge.machine"),
        _module("rayforge.machine.driver"),
        _module(
            "rayforge.machine.driver.driver",
            DeviceStatus=enum.Enum("DeviceStatus", "IDLE RUN"),
        ),
        _module("rayforge.shared"),
        _module("rayforge.shared.tasker", task_mgr=None),
    ]
    for module in stubs:
        monkeypatch.setitem(sys.modules, module.__name__, module)

    def forget():
        for name in MODULES:
            sys.modules.pop(f"hass_power.{name}", None)

    forget()
    yield lambda name: importlib.import_module(f"hass_power.{name}")
    forget()


@pytest.fixture
def addon_modules(gtk_modules, monkeypatch):
    """Like gtk_modules, but for tests that replace GLib and Adw too."""
    repository = _module("gi.repository", GLib=None, Adw=None)
    monkeypatch.setitem(sys.modules, "gi", _module("gi"))
    monkeypatch.setitem(sys.modules, "gi.repository", repository)
    return gtk_modules
