# Compare two schematics or two PCBs

Pass the earlier revision first. Both inputs must have the same KiCad file type.
The script reads the saved files and leaves them untouched.

```powershell
python compare.py old.kicad_sch new.kicad_sch --output sch-diff
python compare.py old.kicad_pcb new.kicad_pcb --output pcb-diff
```

Open **comparison.html** in the output directory. Use the mouse wheel over the drawing to zoom.  A single click cycles through Overlay, Before and After.

**Important only** shows electrical assignments, components, wiring,
placement, copper, pads and board outlines.

- **Schematics** compare component fields, library definitions, positions,
wiring, labels and exported pin nets. Check Electrical to distinguish
pin assignment changes from rearranged wiring. Use single-sheet files.
- **PCBs** compare footprints, placement, pad geometry, net assignments,
tracks, vias, zone definitions, drawings and settings. The overlay shows
front and back copper, silkscreen and board edges by default. Use
`--layers F.Cu,Edge.Cuts` for a simpler view. The table checks all layers.
The overlay uses common drawing coordinates with a 5 mm margin around
board points. Graphics beyond that window may be clipped.

Changes in segmentation or internal record order
can appear even if the drawing looks identical. Use KiCad DRC for copper checks.

## Requirements and exit codes

Use Python and KiCad CLI 10. The CLI is needed for schematic netlists
and visual overlays. Use `--no-visual` to skip the overlay. Pass `--cli` to specify its path.  Exit codes are 0 for no changes in the
initial selection, 1 for differences in that selection and 2 for invalid
inputs or tool errors.
