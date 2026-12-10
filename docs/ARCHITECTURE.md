# HP2LP architecture

## Flow
```
HP2LP.pyw (app)  ──builds command──►  run.py
run.py
  1. blender -b --python blender_stage.py   (job.json, mode=build)   -> <asset>.blend, bake FBXs, stage1.json
  2. --review: opens <asset>.blend in Blender; on close, blender_stage.py mode=reexport re-exports
  3. toolbag.exe toolbag_stage.py            -> textures/, <asset>.tbscene, preview PNG
  4. blender -b --python validate_stage.py   -> validate.json (checks on the baked maps)
  5. report.md / report.html / report.json
```
Each stage talks through JSON files in the output folder. Every Blender/Toolbag process is started
fresh, so the owner's open Blender is never touched. Console windows are hidden (`NO_WINDOW`).

## Config
- `config.json`: shared thresholds (budgets per asset type/class and tier, error limits, UV, bake, organic).
- `local_paths.json`: per-PC Blender/Toolbag paths (`tool_paths.py`; git-ignored, made by `install.py`).
- Command-line options override config (`--max-tris`, `--uv-gap`, `--scale`, `--organic`, ...).
- `--organic` merges `config.organic.overrides` into the config for that run only.

## blender_stage.py, build mode, in order
1. **Import** the FBX, apply `--scale`, apply transforms. Warn if size > 20 m and not a building.
2. **Classify** asset type (by name or size) → triangle budget, max error, texture size. A typed count
   is a forced target (`force_tris`).
3. **Split pieces**: each HP object → loose pieces (`hp2lp_origin` keeps the parent). Floaters exist
   in code but are off. Exact copies (also mirrored) are detected; one master per group.
4. **Retopo**
   - Hard-surface: per piece, a decimation ladder (planar cleanup + collapse), measured error at each
     step. Then either the largest error ≤ limit (automatic) or `fill_budget()` (forced count, greedy
     with look-ahead). Quad remeshers (Instant Meshes, QRemeshify, QuadriFlow) are tried for pieces
     ≥ `quad_min_tris`, snapped to the HP, and used only if about as accurate. `clean_folds()` fixes
     folded faces.
   - Organic (`organic_build()`): quad remesh every piece. X-symmetric pieces are remeshed on one half,
     mirrored and welded. Triangles split by surface area. `orient_to_hp()` fixes flipped halves.
5. `make_copies()` places the copy pieces, then `regroup()` joins them: **one LP and one HP object per
   original HP object**.
6. **Visibility** per face (ray sampling). Used for UV density and seam placement. Hidden-face removal
   is off.
7. **Hard edges**: LP angle > `sharp_angle_deg` and a real HP crease (`hp_crease_deg`). Organic: none.
8. **UVs** (`unwrap_all`): cut graph on hard edges + visibility-weighted seams, MINIMUM_STRETCH unwrap,
   split only islands that overlap themselves or stretch too much. Hidden islands at half density.
   Pack AXIS_ALIGNED with a margin of `uv.gap_uv`. Resolution doubles for > `uv.many_pieces` pieces.
   `validate_uvs()` checks utilization, overlap, tiny islands, stretch and padding.
9. **Normals**: weighted normals (hard-surface) or smooth (organic). Material `M_<asset>`.
10. **Collision** `_COL` convex hull. **Cage** distances per part from measured HP–LP gaps, capped.
11. **Export** `<asset>.fbx` (game mesh, triangulated), `<asset>_bake_low/_high.fbx` (pairs named
    `<asset>_<part>_low` / `_high` for Toolbag's quick loader), `<asset>.blend`, `stage1.json`.

## toolbag_stage.py
Quick-loads the bake FBXs: one group per HP object, `High` (HP, hidden afterwards) and `Low`
(BakerTargetObject with the cage offset from stage1). Bakes the maps (OpenGL normals, MikkTSpace), makes
a preview material, renders the preview PNG and saves `<asset>.tbscene`.

## validate_stage.py
Reads the baked maps and the LP UVs: invalid normals, back-facing pixels, extreme tilt per island,
padding fill, quarter-res mip bleed and AO darkness. Results go into the report as unresolved issues.

## Third-party (vendor/, fetched by setup_vendor.py)
- `vendor/QRemeshify` (QuadWild, GPL-3.0): called through `qremesh_worker.py` in a separate process
  with a timeout. It needs a `.sharp` file next to the OBJ. Its lib is loaded by file path because
  its `operator.py` shadows the stdlib.
- `vendor/InstantMeshes/Instant Meshes.exe` (BSD-3): command line, `-o out.obj -f faces [-D] -b`.
