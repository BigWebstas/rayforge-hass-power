"""Settings dialog page for the Home Assistant power switch."""

import logging
import threading
from gettext import gettext as _

from gi.repository import Adw, GLib, Gtk

from .controller import CONNECTION_FIELDS, get_controller
from .ha_client import HAClient, HAError
from .settings import HassSettings

logger = logging.getLogger(__name__)

SPIN_APPLY_DELAY_MS = 500


def run_in_thread(func, on_done) -> None:
    """Call func in a thread, then on_done(result, error) in GTK's."""

    def work():
        result, error = None, None
        try:
            result = func()
        except HAError as e:
            error = str(e)
        except Exception:
            logger.exception("Unexpected error talking to Home Assistant")
            error = _("Unexpected error, see log.")
        GLib.idle_add(finish, result, error)

    def finish(result, error):
        on_done(result, error)
        return GLib.SOURCE_REMOVE

    threading.Thread(target=work, name="hass-power-ui", daemon=True).start()


class HassPowerSettingsPage(Adw.PreferencesPage):
    def __init__(self):
        super().__init__(
            title=_("Home Assistant Power"),
            icon_name="system-shutdown-symbolic",
        )
        self._controller = get_controller()
        self._syncing = False
        self._spin_timer = 0
        self._spin_changes: dict[str, int] = {}
        # Entity IDs behind the rows of the list. The first row stands
        # for an entity that is not in the list.
        self._listed: list[str] = []
        self._listed_for: tuple | None = None

        self._build_connection_group()
        self._build_device_group()
        self._build_safety_group()
        self._build_automation_group()

        self._controller.changed.connect(self._on_controller_changed)
        self.connect("unmap", lambda _page: self._apply_spins())
        self._sync()
        self._load_entities()

    # === Building ===

    def _group(self, title, description=None):
        group = Adw.PreferencesGroup(title=title, description=description)
        self.add(group)
        return group

    def _text_row(self, group, field, title, row_class=Adw.EntryRow):
        # Applied explicitly rather than while typing: a half-typed URL
        # could send the access token to the wrong server.
        row = row_class(title=title, show_apply_button=True)
        row.set_text(getattr(self._controller.settings, field))
        row.connect("apply", self._on_text_applied, field)
        group.add(row)
        return row

    def _switch_row(self, group, field, title, subtitle=""):
        row = Adw.SwitchRow(
            title=title,
            subtitle=subtitle,
            active=getattr(self._controller.settings, field),
        )
        row.connect(
            "notify::active",
            lambda row, _p: self._update(**{field: row.get_active()}),
        )
        group.add(row)
        return row

    def _spin_row(self, group, field, title, lo, hi, step=1):
        row = Adw.SpinRow.new_with_range(lo, hi, step)
        row.set_title(title)
        row.set_subtitle(_("Seconds"))
        row.set_value(getattr(self._controller.settings, field))
        row.connect("notify::value", self._on_spin_changed, field)
        group.add(row)
        return row

    @staticmethod
    def _add_button(row, label, on_clicked):
        button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
        button.connect("clicked", on_clicked)
        row.add_suffix(button)
        return button

    def _build_connection_group(self):
        group = self._group(
            _("Connection"),
            _(
                "Create a long-lived access token in Home Assistant under "
                "your profile, on the Security tab."
            ),
        )
        self.url_row = self._text_row(
            group, "base_url", _("URL, e.g. http://homeassistant.local:8123")
        )
        self.token_row = self._text_row(
            group, "token", _("Access Token"), Adw.PasswordEntryRow
        )
        self.tls_row = self._switch_row(
            group,
            "verify_tls",
            _("Verify TLS Certificate"),
            _("Turn off only for a self-signed certificate you trust"),
        )
        self.test_row = Adw.ActionRow(
            title=_("Connection Test"), use_markup=False
        )
        self.test_button = self._add_button(
            self.test_row, _("Test Connection"), self._on_test_clicked
        )
        group.add(self.test_row)

    def _build_device_group(self):
        group = self._group(_("Device"))
        self.state_row = Adw.ActionRow(title=_("Status"), use_markup=False)
        group.add(self.state_row)

        self.entity_list_row = Adw.ComboRow(
            title=_("Outlet"),
            use_markup=False,
            enable_search=True,
            expression=Gtk.PropertyExpression.new(
                Gtk.StringObject, None, "string"
            ),
        )
        self.entity_list_row.connect(
            "notify::selected", self._on_entity_selected
        )
        self.refresh_button = self._add_button(
            self.entity_list_row,
            _("Refresh"),
            lambda _button: self._load_entities(),
        )
        group.add(self.entity_list_row)
        self.entity_row = self._text_row(
            group, "entity_id", _("Entity ID, e.g. switch.laser_cutter")
        )
        self.name_row = self._text_row(
            group, "display_name", _("Display Name")
        )

    def _build_safety_group(self):
        group = self._group(
            _("Safety"),
            _("Cutting power during a job always asks for confirmation."),
        )
        self.confirm_row = self._switch_row(
            group,
            "confirm_off_when_connected",
            _("Confirm Power-Off When Connected"),
        )
        self.disconnect_row = self._switch_row(
            group, "disconnect_before_off", _("Disconnect Before Power-Off")
        )

    def _build_automation_group(self):
        group = self._group(_("Automation"))
        self.auto_connect_row = self._switch_row(
            group, "auto_connect_after_on", _("Connect After Power-On")
        )
        self.connect_delay_row = self._spin_row(
            group, "connect_delay", _("Delay Before Connecting"), 0, 120
        )
        self.auto_off_row = self._switch_row(
            group, "auto_off_after_job", _("Power Off After a Job")
        )
        self.off_delay_row = self._spin_row(
            group, "auto_off_delay", _("Delay Before Power-Off"), 10, 3600, 10
        )
        self.poll_row = self._spin_row(
            group, "poll_interval", _("Check Outlet Every"), 2, 60
        )

    # === Applying changes ===

    def _update(self, **changes):
        if self._syncing:
            return
        try:
            self._controller.update_settings(**changes)
        except OSError as e:
            logger.error(f"Could not save the settings: {e}")
            self.state_row.set_subtitle(_("Could not save the settings."))
            return
        if any(name in changes for name in CONNECTION_FIELDS):
            self._load_entities(only_if_changed=True)

    def _on_text_applied(self, row, field):
        text = row.get_text().strip()
        if field == "display_name":
            text = text or HassSettings.display_name
        row.set_text(text)
        self._update(**{field: text})

    def _on_spin_changed(self, row, _pspec, field):
        self._spin_changes[field] = int(row.get_value())
        if self._spin_timer:
            GLib.source_remove(self._spin_timer)
        self._spin_timer = GLib.timeout_add(
            SPIN_APPLY_DELAY_MS, self._on_spin_timer
        )

    def _on_spin_timer(self):
        self._spin_timer = 0
        self._apply_spins()
        return GLib.SOURCE_REMOVE

    def _apply_spins(self):
        """Apply at once, also when the page closes before the delay."""
        if self._spin_timer:
            GLib.source_remove(self._spin_timer)
            self._spin_timer = 0
        changes, self._spin_changes = self._spin_changes, {}
        if changes:
            self._update(**changes)

    # === Following the controller ===

    def _on_controller_changed(self, _sender):
        self._sync()

    def _sync(self):
        self.state_row.set_subtitle(self._controller.status_text)

    # === Connection test ===

    def _on_test_clicked(self, _button):
        # Test what is on screen, even if it has not been applied yet.
        url = self.url_row.get_text().strip()
        token = self.token_row.get_text().strip()
        client_args = (url, token, self.tls_row.get_active())
        self.test_button.set_sensitive(False)
        self.test_row.set_subtitle(_("Connecting…"))

        def on_done(message, error):
            self.test_button.set_sensitive(True)
            self.test_row.set_subtitle(
                error or _("Connected: {message}").format(message=message)
            )
            if error is None:
                self._save_tested(url, token)

        run_in_thread(lambda: HAClient(*client_args).check(), on_done)

    def _save_tested(self, url, token):
        """Save what was just proven to work, like the apply buttons."""
        for row, text in ((self.url_row, url), (self.token_row, token)):
            # Leave it alone if it was edited again during the test.
            if row.get_text().strip() == text:
                row.set_text(text)
                # The only way to hide a pending apply button.
                row.set_show_apply_button(False)
                row.set_show_apply_button(True)
        settings = self._controller.settings
        if (url, token) != (settings.base_url, settings.token):
            self._update(base_url=url, token=token)

    # === Entity list ===

    def _load_entities(self, only_if_changed=False):
        settings = self._controller.settings
        source = (settings.base_url, settings.token, settings.verify_tls)
        if only_if_changed and source == self._listed_for:
            self._show_entity()
            return
        self._listed_for = source
        if not settings.base_url or not settings.token:
            self._set_entities([], _("Set up the connection first"))
            return
        self.refresh_button.set_sensitive(False)
        self.entity_list_row.set_subtitle(_("Loading…"))

        def on_done(entities, error):
            # Ignore the answer of a server that was replaced meanwhile.
            if source != self._listed_for:
                return
            self.refresh_button.set_sensitive(True)
            self._set_entities(entities or [], error or "")

        run_in_thread(lambda: HAClient(*source).list_entities(), on_done)

    def _set_entities(self, entities, subtitle):
        self._listed = [entity_id for entity_id, _name in entities]
        labels = [f"{name} ({entity_id})" for entity_id, name in entities]
        self._syncing = True
        try:
            self.entity_list_row.set_model(
                Gtk.StringList.new([_("Not in this list"), *labels])
            )
        finally:
            self._syncing = False
        self.refresh_button.set_sensitive(True)
        self.entity_list_row.set_subtitle(subtitle)
        self._show_entity()

    def _show_entity(self):
        """
        Select the configured entity in the list. This can run while GTK
        handles a selection, when changing the model would freeze it.
        """
        entity_id = self._controller.settings.entity_id
        listed = entity_id in self._listed
        self._syncing = True
        try:
            self.entity_list_row.set_selected(
                self._listed.index(entity_id) + 1 if listed else 0
            )
        finally:
            self._syncing = False

    def _on_entity_selected(self, row, _pspec):
        selected = row.get_selected()
        if self._syncing or not 0 < selected <= len(self._listed):
            return
        entity_id = self._listed[selected - 1]
        self.entity_row.set_text(entity_id)
        self._update(entity_id=entity_id)
