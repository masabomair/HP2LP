# Troubleshooting

Always start with `report.md` and `log.txt` in the output folder.

| Symptom | Likely cause | What to check / do |
|---|---|---|
| App says Blender or Toolbag NOT FOUND | new PC, paths not set | `python install.py`, or the Settings tab → Save (writes `local_paths.json`) |
| Asset classified as a large building, budget odd | FBX units wrong (e.g. 28 m cannon) | run with Scale correction `x0.1` (`--scale 0.1`) |
| Missing parts in the lowpoly | floaters or hidden-face removal turned on | `config.json`: `pieces.floaters` and `remove_hidden_faces` must be `false`; check with `tools/coverage_check.py` |
| Toolbag `High` folder empty | HP bake FBX empty (was a bug after review) | `<asset>_bake_high.fbx` must be MBs, not KB; the run stops if it is < 6 KB |
| Many tiny UV islands, low utilization | too many seams on dense or multi-piece meshes | `tools/uv_layout.py` to see them; `uv.split_min_px`, `hp_crease_deg` |
| UV overlap in the report | an island overlaps itself, or two islands overlap | `tools/uv_overlap.py` tells you which kind |
| Normal map has red/black spots | folded LP faces, or the cage is too short | report lists the UV positions; check folds in the .blend; cage distances in `stage1.json` |
| "highpoly too far away" warnings | HP detail further than the cage cap | real gap; add LP geometry there or raise `bake.max_ray_distance_rel` with care |
| QRemeshify: "sum of edge subdivisions should be even" | QuadWild parity on half or open meshes | expected on symmetric halves; Instant Meshes is used instead |
| QRemeshify: "remeshAndField failed" | very small or degenerate piece | falls back to simplification; reported per piece |
| Organic lowpoly faces point inward | remesher output orientation | `orient_to_hp()` fixes it; check the topology report's "faces point away" line |
| `curl` SSL error 35 | Windows revocation check | `curl --ssl-no-revoke`; `setup_vendor.py` uses urllib |

## Diagnostic scripts
```powershell
$B = "C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe"   # or your path from local_paths.json
& $B -b out\asset.blend --python tools\uv_layout.py -- uv.png 1024
& $B -b out\asset.blend --python tools\coverage_check.py
& $B -b out\asset.blend --python tools\uv_overlap.py -- 2048
```
Toolbag scene tree (bake groups, High/Low):
```powershell
$env:TB_SCENE = "out\asset.tbscene"; $env:TB_OUT = "tree.txt"
& "C:\Program Files\Marmoset\Toolbag 5\toolbag.exe" tools\toolbag_tree.py
```
