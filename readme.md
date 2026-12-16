# Home Assistant Power Switch for Rayforge

A [Rayforge](https://github.com/barebaric/rayforge) addon that turns the
Home Assistant outlet your laser cutter is plugged into on and off.

> **Work in progress.** It has been tested in Rayforge 1.14.0 with a
> simulated outlet and machine, but not yet with real hardware.

It adds a power button to the title bar, a toggle to the Tools menu and a
"Home Assistant Power" page to the settings. Before cutting the power it
stops a running job and disconnects the machine. Optionally it connects
the machine after power-on and cuts the power some time after a job.

Never rely on this addon as an emergency stop.

## Requirements

- Rayforge 1.13.0 or later
- Home Assistant and a long-lived access token

## Development

Link the repository into Rayforge's addon folder and restart Rayforge:

```bash
ln -s "$PWD" ~/.config/rayforge/addons/hass_power
```

Run the tests (needs `pytest` and `pyyaml`, but not Rayforge):

```bash
python3 -m pytest
```

## License

MIT
