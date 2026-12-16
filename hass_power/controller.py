"""
Single source of truth for the state of the outlet, shared by all UI.

Everything here runs on the GTK main thread except _work(), which does
the HTTP calls in a worker thread and hands its result back.
"""

import logging
import threading
from dataclasses import replace
from enum import Enum, auto
from gettext import gettext as _

from blinker import Signal
from gi.repository import GLib

from .ha_client import HAClient, HAConnectionError, HAError
from .settings import HassSettings, get_settings, save_settings

logger = logging.getLogger(__name__)

MIN_POLL_INTERVAL = 2
CONNECTION_FIELDS = ("base_url", "token", "entity_id", "verify_tls")


class PowerState(Enum):
    UNKNOWN = auto()
    ON = auto()
    OFF = auto()
    UNAVAILABLE = auto()
    BUSY = auto()
    NOT_CONFIGURED = auto()
    ERROR = auto()


_HA_STATES = {
    "on": PowerState.ON,
    "off": PowerState.OFF,
    "unavailable": PowerState.UNAVAILABLE,
}


class PowerController:
    """
    Callers are responsible for safety prompts and for the machine; this
    class switches the outlet as soon as it is told to.
    """

    def __init__(self):
        self.changed = Signal()
        self.state = PowerState.UNKNOWN
        self.error: str | None = None
        self._timer: int | None = None
        self._closed = False
        self._in_flight = False
        # Requested while another call was in flight; the latest wins.
        self._pending: bool | None = None
        # Bumped when the connection settings change, to recognize
        # results that belong to the previous ones.
        self._generation = 0

    @property
    def settings(self) -> HassSettings:
        return get_settings()

    @property
    def status_text(self) -> str:
        """The state, or what is wrong, in words for the user."""
        if self.error:
            return self.error
        if self.state == PowerState.NOT_CONFIGURED:
            return self.settings.problem() or _("Not configured")
        return {
            PowerState.ON: _("On"),
            PowerState.OFF: _("Off"),
            PowerState.BUSY: _("Switching\u2026"),
            PowerState.UNAVAILABLE: _("Unavailable"),
        }.get(self.state, _("Unknown"))

    def start(self) -> None:
        """Begin polling, or restart it with the current interval."""
        self.stop()
        if self._closed:
            return
        interval = max(MIN_POLL_INTERVAL, self.settings.poll_interval)
        self._timer = GLib.timeout_add_seconds(interval, self._on_timer)
        self.refresh()

    def stop(self) -> None:
        """Stop polling. A call that is already running still finishes."""
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None

    def close(self) -> None:
        """
        Stop for good. An open settings page may outlive the addon, and
        saving a setting there must not start the polling again.
        """
        self._closed = True
        self.stop()

    def refresh(self) -> None:
        """Read the state now, unless a call is already in flight."""
        if not self.settings.configured:
            self._set_state(PowerState.NOT_CONFIGURED)
        elif not self._in_flight:
            self._launch(None)

    def turn_on(self) -> None:
        self._switch(True)

    def turn_off(self) -> None:
        self._switch(False)

    def toggle(self) -> None:
        """
        Switch to the opposite state. When the state is not known this
        only refreshes it, so it can never power the laser by surprise.
        """
        if self.state == PowerState.ON:
            self.turn_off()
        elif self.state == PowerState.OFF:
            self.turn_on()
        elif self.state != PowerState.BUSY:
            self.refresh()

    def update_settings(self, **changes) -> None:
        """Save the changed settings and restart polling with them."""
        settings = self.settings
        updated = replace(settings, **changes)
        save_settings(updated)
        reconnect = any(
            getattr(settings, name) != getattr(updated, name)
            for name in CONNECTION_FIELDS
        )
        for name in changes:
            setattr(settings, name, getattr(updated, name))
        if reconnect:
            self._generation += 1
            # It was meant for the previous outlet.
            self._pending = None
            self.state = PowerState.UNKNOWN
            self.error = None
        # Also covers settings that only affect the UI.
        self.changed.send(self)
        self.start()

    def _on_timer(self) -> bool:
        self.refresh()
        return GLib.SOURCE_CONTINUE

    def _switch(self, on: bool) -> None:
        if not self.settings.configured:
            self._set_state(PowerState.NOT_CONFIGURED)
            return
        if self._in_flight:
            self._pending = on
        else:
            self._launch(on)
        self._set_state(PowerState.BUSY)

    def _launch(self, on: bool | None) -> None:
        """Start a worker that switches the outlet, or only reads it."""
        self._in_flight = True
        threading.Thread(
            target=self._work,
            args=(self._generation, replace(self.settings), on),
            name="hass-power",
            daemon=True,
        ).start()

    def _work(
        self, generation: int, settings: HassSettings, on: bool | None
    ) -> None:
        error = None
        try:
            client = HAClient(
                settings.base_url, settings.token, settings.verify_tls
            )
            entity_id = settings.entity_id
            if on is None:
                reported = client.get_state(entity_id)
            else:
                if on:
                    client.turn_on(entity_id)
                else:
                    client.turn_off(entity_id)
                reported = client.wait_for_state(
                    entity_id, "on" if on else "off"
                )
            state = _HA_STATES.get(reported, PowerState.UNKNOWN)
        except HAConnectionError as e:
            state, error = PowerState.UNAVAILABLE, str(e)
        except HAError as e:
            state, error = PowerState.ERROR, str(e)
        except Exception:
            # Without a result, no further call would ever be made.
            logger.exception("Unexpected error talking to Home Assistant")
            state, error = PowerState.ERROR, _("Unexpected error, see log.")
        GLib.idle_add(self._finish, generation, state, error)

    def _finish(
        self, generation: int, state: PowerState, error: str | None
    ) -> bool:
        self._in_flight = False
        pending, self._pending = self._pending, None
        if pending is not None:
            self._launch(pending)
        elif generation != self._generation:
            self.refresh()
        else:
            self._set_state(state, error)
        return GLib.SOURCE_REMOVE

    def _set_state(self, state: PowerState, error: str | None = None) -> None:
        if (state, error) == (self.state, self.error):
            return
        self.state = state
        self.error = error
        self.changed.send(self)


_controller: PowerController | None = None


def get_controller() -> PowerController:
    global _controller
    if _controller is None:
        _controller = PowerController()
    return _controller
