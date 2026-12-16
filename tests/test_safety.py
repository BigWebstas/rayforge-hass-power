from types import SimpleNamespace

import pytest


class FakeGLib:
    SOURCE_CONTINUE = True
    SOURCE_REMOVE = False

    def __init__(self):
        self.now = 0
        self.timers = []

    def timeout_add(self, delay, func):
        self.timers.append([self.now + delay, delay, func])

    def advance(self, ms):
        end = self.now + ms
        while due := [t for t in self.timers if t[0] <= end]:
            timer = min(due, key=lambda t: t[0])
            self.now = timer[0]
            if timer[2]():
                timer[0] += timer[1]
            else:
                self.timers.remove(timer)
        self.now = end


class Env:
    """A connected machine whose jobs and tasks finish on demand."""

    def __init__(self, monkeypatch, mod):
        self.mod = mod
        self.log = []
        self.dialogs = []
        self.disconnected = None
        self.stop_works = True
        self.cancel_task = None
        env = self
        status = mod.DeviceStatus
        self.machine = SimpleNamespace(
            connected=True,
            is_connected=lambda: self.machine.connected,
            device_state=SimpleNamespace(status=status.IDLE),
            disconnect=lambda: None,
        )
        self.context = SimpleNamespace(
            machine=self.machine,
            machine_mgr=SimpleNamespace(
                get_machine_by_id={"m1": self.machine}.get
            ),
        )
        self.cmd = SimpleNamespace(
            is_job_running=False,
            current_monitor=None,
            cancel_job=self._cancel_job,
        )
        self.window = SimpleNamespace(machine_cmd=self.cmd)
        self.settings = SimpleNamespace(
            display_name="Laser",
            confirm_off_when_connected=True,
            disconnect_before_off=True,
        )
        self.controller = SimpleNamespace(
            turn_on=lambda: self.log.append("on"),
            turn_off=lambda: self.log.append("off"),
        )

        class FakeDialog:
            def __init__(self, heading, body):
                self.heading, self.body = heading, body
                env.dialogs.append(self)

            def connect(self, signal, func, *args):
                self.respond = lambda r: func(self, r, *args)

            def present(self, window):
                assert window is env.window

            def __getattr__(self, name):
                return lambda *args: None

        def add_coroutine(coro, key, when_done):
            env.log.append("disconnect")
            env.disconnected = when_done

        self.glib = FakeGLib()
        adw = SimpleNamespace(
            AlertDialog=FakeDialog,
            ResponseAppearance=SimpleNamespace(DESTRUCTIVE=1),
        )
        tasks = SimpleNamespace(
            add_coroutine=add_coroutine,
            get_task=lambda key: self.cancel_task,
        )
        monkeypatch.setattr(mod, "GLib", self.glib)
        monkeypatch.setattr(mod, "Adw", adw)
        monkeypatch.setattr(mod, "task_mgr", tasks)
        monkeypatch.setattr(mod, "get_context", lambda: self.context)

    def _cancel_job(self, machine):
        assert machine is self.machine
        self.log.append("cancel")
        if self.stop_works:
            self.end_job()

    def start_job(self):
        self.cmd.is_job_running = True
        self.cmd.current_monitor = SimpleNamespace(
            status=SimpleNamespace(machine_id="m1")
        )

    def end_job(self):
        self.cmd.is_job_running = False
        self.cmd.current_monitor = None

    def request(self):
        self.mod.request_power_off(self.window, self.controller, self.settings)


@pytest.fixture
def env(monkeypatch, addon_modules):
    return Env(monkeypatch, addon_modules("safety"))


@pytest.mark.parametrize("no_machine", [True, False])
def test_not_connected_needs_no_dialog(env, no_machine):
    env.machine.connected = False
    if no_machine:
        env.context.machine = None
    env.request()
    assert env.dialogs == []
    assert env.log == ["off"]


def test_stale_status_of_disconnected_machine_is_ignored(env):
    env.machine.connected = False
    env.machine.device_state.status = env.mod.DeviceStatus.RUN
    env.request()
    assert env.log == ["off"]


def test_cancel_leaves_outlet_on(env):
    env.request()
    (dialog,) = env.dialogs
    assert "Laser" in dialog.heading
    dialog.respond("cancel")
    env.glib.advance(10000)
    assert env.log == []
    env.request()
    assert len(env.dialogs) == 2


def test_connected_disconnects_before_off(env):
    env.request()
    env.dialogs[0].respond("off")
    assert env.log == ["disconnect"]
    env.disconnected(None)
    assert env.log == ["disconnect", "off"]
    env.glib.advance(10000)
    assert env.log == ["disconnect", "off"]


def test_hanging_disconnect_times_out(env):
    env.request()
    env.dialogs[0].respond("off")
    env.glib.advance(2900)
    assert env.log == ["disconnect"]
    env.glib.advance(200)
    env.disconnected(None)
    assert env.log == ["disconnect", "off"]


def test_settings_turn_off_prompt_and_disconnect(env):
    env.settings.confirm_off_when_connected = False
    env.settings.disconnect_before_off = False
    env.request()
    assert env.dialogs == []
    assert env.log == ["off"]


def test_job_always_asks_and_is_cancelled_first(env):
    env.settings.confirm_off_when_connected = False
    env.start_job()
    env.request()
    assert "job is running" in env.dialogs[0].body
    assert env.log == []
    env.dialogs[0].respond("off")
    env.glib.advance(100)
    env.disconnected(None)
    assert env.log == ["cancel", "disconnect", "off"]


def test_waits_until_stop_was_sent(env):
    env.start_job()
    env.cancel_task = object()
    env.request()
    env.dialogs[0].respond("off")
    env.glib.advance(1000)
    assert env.log == ["cancel"]
    env.cancel_task = None
    env.glib.advance(100)
    assert env.log == ["cancel", "disconnect"]


def test_job_that_does_not_stop_loses_power_anyway(env):
    env.stop_works = False
    env.start_job()
    env.request()
    env.dialogs[0].respond("off")
    env.glib.advance(2900)
    assert env.log == ["cancel"]
    env.glib.advance(3200)
    assert env.log == ["cancel", "disconnect", "off"]


def test_job_not_started_by_rayforge(env):
    env.settings.confirm_off_when_connected = False
    env.machine.device_state.status = env.mod.DeviceStatus.RUN
    env.request()
    assert "job is running" in env.dialogs[0].body


def test_job_on_other_machine_than_the_active_one(env):
    env.start_job()
    env.context.machine = None
    env.request()
    env.dialogs[0].respond("off")
    assert env.log == ["cancel"]


def test_job_started_while_prompt_is_open_asks_again(env):
    env.request()
    env.start_job()
    env.dialogs[0].respond("off")
    assert env.log == []
    assert "job is running" in env.dialogs[1].body
    env.dialogs[1].respond("off")
    assert env.log == ["cancel"]


def test_second_request_is_ignored_until_done(env):
    env.request()
    env.request()
    assert len(env.dialogs) == 1
    env.dialogs[0].respond("off")
    env.request()
    assert len(env.dialogs) == 1
    env.disconnected(None)
    env.machine.connected = False
    env.request()
    assert env.log == ["disconnect", "off", "off"]


def test_error_does_not_block_later_requests(env):
    good = env.context
    env.context = None
    with pytest.raises(AttributeError):
        env.request()
    env.context = good
    env.request()
    assert len(env.dialogs) == 1


def test_power_on(env):
    env.mod.request_power_on(env.controller)
    assert env.log == ["on"]


def test_announced_power_off_skips_only_the_connected_prompt(env):
    env.mod.request_power_off(
        env.window, env.controller, env.settings, announced=True
    )
    assert not env.dialogs and env.log == ["disconnect"]


def test_announced_power_off_still_asks_during_a_job(env):
    env.start_job()
    env.mod.request_power_off(
        env.window, env.controller, env.settings, announced=True
    )
    assert len(env.dialogs) == 1 and env.log == []
