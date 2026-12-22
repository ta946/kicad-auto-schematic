# One-command reconstruction

Use Python and KiCad CLI 10. No third-party Python packages are required.

Supported input: one landscape A2 sheet, a unique reference per symbol, and a
global label or no-connect directly on every pin. The generator accepts only
this subset.

```powershell
python generate.py "design.kicad_sch" --project design.kicad_pro --pcb design.kicad_pcb --output run-01
```

Select the schematic explicitly. The project filename does not select a
schematic. The command copies inputs to temporary storage and uses the same
project settings for both KiCad exports. Choose a new directory for each run.
Use `--cli` for a custom KiCad CLI path, omit `--pcb` for connectivity-only
grouping or pass `--overrides placements.json` for placement choices.

- Open `run-01/reconstructed.kicad_sch` alongside its generated project settings.
- Read `verification/verification.md` and inspect `verification/reconstructed.pdf`.
- Keep `verification/verified.zip` with `verification/verified.sha256` for a snapshot.
- Inspect `analysis/` for intermediate graphs and previews. The placement preview precedes routing and page fitting.
- Check `run.json` for input fingerprints and completed stages and `run.log` for diagnostic output. A failing stage exits nonzero. Only verified drafts are copied out of temporary storage.

For reproducibility compare the schematic
SHA-256 in `run.json`. PDF and archive timestamps can vary.

## Run individual stages

For advanced debugging only, run this once in PowerShell from the repository root.
The main scripts already handle this step.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
```

Use KiCad CLI 10 on PATH or pass its executable path with `--cli`.
The exporter reads the specified schematic. Keep its project settings and
referenced sheets alongside it.

```powershell
python -m kicad_auto connectivity "design.kicad_sch" --output preview
python -m kicad_auto topology-grouping preview/connectivity.json --output preview
python -m kicad_auto pcb-association preview/connectivity.json board.kicad_pcb --output preview
python -m kicad_auto review preview/grouping.json preview/pcb_associations.json --output preview
python -m kicad_auto functional-blocks preview/connectivity.json --review preview/review.json --output preview
python -m kicad_auto layout design.kicad_sch preview/blocks.json --circuits preview/circuits.json --output preview
```

`connectivity.json` indexes pin numbers by component and lists the pins on each
net. Single-pin nets stay in this file and are excluded from shared interfaces.
The exporter rejects unknown or duplicate pin assignments. Missing library pins
are listed in the graph and stop the pipeline. For multi-unit symbols check
whether every library pin is expected in the design.

`topology-grouping` and `pcb-association` still accept legacy `analysis.json`
files; use the same input for both. The review checks the schematic filename
and compares root schematic hashes when available. These checks do not cover
child sheets, project settings or board revisions.

## Generate an editable draft

After reviewing the layout, choose a new filename in a separate folder.

```powershell
python -m kicad_auto generate design.kicad_sch preview/layout.json --output preview/reconstructed.kicad_sch
kicad-cli sch export pdf -o preview/reconstructed.pdf preview/reconstructed.kicad_sch
```

The writer refuses to overwrite existing files. It stops on wires,
hierarchical sheets, other unsupported drawing elements, rotated or mirrored
symbols, repeated references, missing pin markers and non-A2 sheets. The
generator repacks the preview groups to allow room for labels, moves fields
and wraps long title comments. It joins adjacent same-net branches locally
and links distant same-net branches while keeping each net name.

## Verify and freeze

Supply the project settings explicitly.

```powershell
python -m kicad_auto verify design.kicad_sch preview/reconstructed.kicad_sch --project design.kicad_pro --output verification --freeze
```

The verifier exports both drawings in isolated folders with the same project
settings. It compares pin groups in both directions and also requires matching
net names, pin types, symbol identities, property values, library definitions,
no-connect attachments and labelled power flags. Power flag tracing follows
explicit wire endpoints. The supported scope matches the single-sheet generator.

Review `verification.md`, `verification.json` and the two ERC JSON reports.
New warnings or any draft ERC error block acceptance. Existing warnings can
remain. The comparison ignores item coordinates and checks affected UUIDs.
A failed comparison exits with code 1. Invalid inputs and tool failures exit
with code 2. With `--freeze`, a pass also produces a PDF, `verified.zip` and a
SHA-256 checksum. The archive contains the draft, project settings, PDF and
reports. Visual quality and the underlying circuit design need separate review.

## Placement preview

Open `preview/layout.svg` in a browser and zoom in to inspect symbols and pin
names. Blue headings identify anchor groups. Amber headings identify shared
or unassigned parts and schematic markers. The pipeline uses a 1.27 mm grid and the A2 drawing area.

`layout.json` stores millimetre positions, angles, pin endpoints, field boxes
and overlap pairs. Duplicate or missing placements and detected overlaps
make the command fail. Text extents are estimates. The preview covers
single-sheet designs with unique references and standard symbol bodies.
It omits wiring, net labels and KiCad page furniture. Repositioned fields
and sampled graphics still need verification in KiCad.

## Follow operating circuits

Open `analysis/circuits.md` to trace the current path, see component values
and follow signal names to external pins. For example, an indicator circuit
records the resistor, LED and switching transistor together. The control
signal lists the pin on the other side of the circuit boundary.

`python -m kicad_auto functional-blocks` also writes `circuits.json`. Each candidate records
roles, members, internal nets, boundary pins and missing evidence. Rails
always appear as boundaries. The shared component index allows a capacitor
to serve both a regulator and a load while retaining one schematic placement.
Unclassified shared signals and components are listed separately.

Recognition uses pin names, electrical types, net patterns, existing roles
and optional pad evidence. Some rules rely on specific net names.
A missing match can reflect limited evidence or naming differences.
## Local placement patterns

The pipeline sends the circuit report to the layout stage. Standalone
`python -m kicad_auto layout` accepts `--circuits` for the same behaviour. Omitting that option
retains row-based placement. Regenerate the report and block files together
after changing PCB evidence or overrides.

- The LED resistor, LED and transistor collector line up vertically. The
  voltage divider places its filter in parallel with the lower resistor.
  Facing pins on these paths connect directly while retaining net names.
- Pull-ups share a supply above the signals. USB-C termination and protection
  parts share horizontal branches for each CC line. The USB-C pattern
  leaves room for wires beside the clamp values and places the VBUS
  clamp beneath the connector.
- The supply pattern positions bypass capacitors on the same side of the
  symbol as their associated power pin. The supply filter places a series
  resistor above its capacitor. Shared capacitors appear only once.
- Overrides take priority. Unsupported or incomplete groups retain ordinary
  placement. The final A2 packing can reduce gaps between sections to fit.

## Following local connections

The connected preview and drawing center each heading over its group.
The router reserves space on both sides of the heading's center.
Embedded symbol graphics stay unchanged, including any overlapping pin text.

With connected placement, the generator tries to join nearby branches of
the same net, including branches in neighbouring groups. Each joined path
keeps a visible net name. Dots mark three-way junctions. GND, VDD and
power flags keep their labels.

The search allows up to two bends and 48 grid steps (60.96 mm on a
1.27 mm grid) and routes only through clear space: wires, symbol and text
keepouts and other labels block a path. Relocating one label to a free
side is the fallback. Text widths are estimates, so inspect the exported
PDF for tight clearances.

Open `analysis/wiring.json` for label counts before and after routing,
added paths in millimetres and label positions at each routing step.
The `skipped` list records blocked attempts. A later path can still
connect those branches. For standalone generation, use
`python -m kicad_auto generate` with `--report preview/wiring.json`.

The preview shows symbol placement. Use the verified PDF to inspect actual
fields, labels and wire paths after page fitting.

## Functional blocks

Read `blocks.md` for placement proposals and `blocks.json` for the role evidence,
all non-rail interfaces, candidate anchors and unassigned references. Each
component occurs once across the block lists and the unassigned list.
Regenerate the review from the same connectivity graph and board, or omit
`--review` to use electrical evidence alone.

The rules assume U, J, Q and SW anchor prefixes and conventional rail and signal
names. Names starting with `VDD_` count as supply domains unless they end
in `_EN`, `_SENSE`, `_PG` or `_OK`. A unique signal anchor can suggest a target, including one hop through
a resistor, inductor or diode on a junction without anchors. Supply capacitor placement uses the pad rules below. Shared signals
remain visible even when a target is chosen. Inspect the suggestions before
layout, especially on boards with other naming conventions.

To change a placement, pass `--overrides placements.json` to python -m kicad_auto functional-blocks.
For example, this places C1 with U1 and leaves C2 unassigned.

```json
{"C1": "U1", "C2": null}
```

The JSON retains the original target and basis. Overrides only affect block
membership. The netlist and recorded placement disagreements stay intact.

## Connected page placement

The pipeline measures each local circuit including label and field clearances,
then moves the entire group on the A2 sheet. It tries several repeatable
insertion orders, placing groups with shared pins near one another. It
reserves space for the title block. Individual loose parts are separated
by signal so unrelated branches can move independently.

`analysis/connections.md` compares the initial column positions with the
connected positions. The span of a net is the width plus height of the
rectangle around its pins. A smaller span suggests less page travel.
Some nets can span more of the sheet after placement. This measure excludes
power flags, GND, VDD and signals within a single group. It includes
dedicated supply rails.

The connected mode uses circuit input and the same directly labelled A2
source subset as the generator. Without `--circuits`, standalone layout
retains the earlier column preview.

## Supply capacitor placement

With a PCB and XML graph, inspect the supply table in `analysis/blocks.md`.
It lists the nearest two ICs by pad-centre distance. All eligible ICs and
any missing pins appear under `supply_matches` in `blocks.json`. The IC
target is a proposed schematic group. The layout keeps capacitors sharing
a pin and existing divider pairs together when they fit on the same row.

- For two-pin capacitors between GND and a configured supply, validate
  pad numbers and net names. Rank the closest supply pin per IC. Include
  power inputs, power outputs and passive pins named for the rail, such as
  VDD_1. Exclude signal inputs tied to the supply.
- Require matching board sides, distance at most 3 mm and a nearest distance
  strictly below 80% of the next IC distance when a second IC exists.
  Leave ambiguous or incomplete matches unassigned. Flag a runner-up within
  0.5 mm of the chosen distance for possible shared use.
- These are placement heuristics. Copper paths, vias, return loops and
  component intent need separate review. A placement override takes priority.
  Older reports without pad data retain the footprint-origin rules.

## Interpret the results

- Start with **Nearest IC differs**. Check the labelled interface and circuit
  function before drawing conclusions about placement.
- **Same IC** means one IC appears on the resolved interface and is closest.
  **Shared IC interface** means the closest IC is one of several on that net.
- Parts spanning multiple interfaces retain all memberships. Rail-only parts,
  parts without a labelled IC and missing PCB candidates remain visible.
  Power flags are excluded.
- Legacy analysis uses only directly matched global labels. Check the
  project-specific rail names in `src/kicad_auto/analysis/topology_grouping.py`. Proximity confidence
  describes distances between footprint origins. It ignores board side, pad
  positions and routing. Supply-pad proposals are listed separately.
