# Home Assistant Power Switch for Rayforge

A [Rayforge](https://github.com/barebaric/rayforge) addon that turns the
Home Assistant outlet your laser cutter is plugged into on and off.

> **Work in progress.** The addon loads in Rayforge but has no user
> interface yet. So far it contains the settings model and the Home
> Assistant client.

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
