"""
Frontend hooks: a Tools menu toggle, a header-bar power button and a
Settings page for the Home Assistant outlet.
"""

import logging
from gettext import gettext as _

from gi.repository import Adw, Gio, GLib

from rayforge.core.hooks import hookimpl
from rayforge.ui_gtk.action_registry import MenuPlacement, action_registry

from . import ADDON_NAME, header_button
from .automation import PowerAutomation
from .controller import PowerState, get_controller
from .safety import request_power_off, request_power_on
from .settings_page import HassPowerSettingsPage

logger = logging.getLogger(__name__)

TOGGLE_ACTION = "hass-power-toggle"


class PowerFrontend:
    """Everything the addon adds to one main window."""

    def __init__(self, window):
        self.window = window
        self.controller = get_controller()
        self.automation = PowerAutomation(window, self.controller)
        self.button = header_button.PowerButton(self.controller, self.request)
        self.started = False
        self._previous = self.controller.state
        self.action = Gio.SimpleAction.new_stateful(
            TOGGLE_ACTION, None, GLib.Variant.new_boolean(False)
        )
        self.action.connect("change-state", self._on_change_state)
        self._sync()
        action_registry.register(
            action_name=TOGGLE_ACTION,
            action=self.action,
            addon_name=ADDON_NAME,
            label=self._label(),
            menu=MenuPlacement(menu_id="tools", priority=80),
        )
        self.controller.changed.connect(self._on_controller_changed)
        action_registry.changed.connect(self._on_registry_changed)

    def start(self) -> None:
        if self.started:
            return
        self.started = True
        header_button.attach(self.window, self.button)
        self.automation.start()
        self.controller.start()
        if not self.controller.settings.configured:
            self._toast(
                _("Set up the power switch in Settings → {page}").format(
                    page=_("Home Assistant Power")
                )
            )

    def close(self) -> None:
        action_registry.changed.disconnect(self._on_registry_changed)
        self.controller.changed.disconnect(self._on_controller_changed)
        self.automation.stop()
        self.controller.close()
        header_button.detach(self.button)

    def request(self, want_on: bool) -> None:
        """Switch the outlet, asking first where that is needed."""
        if want_on:
            request_power_on(self.controller)
        else:
            request_power_off(
                self.window, self.controller, self.controller.settings
            )

    def _label(self) -> str:
        name = self.controller.settings.display_name
        # Menus treat a single underscore as a keyboard mnemonic.
        return _("{name} Power").format(name=name).replace("_", "__")

    def _toast(self, text: str) -> None:
        self.window.toast_overlay.add_toast(
            Adw.Toast(title=text, use_markup=False)
        )

    def _on_change_state(self, _action, _value) -> None:
        # The action keeps its state until Home Assistant confirms a new
        # one. Not knowing the state, only retry reading it.
        state = self.controller.state
        if state in (PowerState.ON, PowerState.OFF):
            self.request(state == PowerState.OFF)
        else:
            self.controller.refresh()

    def _sync(self) -> None:
        state = self.controller.state
        # While busy, keep showing the last confirmed state.
        if state != PowerState.BUSY:
            self.action.set_state(
                GLib.Variant.new_boolean(state == PowerState.ON)
            )
        self.action.set_enabled(
            state not in (PowerState.BUSY, PowerState.NOT_CONFIGURED)
        )

    def _on_controller_changed(self, controller) -> None:
        self._sync()
        previous, self._previous = self._previous, controller.state
        # Polling errors only show on the button, but whoever switched
        # the outlet must learn that it did not work.
        if previous == PowerState.BUSY and controller.error:
            self._toast(
                f"{controller.settings.display_name}: {controller.error}"
            )
        info = action_registry.get(TOGGLE_ACTION)
        if info is not None and info.label != self._label():
            info.label = self._label()
            action_registry.changed.send(action_registry)

    def _on_registry_changed(self, _sender) -> None:
        """
        Rayforge removes the action when the addon is disabled, updated
        or uninstalled. on_unload would only cover the first of these.
        """
        info = action_registry.get(TOGGLE_ACTION)
        if info is None or info.action is not self.action:
            _close_frontend()


_frontend: PowerFrontend | None = None


def _close_frontend() -> None:
    global _frontend
    frontend, _frontend = _frontend, None
    if frontend is not None:
        frontend.close()


def _set_up() -> None:
    """
    Rayforge calls register_actions while building the window, and again
    whenever any addon is enabled, so this must be idempotent.
    """
    global _frontend
    window = action_registry.window
    if window is None:
        return
    if _frontend is None:
        _frontend = PowerFrontend(window)
    # Enabled while Rayforge is running: main_window_ready has already
    # fired, so start from here.
    if window.get_realized():
        _frontend.start()


def _set_up_if_installed_at_runtime() -> bool:
    """
    Installing from the Addon Manager loads this module into a running
    Rayforge without calling register_actions or main_window_ready. At
    normal startup the window does not exist yet, or setup already ran.
    """
    _set_up()
    return GLib.SOURCE_REMOVE


GLib.idle_add(_set_up_if_installed_at_runtime)


@hookimpl
def register_actions(action_registry):
    _set_up()


@hookimpl
def register_settings_pages(settings_page_registry):
    settings_page_registry.register(
        HassPowerSettingsPage, addon_name=ADDON_NAME
    )


@hookimpl
def main_window_ready(main_window):
    if _frontend is not None:
        _frontend.start()


@hookimpl
def on_job_started(status):
    if _frontend is not None:
        _frontend.automation.on_job_started()


@hookimpl
def on_job_finished(status, outcome):
    if _frontend is not None:
        _frontend.automation.on_job_finished(status, outcome)
