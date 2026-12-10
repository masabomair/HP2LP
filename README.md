# HP2LP — highpoly FBX → game-ready lowpoly + Toolbag bake

## Setup on a new PC
```powershell
git clone https://github.com/masabomair/HP2LP
cd HP2LP
python install.py
```
Needs Windows, Python 3.11+ (python.org, with tkinter), Blender 4.2+ and Marmoset Toolbag 5.
`install.py` downloads the quad remeshers, finds Blender and Toolbag (saved in `local_paths.json`)
and creates the Desktop shortcut.

More docs: `CLAUDE.md` (for Claude Code), `docs/ARCHITECTURE.md`, `docs/TROUBLESHOOTING.md`,
production rules in `docs/rules/`.

## The app
Double-click **HP2LP.pyw** (or the *HP2LP* desktop shortcut).
1. Pick your highpoly `.fbx` (Browse, or drag it onto the window / the shortcut).
2. Output defaults to `<your fbx folder>\<name>_lowpoly\` — change it if you like.
3. Choose type / tier / texture size / maps, press **Run**.
4. When done: **Open report**, **Open output folder**, **Open in Toolbag**, **Open in Blender**.

Settings tab: Blender and Toolbag paths (auto-detected, saved to `config.json`).

## Command line (same pipeline)

```
python run.py path\to\thing_high.fbx            # everything automatic
python run.py thing_high.fbx --type chair --tier 1 --maps normal,ao,curvature
python run.py thing_high.fbx --review            # stop in Blender before baking
```
Or drag an `.fbx` onto `HP2LP.bat`. Output: `output/<asset>/` — `report.md` first.

| Option | Meaning |
|---|---|
| `--type` | asset type from `config.json → asset_types` (overrides size-based class) |
| `--tier 1/2/3` | hero / standard / background: budget position, allowed silhouette error, texture size |
| `--res` | force texture size (never picks 4K automatically) |
| `--max-tris` | triangle count for the lowpoly: used as the target and never exceeded (app: *Triangle count* field, empty = automatic from type/tier) |
| `--maps` | `normal, ao, curvature, thickness, position, world_normal, id, material_id` |
| `--review` | opens the `.blend`; edit LP, save, close → re-validated and re-exported |
| `--no-preview` | close Toolbag after baking (batch use) |

## Retopo tools (`vendor/`, installed by `python setup_vendor.py` after cloning)
| Tool | Source | Used for |
|---|---|---|
| Instant Meshes | official release `instant-meshes-windows.zip` | fast field-aligned quads |
| QRemeshify 1.1.0 (QuadWild) | github.com/ksami/QRemeshify | quads that follow sharp edges; run by `qremesh_worker.py` in its own process (60 s limit) |
| QuadriFlow | built into Blender | fallback quad remesher |

Edit `"remeshers"` in `config.json` to change the order or turn one off. Parts under
`quad_min_tris` (150) skip quad remeshing - quads can't beat simplification at that size.
Your own Blender install is not touched: everything runs from this folder.

## Organic mode (sculpts, characters, creatures)
Choose **Model kind = Organic (sculpt)** in the app (`--organic` on the command line). Only that run changes;
hard-surface runs keep their own settings.
- Every piece is **quad-remeshed** (QRemeshify/QuadWild, Instant Meshes; QuadriFlow as fallback) - no decimation.
- Pieces that are **mirror-symmetric across X** are retopo'd on one half and mirrored: matching left/right topology.
- Triangles are split by **surface area** (even quad size). Default budgets: Tier 1 25,000 / Tier 2 12,000 /
  Tier 3 4,000 tris - starting points only; set *Triangle count* for the real budget.
- **Quads are kept** in the `.blend`; the FBX export triangulates (bake and Unity get the same triangles).
- Smooth shading, no hard edges; UV seams go to the least visible edges.
- **Topology report**: quad %, triangles, n-gons, poles, thin faces, density jumps, non-manifold edges, faces
  pointing away from the sculpt.
- Without a rig it is **not validated for deformation**, and the report says so. Edge flow follows surface
  curvature, not anatomy - check eyes, mouth and joints in review.

## Pipeline
1. **Blender** (`blender_stage.py`): import + apply transforms → classify by size → per part, an
   error-vs-triangles curve from simplification → one global silhouette tolerance spends triangles
   where the shape needs them → quad remeshers (Instant Meshes, QRemeshify/QuadWild, QuadriFlow) are
   tried per part at the same budget, snapped to the HP and **measured**; a quad result replaces
   simplification only if it is within the cap and about as accurate → folded faces collapsed (or a
   denser fold-free version is used) →
   fully enclosed faces removed → hard edges (>60°) = UV seams → visibility-weighted cut graph
   (seams go to hidden/creased edges) → unwrap, split distorted/overlapping islands → equal texel
   density, hidden islands at 50% → pack with resolution-based padding → UV validation → weighted
   normals → convex `_COL` → per-part cage distances from the real HP↔LP gap → export.
2. **Toolbag** (`toolbag_stage.py`): quick-loader bake groups (`<part>_low/_high`), measured cage per
   group, Mikk tangents, OpenGL normals, Extreme padding → bake → preview material on LP, HP hidden.
3. **Validation** (`validate_stage.py`): invalid/back-facing/extreme normals per island, AO darkness,
   padding fill, colour bleed at 1/4 resolution.

## Outputs
`<asset>.fbx` (Unity: joined LP + `_COL`), `<asset>_bake_low/high.fbx`, `<asset>.blend`,
`textures/<asset>_normal.png …`, `<asset>.tbscene`, preview PNG, `report.md/json`, `log.txt`.

## Unity import
Normal map → *Texture Type: Normal map* (no flip, OpenGL). AO → *sRGB off*.
Model → *Normals: Import*, *Tangents: Calculate Mikktspace*. `_COL` → convex MeshCollider.

Paths and every threshold live in `config.json`.
