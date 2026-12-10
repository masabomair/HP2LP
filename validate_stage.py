"""HP2LP - bake validation (Blender, background).

  blender -b <asset>.blend --python validate_stage.py -- <job.json>

Checks the baked maps against the lowpoly UV layout and writes validate.json:
  normal: invalid / back-facing / extreme-tilt pixels per island (projection errors, ray misses)
  ao: overall darkness, crushed pixels
  padding: background filled (no black bleed), colour shift at 1/4 resolution (mip check)
"""
import bpy
import sys
import os
import json
import numpy as np

job = json.load(open(sys.argv[sys.argv.index("--") + 1]))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blender_stage as bs  # noqa: E402

cfg = job["config"]
s1 = json.load(open(os.path.join(job["outdir"], "stage1.json")))
tb = json.load(open(os.path.join(job["outdir"], "tb_result.json")))
res = s1["info"]["res"]
out = {"checks": [], "warnings": []}


def check(name, ok, detail):
    out["checks"].append({"check": name, "ok": bool(ok), "detail": detail})
    if not ok:
        out["warnings"].append(f"{name}: {detail}")


def load(path):
    img = bpy.data.images.load(path)
    w, h = img.size
    px = np.empty(w * h * img.channels, np.float32)
    img.pixels.foreach_get(px)
    return px.reshape(h, w, img.channels)[..., :3], (w, h)


lp = [o for o in bpy.data.collections["LP"].objects if o.type == "MESH"]
label, cover = bs.raster_islands(lp, res)
mask = label >= 0
# island id -> part name for reporting
names = []
for o in lp:
    names += [o["hp2lp_part"]] * len(bs.island_stats(o))

if "normal" in tb["files"]:
    rgb, size = load(tb["files"]["normal"])
    if size != (res, res):
        check("normal resolution", False, f"{size} != {res}")
    n = rgb * 2 - 1
    if cfg["bake"]["normal_flip_y"]:
        n[..., 1] *= -1
    ln = np.linalg.norm(n, axis=2)
    m = mask
    invalid = (np.abs(ln - 1) > 0.25) & m
    back = (n[..., 2] < 0) & m
    extreme = (n[..., 2] < 0.35) & m
    tot = max(m.sum(), 1)
    check("normal: valid vectors", invalid.sum() / tot < 0.002, f"{invalid.sum() / tot * 100:.2f}% invalid pixels")
    check("normal: no back-facing pixels", back.sum() / tot < 0.001, f"{back.sum() / tot * 100:.2f}% back-facing (ray misses / inverted projection)")
    bad_isl = []
    for k in np.unique(label[extreme]):
        isl = label == k
        frac = (extreme & isl).sum() / max(isl.sum(), 1)
        if frac > 0.05 and isl.sum() > 30:
            ys, xs = np.where(isl)
            bad_isl.append(dict(part=names[k] if k < len(names) else "?", island=int(k), extreme_pct=round(float(frac) * 100, 1),
                                uv_center=[round(float(xs.mean()) / res, 3), round(float(ys.mean()) / res, 3)], px=int(isl.sum())))
    out["normal_suspect_islands"] = bad_isl
    check("normal: no projection artefacts (>70deg tilt)", not bad_isl,
          "; ".join(f"{b['part']} island@uv{b['uv_center']} {b['extreme_pct']}% extreme" for b in bad_isl) or "clean")
    black = (rgb.sum(axis=2) < 0.02) & ~m
    check("padding: background filled", black.sum() / max((~m).sum(), 1) < 0.01,
          f"{black.sum() / max((~m).sum(), 1) * 100:.1f}% unfilled background")
    # mip check: at 1/4 res, border pixels must stay close to their in-island colour
    f = 4
    R = res // f
    blk = rgb[:R * f, :R * f].reshape(R, f, R, f, 3)
    mb = m[:R * f, :R * f].reshape(R, f, R, f)
    full = blk.mean(axis=(1, 3))
    cnt = mb.sum(axis=(1, 3))
    inside_mean = (blk * mb[..., None]).sum(axis=(1, 3)) / np.maximum(cnt, 1)[..., None]
    partial = (cnt > 0) & (cnt < f * f)
    diff = np.abs(full - inside_mean).max(axis=2)[partial]
    p95 = float(np.percentile(diff, 95)) if diff.size else 0.0
    check("mip 1/4: no bleed at island borders", p95 < 0.08, f"95th pct colour shift {p95:.3f}")
    out["normal_stats"] = dict(mean_z=round(float(n[..., 2][m].mean()), 3), coverage=round(float(m.mean()), 3))

if "ao" in tb["files"]:
    rgb, size = load(tb["files"]["ao"])
    g = rgb.mean(axis=2)[mask]
    dark = float((g < 0.25).mean())
    check("ao: not over-darkened", g.mean() > 0.55 and dark < cfg["bake"]["ao_dark_warn"],
          f"mean {g.mean():.2f}, {dark * 100:.1f}% below 0.25")
    out["ao_stats"] = dict(mean=round(float(g.mean()), 3), dark_pct=round(dark * 100, 1))

check("normal convention", True, f"{tb.get('normal_convention')} + {tb.get('tangent_space')} tangents (Unity: import as Normal map, no flip)")
with open(os.path.join(job["outdir"], "validate.json"), "w") as fh:
    json.dump(out, fh, indent=2)
print("VALIDATE", json.dumps([c["check"] + ("" if c["ok"] else " FAIL") for c in out["checks"]]))
