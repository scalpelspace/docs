# Pinout figures

`generate.py` draws the connector pinout figure of a datasheet as an SVG. The
same inputs always give the same file.

- **Pad positions, pin numbers and nets** come from the revision's gerber ZIP
  (KiCad Gerber X2, the file listed as `Gerbers` under `downloads`).
- **Pin names and types** come from `connectors` in the revision's data file.

```
pip install pyyaml
python _tools/pinout/generate.py             # Check pins, write figures.
python _tools/pinout/generate.py --check     # Write nothing, fail if stale.
python _tools/pinout/generate.py mc_stepper  # One product only.
```

## Add a figure to a revision

1. Set `pinout_figure: <product>_<rev>_pinout.svg` in the revision's data file.
2. Run the script and commit the SVG it writes to the revision's `assets`.

The datasheet layout shows the figure in place of the placeholder.

## Pin checks

Every documented pin must exist on the board, and its name must match the net
on that pad. Names that always mean the same thing (`CIPO` = `MISO`) belong in
`ALIASES` in the script. For anything board specific, put the net on the pin:

```yaml
- { pin: "3", name: GPIO1, type: io, desc: General purpose I/O, net: PA1 }
```

Pads that carry a net but are not documented also fail the check. Unconnected
pads can be left out.

## Headers documented by function

When the documented reference or pin labels differ from the PCB (Uno-style
headers), give the PCB reference and pad numbers:

```yaml
- ref: Uno
  component: A1
  pins:
    - { pin: D13, name: SCK, type: in, desc: SPI clock, pad: 28 }
    - { pin: GND, name: GND, type: pwr, desc: Ground, pad: [ 6, 7, 29 ] }
```

## Limits

- Connectors must be on the top side, with one row of pins, two separate rows
  (Uno-style) or a vertical double row (2x20).
- The script stops with an error if labels would overlap.
