from types import SimpleNamespace

import pytest


class FakeGLib:
    SOURCE_REMOVE = False

    def __init__(self):
        self.now = 0
        self.timers = {}
        self.next_id = 0

    def timeout_add_seconds(self, seconds, func):
        self.next_id += 1
        self.timers[self.next_id] = (self.now + seconds, func)
        return self.next_id

    def source_remove(self, source):
        del self.timers[source]

    def advance(self, seconds):
        end = self.now + seconds
        while due := [i for i, t in self.timers.items() if t[0] <= end]:
            first = min(due, key=lambda i: self.timers[i][0])
            self.now, func = self.timers.pop(first)
            assert func() is False
        self.now = end


class Env:
    def __init__(self, monkeypatch, modules):
        self.mod = mod = modules("automation")
        self.states = modules("controller").PowerState
        self.signal = modules("controller").Signal()
        env = self
        self.toasts = []
        self.off = []
        self.connects = 0
        self.job_running = False
        self.glib = FakeGLib()
        self.machine = SimpleNamespace(
            connection_status=mod.TransportStatus.DISCONNECTED,
            connect=lambda: None,
        )
        self.controller = SimpleNamespace(
            changed=self.signal,
            state=self.states.UNKNOWN,
            settings=SimpleNamespace(
                display_name="Laser",
                auto_connect_after_on=True,
                connect_delay=8,
                auto_off_after_job=True,
                auto_off_delay=300,
            ),
        )

        class FakeToast:
            def __init__(self, title, **kwargs):
                self.title, self.shown = title, True
                self.handlers = {}
                env.toasts.append(self)

            def connect(self, signal, func):
                self.handlers[signal] = func

            def dismiss(self):
                self.shown = False
                self.handlers["dismissed"](self)

        def add_coroutine(coro, key):
            coro(None)
            env.connects += 1

        monkeypatch.setattr(mod, "GLib", self.glib)
        monkeypatch.setattr(
            mod,
            "Adw",
            SimpleNamespace(
                Toast=FakeToast, ToastPriority=SimpleNamespace(HIGH=1)
            ),
        )
        monkeypatch.setattr(
            mod, "task_mgr", SimpleNamespace(add_coroutine=add_coroutine)
        )
        monkeypatch.setattr(
            mod, "get_context", lambda: SimpleNamespace(machine=self.machine)
        )
        monkeypatch.setattr(mod, "is_job_running", lambda w: self.job_running)
        monkeypatch.setattr(
            mod,
            "request_power_off",
            lambda *args, announced: self.off.append(announced),
        )
        window = SimpleNamespace(
            toast_overlay=SimpleNamespace(add_toast=lambda toast: None)
        )
        self.automation = mod.PowerAutomation(window, self.controller)
        self.automation.start()

    def state(self, *names):
        for name in names:
            self.controller.state = self.states[name]
            self.signal.send(self.controller)

    def finish_job(self, outcome="COMPLETED", kind="SEND"):
        self.automation.on_job_finished(
            SimpleNamespace(kind=self.mod.JobKind[kind]),
            self.mod.JobOutcome[outcome],
        )

    @property
    def visible(self):
        return [toast.title for toast in self.toasts if toast.shown]


@pytest.fixture
def env(addon_modules, monkeypatch):
    return Env(monkeypatch, addon_modules)


# === Connect after power-on ===


def test_connects_after_the_delay(env):
    env.state("OFF", "BUSY", "ON")
    env.glib.advance(7)
    assert env.connects == 0
    env.glib.advance(1)
    assert env.connects == 1


@pytest.mark.parametrize(
    "states",
    [
        ["ON"],
        ["ON", "UNAVAILABLE", "ON"],
        ["ON", "BUSY", "ON"],
        ["OFF", "UNKNOWN", "ON"],
        ["OFF", "ON", "BUSY", "OFF"],
    ],
)
def test_does_not_connect_without_a_lasting_power_on(env, states):
    env.state(*states)
    env.glib.advance(100)
    assert env.connects == 0


@pytest.mark.parametrize("status", ["CONNECTED", "CONNECTING", "SLEEPING"])
def test_does_not_connect_twice(env, status):
    env.state("OFF", "ON")
    env.machine.connection_status = env.mod.TransportStatus[status]
    env.glib.advance(8)
    assert env.connects == 0


def test_connect_without_a_machine(env):
    env.machine = None
    env.state("OFF", "ON")
    env.glib.advance(8)
    assert env.connects == 0


def test_turning_auto_connect_off_cancels_it(env):
    env.state("OFF", "ON")
    env.controller.settings.auto_connect_after_on = False
    env.state("ON")
    env.glib.advance(8)
    assert env.connects == 0


# === Power off after a job ===


def test_powers_off_after_a_job_with_two_announcements(env):
    env.state("ON")
    env.finish_job()
    assert env.visible == ["Laser will power off in 5 minutes"]
    env.glib.advance(270)
    assert env.visible == ["Laser will power off in 30 seconds"]
    env.glib.advance(29)
    assert env.off == []
    env.glib.advance(1)
    assert env.off == [True]
    assert env.visible == [] and not env.glib.timers


def test_short_delay_is_announced_once(env):
    env.controller.settings.auto_off_delay = 10
    env.state("ON")
    env.finish_job()
    env.glib.advance(10)
    assert env.off == [True]
    assert len(env.toasts) == 1


@pytest.mark.parametrize(
    "cancel",
    [
        lambda env: env.automation.on_job_started(),
        lambda env: env.state("BUSY"),
        lambda env: env.state("OFF"),
        lambda env: env.state("UNKNOWN"),
        lambda env: env.toasts[-1].handlers["button-clicked"](None),
        lambda env: env.automation.stop(),
    ],
)
@pytest.mark.parametrize("after", [5, 280])
def test_countdown_can_be_cancelled(env, cancel, after):
    env.state("ON")
    env.finish_job()
    env.glib.advance(after)
    cancel(env)
    assert not env.glib.timers
    env.glib.advance(1000)
    assert env.off == []


def test_turning_auto_off_off_cancels_the_countdown(env):
    env.state("ON")
    env.finish_job()
    env.controller.settings.auto_off_after_job = False
    env.state("ON")
    assert not env.glib.timers and env.visible == []


def test_failed_poll_does_not_cancel_the_countdown(env):
    env.state("ON")
    env.finish_job()
    env.state("UNAVAILABLE", "ON")
    env.glib.advance(300)
    assert env.off == [True]


def test_waits_again_while_the_machine_is_still_running(env):
    env.state("ON")
    env.finish_job()
    env.job_running = True
    env.glib.advance(300)
    assert env.off == []
    env.job_running = False
    env.glib.advance(300)
    assert env.off == [True]


@pytest.mark.parametrize(
    "state, job",
    [
        ("ON", {"outcome": "CANCELLED"}),
        ("ON", {"outcome": "FAILED"}),
        ("ON", {"kind": "FRAME"}),
        ("OFF", {}),
    ],
)
def test_no_countdown(env, state, job):
    env.state(state)
    env.finish_job(**job)
    assert not env.glib.timers and not env.toasts


def test_does_nothing_by_default(env):
    env.controller.settings.auto_connect_after_on = False
    env.controller.settings.auto_off_after_job = False
    env.state("OFF", "ON")
    env.finish_job()
    assert not env.glib.timers and not env.toasts


def test_stop_leaves_nothing_behind(env):
    env.state("OFF", "ON")
    env.finish_job()
    assert len(env.glib.timers) == 2
    env.automation.stop()
    env.automation.stop()
    assert not env.glib.timers and not env.signal._receivers
    env.finish_job()
    assert not env.glib.timers
