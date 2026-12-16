"""Power button for the header bar of the main window."""

from collections.abc import Callable
from gettext import gettext as _

from gi.repository import Gtk

from .controller import PowerController, PowerState


POWER_ICON = "system-shutdown-symbolic"
WARNING_ICON = "dialog-warning-symbolic"
# The outlet may be on or off; must not look like a plain "off".
NOT_KNOWN = (PowerState.UNKNOWN, PowerState.UNAVAILABLE, PowerState.ERROR)


class PowerButton(Gtk.ToggleButton):
    """
    Shows the state of the outlet. Clicking does not switch it directly
    but calls on_request(want_on), so the caller can ask first.
    """

    def __init__(
        self, controller: PowerController, on_request: Callable[[bool], None]
    ):
        super().__init__(icon_name=POWER_ICON)
        self._controller = controller
        self._on_request = on_request
        self._syncing = False
        self._header_bar = None
        self.connect("toggled", self._on_toggled)
        self._sync()

    def _on_controller_changed(self, _sender):
        self._sync()

    def _sync(self):
        controller = self._controller
        state = controller.state
        name = controller.settings.display_name
        self._syncing = True
        try:
            # While busy, keep showing the last confirmed state.
            if state != PowerState.BUSY:
                self.set_active(state == PowerState.ON)
                self.set_icon_name(
                    WARNING_ICON if state in NOT_KNOWN else POWER_ICON
                )
            if state == PowerState.ON:
                self.add_css_class("suggested-action")
            else:
                self.remove_css_class("suggested-action")
            self.set_sensitive(
                state not in (PowerState.BUSY, PowerState.NOT_CONFIGURED)
            )
            self.set_tooltip_text(f"{name}: {controller.status_text}")
            self.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [_("{name} Power").format(name=name)],
            )
        finally:
            self._syncing = False

    def _on_toggled(self, _button):
        if self._syncing:
            return
        want_on = self.get_active()
        # GTK has already flipped the button; show the real state until
        # Home Assistant confirms a new one.
        self._sync()
        if self._controller.state in (PowerState.ON, PowerState.OFF):
            self._on_request(want_on)
        else:
            # Not knowing the state, only retry reading it: a click must
            # not power the laser by surprise.
            self._controller.refresh()


def attach(main_window, button: PowerButton) -> None:
    """Add the button to the header bar, unless it is already there."""
    if button._header_bar is not None:
        return
    button._header_bar = main_window.header_bar
    button._header_bar.pack_end(button)
    button._controller.changed.connect(button._on_controller_changed)
    button._sync()


def detach(button: PowerButton) -> None:
    """Remove the button from the header bar and stop following changes."""
    if button._header_bar is None:
        return
    button._controller.changed.disconnect(button._on_controller_changed)
    button._header_bar.remove(button)
    button._header_bar = None
