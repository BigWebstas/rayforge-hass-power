"""
Optional automation, off by default: connect the machine after power-on,
and cut the power some time after a job. Never turns the power on.
"""

import logging
from gettext import gettext as _
from gettext import ngettext

from gi.repository import Adw, GLib

from rayforge.context import get_context
from rayforge.machine.job_status import JobKind, JobOutcome
from rayforge.machine.transport import TransportStatus
from rayforge.shared.tasker import task_mgr

from .controller import PowerController, PowerState
from .safety import is_job_running, request_power_off

logger = logging.getLogger(__name__)

# The countdown is announced when it starts and again this long before
# it ends. A toast that stays up throughout would hold back Rayforge's
# own toasts.
WARNING_SECONDS = 30

# Rayforge is connected, or is already trying by itself.
_CONNECTING = (
    TransportStatus.CONNECTED,
    TransportStatus.CONNECTING,
    TransportStatus.SLEEPING,
)
# A failed poll says nothing about the outlet, so it does not stop the
# countdown.
_MAYBE_ON = (PowerState.ON, PowerState.UNAVAILABLE, PowerState.ERROR)


class _Timer:
    """A GLib timeout that can be restarted and cancelled."""

    def __init__(self):
        self._source: int | None = None

    @property
    def active(self) -> bool:
        return self._source is not None

    def start(self, seconds: int, func) -> None:
        self.cancel()

        def fire():
            self._source = None
            func()
            return GLib.SOURCE_REMOVE

        self._source = GLib.timeout_add_seconds(seconds, fire)

    def cancel(self) -> None:
        if self._source is not None:
            GLib.source_remove(self._source)
            self._source = None


class PowerAutomation:
    """The settings are read every time, so changes apply at once."""

    def __init__(self, main_window, controller: PowerController):
        self._window = main_window
        self._controller = controller
        self._running = False
        self._connect_timer = _Timer()
        self._off_timer = _Timer()
        self._toast: Adw.Toast | None = None
        # Last state that Home Assistant confirmed, if any.
        self._confirmed: PowerState | None = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._controller.changed.connect(self._on_controller_changed)
        self._on_controller_changed(self._controller)

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._controller.changed.disconnect(self._on_controller_changed)
        self._connect_timer.cancel()
        self._cancel_power_off()
        self._confirmed = None

    # === Events ===

    def on_job_started(self) -> None:
        self._cancel_power_off()

    def on_job_finished(self, status, outcome) -> None:
        # After a cancelled or failed job somebody has to look at the
        # machine, and framing is usually followed by the actual job.
        if (
            self._running
            and status.kind == JobKind.SEND
            and outcome == JobOutcome.COMPLETED
            and self._controller.settings.auto_off_after_job
            and self._controller.state in _MAYBE_ON
        ):
            self._start_countdown()

    def _on_controller_changed(self, controller) -> None:
        state = controller.state
        settings = controller.settings
        if state not in _MAYBE_ON or not settings.auto_off_after_job:
            self._cancel_power_off()
        if state not in _MAYBE_ON or not settings.auto_connect_after_on:
            self._connect_timer.cancel()

        # Only a confirmed change from off to on counts: finding the
        # outlet on at startup or after an outage is no power-on.
        if state == PowerState.ON:
            if (
                self._confirmed == PowerState.OFF
                and settings.auto_connect_after_on
            ):
                self._connect_timer.start(
                    settings.connect_delay, self._connect_machine
                )
            self._confirmed = state
        elif state == PowerState.OFF:
            self._confirmed = state
        elif state in (PowerState.UNKNOWN, PowerState.NOT_CONFIGURED):
            # It may be a different outlet from here on.
            self._confirmed = None

    # === Connect after power-on ===

    def _connect_machine(self) -> None:
        machine = get_context().machine
        if machine is None or machine.connection_status in _CONNECTING:
            return
        logger.info("Connecting the machine after power-on")
        task_mgr.add_coroutine(
            lambda _context: machine.connect(), key="hass-power-connect"
        )

    # === Power off after a job ===

    def _start_countdown(self) -> None:
        delay = self._controller.settings.auto_off_delay
        self._announce(delay)
        if delay > 2 * WARNING_SECONDS:
            self._off_timer.start(delay - WARNING_SECONDS, self._warn)
        else:
            self._off_timer.start(delay, self._power_off)

    def _warn(self) -> None:
        self._announce(WARNING_SECONDS)
        self._off_timer.start(WARNING_SECONDS, self._power_off)

    def _power_off(self) -> None:
        self._dismiss_toast()
        if is_job_running(self._window):
            # Some machines still work through their buffer when the job
            # counts as finished.
            self._start_countdown()
            return
        logger.info("Cutting the power after the job")
        request_power_off(
            self._window,
            self._controller,
            self._controller.settings,
            announced=True,
        )

    def _cancel_power_off(self) -> None:
        self._off_timer.cancel()
        self._dismiss_toast()

    def _announce(self, seconds: int) -> None:
        if seconds >= 120:
            minutes = round(seconds / 60)
            when = ngettext("{n} minute", "{n} minutes", minutes).format(
                n=minutes
            )
        else:
            when = ngettext("{n} second", "{n} seconds", seconds).format(
                n=seconds
            )
        self._dismiss_toast()
        toast = Adw.Toast(
            title=_("{name} will power off in {time}").format(
                name=self._controller.settings.display_name, time=when
            ),
            use_markup=False,
            button_label=_("Keep On"),
            timeout=min(seconds, WARNING_SECONDS),
            priority=Adw.ToastPriority.HIGH,
        )
        toast.connect("button-clicked", self._on_keep_on)
        toast.connect("dismissed", self._on_toast_dismissed)
        self._toast = toast
        self._window.toast_overlay.add_toast(toast)

    def _on_keep_on(self, _toast) -> None:
        logger.info("Power-off after the job was cancelled")
        self._off_timer.cancel()

    def _on_toast_dismissed(self, toast) -> None:
        if self._toast is toast:
            self._toast = None

    def _dismiss_toast(self) -> None:
        toast, self._toast = self._toast, None
        if toast is not None:
            toast.dismiss()
