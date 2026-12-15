"""
Minimal blocking client for the Home Assistant REST API.

Standard library only, and independent of Rayforge and GTK, so it can be
used and tested on its own. Call it from a worker thread.
"""

import http.client
import json
import ssl
import time
import urllib.error
import urllib.request
from gettext import gettext as _
from typing import Any
from urllib.parse import quote

SWITCHABLE_DOMAINS = ("switch", "light", "input_boolean", "fan")


class HAError(Exception):
    """Base of all errors raised by HAClient."""


class HAAuthError(HAError):
    """Home Assistant rejected the access token."""


class HANotFoundError(HAError):
    """The entity or API endpoint does not exist."""


class HAConnectionError(HAError):
    """Home Assistant could not be reached."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """
    urllib would resend the access token to whatever host a redirect
    names, and turn a redirected POST into a GET.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HAClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        verify_tls: bool = True,
        timeout: float = 5.0,
    ):
        self.base_url = base_url.strip().rstrip("/")
        self.timeout = timeout
        self._token = token.strip()
        context = ssl.create_default_context()
        if not verify_tls:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context), _NoRedirect()
        )

    def check(self) -> str:
        """Verify URL and token; return Home Assistant's greeting."""
        return self._field(self._request("/api/"), "message")

    def get_state(self, entity_id: str) -> str:
        """Return the entity's state, e.g. "on", "off", "unavailable"."""
        path = f"/api/states/{quote(entity_id, safe='')}"
        return self._field(self._request(path), "state")

    def turn_on(self, entity_id: str) -> None:
        self._call_service("turn_on", entity_id)

    def turn_off(self, entity_id: str) -> None:
        self._call_service("turn_off", entity_id)

    def wait_for_state(
        self,
        entity_id: str,
        wanted: str,
        attempts: int = 6,
        delay: float = 0.5,
    ) -> str:
        """
        Re-read the state until it is the wanted one, and return the last
        state read. Some devices report a change only a moment after the
        service call has returned.
        """
        state = self.get_state(entity_id)
        for _attempt in range(attempts - 1):
            if state == wanted:
                break
            time.sleep(delay)
            state = self.get_state(entity_id)
        return state

    def list_entities(self) -> list[tuple[str, str]]:
        """Return (entity_id, friendly_name) of switchable entities."""
        states = self._request("/api/states")
        if not isinstance(states, list):
            raise self._unexpected_response()
        entities = []
        for state in states:
            entity_id = self._field(state, "entity_id")
            if entity_id.partition(".")[0] not in SWITCHABLE_DOMAINS:
                continue
            attributes = state.get("attributes") or {}
            name = attributes.get("friendly_name") or entity_id
            entities.append((entity_id, str(name)))
        return sorted(entities, key=lambda e: (e[1].casefold(), e[0]))

    def _call_service(self, service: str, entity_id: str) -> None:
        domain, _dot, name = entity_id.partition(".")
        if not domain or not name:
            raise HAError(
                _("Invalid entity ID: {entity}").format(entity=entity_id)
            )
        self._request(
            f"/api/services/{quote(domain, safe='')}/{service}",
            {"entity_id": entity_id},
        )

    def _request(self, path: str, body: dict | None = None) -> Any:
        """GET the path, or POST to it when there is a body."""
        if not self.base_url.lower().startswith(("http://", "https://")):
            raise HAError(_("The URL must start with http:// or https://."))
        headers = {"Authorization": f"Bearer {self._token}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            request = urllib.request.Request(
                self.base_url + path, data=data, headers=headers
            )
            with self._opener.open(request, timeout=self.timeout) as resp:
                payload = resp.read()
        except urllib.error.HTTPError as e:
            with e:
                raise self._http_error(e) from e
        except (OSError, http.client.HTTPException) as e:
            reason = getattr(e, "reason", None) or e
            raise HAConnectionError(
                _("Cannot reach Home Assistant: {reason}").format(
                    reason=reason
                )
            ) from e
        except ValueError:
            # Raised for characters not allowed in a header or URL. The
            # original message contains the token, so do not chain it.
            raise HAError(
                _("The URL or access token contains invalid characters.")
            ) from None
        try:
            return json.loads(payload)
        except ValueError as e:
            raise self._unexpected_response() from e

    @staticmethod
    def _http_error(e: urllib.error.HTTPError) -> HAError:
        if e.code in (401, 403):
            return HAAuthError(
                _("Home Assistant rejected the access token.")
            )
        if e.code == 404:
            return HANotFoundError(
                _("Home Assistant does not know this entity or address.")
            )
        if 300 <= e.code < 400:
            return HAError(
                _("The server redirects to {url}. Use its address.").format(
                    url=e.headers.get("Location", "?")
                )
            )
        return HAError(
            _("Home Assistant answered with HTTP error {code}.").format(
                code=e.code
            )
        )

    @classmethod
    def _field(cls, data: Any, key: str) -> str:
        value = data.get(key) if isinstance(data, dict) else None
        if not isinstance(value, str):
            raise cls._unexpected_response()
        return value

    @staticmethod
    def _unexpected_response() -> HAError:
        return HAError(
            _("Unexpected response. Is this a Home Assistant server?")
        )
