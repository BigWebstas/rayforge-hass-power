# Home Assistant Power Switch for Rayforge

A [Rayforge](https://github.com/rayforge-org/rayforge) addon that turns the
Home Assistant outlet your laser cutter is plugged into on and off, and
shows its current state.

- Power button in the title bar and a toggle in the Tools menu
- Asks before cutting the power while the machine is in use, then stops
  the job and disconnects first
- Follows changes made in Home Assistant or on the outlet itself
- Optional: connect the machine after power-on, and power off after a job

> **Experimental.** Tested in Rayforge 1.14.0. Reading the state works
> with a real Home Assistant; stopping a job and cutting the power have so
> far only been tested with a simulated machine and outlet.

## Safety

**This is not an emergency stop.** It depends on your computer, your
network, Home Assistant and the outlet all working. Keep a physical way to
cut the power within reach, and never leave a running laser unattended.

- Use an outlet or smart plug rated for everything plugged into it,
  including the chiller, pump and exhaust fan.
- Cutting the power also stops cooling and exhaust if they share the
  outlet. Set the delay after a job long enough for both.
- Once you confirm a power-off, the power is cut even if the machine does
  not respond: the addon waits at most 3 seconds for the job to stop and
  another 3 seconds for the disconnect.
- The addon never turns the outlet on by itself.

## Requirements

- Rayforge 1.13.0 or later
- Home Assistant, reachable from the computer that runs Rayforge
- The outlet as a `switch`, `light`, `input_boolean` or `fan` entity

## Installation

In Rayforge, open **Settings → Addons** and install from this URL:

```
https://github.com/BigWebstas/rayforge-hass-power
```

If the **Home Assistant Power** page does not show up in the settings
afterwards, restart Rayforge. Install from the same URL again to update.

## Setup

1. In Home Assistant, open your profile, go to the **Security** tab and
   create a **long-lived access token**. It is shown only once.
2. In Rayforge, open **Settings → Home Assistant Power** and enter the URL
   and the token.
3. Click **Test Connection**. If it succeeds, both are saved.
4. Choose your outlet from the list.

**Status** now shows whether the outlet is on.

The token gives access to everything its user can do in Home Assistant, so
consider creating a separate user for it. It is stored unencrypted in
`settings.yaml` in the addon's data folder, readable only by you. Over
`http://` it also travels through your network unencrypted.

## The power button

| Button | Meaning |
| --- | --- |
| Blue | On |
| Plain | Off |
| Warning sign | State not known; click to check again |
| Greyed out | Switching, or not set up yet |

Hover over it for details. While the state is not known, a click never
switches the outlet.

## Settings

Text fields are saved with the check mark or the Enter key, everything
else at once.

| Setting | Default | What it does |
| --- | --- | --- |
| URL | | Address of Home Assistant, e.g. `http://homeassistant.local:8123` |
| Access Token | | The long-lived access token |
| Verify TLS Certificate | On | Turn off only for a self-signed certificate you trust |
| Outlet | | Pick the outlet from a list of switchable entities |
| Entity ID | | The same, typed by hand, e.g. `switch.laser_cutter` |
| Display Name | Laser Cutter | Name used in the menu and in messages |
| Confirm Power-Off When Connected | On | Ask before cutting the power while the machine is connected. During a job it always asks. |
| Disconnect Before Power-Off | On | Disconnect the machine before cutting the power |
| Connect After Power-On | Off | Connect the machine when the outlet goes from off to on |
| Delay Before Connecting | 8 s | Time the machine needs to start up |
| Power Off After a Job | Off | Cut the power some time after a completed job |
| Delay Before Power-Off | 300 s | Length of that countdown |
| Check Outlet Every | 5 s | How often the state is read |

### Power off after a job

The countdown only starts after a job that completed, not after a
cancelled or failed one, and not after framing. A message with a **Keep
On** button appears when it starts and, for delays over a minute, again
30 seconds before the end. Starting another job or switching the outlet
also cancels it.

As you had the chance to object, it does **not** ask for confirmation, even
if **Confirm Power-Off When Connected** is on. If the machine still reports
that it is running, the countdown starts over.

## Troubleshooting

| Message | What to do |
| --- | --- |
| Enter a Home Assistant long-lived access token | The token is not saved yet: click the check mark next to it, or **Test Connection** |
| Home Assistant rejected the access token | Create a new token and paste all of it |
| Home Assistant does not know this entity or address | Check the entity ID in Home Assistant, and that the URL has no extra path |
| Cannot reach Home Assistant: … | Check the URL, the port and the network |
| Cannot reach Home Assistant: … CERTIFICATE_VERIFY_FAILED … | Use the host name the certificate was issued for, or turn off **Verify TLS Certificate** if it is your own |
| The server redirects to … | Use the address from the message, often `https://` |
| Unavailable | Home Assistant works, but has lost contact with the outlet |

**Connection errors after a power-off:** if auto-connect is enabled for the
machine, Rayforge keeps trying to reconnect until it has power again.

## Development

Link the repository into Rayforge's addon folder and restart Rayforge.
Remove an installed copy first.

```bash
ln -s "$PWD" ~/.config/rayforge/addons/hass_power
```

Run the tests. They need `pytest` and `pyyaml`, but not Rayforge; the
interface tests are skipped without GTK or a display.

```bash
python3 -m pytest
```

Try the Home Assistant client without Rayforge. This only reads, unless you
add `--toggle`, which **really switches the outlet** off and on:

```bash
export HASS_URL=http://homeassistant.local:8123
read -rs HASS_TOKEN && export HASS_TOKEN
python3 dev/smoke_test.py switch.laser_cutter
```

## License

MIT
