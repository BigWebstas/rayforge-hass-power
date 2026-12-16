"""Tests with real GTK widgets. Skipped without GTK or a display."""

import time
from types import SimpleNamespace

import pytest

from hass_power.ha_client import HAAuthError, HAConnectionError

gi = pytest.importorskip("gi")
try:
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk
except (ValueError, ImportError):
    pytest.skip("GTK is not installed", allow_module_level=True)
if not Gtk.init_check():
    pytest.skip("no display", allow_module_level=True)
Adw.init()

ENTITIES = [("switch.fan", "Fan"), ("switch.laser", "Laser & Co")]


def wait_for(condition, timeout=3):
    context = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        context.iteration(False)
        time.sleep(0.001)


class FakeClient:
    fail = None

    def __init__(self, base_url, token, verify_tls):
        self.url = base_url

    def _result(self, value):
        if FakeClient.fail:
            raise FakeClient.fail
        return value

    def get_state(self, entity_id):
        return self._result("on")

    def check(self):
        return self._result(f"hello from {self.url}")

    def list_entities(self):
        return self._result(ENTITIES)


@pytest.fixture
def controller(gtk_modules, monkeypatch):
    mod = gtk_modules("controller")
    monkeypatch.setattr(mod, "HAClient", FakeClient)
    monkeypatch.setattr(FakeClient, "fail", None)
    controller = mod.get_controller()
    yield controller
    controller.stop()


# === Header bar button ===


@pytest.fixture
def button(controller, gtk_modules):
    requests = []
    mod = gtk_modules("header_button")
    button = mod.PowerButton(controller, requests.append)
    button.requests = requests
    button.window = SimpleNamespace(header_bar=Adw.HeaderBar())
    mod.attach(button.window, button)
    return button


def set_state(controller, name, error=None):
    controller._set_state(type(controller.state)[name], error)


@pytest.mark.parametrize(
    "state, active, sensitive, text",
    [
        ("UNKNOWN", False, True, "Unknown"),
        ("ON", True, True, "On"),
        ("OFF", False, True, "Off"),
        ("UNAVAILABLE", False, True, "Unavailable"),
        ("BUSY", False, False, "Switching…"),
        ("NOT_CONFIGURED", False, False, "Enter the"),
        ("ERROR", False, True, "Unknown"),
    ],
)
def test_button_follows_state(
    controller, button, state, active, sensitive, text
):
    set_state(controller, state)
    assert button.get_active() is active
    assert button.get_sensitive() is sensitive
    assert button.has_css_class("suggested-action") is (state == "ON")
    assert button.get_tooltip_text().startswith(f"Laser Cutter: {text}")
    assert button.requests == []


@pytest.mark.parametrize(
    "state, warns",
    [
        ("UNKNOWN", True),
        ("UNAVAILABLE", True),
        ("ERROR", True),
        ("ON", False),
        ("OFF", False),
        ("NOT_CONFIGURED", False),
    ],
)
def test_button_warns_when_the_state_is_not_known(
    controller, button, state, warns
):
    set_state(controller, "OFF" if warns else "ERROR")
    set_state(controller, state)
    icon = button.get_icon_name()
    assert (icon == "dialog-warning-symbolic") is warns
    set_state(controller, "BUSY")
    assert button.get_icon_name() == icon


def test_button_keeps_last_state_while_busy(controller, button):
    set_state(controller, "ON")
    set_state(controller, "BUSY")
    assert button.get_active()
    assert button.requests == []


def test_button_shows_error(controller, button):
    set_state(controller, "ERROR", "bad token")
    assert button.get_tooltip_text() == "Laser Cutter: bad token"


@pytest.mark.parametrize("state, want", [("ON", False), ("OFF", True)])
def test_click_requests_without_changing_the_look(
    controller, button, state, want
):
    set_state(controller, state)
    button.emit("clicked")
    assert button.requests == [want]
    assert button.get_active() is (state == "ON")


@pytest.mark.parametrize("state", ["UNKNOWN", "UNAVAILABLE", "ERROR"])
def test_click_in_unknown_state_only_refreshes(
    controller, button, monkeypatch, state
):
    refreshed = []
    monkeypatch.setattr(controller, "refresh", lambda: refreshed.append(1))
    set_state(controller, state)
    button.emit("clicked")
    assert button.requests == []
    assert refreshed == [1]
    assert not button.get_active()


def test_attach_and_detach(controller, button, gtk_modules):
    mod = gtk_modules("header_button")
    parent = button.get_parent()
    assert parent is not None
    mod.attach(button.window, button)
    siblings = []
    child = parent.get_first_child()
    while child:
        siblings.append(child)
        child = child.get_next_sibling()
    assert siblings.count(button) == 1
    mod.detach(button)
    mod.detach(button)
    assert button.get_parent() is None
    set_state(controller, "ON")
    assert not button.get_active()
    mod.attach(button.window, button)
    assert button.get_active()


# === Settings page ===


@pytest.fixture
def page(controller, gtk_modules, monkeypatch):
    mod = gtk_modules("settings_page")
    monkeypatch.setattr(mod, "HAClient", FakeClient)
    controller.update_settings(base_url="http://ha", token="t")
    page = mod.HassPowerSettingsPage()
    wait_for(lambda: page.entity_list_row.get_subtitle() != "Loading…")
    return page


def test_every_setting_can_be_edited_and_is_saved(
    page, controller, gtk_modules
):
    texts = {
        "base_url": (page.url_row, "https://other"),
        "token": (page.token_row, "new"),
        "entity_id": (page.entity_row, "light.custom"),
        "display_name": (page.name_row, "Big Laser"),
    }
    switches = {
        "verify_tls": page.tls_row,
        "confirm_off_when_connected": page.confirm_row,
        "disconnect_before_off": page.disconnect_row,
        "auto_connect_after_on": page.auto_connect_row,
        "auto_off_after_job": page.auto_off_row,
    }
    spins = {
        "connect_delay": (page.connect_delay_row, 20),
        "auto_off_delay": (page.off_delay_row, 600),
        "poll_interval": (page.poll_row, 30),
    }
    expected = {}
    for field, (row, text) in texts.items():
        row.set_text(f"  {text} ")
        row.emit("apply")
        expected[field] = text
    for field, row in switches.items():
        expected[field] = not row.get_active()
        row.set_active(expected[field])
    for field, (row, value) in spins.items():
        row.set_value(value)
        expected[field] = value
    wait_for(lambda: controller.settings.poll_interval == 30)

    settings = gtk_modules("settings")
    assert vars(settings.load_settings()) == expected


def test_opening_the_page_changes_nothing(page, controller):
    before = dict(vars(controller.settings))
    time.sleep(0.6)
    wait_for(lambda: not GLib.MainContext.default().pending())
    assert vars(controller.settings) == before


def test_spin_changes_are_applied_when_page_closes(page, controller):
    page.poll_row.set_value(40)
    assert controller.settings.poll_interval == 5
    page.emit("unmap")
    assert controller.settings.poll_interval == 40


def test_empty_display_name_falls_back(page, controller):
    page.name_row.set_text("")
    page.name_row.emit("apply")
    assert controller.settings.display_name == "Laser Cutter"


@pytest.mark.parametrize(
    "fail, text, saved",
    [
        (None, "Connected: hello from http://typed", ("http://typed", "new")),
        (HAAuthError("bad <token>"), "bad <token>", ("http://ha", "t")),
        (HAConnectionError("unreachable"), "unreachable", ("http://ha", "t")),
    ],
)
def test_connection_test_saves_only_what_works(
    page, controller, monkeypatch, fail, text, saved
):
    controller.settings.token = "t"
    monkeypatch.setattr(FakeClient, "fail", fail)
    page.url_row.set_text("http://typed")
    page.token_row.set_text(" new ")
    page.test_button.emit("clicked")
    assert not page.test_button.get_sensitive()
    wait_for(page.test_button.get_sensitive)
    assert page.test_row.get_subtitle() == text
    settings = controller.settings
    assert (settings.base_url, settings.token) == saved


def test_edit_during_the_connection_test_is_kept(page, controller):
    page.url_row.set_text("http://typed")
    page.test_button.emit("clicked")
    page.url_row.set_text("http://edited")
    wait_for(page.test_button.get_sensitive)
    assert controller.settings.base_url == "http://typed"
    assert page.url_row.get_text() == "http://edited"


def test_successful_test_clears_the_apply_button(page):
    def apply_button(widget):
        if widget.has_css_class("apply-button"):
            return widget
        child = widget.get_first_child()
        while child:
            if found := apply_button(child):
                return found
            child = child.get_next_sibling()

    window = Adw.Window(content=page)
    window.present()
    try:
        button = apply_button(page.token_row)
        page.token_row.grab_focus()
        page.token_row.get_delegate().insert_text("x", 0)
        wait_for(button.get_child_visible)
        page.test_button.emit("clicked")
        wait_for(page.test_button.get_sensitive)
        wait_for(lambda: not button.get_child_visible())
    finally:
        window.destroy()


def test_choosing_entity_from_list(page, controller):
    row = page.entity_list_row
    labels = [item.get_string() for item in row.get_model()]
    assert labels == [
        "Not in this list",
        "Fan (switch.fan)",
        "Laser & Co (switch.laser)",
    ]
    assert row.get_selected() == 0
    row.set_selected(2)
    assert controller.settings.entity_id == "switch.laser"
    assert page.entity_row.get_text() == "switch.laser"
    wait_for(lambda: page.state_row.get_subtitle() == "On")


def test_typed_entity_is_shown_in_list(page, controller):
    row = page.entity_list_row
    page.entity_row.set_text("switch.fan")
    page.entity_row.emit("apply")
    assert row.get_selected() == 1
    page.entity_row.set_text("light.custom")
    page.entity_row.emit("apply")
    assert row.get_selected() == 0
    assert controller.settings.entity_id == "light.custom"


def test_list_failure_keeps_text_entry_working(page, controller, monkeypatch):
    monkeypatch.setattr(FakeClient, "fail", HAConnectionError("unreachable"))
    page.refresh_button.emit("clicked")
    wait_for(page.refresh_button.get_sensitive)
    assert page.entity_list_row.get_subtitle() == "unreachable"
    page.entity_row.set_text("switch.other")
    page.entity_row.emit("apply")
    assert controller.settings.entity_id == "switch.other"


def test_failed_save_is_reported(page, controller, monkeypatch):
    def fail(**changes):
        raise OSError("disk full")

    monkeypatch.setattr(controller, "update_settings", fail)
    page.confirm_row.set_active(False)
    assert "Could not save" in page.state_row.get_subtitle()


# === Frontend wiring ===


@pytest.fixture
def app(controller, gtk_modules, monkeypatch):
    """The frontend module with a window that is not shown yet."""
    mod = gtk_modules("frontend")
    toasts = []
    window = SimpleNamespace(
        header_bar=Adw.HeaderBar(),
        toast_overlay=SimpleNamespace(add_toast=toasts.append),
        realized=False,
    )
    window.get_realized = lambda: window.realized
    requests = []
    monkeypatch.setattr(
        mod, "request_power_on", lambda c: requests.append("on")
    )
    monkeypatch.setattr(
        mod, "request_power_off", lambda w, c, s: requests.append("off")
    )
    mod.action_registry.window = window
    yield SimpleNamespace(
        mod=mod,
        registry=mod.action_registry,
        window=window,
        requests=requests,
        toasts=toasts,
    )
    mod._close_frontend()


def count_buttons(app):
    found, queue = 0, [app.window.header_bar]
    while queue:
        widget = queue.pop()
        found += type(widget).__name__ == "PowerButton"
        child = widget.get_first_child()
        while child:
            queue.append(child)
            child = child.get_next_sibling()
    return found


def info(app):
    return app.registry.get(app.mod.TOGGLE_ACTION)


def test_startup_adds_one_button_and_one_menu_item(app, controller):
    app.mod.register_actions(app.registry)
    assert controller._timer is None
    app.mod.main_window_ready(app.window)
    app.mod.register_actions(app.registry)
    app.mod._set_up_if_installed_at_runtime()
    assert count_buttons(app) == 1
    assert controller._timer is not None
    assert info(app).label == "Laser Cutter Power"
    assert [t.get_title() for t in app.toasts] == [
        "Set up the power switch in Settings → Home Assistant Power"
    ]


def test_install_at_runtime_starts_at_once(app, controller):
    app.window.realized = True
    app.mod._set_up_if_installed_at_runtime()
    assert count_buttons(app) == 1 and controller._timer is not None


def test_removing_the_action_cleans_up(app, controller):
    app.mod.register_actions(app.registry)
    app.mod.main_window_ready(app.window)
    app.registry.unregister(app.mod.TOGGLE_ACTION)
    assert count_buttons(app) == 0
    assert not controller.changed._receivers
    assert not app.registry.changed._receivers
    # Saving from a settings page that is still open.
    controller.update_settings(poll_interval=9)
    assert controller._timer is None


def test_menu_item_follows_the_state_and_asks_first(app, controller):
    app.mod.register_actions(app.registry)
    action = info(app).action
    set_state(controller, "ON")
    assert action.get_state().get_boolean() and action.get_enabled()
    action.activate(None)
    assert app.requests == ["off"]
    assert action.get_state().get_boolean()
    set_state(controller, "BUSY")
    assert not action.get_enabled() and action.get_state().get_boolean()
    set_state(controller, "OFF")
    action.activate(None)
    assert app.requests == ["off", "on"]
    set_state(controller, "UNAVAILABLE", "no route")
    action.activate(None)
    assert app.requests == ["off", "on"]


def test_only_a_failed_switch_shows_a_toast(app, controller):
    app.mod.register_actions(app.registry)
    set_state(controller, "UNAVAILABLE", "no route")
    assert not app.toasts
    set_state(controller, "BUSY")
    set_state(controller, "UNAVAILABLE", "no route")
    assert [t.get_title() for t in app.toasts] == ["Laser Cutter: no route"]


def test_renaming_updates_the_menu(app, controller):
    app.mod.register_actions(app.registry)
    controller.update_settings(display_name="K40_old")
    assert info(app).label == "K40__old Power"
