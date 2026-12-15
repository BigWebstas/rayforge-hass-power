#!/usr/bin/env python3
"""
Smoke test for the Home Assistant client against a real server, without
Rayforge. By default it only reads: it checks the connection, prints the
state of the entity if one is given, and lists switchable entities.

    export HASS_URL=http://homeassistant.local:8123
    read -rs HASS_TOKEN && export HASS_TOKEN
    python3 dev/smoke_test.py [entity_id] [--toggle] [--insecure]

--toggle switches the entity to its opposite state and back. THIS CUTS OR
APPLIES POWER to whatever is plugged in: it does not check for a running
job, so never use it while the laser is working.

--insecure accepts self-signed TLS certificates.

Exit codes: 0 success, 1 failure, 2 wrong usage.
"""

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hass_power.ha_client import HAClient, HAError  # noqa: E402

MAX_LISTED = 20
RESTORE_ATTEMPTS = 3


def switch(client: HAClient, entity_id: str, wanted: str) -> None:
    print(f"Turning {wanted}...")
    if wanted == "on":
        client.turn_on(entity_id)
    else:
        client.turn_off(entity_id)
    state = client.wait_for_state(entity_id, wanted)
    print(f"  state: {state}")
    if state != wanted:
        raise HAError(f"expected {wanted!r}, but it is {state!r}")


def restore(client: HAClient, entity_id: str, original: str) -> bool:
    for attempt in range(RESTORE_ATTEMPTS):
        if attempt:
            time.sleep(1)
        try:
            switch(client, entity_id, original)
            return True
        except HAError as e:
            print(f"  could not restore: {e}", file=sys.stderr)
    print(
        f"WARNING: {entity_id} may not be {original!r} as before. "
        "Check it yourself.",
        file=sys.stderr,
    )
    return False


def toggle(client: HAClient, entity_id: str, original: str) -> bool:
    if original not in ("on", "off"):
        raise HAError(f"not toggling, the state is {original!r}")
    restored = False
    try:
        switch(client, entity_id, "off" if original == "on" else "on")
    finally:
        # Also after Ctrl+C, and when the call failed: it may still have
        # reached the outlet.
        restored = restore(client, entity_id, original)
    return restored


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("entity_id", nargs="?")
    parser.add_argument("--toggle", action="store_true")
    parser.add_argument("--insecure", action="store_true")
    args = parser.parse_args()
    url = os.environ.get("HASS_URL")
    token = os.environ.get("HASS_TOKEN")
    if not url or not token:
        parser.error("set the HASS_URL and HASS_TOKEN environment variables")
    if args.toggle and not args.entity_id:
        parser.error("--toggle needs an entity_id")

    client = HAClient(url, token, verify_tls=not args.insecure)
    try:
        print(f"Connected: {client.check()}")
        state = None
        if args.entity_id:
            state = client.get_state(args.entity_id)
            print(f"{args.entity_id}: {state}")
        entities = client.list_entities()
        print(f"{len(entities)} switchable entities:")
        for entity_id, name in entities[:MAX_LISTED]:
            print(f"  {entity_id}  ({name})")
        if len(entities) > MAX_LISTED:
            print(f"  ... and {len(entities) - MAX_LISTED} more")
        if args.toggle and not toggle(client, args.entity_id, state):
            return 1
    except HAError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
