import pytest

from hass_power.ha_client import (
    HAAuthError,
    HAConnectionError,
    HANotFoundError,
)

LASER = "switch.laser"


class Env:
    """Fake Home Assistant, GLib timers and worker threads."""

    def __init__(self, monkeypatch, mod):
        self.mod = mod
        self.ha_state = "off"
        self.fail = None
        self.calls = []
        self.timers = {}
        self.jobs = []
        self.seen = []
        env = self

        class FakeClient:
            def __init__(self, base_url, token, verify_tls):
                pass

            def _call(self, name, entity_id):
                env.calls.append((name, entity_id))
                if env.fail:
                    raise env.fail

            def get_state(self, entity_id):
                self._call("get_state", entity_id)
                return env.ha_state

            def wait_for_state(self, entity_id, wanted):
                return self.get_state(entity_id)

            def turn_on(self, entity_id):
                self._call("turn_on", entity_id)
                env.ha_state = "on"

            def turn_off(self, entity_id):
                self._call("turn_off", entity_id)
                env.ha_state = "off"

        class FakeThread:
            def __init__(self, target, args, **kwargs):
                self.run = lambda: target(*args)

            def start(self):
                env.jobs.append(self.run)

        class FakeGLib:
            SOURCE_CONTINUE = True
            SOURCE_REMOVE = False
            next_id = 0

            @staticmethod
            def idle_add(func, *args):
                assert func(*args) is False

            @classmethod
            def timeout_add_seconds(cls, seconds, func):
                cls.next_id += 1
                env.timers[cls.next_id] = (seconds, func)
                return cls.next_id

            @staticmethod
            def source_remove(source):
                del env.timers[source]

        monkeypatch.setattr(mod, "HAClient", FakeClient)
        monkeypatch.setattr(mod, "GLib", FakeGLib)
        monkeypatch.setattr(mod.threading, "Thread", FakeThread)
        self.controller = mod.get_controller()
        self.controller.changed.connect(self._on_changed)

    def _on_changed(self, sender):
        self.seen.append(sender.state.name)

    def configure(self):
        for name, value in {
            "base_url": "http://ha", "token": "t", "entity_id": LASER
        }.items():
            setattr(self.controller.settings, name, value)

    def run(self):
        """Finish the call in flight; there may never be more than one."""
        while self.jobs:
            assert len(self.jobs) == 1
            self.jobs.pop()()

    def tick(self):
        ((_seconds, func),) = self.timers.values()
        assert func() is True


@pytest.fixture
def env(monkeypatch, addon_modules):
    env = Env(monkeypatch, addon_modules("controller"))
    env.configure()
    return env


def test_start_reads_state_and_polls(env):
    c = env.controller
    c.start()
    env.run()
    assert c.state.name == "OFF"
    env.ha_state = "on"
    env.tick()
    env.run()
    assert c.state.name == "ON"
    assert env.seen == ["OFF", "ON"]


def test_start_twice_keeps_one_timer(env):
    env.controller.start()
    env.controller.start()
    assert len(env.timers) == 1
    env.run()


def test_stop_and_update_settings(env):
    c = env.controller
    c.start()
    c.stop()
    c.stop()
    assert env.timers == {}
    c.update_settings(poll_interval=9)
    assert [seconds for seconds, _func in env.timers.values()] == [9]
    c.update_settings(poll_interval=0)
    assert [seconds for seconds, _func in env.timers.values()] == [2]


def test_switching(env):
    c = env.controller
    c.turn_on()
    assert c.state.name == "BUSY"
    env.run()
    c.turn_off()
    env.run()
    assert env.seen == ["BUSY", "ON", "BUSY", "OFF"]
    assert env.calls == [
        ("turn_on", LASER),
        ("get_state", LASER),
        ("turn_off", LASER),
        ("get_state", LASER),
    ]


def test_shows_what_ha_reports_not_what_was_requested(env, monkeypatch):
    env.controller.turn_on()
    job = env.jobs.pop()
    monkeypatch.setattr(
        env.mod.HAClient, "wait_for_state", lambda *args: "off"
    )
    job()
    assert env.controller.state.name == "OFF"


@pytest.mark.parametrize(
    "error, state",
    [
        (HAConnectionError("gone"), "UNAVAILABLE"),
        (HAAuthError("bad token"), "ERROR"),
        (HANotFoundError("no entity"), "ERROR"),
    ],
)
@pytest.mark.parametrize("action", ["refresh", "turn_off"])
def test_errors_and_recovery(env, error, state, action):
    c = env.controller
    env.fail = error
    getattr(c, action)()
    env.run()
    assert (c.state.name, c.error) == (state, str(error))
    env.fail = None
    c.refresh()
    env.run()
    assert (c.state.name, c.error) == ("OFF", None)


def test_unexpected_exception_does_not_block_later_calls(env):
    env.fail = RuntimeError("bug")
    env.controller.refresh()
    env.run()
    assert env.controller.state.name == "ERROR"
    env.fail = None
    env.controller.refresh()
    env.run()
    assert env.controller.state.name == "OFF"


@pytest.mark.parametrize(
    "reported, state", [("unavailable", "UNAVAILABLE"), ("odd", "UNKNOWN")]
)
def test_other_ha_states(env, reported, state):
    env.ha_state = reported
    env.controller.start()
    env.run()
    assert env.controller.state.name == state


def test_polls_do_not_pile_up(env):
    env.controller.start()
    env.tick()
    env.tick()
    assert len(env.jobs) == 1


def test_command_during_poll_is_not_lost(env):
    c = env.controller
    env.ha_state = "on"
    c.start()
    c.turn_off()
    assert len(env.jobs) == 1
    env.run()
    assert env.calls[1] == ("turn_off", LASER)
    # The outdated poll result must not show up in between.
    assert env.seen == ["BUSY", "OFF"]


def test_latest_command_wins(env):
    c = env.controller
    c.turn_on()
    c.turn_on()
    c.turn_off()
    env.run()
    assert env.ha_state == "off"
    assert c.state.name == "OFF"
    assert [name for name, _entity in env.calls].count("turn_on") == 1


def test_toggle(env):
    c = env.controller
    c.toggle()  # state unknown: only reads it
    env.run()
    assert env.calls == [("get_state", LASER)]
    c.toggle()
    c.toggle()  # ignored while busy
    env.run()
    assert c.state.name == "ON"
    c.toggle()
    env.run()
    assert c.state.name == "OFF"


def test_not_configured(env):
    c = env.controller
    c.settings.token = ""
    c.start()
    c.turn_on()
    c.toggle()
    assert c.state.name == "NOT_CONFIGURED"
    assert env.jobs == []
    c.update_settings(token="new")
    env.run()
    assert c.state.name == "OFF"


def test_changing_outlet_drops_old_result_and_command(env):
    c = env.controller
    c.start()
    c.turn_on()
    c.update_settings(entity_id="switch.other")
    assert c.state.name == "UNKNOWN"
    env.run()
    assert env.calls == [("get_state", LASER), ("get_state", "switch.other")]
    assert c.state.name == "OFF"


def test_ui_settings_keep_state_and_notify(env):
    c = env.controller
    c.start()
    env.run()
    env.seen.clear()
    c.update_settings(display_name="Laser 2")
    assert env.seen == ["OFF"]
    assert c.settings.display_name == "Laser 2"


def test_status_text(env):
    c = env.controller
    c.start()
    env.run()
    assert c.status_text == "Off"
    env.fail = HAAuthError("bad token")
    c.refresh()
    env.run()
    assert c.status_text == "bad token"
    c.update_settings(token="")
    assert "token" in c.status_text


def test_failed_save_changes_nothing(env, monkeypatch):
    def fail(settings):
        raise OSError("disk full")

    monkeypatch.setattr(env.mod, "save_settings", fail)
    with pytest.raises(OSError):
        env.controller.update_settings(display_name="Laser 2")
    assert env.controller.settings.display_name == "Laser Cutter"
