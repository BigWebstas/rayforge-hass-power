"""Persistent settings of the power switch, stored in the addon data dir."""

import logging
import os
from dataclasses import asdict, dataclass, field, fields
from gettext import gettext as _
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from rayforge.config import get_addon_data_dir

from . import ADDON_NAME

logger = logging.getLogger(__name__)


@dataclass
class HassSettings:
    base_url: str = ""
    # Kept out of repr() so that logging the settings cannot leak it.
    token: str = field(default="", repr=False)
    entity_id: str = "switch.asgard_outlets_switch"
    display_name: str = "Laser Cutter"
    poll_interval: int = 5
    verify_tls: bool = True
    confirm_off_when_connected: bool = True
    disconnect_before_off: bool = True
    auto_connect_after_on: bool = False
    connect_delay: int = 8
    auto_off_after_job: bool = False
    auto_off_delay: int = 300

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.token and self.entity_id)

    def problem(self) -> str | None:
        """Return why these settings cannot work, or None if they can."""
        try:
            url = urlsplit(self.base_url)
            valid_url = url.scheme in ("http", "https") and bool(url.hostname)
        except ValueError:
            valid_url = False
        if not valid_url:
            return _(
                "Enter the Home Assistant URL, starting with http:// or "
                "https://."
            )
        if not self.token:
            return _("Enter a Home Assistant long-lived access token.")
        domain, _dot, name = self.entity_id.partition(".")
        if not domain or not name:
            return _("The entity ID must look like switch.laser_cutter.")
        return None


_current: HassSettings | None = None


def settings_path() -> Path:
    return get_addon_data_dir(ADDON_NAME) / "settings.yaml"


def load_settings() -> HassSettings:
    path = settings_path()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return HassSettings()
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        # A YAML error quotes the offending line, which may be the token.
        logger.warning(
            f"Could not read {path}, using defaults: {type(e).__name__}"
        )
        return HassSettings()
    if not isinstance(data, dict):
        logger.warning(f"Unexpected content in {path}, using defaults")
        return HassSettings()

    settings = HassSettings()
    for f in fields(HassSettings):
        if f.name not in data:
            continue
        value = data[f.name]
        # Compare exact types: bool is a subclass of int, and converting
        # would turn the string "false" into True.
        if type(value) is not type(f.default):
            logger.warning(f"Ignoring invalid {f.name!r} in {path}")
            continue
        setattr(settings, f.name, value)
    return settings


def save_settings(settings: HassSettings) -> None:
    path = settings_path()
    tmp = path.with_suffix(".tmp")
    # The file holds the access token, so create it private rather than
    # restricting it after the token has been written.
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        yaml.safe_dump(asdict(settings), f)
    tmp.replace(path)


def get_settings() -> HassSettings:
    global _current
    if _current is None:
        _current = load_settings()
    return _current
