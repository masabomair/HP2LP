# HP2LP — instructions for Claude

HP2LP turns a **highpoly FBX** into a **game-ready lowpoly** for a stylized neighbourhood-building game in
**Unity**: retopo → UVs → material → export → **Marmoset Toolbag 5** bake (normal, AO, …) → preview on the
lowpoly → automatic checks → report. The owner is a 3D artist who models in Blender. They use the
desktop app (`HP2LP.pyw`) rather than the command line.

## Working with the owner (read first)
- **Share the plan and get approval before building anything.** Explain what will change and what the
  trade-offs are, then wait for "go". This is the owner's standing rule.
- **Follow the production rules in `docs/rules/`** (all four) for any modelling, UV, baking or retopo
  decision. When a rule and a convenience conflict, the rule wins. Explain decisions that break a rule.
- **Be honest about quality.** Say what is not production-ready yet (UV utilization, artifacts,
  "not validated for deformation"). Never call a result final without checking it.
- Keep answers short and plain: the owner is an artist, not a programmer.
- Never commit run outputs, `gui_state.json` or `local_paths.json`. Never commit `vendor/` binaries.

## Decisions the owner made (do not undo without asking)
1. **Never strip geometry.** Every highpoly piece gets lowpoly geometry. Floaters are off and
   hidden-face removal is off (`pieces.floaters=false`, `remove_hidden_faces=false`). The owner saw
   missing bolts and brackets and said "dont strip anything".
2. **One lowpoly object per highpoly object, and one Toolbag bake group per highpoly object.**
   Inside the tool, objects are split into loose pieces and each piece is simplified separately, then
   the pieces are joined back (`regroup()`). The owner rejected the earlier output that had many
   separate lowpoly parts.
3. **Triangle count is a forced target.** If the owner types 20000, the tool uses about 20000
   (`fill_budget()`), never more. When the field is empty, the budget is automatic from asset
   type/class and tier.
4. **UV shell gap = 0.001 of the UV square** by default (`uv.gap_uv`; the owner asked for "0.1 cm").
   It can be changed in the app.
5. **The highpoly must be in each bake group's `High` folder** in Toolbag. It is hidden (eye icon) for
   the preview.
6. **Hard-surface and Organic modes are separate.** Organic changes must not change how
   hard-surface runs behave (organic settings live in `config.json → organic.overrides`).
7. Normal maps: **OpenGL (Y+), MikkTSpace** for Unity. Never flip the green channel blindly.

## Setup on a new PC
```powershell
git clone https://github.com/masabomair/HP2LP
cd HP2LP
python install.py
```
`install.py` does four things:
1. Checks Python 3.11+ and tkinter.
2. Downloads the remeshers into `vendor/` (`setup_vendor.py`).
3. Finds Blender and Toolbag and writes their paths to `local_paths.json`.
4. Creates the Desktop shortcut.

Requirements: Windows, Python 3.11+ (python.org build, with tkinter), Blender 4.2+ (tested 5.3.1 Steam),
Marmoset Toolbag 5 (licensed). No pip packages are needed: Blender ships numpy.
If `curl` fails with SSL error 35 on this kind of machine, use `curl --ssl-no-revoke`
(`setup_vendor.py` uses urllib and is not affected).

## How to run and test
```powershell
python run.py tests\stool_high.fbx --no-preview --out tests\_stool_out          # hard-surface, ~1 min
python run.py tests\house_high.fbx --no-preview --out tests\_house_out          # hard-surface building
python run.py tests\creature_high.fbx --organic --no-preview --out tests\_creature_out   # organic, ~2 min
pythonw HP2LP.pyw --smoke                                                        # app starts and exits (exit 0)
```
Useful options:
- `--type`, `--tier 1|2|3`, `--res`
- `--max-tris N` (forced count)
- `--scale 0.1` (fixes wrong FBX units)
- `--uv-gap 0.001`
- `--maps normal,ao,curvature,...`
- `--review` (stops in Blender before the bake)
- `--organic`

Results go to the output folder: `report.md` / `report.html` (read these first), `stage1.json`,
`validate.json`, `log.txt`, `<asset>.blend`, `<asset>.fbx` (the game mesh plus `_COL`), the bake FBXs,
`textures/` and `<asset>.tbscene`.

The test generators are in `tests/make_test_*.py` (run them with `blender -b --factory-startup --python …`).
The owner's real test model was an old cannon: one object with 194 pieces, 944k tris, and it needs
`--scale 0.1`. It is not in the repo.

Diagnostic scripts in `tools/` (see `docs/TROUBLESHOOTING.md`):
- `uv_layout.py`: draws the UV islands as a PNG.
- `coverage_check.py`: lists highpoly pieces with no lowpoly over them.
- `uv_overlap.py`: overlap inside an island vs between islands.
- `toolbag_tree.py`: prints the bake groups of a saved scene.

**Always verify a change** by running stool (hard-surface) and creature (organic), and the cannon if the
owner provides it. Then look at the preview PNG and the UV layout and read the report. Check that the
hard-surface stool did not change when you only touched organic code.

## Code map
See `docs/ARCHITECTURE.md` for the full pipeline. In short:
- `HP2LP.pyw`: tkinter app. It builds a `run.py` command and streams the log. It saves its options to
  `gui_state.json`.
- `run.py`: the orchestrator. It runs, in order:
  1. Blender `blender_stage.py`
  2. optional review
  3. Toolbag `toolbag_stage.py`
  4. Blender `validate_stage.py`
  5. the report
- `blender_stage.py`: everything geometric. It handles import/scale, classification, the piece split,
  retopo (hard-surface ladder or organic quads), visibility, hard edges, UV cut graph, unwrap and pack,
  UV checks, normals, material, collision, cage distances and export.
- `toolbag_stage.py`: runs inside Toolbag (the `mset` API). It loads the bake FBXs, sets the cage per
  group, bakes, applies the preview material and renders the preview.
- `validate_stage.py`: checks the baked maps (normal validity, back-facing pixels, extreme tilt per UV
  island, padding, mip bleed, AO darkness).
- `qremesh_worker.py`: runs QuadWild (QRemeshify) outside Blender. Its native DLLs can crash, so each
  run is isolated.
- `tool_paths.py`: per-PC Blender/Toolbag paths (`local_paths.json`) and auto-detection.
- `config.json`: all thresholds (shared). `local_paths.json`: this PC's tool paths (git-ignored).

## Open work / known issues (as of 2026-12-10)
- **Hard-surface UV utilization** on complex multi-piece assets is about 33–36% (cannon). The cause is
  thin "spiky" islands (narrow bevel strips) and many small pieces. The owner was offered a "spike"
  cleanup next. Sharing UV space between identical pieces is not decided yet (ask).
- **Organic edge flow follows surface curvature, not anatomy.** Without a rig the result is "not
  validated for deformation", and the report says so. QuadWild fails on the half mesh of symmetric
  bodies (parity error, even with soft parity), so Instant Meshes does the main body.
- The **Marmoset baking rules document is incomplete**: it was received only up to section 8.1. Ask the
  owner for the rest.
- Earlier proposals not built yet:
  - highpoly inspection report
  - lowpoly sliver-triangle cleanup
  - `_HP`/`_LP` naming (needs a Toolbag quick-loader check)
  - per-part cage re-bake on failed checks
  - shading check without the normal map
  - rotating-light preview renders
  - issue cause categories in the report
  - bent-normal map
- No Unity-side test. The report lists the Unity import settings.
