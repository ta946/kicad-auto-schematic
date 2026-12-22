# KiCad Compare and Generate

Open a terminal in this folder. You only need Python and KiCad 10 with
`kicad-cli`. No pip install, virtual environment or additional Python packages.

| Run | What happens |
| --- | --- |
| `python compare.py` | Pick the earlier and later schematic or PCB. The report opens in your browser. |
| `python generate.py` | Pick a source schematic. The script generates and verifies an editable copy. |
| `python compare.py --demo` | Create sample LED projects and both comparison reports under `demo/`. |

The file pickers use Tkinter. You can also pass paths directly.

## Compare

```powershell
python compare.py old.kicad_sch new.kicad_sch
python compare.py old.kicad_pcb new.kicad_pcb
```

Open `comparison/comparison.html`. Click a change to zoom to it.
For the demo, open `demo/schematic/comparison.html` or
`demo/pcb/comparison.html` and follow TP1 as it moves across R1.

See the [comparison guide](docs/comparison.md).

## Generate

```powershell
python generate.py design.kicad_sch
python generate.py "design.kicad_sch" --project design.kicad_pro --pcb design.kicad_pcb
```

Use a single landscape A2 sheet with labels directly on pins and no wires.
The wired comparison demo is unsuitable as generation input.
The script looks for a matching `.kicad_pro` beside the schematic.
The board is optional. Pass `--pcb` to use placement evidence.

Review `generated/verification/verification.md` before using
`generated/reconstructed.kicad_sch`. See the [generation guide](docs/reconstruction.md).

Both scripts accept `--output` for a new destination and `--cli` for the
KiCad executable. Default comparison and generation folders are numbered
on repeat runs. Keep reports private because they can contain complete drawings.
