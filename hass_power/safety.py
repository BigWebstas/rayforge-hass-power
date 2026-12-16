"""
Guards in front of the outlet: asks before cutting power to a machine in
use, then stops the job and disconnects before the power goes away.
"""

import logging
from gettext import gettext as _

from gi.repository import Adw, GLib

from rayforge.context import get_context
from rayforge.machine.driver.driver import DeviceStatus
from rayforge.shared.tasker import task_mgr

logger = logging.getLogger(__name__)

# How long to wait for the job to stop, and then for the disconnect. The
# user has confirmed by then, so power is cut even if the machine hangs.
STEP_TIMEOUT_MS = 3000
CHECK_INTERVAL_MS = 100


class _PowerOff:
    """One power-off request, from the prompt to the outlet."""

    def __init__(self, main_window, controller, settings):
        self._window = main_window
        self._controller = controller
        self._settings = settings

    def begin(self) -> None:
        machine = self._machine()
        running = self._job_running(machine)
        if running or (
            self._settings.confirm_off_when_connected
            and machine is not None
            and machine.is_connected()
        ):
            self._ask(running)
        else:
            self._stop_job()

    def _machine(self):
        """The machine running the job, or else the active machine."""
        context = get_context()
        monitor = self._window.machine_cmd.current_monitor
        if monitor is not None:
            # The user may have selected another machine since it started.
            machine = context.machine_mgr.get_machine_by_id(
                monitor.status.machine_id
            )
            if machine is not None:
                return machine
        return context.machine

    def _job_running(self, machine) -> bool:
        if self._window.machine_cmd.is_job_running:
            return True
        # Also covers jobs that Rayforge did not start itself. After a
        # disconnect the last reported status is meaningless.
        return (
            machine is not None
            and machine.is_connected()
            and machine.device_state.status == DeviceStatus.RUN
        )

    def _ask(self, running: bool) -> None:
        if running:
            body = _(
                "A job is running. It will be stopped before the power "
                "is cut."
            )
        else:
            body = _("The machine is still connected.")
        dialog = Adw.AlertDialog(
            heading=_("Cut power to {name}?").format(
                name=self._settings.display_name
            ),
            body=body,
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("off", _("Power Off"))
        dialog.set_response_appearance(
            "off", Adw.ResponseAppearance.DESTRUCTIVE
        )
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_response, running)
        dialog.present(self._window)

    def _on_response(self, _dialog, response: str, asked_running) -> None:
        if response != "off":
            _finish(self)
        elif not asked_running and self._job_running(self._machine()):
            # Started while the prompt was open, so it was not confirmed.
            self._ask(True)
        else:
            self._stop_job()

    def _stop_job(self) -> None:
        machine = self._machine()
        if machine is None or not self._job_running(machine):
            self._disconnect(machine)
            return
        try:
            self._window.machine_cmd.cancel_job(machine)
        except Exception:
            logger.exception("Could not stop the job before power-off")
        remaining = STEP_TIMEOUT_MS // CHECK_INTERVAL_MS

        def check():
            nonlocal remaining
            remaining -= 1
            # cancel_job() only queues the stop. Disconnecting before it
            # was sent could leave the machine running.
            stopping = (
                self._job_running(machine)
                or task_mgr.get_task("cancel-job") is not None
            )
            if stopping and remaining > 0:
                return GLib.SOURCE_CONTINUE
            if stopping:
                logger.warning("The job did not stop, cutting power anyway")
            self._disconnect(machine)
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(CHECK_INTERVAL_MS, check)

    def _disconnect(self, machine) -> None:
        if (
            machine is None
            or not self._settings.disconnect_before_off
            or not machine.is_connected()
        ):
            self._cut_power()
            return
        done = False

        def proceed(*_args):
            nonlocal done
            if not done:
                done = True
                self._cut_power()
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(STEP_TIMEOUT_MS, proceed)
        task_mgr.add_coroutine(
            lambda _context: machine.disconnect(),
            key="hass-power-disconnect",
            when_done=proceed,
        )

    def _cut_power(self) -> None:
        _finish(self)
        self._controller.turn_off()


_active: _PowerOff | None = None


def _finish(request: _PowerOff) -> None:
    global _active
    if _active is request:
        _active = None


def request_power_off(main_window, controller, settings) -> None:
    """
    Turn the outlet off, asking first when the machine is in use. Does
    nothing while an earlier request is still waiting for an answer.
    """
    global _active
    if _active is not None:
        return
    request = _PowerOff(main_window, controller, settings)
    _active = request
    try:
        request.begin()
    except Exception:
        # Otherwise every later request would be ignored.
        _finish(request)
        raise


def request_power_on(controller) -> None:
    controller.turn_on()
