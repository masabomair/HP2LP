"""HP2LP - Blender stage.

Highpoly FBX in -> game-ready lowpoly out:
  analyze -> error-driven retopo per part -> hidden-face removal -> hard edges/seams
  -> visibility-aware cut graph -> unwrap -> texel density -> pack -> UV validation
  -> weighted normals -> collision -> per-part cage distances -> export (bake + Unity)

Run by run.py:
  blender -b --factory-startup --python blender_stage.py -- <job.json>
job.json keys: mode ("build" | "reexport"), input, outdir, asset, config, overrides
Writes <outdir>/stage1.json
"""
import bpy
import bmesh
import sys
import os
import json
import math
import time
import subprocess
import shutil
from collections import defaultdict

import numpy as np
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree

T0 = time.time()
DECISIONS = []   # significant decisions, explained (goes to the report)
WARNINGS = []    # unresolved problems (goes to the report)


def log(msg):
    print(f"[hp2lp {time.time() - T0:6.1f}s] {msg}", flush=True)


def decide(msg):
    DECISIONS.append(msg)
    log("DECISION: " + msg)


def warn(msg):
    WARNINGS.append(msg)
    log("WARNING: " + msg)


# ----------------------------------------------------------------------------- utils

def mesh_arrays(mesh):
    """World-space (transforms are applied) vertex + triangle arrays."""
    mesh.calc_loop_triangles()
    nv = len(mesh.vertices)
    verts = np.empty(nv * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", verts)
    nt = len(mesh.loop_triangles)
    tris = np.empty(nt * 3, dtype=np.int64)
    mesh.loop_triangles.foreach_get("vertices", tris)
    return verts.reshape(-1, 3), tris.reshape(-1, 3)


def tri_count(mesh):
    return sum(len(p.vertices) - 2 for p in mesh.polygons)


def sample_surface(verts, tris, n, rng):
    if len(tris) == 0:
        return np.zeros((0, 3))
    a, b, c = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    if area.sum() <= 0:
        return a[:1]
    idx = rng.choice(len(tris), size=n, p=area / area.sum())
    r1, r2 = rng.random(n), rng.random(n)
    s = np.sqrt(r1)
    u, v, w = 1 - s, s * (1 - r2), s * r2
    return a[idx] * u[:, None] + b[idx] * v[:, None] + c[idx] * w[:, None]


def bvh_from(verts, tris):
    return BVHTree.FromPolygons([tuple(v) for v in verts], [tuple(t) for t in tris], all_triangles=True)


def nearest_dists(points, bvh):
    out = np.empty(len(points))
    for i, p in enumerate(points):
        hit = bvh.find_nearest(Vector(p))
        out[i] = hit[3] if hit[0] is not None else 1e9
    return out


def select_only(objs, active=None):
    bpy.ops.object.mode_set(mode="OBJECT") if bpy.context.object and bpy.context.object.mode != "OBJECT" else None
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = active or (objs[0] if objs else None)


def get_collection(name):
    col = bpy.data.collections.get(name)
    if not col:
        col = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(col)
    return col


def move_to(obj, col):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)


def safe_name(s):
    out = "".join(ch if ch.isalnum() else "_" for ch in s).strip("_").lower()
    for suf in ("_high", "_hp", "_hi"):
        if out.endswith(suf):
            out = out[: -len(suf)]
    return out or "part"


def fib_dirs(n):
    i = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * i / n)
    theta = math.pi * (1 + 5 ** 0.5) * i
    return np.stack([np.cos(theta) * np.sin(phi), np.sin(theta) * np.sin(phi), np.cos(phi)], axis=1)


# ----------------------------------------------------------------------------- stage: import + analyze

def import_highpoly(path, scale=1.0):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.fbx_import(filepath=path)
    for o in list(bpy.context.scene.objects):
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)
    objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and len(o.data.polygons)]
    if not objs:
        raise RuntimeError("No mesh objects found in " + path)
    select_only(objs)
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    if scale and abs(scale - 1.0) > 1e-9:
        for o in objs:
            o.data.transform(Matrix.Scale(scale, 4))
        decide(f"Scale correction x{scale:g} applied at import (set by you) - all outputs use the corrected size.")

    hp_col = get_collection("HP")
    used = set()
    for o in objs:
        if o.data.users > 1:
            o.data = o.data.copy()
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(o.data)
        bm.free()
        key = safe_name(o.name)
        base, k = key, 1
        while key in used:
            key, k = f"{base}_{k}", k + 1
        used.add(key)
        o["hp2lp_part"] = key
        o.name = "HP_" + key
        move_to(o, hp_col)
    return objs


def classify(hp_objs, cfg, overrides):
    allv = np.concatenate([mesh_arrays(o.data)[0] for o in hp_objs])
    mn, mx = allv.min(0), allv.max(0)
    dims = mx - mn
    diag = float(np.linalg.norm(dims))
    max_dim = float(dims.max())
    hp_tris = sum(tri_count(o.data) for o in hp_objs)

    building = (overrides.get("type") or "").endswith("building")
    if max_dim > 20 and not building:
        warn(f"Highpoly problem (size): the model is {max_dim:.1f} m long - only big buildings are that size. "
             f"If this is a prop, the FBX units are probably off: set 'Scale correction' (e.g. x0.1 or x0.01) "
             f"or pick the asset type; texture size and budgets depend on it.")

    tier = int(overrides.get("tier") or cfg["default_tier"])
    tcfg = cfg["tiers"][str(tier)]
    if overrides.get("organic") and not overrides.get("type"):
        ot = cfg["organic"]["tiers"][str(tier)]
        cls_name, tris, res = "organic", [ot["tris"], ot["tris"]], ot["res"]
        decide(f"Organic sculpt, tier {tier} -> starting budget {ot['tris']} tris, texture {res}px "
               f"(a starting point only: set Triangle count for this character's real budget).")
    elif overrides.get("type"):
        t = overrides["type"]
        spec = cfg["asset_types"][t]
        cls_name, tris, res = t, spec["tris"], spec["res"]
        decide(f"Asset type '{t}' given explicitly -> budget {tris[0]}-{tris[1]} tris, base texture {res}px.")
    else:
        spec = next(c for c in cfg["asset_classes"] if max_dim <= c["max_dim"])
        cls_name, tris, res = spec["name"], spec["tris"], spec["res"]
        decide(f"Largest dimension {max_dim:.2f} m -> classified as '{cls_name}' "
               f"(budget {tris[0]}-{tris[1]} tris, base texture {res}px). Override with --type if wrong.")

    budget = int(round(tris[0] + (tris[1] - tris[0]) * tcfg["budget_pos"]))
    res_list = [512, 1024, 2048, 4096]
    ri = max(0, min(len(res_list) - 1, res_list.index(res) + tcfg["res_step"]))
    res = min(res_list[ri], cfg["max_auto_resolution"])
    if overrides.get("res"):
        res = int(overrides["res"])
        decide(f"Texture resolution forced to {res}px by --res.")
    hard_cap = int(tris[1] * cfg["hard_cap_multiplier"])
    user_cap = int(overrides["max_tris"]) if overrides.get("max_tris") else None
    if user_cap:
        hard_cap = user_cap
        if budget > user_cap:
            budget = user_cap
        budget = user_cap
        decide(f"Triangle count set by you: {user_cap} tris - used as the target and spent where it improves "
               f"the shape most (never exceeded; hidden faces removed afterwards can lower it slightly).")
    decide(f"Tier {tier} -> triangle target {budget} (hard cap {hard_cap}), "
           f"max silhouette error {tcfg['max_error'] * 100:.2f}% of the {diag:.2f} m diagonal, texture {res}px.")
    return dict(dims=dims.tolist(), diag=diag, max_dim=max_dim, hp_tris=hp_tris, cls=cls_name, tier=tier,
                budget=budget, budget_range=tris, hard_cap=hard_cap, user_cap=user_cap,
                max_error=tcfg["max_error"], res=res, bounds=[mn.tolist(), mx.tolist()],
                force_tris=bool(user_cap), organic=bool(overrides.get("organic")))


# ----------------------------------------------------------------------------- stage: pieces

def is_closed(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    open_edges = sum(1 for e in bm.edges if not e.is_manifold)
    bm.free()
    return open_edges


def split_pieces(hp_objs, info, cfg, rng):
    """Break objects into their loose pieces, then:
    - small pieces lying on a bigger piece -> floaters: no lowpoly, baked onto the host;
    - exact copies (incl. mirrored) of another piece -> reuse that piece's retopo.
    Returns (pieces, floaters{host_key: [objs]}, copies{key: (master_key, M, cx, cy)})."""
    pc = cfg.get("pieces", {})
    hp_col = get_collection("HP")
    pieces = []
    for o in hp_objs:
        base = o["hp2lp_part"]
        select_only([o])
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.separate(type="LOOSE")
        bpy.ops.object.mode_set(mode="OBJECT")
        objs = [x for x in bpy.context.selected_objects if x.type == "MESH"]
        for x in objs:
            x["hp2lp_origin"] = base
        if len(objs) > 1:
            objs.sort(key=lambda x: -len(x.data.polygons))
            for i, x in enumerate(objs):
                x["hp2lp_part"] = f"{base}_{i:03d}"
                x.name = "HP_" + x["hp2lp_part"]
                move_to(x, hp_col)
        pieces += objs
    if len(pieces) > len(hp_objs):
        decide(f"{len(hp_objs)} highpoly object(s) contain {len(pieces)} separate pieces - each piece is simplified "
               f"on its own (so pieces passing through each other can't fold into each other), then joined back: "
               f"one lowpoly object and one bake group per highpoly object.")

    diag = info["diag"]
    data = {}
    open_total, open_pieces = 0, 0
    for x in pieces:
        v, t = mesh_arrays(x.data)
        oe = is_closed(x.data)
        x["hp2lp_open_edges"] = oe
        if oe:
            open_total += oe
            open_pieces += 1
        data[x["hp2lp_part"]] = dict(obj=x, v=v, t=t, mn=v.min(0), mx=v.max(0),
                                     d=float(np.linalg.norm(v.max(0) - v.min(0))))
    if open_pieces:
        warn(f"Highpoly problem (open shells): {open_pieces} of {len(pieces)} pieces are not closed "
             f"({open_total} open/non-manifold edges). Handled: they are skipped in the 'buried inside' test and "
             f"the bake still works, but holes in the highpoly can show as missed rays - close them if visible.")

    # ---- floaters
    floaters, is_floater = {}, set()
    order = sorted(data, key=lambda k: -data[k]["d"])
    max_size = pc.get("floater_max_size_rel", 0.04) * diag
    max_height = pc.get("floater_max_height_rel", 0.012) * diag
    contact = pc.get("floater_contact_rel", 0.004) * diag
    bvhs = {}
    for k in (order if pc.get("floaters", False) else []):
        f = data[k]
        if f["d"] > max_size:
            continue
        pts = f["v"] if len(f["v"]) <= 400 else f["v"][rng.choice(len(f["v"]), 400, replace=False)]
        best = None
        for h in order:
            hd = data[h]
            if h == k or h in is_floater or hd["d"] < 2 * f["d"]:
                continue
            if np.any(f["mn"] > hd["mx"] + contact) or np.any(f["mx"] < hd["mn"] - contact):
                continue
            if h not in bvhs:
                bvhs[h] = bvh_from(hd["v"], hd["t"])
            dist = nearest_dists(pts, bvhs[h])
            if dist.min() <= contact and np.percentile(dist, 99) <= max_height:
                if best is None or np.percentile(dist, 99) < best[1]:
                    best = (h, float(np.percentile(dist, 99)))
        if best:
            is_floater.add(k)
            floaters.setdefault(best[0], []).append(f["obj"])
            f["obj"]["hp2lp_float_height"] = best[1]
    if is_floater:
        decide(f"{len(is_floater)} small pieces sit on a bigger piece (<= {max_height:.3g} m high) -> baked as "
               f"floaters onto {len(floaters)} host pieces, no lowpoly geometry of their own (rule: small surface "
               f"detail goes into the normal map).")

    # ---- exact copies (same vertex order, rigid transform incl. mirror)
    copies, masters = {}, []
    tol = pc.get("copy_tolerance_rel", 0.0005)
    for k in sorted((k for k in data if k not in is_floater), key=lambda k: -data[k]["d"]):
        a = data[k]
        found = None
        for m in masters:
            b = data[m]
            if len(b["v"]) != len(a["v"]) or len(b["t"]) != len(a["t"]) or abs(b["d"] - a["d"]) > tol * a["d"] * 4:
                continue
            cx, cy = b["v"].mean(0), a["v"].mean(0)
            X, Y = b["v"] - cx, a["v"] - cy
            M, *_ = np.linalg.lstsq(X, Y, rcond=None)
            if np.abs(M.T @ M - np.eye(3)).max() > 1e-3:
                continue
            if np.abs(X @ M - Y).max() > tol * max(a["d"], 1e-9):
                continue
            found = (m, M, cx, cy)
            break
        if found:
            copies[k] = found
        else:
            masters.append(k)
    if copies:
        mirrored = sum(1 for c in copies.values() if np.linalg.det(c[1]) < 0)
        decide(f"{len(copies)} pieces are exact copies of another piece ({mirrored} mirrored) - they reuse that "
               f"piece's lowpoly, so matching parts get identical topology (own UV space each).")
    return [data[k]["obj"] for k in data if k not in is_floater], floaters, copies


def regroup(lp_objs, hp_pieces):
    """Join pieces back: one lowpoly object + one highpoly object (= one bake group) per original HP object."""
    lp_col, hp_col = get_collection("LP"), get_collection("HP")
    origin_of = {h["hp2lp_part"]: h["hp2lp_origin"] for h in hp_pieces}
    new_lp, new_hp = [], []
    for origin in dict.fromkeys(h["hp2lp_origin"] for h in hp_pieces):
        hps = [h for h in hp_pieces if h["hp2lp_origin"] == origin]
        lps = [o for o in lp_objs if origin_of.get(o["hp2lp_part"]) == origin]
        float_h = max([float(h.get("hp2lp_float_height", 0)) for h in hps] + [0.0])
        open_e = sum(int(h.get("hp2lp_open_edges", 0)) for h in hps)
        n_float = sum(1 for h in hps if h.get("hp2lp_float_height"))
        select_only(hps, active=hps[0])
        if len(hps) > 1:
            bpy.ops.object.join()
        h = bpy.context.view_layer.objects.active
        h["hp2lp_part"], h["hp2lp_float_height"], h["hp2lp_open_edges"] = origin, float_h, open_e
        h["hp2lp_floaters"] = n_float
        h.name = "HP_" + origin
        new_hp.append(h)
        if not lps:
            continue
        err = max(float(o.get("hp2lp_error", 0)) for o in lps)
        methods = sorted({str(o.get("hp2lp_method", "?")).split(" of ")[0] for o in lps})
        select_only(lps, active=lps[0])
        if len(lps) > 1:
            bpy.ops.object.join()
        o = bpy.context.view_layer.objects.active
        o["hp2lp_part"], o["hp2lp_error"] = origin, err
        o["hp2lp_method"] = methods[0] if len(methods) == 1 else "per piece: " + ", ".join(methods)
        o["hp2lp_pieces"] = len(lps)
        o.name = o.data.name = "LP_" + origin
        new_lp.append(o)
    return new_lp, new_hp


def make_copies(lp_objs, copies, cfg):
    """Instantiate lowpoly copies for duplicated pieces."""
    lp_col = get_collection("LP")
    by_key = {o["hp2lp_part"]: o for o in lp_objs}
    out = []
    for k, (m, M, cx, cy) in copies.items():
        src = by_key[m]
        me = src.data.copy()
        me.name = f"LP_{k}"
        v = np.array([x.co for x in me.vertices])
        v = (v - cx) @ M + cy
        for x, co in zip(me.vertices, v):
            x.co = co
        if np.linalg.det(M) < 0:
            bm = bmesh.new()
            bm.from_mesh(me)
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
            bm.to_mesh(me)
            bm.free()
        me.update()
        o = bpy.data.objects.new(f"LP_{k}", me)
        lp_col.objects.link(o)
        o["hp2lp_part"] = k
        o["hp2lp_error"] = src.get("hp2lp_error", 0)
        o["hp2lp_method"] = f"copy of {m}"
        out.append(o)
    return out


def attach_floaters(hp_objs, floaters):
    """Join floater pieces into their host's highpoly object so they bake in the host's group."""
    for host_key, fl in floaters.items():
        host = next(o for o in hp_objs if o["hp2lp_part"] == host_key)
        select_only([host] + fl, active=host)
        bpy.ops.object.join()
        host["hp2lp_floaters"] = len(fl)
    return hp_objs


# ----------------------------------------------------------------------------- stage: retopo

def eval_mesh_copy(src_mesh, modifier_setup, name):
    tmp = bpy.data.objects.new("_tmp", src_mesh)
    bpy.context.scene.collection.objects.link(tmp)
    modifier_setup(tmp)
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(tmp.evaluated_get(dg))
    me.name = name
    bpy.data.objects.remove(tmp, do_unlink=True)
    return me


def cleanup_lowpoly(me, cfg):
    """Flat areas collapse to minimal geometry, then predictable (beauty) triangulation."""
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=1e-6)
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(cfg["planar_dissolve_deg"]),
                               verts=bm.verts, edges=bm.edges)
    bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    return me


def decimate_mesh(src, src_tris, target, name, cfg):
    ratio = min(1.0, max(target / max(src_tris, 1), 1e-5))

    def setup(o):
        m = o.modifiers.new("dec", "DECIMATE")
        m.decimate_type = "COLLAPSE"
        m.ratio = ratio
        m.use_collapse_triangulate = True

    return cleanup_lowpoly(eval_mesh_copy(src, setup, name), cfg)


def quadriflow_mesh(src, target_tris, name, cfg):
    me = src.copy()
    o = bpy.data.objects.new("_qf", me)
    bpy.context.scene.collection.objects.link(o)
    select_only([o])
    before = len(me.polygons)
    try:
        bpy.ops.object.quadriflow_remesh(mode="FACES", target_faces=max(8, target_tris // 2),
                                         use_mesh_symmetry=False, seed=0)
    except Exception as e:  # non-manifold input etc.
        bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.meshes.remove(me)
        return None, str(e)
    if len(o.data.polygons) == before:
        bpy.data.objects.remove(o, do_unlink=True)
        return None, "QuadriFlow made no change (input not manifold?)"
    me = o.data
    me.name = name
    bpy.data.objects.remove(o, do_unlink=True)
    return cleanup_lowpoly(me, cfg), None


class PartData:
    pass


def measure_error(me, part, diag, rng):
    v, t = mesh_arrays(me)
    if len(t) == 0:
        return 1e9
    lp_bvh = bvh_from(v, t)
    d1 = nearest_dists(part.hp_samples, lp_bvh)
    lp_samples = sample_surface(v, t, 1500, rng)
    d2 = nearest_dists(lp_samples, part.hp_bvh)
    return float(max(np.percentile(d1, 99), np.percentile(d2, 99)) / diag)


def build_error_curves(hp_objs, info, cfg, rng):
    """For every part: tris -> silhouette error curve (relative to the asset diagonal)."""
    diag = info["diag"]
    parts = []
    cap = info["hard_cap"]
    for o in hp_objs:
        p = PartData()
        p.key = o["hp2lp_part"]
        p.hp = o
        v, t = mesh_arrays(o.data)
        p.hp_tris = len(t)
        p.hp_bvh = bvh_from(v, t)
        p.hp_samples = sample_surface(v, t, 6000, rng)
        # proxy: pre-reduced copy so the ladder is fast (error is still measured against the full HP)
        proxy_target = min(p.hp_tris, 20000)
        if p.hp_tris > proxy_target:
            p.proxy = decimate_mesh(o.data, p.hp_tris, proxy_target, f"_proxy_{p.key}", {"planar_dissolve_deg": 0.0})
            p.proxy_tris = tri_count(p.proxy)
        else:
            p.proxy, p.proxy_tris = o.data, p.hp_tris
        p.curve = []   # (tris, err, mesh)
        t_try = 12
        while True:
            me = decimate_mesh(p.proxy, p.proxy_tris, t_try, f"_cand_{p.key}_{t_try}", cfg)
            tc = tri_count(me)
            if p.curve and tc <= p.curve[-1][0]:
                bpy.data.meshes.remove(me)
            else:
                err = measure_error(me, p, diag, rng)
                p.curve.append((tc, err, me))
                if err <= cfg["min_error"] * 0.8 and not info.get("force_tris"):
                    break
                if err <= 1e-5:
                    break
            if t_try >= min(cap, p.proxy_tris):
                break
            t_try = int(math.ceil(t_try * 1.3))
        log(f"part {p.key}: HP {p.hp_tris} tris, curve " +
            ", ".join(f"{c[0]}:{c[1] * 100:.2f}%" for c in p.curve))
        parts.append(p)
    return parts


def fill_budget(parts, budget):
    """Spend exactly up to `budget` tris: start from the coarsest version of every part, then keep
    upgrading the part with the biggest error drop per extra triangle (copies count for every copy)."""
    idx = {p.key: 0 for p in parts}
    mult = {p.key: getattr(p, "mult", 1) for p in parts}
    total = sum(p.curve[0][0] * mult[p.key] for p in parts)
    while True:
        best, best_gain = None, 0.0
        for p in parts:
            i = idx[p.key]
            e_i, t_i = p.curve[i][1], p.curve[i][0]
            # look ahead along the whole curve: plateaus (no gain for a few steps, then a big drop)
            # must not hide a part that badly needs triangles
            for j in range(i + 1, len(p.curve)):
                extra = (p.curve[j][0] - t_i) * mult[p.key]
                if extra <= 0:
                    continue
                if total + extra > budget:
                    break
                gain = (e_i - p.curve[j][1]) * mult[p.key] / extra
                if gain > best_gain:
                    best, best_gain = (p, j, extra), gain
        if best is None:
            break
        p, j, extra = best
        total += extra
        idx[p.key] = j
    return {p.key: p.curve[idx[p.key]] for p in parts}


def choose_per_part(parts, info, cfg):
    """Pick one global error level so geometry is spent where the silhouette needs it."""
    def pick(p, eps):
        for c in p.curve:
            if c[1] <= eps:
                return c
        return p.curve[-1]

    def total(eps):
        return sum(pick(p, eps)[0] * getattr(p, "mult", 1) for p in parts)

    eps_values = sorted({c[1] for p in parts for c in p.curve})
    eps_budget = next((e for e in eps_values if total(e) <= info["budget"]), None)
    max_err, min_err = info["max_error"], cfg["min_error"]

    if eps_budget is None:
        eps = max(eps_values)
        if info.get("user_cap"):
            warn(f"Your cap of {info['user_cap']} tris is below the coarsest usable result ({total(eps)} tris for "
                 f"{len(parts)} parts) - using that. Raise the cap or merge/remove small parts.")
        else:
            warn("Even the coarsest candidates exceed the triangle target.")
    else:
        eps = eps_budget
    if eps < min_err:
        eps = min_err
        decide(f"The silhouette is already within {min_err * 100:.2f}% error below the target budget, "
               f"so no extra triangles were added (rule: no geometry without a visual reason).")
    if eps > max_err:
        if total(max_err) <= info["hard_cap"]:
            decide(f"At the {info['budget']}-tri target the silhouette error would be {eps * 100:.2f}% "
                   f"(> {max_err * 100:.2f}% allowed). Budget exceeded to {total(max_err)} tris to protect the silhouette.")
            eps = max_err
        else:
            eps2 = next((e for e in eps_values if total(e) <= info["hard_cap"]), eps)
            warn(f"Silhouette error {eps2 * 100:.2f}% is above the allowed {max_err * 100:.2f}% even at the hard cap "
                 f"of {info['hard_cap']} tris. Asset may need manual retopo or a higher tier/type.")
            eps = eps2
    chosen = {p.key: pick(p, eps) for p in parts}
    if info.get("force_tris"):
        chosen = fill_budget(parts, info["budget"])
        tot = sum(c[0] * getattr(p, "mult", 1) for p, c in zip(parts, chosen.values()))
        worst = max(c[1] for c in chosen.values())
        decide(f"Forced triangle count: {tot} of {info['budget']} tris used, given to the parts whose shape "
               f"improves most per triangle (worst part error now {worst * 100:.2f}% of the diagonal)."
               + ("" if tot >= info["budget"] * 0.95 else
                  " The highpoly can't usefully take more - every part already matches it closely."))
        return chosen, worst
    decide(f"Global silhouette tolerance {eps * 100:.2f}% of diagonal -> "
           + ", ".join(f"{k}: {c[0]} tris" for k, c in chosen.items()))
    return chosen, eps


def fix_folds(me, hp_bvh, max_angle_deg=75):
    """Collapse lowpoly faces that point away from the highpoly surface under them (decimation folds).
    These bake as fully tilted normals no matter the cage, so they are fixed in geometry."""
    lim = math.cos(math.radians(max_angle_deg))
    fixed = 0
    for _ in range(6):
        bm = bmesh.new()
        bm.from_mesh(me)
        bad = []
        for f in bm.faces:
            loc, n, i, d = hp_bvh.find_nearest(f.calc_center_median())
            if loc is not None and f.normal.length > 0 and f.normal.dot(n) < lim:
                bad.append(f)
        if not bad:
            bm.free()
            break
        edges = list({min(f.edges, key=lambda e: e.calc_length()) for f in bad})
        bmesh.ops.collapse(bm, edges=[e for e in edges if e.is_valid], uvs=False)
        bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=1e-6)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3], quad_method="BEAUTY", ngon_method="BEAUTY")
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(me)
        bm.free()
        fixed += len(bad)
    return fixed


def clean_folds(p, me, err, tris, method, info, rng, headroom):
    """Collapse folded faces; if that would damage the shape, step up to denser simplification
    candidates (within the triangle cap) until one is fold-free or collapses cleanly."""
    options = [(tris, err, me)]
    if method == "decimate+planar-cleanup":
        options += [c for c in p.curve if tris < c[0] <= tris + headroom]
    first_nf = None
    for t_, e_, m_ in options:
        final = m_.copy()
        final.name = f"LP_{p.key}"
        nf = fix_folds(final, p.hp_bvh)
        if not nf:
            if first_nf:
                decide(f"{p.key}: {first_nf} folded faces at {tris} tris could not be collapsed without changing "
                       f"the shape - used the {t_}-tri version instead, which has no folds.")
            return final, e_, tri_count(final)
        new_err = measure_error(final, p, info["diag"], rng)
        if new_err <= max(e_ * 1.5, e_ + 0.001):
            decide(f"{p.key}: {nf} folded faces (pointing > 75 deg away from the highpoly) collapsed - "
                   f"they would bake as fully tilted normals.")
            return final, new_err, tri_count(final)
        first_nf = first_nf or nf
        bpy.data.meshes.remove(final)
    final = me.copy()
    final.name = f"LP_{p.key}"
    warn(f"{p.key}: {first_nf} folded faces could not be removed within the triangle cap without changing the "
         f"shape - kept as-is; check that area in the bake (and for UV overlap there).")
    return final, err, tris


def build_lowpoly(parts, chosen, info, cfg, rng):
    lp_col = get_collection("LP")
    lp_objs = []
    mult = {p.key: getattr(p, "mult", 1) for p in parts}
    headroom = max(0, info["hard_cap"] - sum(c[0] * mult[k] for k, c in chosen.items()))
    for p in parts:
        tris, err, me = chosen[p.key]
        method = "decimate+planar-cleanup"
        limit = tris if info.get("user_cap") else int(tris * 1.15)
        best = None
        for name, cme in quad_candidates(p, tris, info, cfg):
            cerr, ct = measure_error(cme, p, info["diag"], rng), tri_count(cme)
            ok = ct <= limit and cerr <= max(err * 1.15, err + 0.0005)
            log(f"  {p.key}: {name} -> {ct} tris, {cerr * 100:.2f}% error ({'ok' if ok else 'rejected'}; "
                f"simplification {tris} tris {err * 100:.2f}%)")
            if ok and (best is None or cerr < best[2]):
                if best:
                    bpy.data.meshes.remove(best[1])
                best = (name, cme, cerr, ct)
            else:
                bpy.data.meshes.remove(cme)
        if best:
            decide(f"{p.key}: {best[0]} quad topology used ({best[3]} tris, {best[2] * 100:.2f}% error vs "
                   f"{err * 100:.2f}% for simplification) - clean edge loops give straighter UV seams.")
            method, me, err, tris = best[0], best[1], best[2], best[3]
        else:
            log(f"{p.key}: no quad remesher matched simplification at this budget - kept simplification")
        final, err, tris = clean_folds(p, me, err, tris, method, info, rng, headroom // mult[p.key])
        headroom -= (tris - chosen[p.key][0]) * mult[p.key]
        o = bpy.data.objects.new(f"LP_{p.key}", final)
        lp_col.objects.link(o)
        o["hp2lp_part"] = p.key
        o["hp2lp_error"] = err
        o["hp2lp_method"] = method
        lp_objs.append(o)
    # free candidate meshes
    for p in parts:
        for c in p.curve:
            if c[2].users == 0:
                bpy.data.meshes.remove(c[2])
        if p.proxy is not p.hp.data and p.proxy.users == 0:
            bpy.data.meshes.remove(p.proxy)
    return lp_objs



# ----------------------------------------------------------------------------- external quad remeshers

TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def read_obj(path, name):
    verts, faces = [], []
    with open(path) as f:
        for line in f:
            t = line.split()
            if not t:
                continue
            if t[0] == "v":
                verts.append(tuple(float(x) for x in t[1:4]))
            elif t[0] == "f":
                faces.append(tuple(int(x.split("/")[0]) - 1 for x in t[1:]))
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.validate()
    me.update()
    return me


KEEP_QUADS = False   # organic mode: quads stay quads until FBX export


def quads_to_lowpoly(me):
    """Keep the quad flow: no planar dissolve, just predictable triangulation (not in organic mode)."""
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=1e-6)
    if not KEEP_QUADS:
        bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    return me


def write_part_obj(p, tmpdir, sharp_angle):
    """Triangulated proxy as OBJ + QuadWild sharp-feature file."""
    path = os.path.join(tmpdir, f"{p.key}.obj")
    if os.path.exists(path):
        return path
    bm = bmesh.new()
    bm.from_mesh(p.proxy)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    bm.verts.index_update()
    bm.edges.index_update()
    bm.faces.index_update()
    with open(path, "w") as f:
        f.write("\n".join(f"v {v.co.x:.6f} {v.co.y:.6f} {v.co.z:.6f}" for v in bm.verts) + "\n")
        f.write("\n".join("f " + " ".join(str(v.index + 1) for v in fc.verts) for fc in bm.faces) + "\n")
    sharp = []
    for e in bm.edges:
        if e.is_boundary or (len(e.link_faces) == 2 and math.degrees(e.calc_face_angle(0)) > sharp_angle):
            fc = e.link_faces[0]
            sharp.append(f"{1 if e.is_convex else 0},{fc.index},{[x.index for x in fc.edges].index(e.index)}")
    with open(path[:-4] + "_rem.sharp", "w") as f:
        f.write(f"{len(sharp)}\n" + "".join(x + "\n" for x in sharp))
    bm.free()
    return path


def run_instant_meshes(obj, target_tris, cfg, tag):
    exe = os.path.join(TOOL_DIR, "vendor", "InstantMeshes", "Instant Meshes.exe")
    if not os.path.exists(exe):
        return None
    out = obj[:-4] + f"_im_{tag}.obj"
    faces = max(6, target_tris // 2)
    me = None
    for _ in range(3):        # Instant Meshes' face target is approximate: correct once or twice
        args = [exe, obj, "-o", out, "-f", str(faces), "-c", str(cfg["remesh_sharp_angle"]), "-S", "2", "-b"]
        if not KEEP_QUADS:
            args.insert(5, "-D")          # quad-dominant; organic mode asks for pure quads
        r = subprocess.run(args, capture_output=True, timeout=cfg.get("remesh_timeout_s", 180),
                           creationflags=NO_WINDOW)
        if r.returncode != 0 or not os.path.exists(out):
            return me
        if me:
            bpy.data.meshes.remove(me)
        me = quads_to_lowpoly(read_obj(out, f"_im_{tag}"))
        got = tri_count(me)
        if abs(got - target_tris) <= 0.1 * target_tris or got == 0:
            break
        faces = max(6, int(faces * target_tris / got))
    return me


def run_qremeshify(obj, target_tris, cfg, tag, python_exe):
    if not os.path.exists(os.path.join(TOOL_DIR, "vendor", "QRemeshify", "lib", "lib_quadwild.dll")):
        return None
    worker = os.path.join(TOOL_DIR, "qremesh_worker.py")
    scale, me = 3.0, None
    for _ in range(2):        # face count ~ 1/scale^2: one calibration run, one aimed run
        try:
            r = subprocess.run([python_exe, "-I", worker, obj, f"{scale:.3f}", str(cfg["remesh_sharp_angle"]),
                                "0" if getattr(run_qremeshify, "soft_parity", False) else "1"],
                               capture_output=True, text=True, timeout=cfg["remesh_timeout_s"], creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            log(f"  QRemeshify timed out on {tag}")
            return me
        res = [l[7:].strip() for l in r.stdout.splitlines() if l.startswith("RESULT ")]
        if not res:
            tail = (r.stdout.strip().splitlines() or [""])[-1][:160]
            err = (r.stderr.strip().splitlines() or [""])[-1][:160]
            log(f"  QRemeshify gave no result on {tag} (exit {r.returncode}): {tail} {err}")
            if "even" in tail + err and not getattr(run_qremeshify, "soft_parity", False):
                run_qremeshify.soft_parity = True       # retry once without the hard parity constraint
                try:
                    return run_qremeshify(obj, target_tris, cfg, tag, python_exe)
                finally:
                    run_qremeshify.soft_parity = False
            return me
        if me:
            bpy.data.meshes.remove(me)
        me = quads_to_lowpoly(read_obj(res[0], f"_qw_{tag}"))
        got = tri_count(me)
        if got == 0 or abs(got - target_tris) <= 0.12 * target_tris:
            break
        scale = min(10.0, max(0.05, scale * math.sqrt(got / target_tris)))
    return me


def snap_to_hp(me, hp_bvh):
    """Project every vertex onto the nearest highpoly surface (retopo 'shrinkwrap'): quad remeshers
    smooth/shrink the shape, snapping restores the silhouette while keeping the quad flow."""
    for v in me.vertices:
        loc = hp_bvh.find_nearest(v.co)[0]
        if loc is not None:
            v.co = loc
    me.update()
    return me


REMESH_SPENT = 0.0


def quad_candidates(p, tris, info, cfg):
    """Yield (name, mesh) quad-topology candidates aimed at `tris` for this part."""
    global REMESH_SPENT
    if tris < cfg.get("quad_min_tris", 150):
        return
    if REMESH_SPENT > cfg.get("remesh_time_budget_s", 240):
        if REMESH_SPENT < 1e8:
            log(f"quad remesher time budget used up ({REMESH_SPENT:.0f}s) - remaining parts use simplification only")
            REMESH_SPENT = 1e9
        return
    t_start = time.time()
    tmpdir = os.path.join(info["outdir"], "_remesh_tmp")
    os.makedirs(tmpdir, exist_ok=True)
    remeshers = cfg.get("remeshers", [])
    obj = None
    if any(r in remeshers for r in ("instant_meshes", "qremeshify")):
        obj = write_part_obj(p, tmpdir, cfg["remesh_sharp_angle"])
    for r in remeshers:
        me = None
        try:
            if r == "instant_meshes":
                me = run_instant_meshes(obj, tris, cfg, p.key)
            elif r == "qremeshify":
                me = run_qremeshify(obj, tris, cfg, p.key, info["python_exe"])
            elif r == "quadriflow":
                me, _ = quadriflow_mesh(p.hp.data, tris, f"_qf_{p.key}", cfg)
                if me is not None:
                    me = quads_to_lowpoly(me)
        except Exception as e:
            log(f"  {r} failed on {p.key}: {e}")
            me = None
        REMESH_SPENT += time.time() - t_start
        t_start = time.time()
        if me is not None and len(me.polygons):
            yield r, quads_to_lowpoly(snap_to_hp(me, p.hp_bvh))
        elif me is not None:
            bpy.data.meshes.remove(me)


# ----------------------------------------------------------------------------- organic (sculpt) mode

def mirror_symmetric(v, t, diag, rng, tol_rel=0.004):
    """Is this piece mirror-symmetric across X = 0?"""
    if len(t) < 4 or abs(v[:, 0].mean()) > diag * 0.01:
        return False
    pts = sample_surface(v, t, 600, rng)
    if len(pts) < 10:
        return False
    pts[:, 0] *= -1
    d = nearest_dists(pts, bvh_from(v, t))
    return float(np.percentile(d, 97)) <= tol_rel * diag


def half_mesh(src, name):
    """Copy of `src` cut at X = 0, keeping +X (boundary on the plane is kept as a feature)."""
    bm = bmesh.new()
    bm.from_mesh(src)
    geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
    bmesh.ops.bisect_plane(bm, geom=geom, dist=1e-6, plane_co=(0, 0, 0), plane_no=(1, 0, 0), clear_inner=True)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return me


def mirror_weld(me, diag):
    """Snap the cut boundary onto X = 0, mirror to -X and weld the seam."""
    bm = bmesh.new()
    bm.from_mesh(me)
    tol = diag * 0.004
    for v in bm.verts:
        if v.is_boundary and abs(v.co.x) < tol:
            v.co.x = 0.0
    res = bmesh.ops.duplicate(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:])
    nv = [g for g in res["geom"] if isinstance(g, bmesh.types.BMVert)]
    nf = [g for g in res["geom"] if isinstance(g, bmesh.types.BMFace)]
    for v in nv:
        v.co.x = -v.co.x
    bmesh.ops.reverse_faces(bm, faces=nf)
    plane = [v for v in bm.verts if abs(v.co.x) < 1e-7]
    bmesh.ops.remove_doubles(bm, verts=plane, dist=tol * 0.25)
    bm.to_mesh(me)
    bm.free()
    me.update()
    return me


def write_obj_mesh(me, path, sharp_angle):
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    bm.verts.index_update()
    bm.edges.index_update()
    bm.faces.index_update()
    with open(path, "w") as f:
        f.write("\n".join(f"v {v.co.x:.6f} {v.co.y:.6f} {v.co.z:.6f}" for v in bm.verts) + "\n")
        f.write("\n".join("f " + " ".join(str(v.index + 1) for v in fc.verts) for fc in bm.faces) + "\n")
    sharp = []
    for e in bm.edges:
        if e.is_boundary or (len(e.link_faces) == 2 and math.degrees(e.calc_face_angle(0)) > sharp_angle):
            fc = e.link_faces[0]
            sharp.append(f"{1 if e.is_convex else 0},{fc.index},{[x.index for x in fc.edges].index(e.index)}")
    with open(path[:-4] + "_rem.sharp", "w") as f:
        f.write(f"{len(sharp)}\n" + "".join(x + "\n" for x in sharp))
    bm.free()
    return path


def snap_keep_plane(me, hp_bvh, symmetric):
    for v in me.vertices:
        on_plane = symmetric and abs(v.co.x) < 1e-7
        loc = hp_bvh.find_nearest(v.co)[0]
        if loc is not None:
            v.co = loc
            if on_plane:
                v.co.x = 0.0
    me.update()
    return me


def orient_to_hp(me, hp_bvh):
    """Flip any connected piece whose faces mostly point against the sculpt's own normals
    (recalc_face_normals guesses wrong on open/half meshes)."""
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.normal_update()
    seen, flipped = set(), 0
    for f in bm.faces:
        if f.index in seen:
            continue
        comp, stack = [], [f]
        seen.add(f.index)
        while stack:
            g = stack.pop()
            comp.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h.index not in seen:
                        seen.add(h.index)
                        stack.append(h)
        score = 0.0
        for g in comp:
            hit = hp_bvh.find_nearest(g.calc_center_median())
            if hit[0] is not None:
                score += g.normal.dot(hit[1]) * g.calc_area()
        if score < 0:
            bmesh.ops.reverse_faces(bm, faces=comp)
            flipped += len(comp)
    bm.to_mesh(me)
    bm.free()
    me.update()
    return flipped


def quad_stats(me):
    q = sum(1 for p in me.polygons if len(p.vertices) == 4)
    return q / max(len(me.polygons), 1)


def organic_build(masters, copies, info, cfg, rng):
    """Quad retopo for sculpts: every piece is quad-remeshed (QuadWild / Instant Meshes), snapped to the
    sculpt, mirror-symmetric where the sculpt is; triangles are spent by surface area (even quad size)."""
    global KEEP_QUADS
    KEEP_QUADS = True
    ocfg = cfg["organic"]
    diag = info["diag"]
    lp_col = get_collection("LP")
    tmpdir = os.path.join(info["outdir"], "_remesh_tmp")
    os.makedirs(tmpdir, exist_ok=True)
    n_copies = {}
    for m, *_ in copies.values():
        n_copies[m] = n_copies.get(m, 0) + 1

    parts = []
    for o in masters:
        p = PartData()
        p.key, p.hp = o["hp2lp_part"], o
        v, t = mesh_arrays(o.data)
        p.hp_tris = len(t)
        p.hp_bvh = bvh_from(v, t)
        p.hp_samples = sample_surface(v, t, 6000, rng)
        a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
        p.area = float(0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1).sum())
        p.mult = 1 + n_copies.get(p.key, 0)
        p.sym = ocfg.get("symmetry", True) and mirror_symmetric(v, t, diag, rng)
        cap = ocfg.get("proxy_tris", 60000)
        p.proxy = decimate_mesh(o.data, p.hp_tris, cap, f"_proxy_{p.key}", {"planar_dissolve_deg": 0.0}) \
            if p.hp_tris > cap else o.data
        parts.append(p)

    # even quad size: triangles proportional to surface area, a floor so small pieces stay round
    budget = info["budget"]
    floor = ocfg.get("min_piece_tris", 48)
    tot_area = sum(p.area * p.mult for p in parts) or 1.0
    for p in parts:
        p.target = max(floor, int(budget * p.area / tot_area))
    over = sum(p.target * p.mult for p in parts)
    if over > budget:
        k = budget / over
        for p in parts:
            p.target = max(12, int(p.target * k))
    sym_n = sum(1 for p in parts if p.sym)
    decide(f"Organic mode: every piece is quad-remeshed (no decimation) with even quad size - triangles split by "
           f"surface area over {len(parts)} unique pieces (target {budget} tris)."
           + (f" {sym_n} piece(s) are mirror-symmetric across X: retopo is done on one half and mirrored, "
              f"so left and right topology match." if sym_n else ""))

    lp_objs, report = [], []
    for p in parts:
        src = half_mesh(p.proxy, f"_half_{p.key}") if p.sym else p.proxy
        tgt = p.target // 2 if p.sym else p.target
        obj = write_obj_mesh(src, os.path.join(tmpdir, f"{p.key}.obj"), ocfg.get("feature_angle", 60))
        cands = []
        for r in ocfg.get("remeshers", ["qremeshify", "instant_meshes"]):
            try:
                me = run_qremeshify(obj, tgt, cfg, p.key, info["python_exe"]) if r == "qremeshify" \
                    else run_instant_meshes(obj, tgt, cfg, p.key)
            except Exception as e:
                log(f"  {r} failed on {p.key}: {e}")
                me = None
            if me is None or not len(me.polygons):
                continue
            if p.sym:
                mirror_weld(me, diag)
            snap_keep_plane(me, p.hp_bvh, p.sym)
            orient_to_hp(me, p.hp_bvh)
            err = measure_error(me, p, diag, rng)
            qr = quad_stats(me)
            log(f"  {p.key}: {r} -> {tri_count(me)} tris, {qr * 100:.0f}% quads, {err * 100:.2f}% error")
            cands.append((err * (1.5 - qr), r, me, err))
        if src is not p.proxy:
            bpy.data.meshes.remove(src)
        if not cands:
            # last resort: QuadriFlow on the piece itself
            me, msg = quadriflow_mesh(p.hp.data, p.target, f"_qf_{p.key}", {"planar_dissolve_deg": 0.0})
            if me is None:
                me = decimate_mesh(p.proxy, tri_count(p.proxy), p.target, f"_dec_{p.key}", cfg)
                warn(f"{p.key}: no quad remesher worked - simplified instead (triangles, not deformation-ready).")
                r = "decimate (fallback)"
            else:
                r = "quadriflow"
            orient_to_hp(me, p.hp_bvh)
            cands = [(0, r, me, measure_error(me, p, diag, rng))]
        cands.sort(key=lambda c: c[0])
        _, r, me, err = cands[0]
        for c in cands[1:]:
            bpy.data.meshes.remove(c[2])
        me.name = f"LP_{p.key}"
        o = bpy.data.objects.new(f"LP_{p.key}", me)
        lp_col.objects.link(o)
        o["hp2lp_part"], o["hp2lp_error"], o["hp2lp_method"] = p.key, err, r + (" + mirror" if p.sym else "")
        lp_objs.append(o)
        report.append((p.key, tri_count(me), err))
    shutil.rmtree(tmpdir, ignore_errors=True)
    KEEP_QUADS = True   # stays on: quads are kept in the .blend, triangulated only at FBX export
    return lp_objs, max([r[2] for r in report] + [0.0])


def topology_report(lp_objs, hp_by_key, info):
    """Organic checks on the quad mesh (before export triangulation)."""
    tot = dict(faces=0, quads=0, tris=0, ngons=0, poles3=0, poles5=0, thin=0, jumps=0, nonmanifold=0,
               dupes=0, folded=0)
    for o in lp_objs:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.faces.ensure_lookup_table()
        for f in bm.faces:
            n = len(f.verts)
            tot["faces"] += 1
            tot["quads" if n == 4 else "tris" if n == 3 else "ngons"] += 1
            ls = [e.calc_length() for e in f.edges]
            if min(ls) > 0 and max(ls) / min(ls) > 4:
                tot["thin"] += 1
        for v in bm.verts:
            if v.is_boundary or not v.link_faces:
                continue
            val = len(v.link_edges)
            if val == 3:
                tot["poles3"] += 1
            elif val >= 5:
                tot["poles5"] += 1
        for e in bm.edges:
            if not e.is_manifold:
                tot["nonmanifold"] += 1
            elif len(e.link_faces) == 2:
                a1, a2 = (f.calc_area() for f in e.link_faces)
                if min(a1, a2) > 0 and max(a1, a2) / min(a1, a2) > 4:
                    tot["jumps"] += 1
        before = len(bm.verts)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
        tot["dupes"] += before - len(bm.verts)
        h = hp_by_key.get(o["hp2lp_part"])
        if h is not None:
            hb = bvh_from(*mesh_arrays(h.data))
            for f in bm.faces:
                hit = hb.find_nearest(f.calc_center_median())
                if hit[0] is not None and f.normal.dot(hit[1]) < -0.26:
                    tot["folded"] += 1
        bm.free()
    F = max(tot["faces"], 1)
    decide(f"Topology (before export triangulation): {tot['faces']} faces - {tot['quads'] * 100 // F}% quads, "
           f"{tot['tris']} triangles, {tot['ngons']} n-gons; {tot['poles3'] + tot['poles5']} poles "
           f"({tot['poles3']} three-edge, {tot['poles5']} five-plus-edge).")
    if tot["ngons"]:
        warn(f"Organic: {tot['ngons']} n-gons in the quad mesh - they triangulate unpredictably when deforming.")
    if tot["thin"] > 0.02 * F:
        warn(f"Organic: {tot['thin']} thin/stretched faces (edge ratio > 4) - they pinch when deforming.")
    if tot["jumps"] > 0.03 * F:
        warn(f"Organic: {tot['jumps']} abrupt density jumps (neighbour face area ratio > 4).")
    if tot["nonmanifold"] or tot["dupes"]:
        warn(f"Organic: {tot['nonmanifold']} non-manifold edges, {tot['dupes']} duplicate vertices.")
    if tot["folded"]:
        warn(f"Organic: {tot['folded']} faces point away from the sculpt (folded after snapping) - fix in review.")
    warn("Organic: NOT validated for deformation - the sculpt has no rig. Edge flow follows the surface curvature "
         "(QuadWild cross-field), not anatomy: check loops around eyes, mouth, shoulders, elbows, hips, knees, "
         "wrists and fingers, then test poses after rigging/skinning before calling it animation-ready.")
    return tot


# ----------------------------------------------------------------------------- stage: visibility

def compute_visibility(lp_objs, info, cfg):
    """Per-face visibility from the outside world, weighted towards a camera looking from above.
    Stored in face attribute 'hp2lp_vis'; faces with zero escaping rays are 'hidden'."""
    allv, allt, owner = [], [], []
    off = 0
    for i, o in enumerate(lp_objs):
        v, t = mesh_arrays(o.data)
        allv.append(v)
        allt.append(t + off)
        off += len(v)
    bvh = bvh_from(np.concatenate(allv), np.concatenate(allt))
    dirs = fib_dirs(128)
    w_all = 0.25 + cfg["camera_up_bias"] * np.clip(dirs[:, 2], 0, 1)
    eps = info["diag"] * 1e-4
    far = info["diag"] * 4
    stats = {}
    for o in lp_objs:
        me = o.data
        att = me.attributes.get("hp2lp_vis") or me.attributes.new("hp2lp_vis", "FLOAT", "FACE")
        hidden = 0
        vals = []
        for poly in me.polygons:
            n = np.array(poly.normal)
            c = np.array(poly.center) + n * eps
            mask = dirs @ n > 0.05
            esc_w, tot_w, esc = 0.0, 0.0, 0
            for d, w in zip(dirs[mask], w_all[mask]):
                tot_w += w
                if bvh.ray_cast(Vector(c), Vector(d), far)[0] is None:
                    esc_w += w
                    esc += 1
            vis = esc_w / tot_w if tot_w else 0.0
            if esc == 0:
                vis = -1.0
                hidden += 1
            vals.append(vis)
        att.data.foreach_set("value", vals)
        stats[o["hp2lp_part"]] = hidden
    return stats


def remove_hidden(lp_objs, stats):
    removed = 0
    for o in lp_objs:
        if not stats.get(o["hp2lp_part"]):
            continue
        bm = bmesh.new()
        bm.from_mesh(o.data)
        lay = bm.faces.layers.float.get("hp2lp_vis")
        dead = [f for f in bm.faces if f[lay] < 0]
        removed += len(dead)
        bmesh.ops.delete(bm, geom=dead, context="FACES")
        bm.to_mesh(o.data)
        bm.free()
    if removed:
        decide(f"Removed {removed} fully enclosed (never visible) faces, e.g. leg tops buried inside other parts.")
    return removed


# ----------------------------------------------------------------------------- stage: hard edges, seams, UVs

def mark_hard_edges(o, cfg, hp_bvh=None, stats=None):
    """Hard edge = the lowpoly bends sharply AND the highpoly has a real crease there.
    Where the highpoly is rounded (cylinders, soft bevels) the edge stays smooth even if the lowpoly
    angle is big (rule: no hard edges on curved surfaces) - fewer, larger UV islands."""
    sharp = math.radians(cfg["sharp_angle_deg"])
    crease = math.radians(cfg.get("hp_crease_deg", 35))
    bm = bmesh.new()
    bm.from_mesh(o.data)
    n = 0
    for e in bm.edges:
        e.seam = False
        e.smooth = True
        if len(e.link_faces) != 2 or e.calc_face_angle(0) <= sharp:
            continue
        hard = True
        if hp_bvh is not None:
            a, b = e.verts[0].co, e.verts[1].co
            angs = []
            for t in (0.25, 0.5, 0.75):
                m = a.lerp(b, t)
                ns = []
                for f in e.link_faces:
                    q = m.lerp(f.calc_center_median(), 0.15)
                    hit = hp_bvh.find_nearest(q)
                    ns.append(hit[1] if hit[0] is not None else f.normal)
                angs.append(ns[0].angle(ns[1], 0.0))
            hard = sorted(angs)[1] > crease
            if not hard and stats is not None:
                stats["soft"] = stats.get("soft", 0) + 1
        if hard:
            e.smooth = False
            e.seam = True   # rule: every hard edge must be a UV seam
            n += 1
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(o.data)
    bm.free()
    return n


def charts_of(bm):
    """Flood-fill faces across non-seam manifold edges."""
    seen, charts = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        stack, chart = [f], []
        seen.add(f.index)
        while stack:
            g = stack.pop()
            chart.append(g)
            for e in g.edges:
                if e.seam or len(e.link_faces) != 2:
                    continue
                for h in e.link_faces:
                    if h.index not in seen:
                        seen.add(h.index)
                        stack.append(h)
        charts.append(chart)
    return charts


def edge_cost(e, lay):
    """Cost of putting a seam here: long + visible + flat = expensive; hidden + creased = cheap."""
    vis = [max(f[lay], 0.0) for f in e.link_faces] or [0.0]
    v = sum(vis) / len(vis)
    ang = e.calc_face_angle(0) if len(e.link_faces) == 2 else 0.0
    return e.calc_length() * (0.05 + v) / (1.0 + 3.0 * ang / (math.pi / 2))


def cut_chart(bm, chart, lay):
    """Tree-cotree cut graph: makes any chart (tube, torus, closed shell) a topological disk,
    routing the cuts through the cheapest (least visible / most creased) edges."""
    fset = {f.index for f in chart}
    interior, boundary = set(), set()
    for f in chart:
        for e in f.edges:
            if e.seam or len(e.link_faces) != 2 or any(h.index not in fset for h in e.link_faces):
                boundary.add(e)
            else:
                interior.add(e)
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    # dual spanning tree over interior edges only; boundary loops are already part of the cut graph
    dual = [(edge_cost(e, lay), e.link_faces[0].index, e.link_faces[1].index, e) for e in interior]
    dual.sort(key=lambda d: -d[0])          # maximum spanning tree: keep expensive edges uncut
    in_tree = set()
    for w, a, b, e in dual:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
            if e is not None:
                in_tree.add(e)
    cut = {e for e in interior if e not in in_tree}
    deg = defaultdict(int)
    for e in cut | boundary:
        for v in e.verts:
            deg[v] += 1
    changed = True
    while changed:
        changed = False
        for e in list(cut):
            if any(deg[v] == 1 for v in e.verts):
                cut.discard(e)
                for v in e.verts:
                    deg[v] -= 1
                changed = True
    if not boundary and not cut:
        cut = closed_shell_cut(chart, lay)
    for e in cut:
        e.seam = True
    return len(cut)


def closed_shell_cut(chart, lay):
    """Genus-0 closed chart: one cut between two far-apart, least visible vertices (Dijkstra on seam cost)."""
    import heapq
    verts = {v for f in chart for v in f.verts}
    vis = {v: min(max(f[lay], 0) for f in v.link_faces) for v in verts}
    start = min(verts, key=lambda v: vis[v])
    thr = sorted(vis.values())[max(0, len(vis) * 3 // 10)]
    cands = [v for v in verts if vis[v] <= thr] or list(verts)
    end = max(cands, key=lambda v: (v.co - start.co).length)
    dist, prev, pq = {start: 0.0}, {}, [(0.0, id(start), start)]
    while pq:
        d, _, v = heapq.heappop(pq)
        if v is end:
            break
        if d > dist.get(v, 1e18):
            continue
        for e in v.link_edges:
            u = e.other_vert(v)
            if u not in verts:
                continue
            nd = d + edge_cost(e, lay)
            if nd < dist.get(u, 1e18):
                dist[u], prev[u] = nd, e
                heapq.heappush(pq, (nd, id(u), u))
    path, v = set(), end
    while v in prev:
        e = prev[v]
        path.add(e)
        v = e.other_vert(v)
    return path


def make_cuts(o):
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    lay = bm.faces.layers.float.get("hp2lp_vis")
    n = sum(cut_chart(bm, ch, lay) for ch in charts_of(bm))
    bm.to_mesh(o.data)
    bm.free()
    return n


def enter_edit(objs):
    select_only(objs)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.context.scene.tool_settings.use_uv_select_sync = True
    bpy.ops.mesh.select_all(action="SELECT")


def leave_edit():
    bpy.ops.object.mode_set(mode="OBJECT")


def tri_aniso(p0, p1, p2, u0, u1, u2):
    """log(s1/s2) of the 3D->UV Jacobian: 0 = no shear/angle distortion."""
    e1, e2 = p1 - p0, p2 - p0
    if e1.length < 1e-12:
        return 0.0
    x = e1.normalized()
    n = e1.cross(e2)
    if n.length < 1e-14:
        return 0.0
    y = n.cross(x).normalized()
    P = np.array([[e1.dot(x), e2.dot(x)], [e1.dot(y), e2.dot(y)]])
    U = np.array([[u1.x - u0.x, u2.x - u0.x], [u1.y - u0.y, u2.y - u0.y]])
    try:
        J = U @ np.linalg.inv(P)
    except np.linalg.LinAlgError:
        return 0.0
    s = np.linalg.svd(J, compute_uv=False)
    if s[1] <= 1e-12:
        return 3.0
    return float(math.log(s[0] / s[1]))


def raster_tris(tris_uv, R, bbox=None, labels=None):
    """Rasterize UV triangles; strict inside test so shared edges are not double-counted."""
    if bbox is None:
        off, sc = np.zeros(2), np.array([R, R], float)
    else:
        mn, mx = np.array(bbox[0]), np.array(bbox[1])
        off, sc = mn, R / np.maximum(mx - mn, 1e-9)
    cover = np.zeros((R, R), np.int16)
    lab = -np.ones((R, R), np.int32) if labels is not None else None
    eps = 1e-6
    for k, t in enumerate(tris_uv):
        p = (np.array(t) - off) * sc - 0.5
        x0, y0 = np.maximum(np.floor(p.min(0)).astype(int), 0)
        x1, y1 = np.minimum(np.ceil(p.max(0)).astype(int), R - 1)
        if x1 < x0 or y1 < y0:
            continue
        xs, ys = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
        (ax, ay), (bx, by), (cx, cy) = p
        den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(den) < 1e-12:
            continue
        l1 = ((by - cy) * (xs - cx) + (cx - bx) * (ys - cy)) / den
        l2 = ((cy - ay) * (xs - cx) + (ax - cx) * (ys - cy)) / den
        l3 = 1 - l1 - l2
        inside = (l1 > eps) & (l2 > eps) & (l3 > eps)
        cover[ys[inside], xs[inside]] += 1
        if lab is not None:
            lab[ys[inside], xs[inside]] = labels[k]
    return cover, lab


def self_overlap(tris_uv):
    if len(tris_uv) < 2:
        return 0.0
    a = np.array(tris_uv)
    bbox = (a.reshape(-1, 2).min(0), a.reshape(-1, 2).max(0))
    cover, _ = raster_tris(tris_uv, 512 if len(tris_uv) > 64 else 256, bbox)
    filled = (cover > 0).sum()
    return float((cover > 1).sum() / max(filled, 1))


def island_stats(o, res=None):
    """Per UV island: faces, 3D area, UV area, stretch, flipped, mean visibility, uv bbox."""
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    uvl = bm.loops.layers.uv.active
    lay = bm.faces.layers.float.get("hp2lp_vis")
    out = []
    for ch in charts_of(bm):
        a3 = np.array([f.calc_area() for f in ch])
        auv, aniso = [], []
        flipped = 0
        uvs, tris_uv = [], []
        for f in ch:
            pts = [l[uvl].uv.copy() for l in f.loops]
            co = [l.vert.co for l in f.loops]
            uvs += pts
            s = 0.0
            an = 0.0
            for i in range(1, len(pts) - 1):
                e1, e2 = pts[i] - pts[0], pts[i + 1] - pts[0]
                s += 0.5 * (e1.x * e2.y - e1.y * e2.x)
                tris_uv.append(((pts[0].x, pts[0].y), (pts[i].x, pts[i].y), (pts[i + 1].x, pts[i + 1].y)))
                an = max(an, tri_aniso(co[0], co[i], co[i + 1], pts[0], pts[i], pts[i + 1]))
            if s < 0:
                flipped += 1
            auv.append(abs(s))
            aniso.append(an)
        auv = np.array(auv)
        A3, AUV = a3.sum(), auv.sum()
        if A3 <= 0 or AUV <= 0:
            stretch = 1.0
        else:
            r = (auv / AUV) / np.maximum(a3 / A3, 1e-12)
            stretch = float(np.sum(a3 / A3 * np.abs(np.log(np.maximum(r, 1e-6)))))
        angle_dist = float(np.average(aniso, weights=a3)) if A3 > 0 else 0.0
        Nn = np.array([tuple(f.normal) for f in ch])
        cov = (Nn * (a3 / max(A3, 1e-12))[:, None]).T @ Nn
        spread3 = float(np.linalg.eigvalsh(cov)[0])   # ~0 for planes & tubes, large for shells
        uvs = np.array([(u.x, u.y) for u in uvs])
        vis = [max(f[lay], 0) for f in ch] if lay else [1.0]
        out.append(dict(faces=[f.index for f in ch], area3d=float(A3), areauv=float(AUV), stretch=stretch,
                        angle_dist=angle_dist, self_overlap=self_overlap(tris_uv), spread3=spread3,
                        flipped=flipped, vis=float(np.average(vis, weights=a3) if A3 > 0 else 0),
                        uvmin=uvs.min(0).tolist(), uvmax=uvs.max(0).tolist()))
    bm.free()
    return out


def split_bad_island(o, face_ids):
    """Split a distorted island in two by normal direction (2-means), seam on the boundary.
    Hard-edge seams are kept, so hard edges always stay on UV borders."""
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.faces.ensure_lookup_table()
    faces = [bm.faces[i] for i in face_ids]
    # features: surface direction + position (so rings split into arcs, shells into top/bottom)
    N = np.array([tuple(f.normal) for f in faces])
    C = np.array([tuple(f.calc_center_median()) for f in faces])
    ext = np.linalg.norm(C.max(0) - C.min(0)) + 1e-9
    X = np.hstack([N, (C - C.mean(0)) / ext * 1.5])
    W = np.array([f.calc_area() for f in faces])
    i0 = 0
    i1 = int(np.argmax(((X - X[i0]) ** 2).sum(1)))
    c = np.stack([X[i0], X[i1]])
    for _ in range(15):
        lab = np.argmin(((X[:, None, :] - c[None]) ** 2).sum(2), axis=1)
        for k in range(2):
            m = lab == k
            if m.any():
                c[k] = (X[m] * W[m, None]).sum(0) / W[m].sum()
    lab_of = {f.index: int(l) for f, l in zip(faces, lab)}
    # connectivity: each label keeps only its largest connected piece; stray pieces flip
    for _ in range(4):
        changed = False
        for k in (0, 1):
            seen, comps = set(), []
            for f in faces:
                if lab_of[f.index] != k or f.index in seen:
                    continue
                stack, comp = [f], []
                seen.add(f.index)
                while stack:
                    g = stack.pop()
                    comp.append(g)
                    for e in g.edges:
                        if e.seam:
                            continue
                        for h in e.link_faces:
                            if h.index in lab_of and lab_of[h.index] == k and h.index not in seen:
                                seen.add(h.index)
                                stack.append(h)
                comps.append(comp)
            comps.sort(key=len, reverse=True)
            for comp in comps[1:]:
                for g in comp:
                    lab_of[g.index] = 1 - k
                changed = True
        if not changed:
            break
    n = 0
    for f in faces:
        for e in f.edges:
            if len(e.link_faces) == 2:
                a, b = e.link_faces
                if a.index in lab_of and b.index in lab_of and lab_of[a.index] != lab_of[b.index]:
                    e.seam = True
                    n += 1
    bm.to_mesh(o.data)
    bm.free()
    return n


def absorb_tiny_charts(lp_objs, info, cfg):
    """Charts (hard-edge bounded regions) too small to carry texture detail get merged into a neighbour."""
    res = info["res"]
    total_area = sum(sum(p.area for p in o.data.polygons) for o in lp_objs)
    density = res * math.sqrt(0.65) / math.sqrt(max(total_area, 1e-12))   # expected px per metre
    min_px = cfg["uv"]["min_island_px"]
    merged = 0
    for o in lp_objs:
        for _ in range(50):
            bm = bmesh.new()
            bm.from_mesh(o.data)
            bm.faces.ensure_lookup_table()
            bm.faces.index_update()
            changed = False
            for ch in charts_of(bm):
                area = sum(f.calc_area() for f in ch)
                if math.sqrt(area) * density >= min_px:
                    continue
                fset = set(ch)
                cand = [e for f in ch for e in f.edges
                        if len(e.link_faces) == 2 and any(h not in fset for h in e.link_faces)]
                if not cand:
                    continue
                e = min(cand, key=lambda e: e.calc_face_angle(0))
                if e.calc_face_angle(0) > math.radians(89):
                    continue
                e.seam = False
                e.smooth = True
                merged += 1
                changed = True
                break
            bm.to_mesh(o.data)
            bm.free()
            if not changed:
                break
    return merged


def unwrap_all(lp_objs, info, cfg):
    for o in lp_objs:
        if not o.data.uv_layers:
            o.data.uv_layers.new(name="UVMap")
    ucfg = cfg["uv"]
    merged = absorb_tiny_charts(lp_objs, info, cfg)
    if merged:
        decide(f"{merged} tiny facets (would be < {ucfg['min_island_px']}px islands) merged into neighbours by "
               f"softening their gentlest edge (hard edge and seam removed together; the bake carries the shape).")
    splits = 0
    max_it = 6
    for it in range(max_it + 9):
        for o in lp_objs:
            make_cuts(o)
        enter_edit(lp_objs)
        bpy.ops.uv.unwrap(method="MINIMUM_STRETCH", fill_holes=True, correct_aspect=True, margin=0.0)
        leave_edit()
        bad = []
        total_area = sum(sum(p.area for p in o.data.polygons) for o in lp_objs)
        density = info["res"] * math.sqrt(0.65) / math.sqrt(max(total_area, 1e-12))
        for o in lp_objs:
            isls = island_stats(o)
            log(f"  uv iter {it} {o['hp2lp_part']}: {len(isls)} islands " + " ".join(
                f"[{len(i['faces'])}f s{i['stretch']:.2f} a{i['angle_dist']:.2f} o{i['self_overlap']:.3f} n{i['spread3']:.2f}]" for i in isls))
            for isl in isls:
                if len(isl["faces"]) <= 1:
                    continue
                broken = isl["self_overlap"] > 0 or isl["flipped"]          # never allowed, any size
                px = math.sqrt(isl["area3d"]) * density
                distorted = px >= ucfg.get("split_min_px", 48) and (
                    isl["stretch"] > ucfg["max_island_stretch"] or isl["angle_dist"] > ucfg["max_angle_distortion"])
                if broken or distorted:
                    bad.append((o, isl))
        if not bad:
            break
        if it >= max_it - 1:
            # past the normal budget: keep going only for islands that overlap/flip (never allowed)
            bad = [(o, isl) for o, isl in bad if isl["self_overlap"] > 0 or isl["flipped"]]
            if not bad or it >= max_it + 8:
                break
        for o, isl in bad:
            splits += split_bad_island(o, isl["faces"])
    if splits:
        decide(f"{splits} extra seam edges added where islands overlapped themselves or visibly distorted "
               f"(small islands keep slight stretch instead of being cut up - fewer, larger islands).")
    # texel density: equalise by 3D area, then shrink islands nobody will see
    enter_edit(lp_objs)
    bpy.ops.uv.average_islands_scale()
    leave_edit()
    shrunk = 0
    for o in lp_objs:
        stats = island_stats(o)
        uvl = o.data.uv_layers.active.data
        for isl in stats:
            if isl["vis"] < ucfg["hidden_visibility"]:
                fids = set(isl["faces"])
                loops = [li for p in o.data.polygons if p.index in fids for li in p.loop_indices]
                pts = np.array([tuple(uvl[li].uv) for li in loops])
                cen = pts.mean(0)
                s = ucfg["hidden_island_scale"]
                for li, pt in zip(loops, pts):
                    uvl[li].uv = tuple(cen + (pt - cen) * s)
                shrunk += 1
    if shrunk:
        decide(f"{shrunk} hidden/underside UV islands get {int(ucfg['hidden_island_scale'] * 100)}% texel density "
               f"(rule: don't waste resolution on surfaces the camera can't see).")
    res = info["res"]
    gap = uv_gap_px(cfg, res)
    enter_edit(lp_objs)
    bpy.ops.uv.pack_islands(udim_source="CLOSEST_UDIM", rotate=True, rotate_method="AXIS_ALIGNED", scale=True,
                            merge_overlap=False, margin_method="FRACTION", margin=gap / res, shape_method="CONCAVE")
    leave_edit()
    if ucfg.get("gap_uv"):
        decide(f"UVs packed in 0-1 with a shell gap of {ucfg['gap_uv']:g} of the UV square (set by you) = "
               f"{gap:.1f}px at {res}px. Toolbag's edge padding fills the gaps; colours can mix between shells "
               f"at small mip levels (below ~{int(res / max(gap, 1) * 2)}px).")
    else:
        decide(f"UVs packed in 0-1 with {gap:.0f}px gaps at {res}px, islands rotated to fit.")


# ----------------------------------------------------------------------------- stage: UV validation

def uv_gap_px(cfg, res):
    """Gap between UV shells in pixels: fixed fraction of the UV square if 'gap_uv' is set, else per-resolution table."""
    u = cfg["uv"]
    if u.get("gap_uv"):
        return float(u["gap_uv"]) * res
    return float(u["gap_px"].get(str(res), 16))


def raster_islands(lp_objs, R):
    """Rasterize all UV triangles into an island-id map + coverage count (overlaps)."""
    tris, labels = [], []
    isl_id = 0
    for o in lp_objs:
        me = o.data
        me.calc_loop_triangles()
        uv = me.uv_layers.active.data
        stats = island_stats(o)
        f2i = {f: isl_id + k for k, isl in enumerate(stats) for f in isl["faces"]}
        for lt in me.loop_triangles:
            tris.append(tuple(tuple(uv[li].uv) for li in lt.loops))
            labels.append(f2i[lt.polygon_index])
        isl_id += len(stats)
    cover, label = raster_tris(tris, R, None, labels)
    return label, cover


def validate_uvs(lp_objs, info, cfg):
    res = info["res"]
    ucfg = cfg["uv"]
    gap = uv_gap_px(cfg, res)
    R = min(res, 2048)
    scale = R / res
    label, cover = raster_islands(lp_objs, R)
    overlap_px = int((cover > 1).sum())
    used = float((label >= 0).mean())

    # padding check: grow every island by gap/2 px, count collisions between different islands
    need = int(gap * scale / 2)
    lab = label.copy()
    collisions = 0
    for _ in range(need):
        grown = lab.copy()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            sh = np.roll(lab, (dy, dx), axis=(0, 1))
            empty = grown < 0
            grown[empty & (sh >= 0)] = sh[empty & (sh >= 0)]
            clash = (lab >= 0) & (sh >= 0) & (lab != sh)
            collisions += int(clash.sum())
        lab = grown
    pairs_close = collisions > 0

    all_isl, oob, tiny, texels, stretch_bad, flipped = [], 0, 0, [], 0, 0
    for o in lp_objs:
        for isl in island_stats(o):
            all_isl.append(isl)
            if min(isl["uvmin"]) < -1e-4 or max(isl["uvmax"]) > 1 + 1e-4:
                oob += 1
            w = (isl["uvmax"][0] - isl["uvmin"][0]) * res
            h = (isl["uvmax"][1] - isl["uvmin"][1]) * res
            if min(w, h) < ucfg["min_island_px"]:
                tiny += 1
            if isl["area3d"] > 0 and isl["vis"] >= ucfg["hidden_visibility"]:
                texels.append(math.sqrt(isl["areauv"] * res * res / isl["area3d"]))
            if isl["stretch"] > ucfg["max_island_stretch"]:
                stretch_bad += 1
            flipped += isl["flipped"]

    # hard edges must be UV-split
    unsplit = 0
    for o in lp_objs:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        uvl = bm.loops.layers.uv.active
        for e in bm.edges:
            if e.smooth or len(e.link_faces) != 2:
                continue
            uv_sets = []
            for f in e.link_faces:
                d = {l.vert: tuple(round(c, 6) for c in l[uvl].uv) for l in f.loops if l.vert in e.verts}
                uv_sets.append(d)
            if all(uv_sets[0][v] == uv_sets[1][v] for v in e.verts):
                unsplit += 1
        bm.free()

    tx = np.array(texels) if texels else np.array([0.0])
    spread = float(tx.max() / max(tx.min(), 1e-9)) if len(texels) else 1.0
    r = dict(islands=len(all_isl), utilization=round(used, 3), overlap_px=overlap_px, out_of_bounds=oob,
             tiny_islands=tiny, padding_px=gap, padding_ok=not pairs_close, stretch_bad=stretch_bad,
             flipped_faces=flipped, hard_edges_not_split=unsplit,
             texel_density_px_per_m=dict(min=round(float(tx.min()), 1), median=round(float(np.median(tx)), 1),
                                         max=round(float(tx.max()), 1), spread=round(spread, 2)))
    if used < ucfg["min_utilization"]:
        warn(f"UV space only {used * 100:.0f}% used (target >= {ucfg['min_utilization'] * 100:.0f}%) - "
             f"ragged island shapes waste space; manual straightening/repacking would raise texel density.")
    if overlap_px:
        warn(f"UV overlap detected ({overlap_px} px at {R}px).")
    if oob:
        warn(f"{oob} UV islands outside 0-1.")
    if not r["padding_ok"]:
        warn(f"Some islands are closer than {gap:.1f}px.")
    if stretch_bad:
        warn(f"{stretch_bad} islands still above the stretch limit.")
    if unsplit:
        warn(f"{unsplit} hard edges are not UV-split (will show bake seams).")
    if tiny:
        warn(f"{tiny} islands smaller than {ucfg['min_island_px']}px - detail there will be lost.")
    if spread > ucfg["density_spread_warn"]:
        warn(f"Texel density spread {spread:.2f}x across visible islands (limit {ucfg['density_spread_warn']}x).")
    return r


# ----------------------------------------------------------------------------- stage: normals, material, collision, cage

def finalize_normals(lp_objs, cfg):
    for o in lp_objs:
        if cfg.get("weighted_normals"):
            m = o.modifiers.new("wn", "WEIGHTED_NORMAL")
            m.keep_sharp = True
            m.mode = "FACE_AREA"
            m.weight = 50
            select_only([o])
            bpy.ops.object.modifier_apply(modifier=m.name)
    if cfg.get("weighted_normals"):
        decide("Weighted (face-area) normals with hard edges kept: big flat faces shade flat, "
               "bevels absorb the smoothing. Bake and Unity read the same exported normals.")


def checker_material(name):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    img = bpy.data.images.get("hp2lp_checker") or bpy.data.images.new("hp2lp_checker", 1024, 1024)
    img.generated_type = "COLOR_GRID"
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    bsdf = nt.nodes.get("Principled BSDF")
    if bsdf:
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def assign_material(lp_objs, asset):
    mat = checker_material(f"M_{asset}")
    for o in lp_objs:
        o.data.materials.clear()
        o.data.materials.append(mat)
    return mat.name


def build_collision(lp_objs, asset, cfg):
    bm = bmesh.new()
    for o in lp_objs:
        for v in o.data.vertices:
            bm.verts.new(o.matrix_world @ v.co)
    bmesh.ops.convex_hull(bm, input=bm.verts)
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    bmesh.ops.triangulate(bm, faces=bm.faces)
    me = bpy.data.meshes.new(f"{asset}_COL")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(f"{asset}_COL", me)
    get_collection("COL").objects.link(o)
    maxt = cfg["collision"]["max_tris"]
    if tri_count(me) > maxt:
        m = o.modifiers.new("dec", "DECIMATE")
        m.ratio = maxt / tri_count(me)
        select_only([o])
        bpy.ops.object.modifier_apply(modifier=m.name)
    decide(f"Collision: single convex hull '{o.name}' ({tri_count(o.data)} tris) - Unity MeshCollider(convex). "
           "Use primitive colliders instead if the shape allows.")
    return o


def cage_offsets(lp_objs, hp_by_key, info, cfg, rng):
    """Per-part ray distances measured from the real HP<->LP gap (never one global value)."""
    out = {}
    hp_bvhs, hp_box, hp_closed = {}, {}, {}
    for k, h in hp_by_key.items():
        v_, t_ = mesh_arrays(h.data)
        hp_bvhs[k] = bvh_from(v_, t_)
        hp_box[k] = (v_.min(0), v_.max(0))
        hp_closed[k] = not h.get("hp2lp_open_edges", 0) and not h.get("hp2lp_floaters", 0)
    av, at, off = [], [], 0
    for o in lp_objs:
        v_, t_ = mesh_arrays(o.data)
        av.append(v_)
        at.append(t_ + off)
        off += len(v_)
    all_lp_bvh = bvh_from(np.concatenate(av), np.concatenate(at))
    dirs32 = [Vector(d) for d in fib_dirs(48)]

    def occluded(p_, bvh, dirs):
        o_ = Vector(p_)
        far = info["diag"] * 4
        return all(bvh.ray_cast(o_ + d * 1e-4, d, far)[0] is not None for d in dirs)

    ray_dir = Vector((0.5774, 0.5774, 0.5774))

    def inside(p, bvh):
        """Ray parity test: point inside a closed HP part?"""
        origin, hits = Vector(p), 0
        for _ in range(32):
            loc, n, i, d = bvh.ray_cast(origin, ray_dir)
            if loc is None:
                break
            hits += 1
            origin = loc + ray_dir * 1e-5
        return hits % 2 == 1

    for o in lp_objs:
        key = o["hp2lp_part"]
        hp = hp_by_key[key]
        v, t = mesh_arrays(hp.data)
        pts = sample_surface(v, t, 6000, rng)
        # HP surface buried inside other parts is never seen -> must not drive the ray distance
        others = [(hp_bvhs[k], hp_box[k]) for k in hp_bvhs if k != key and hp_closed[k]]
        keep = [p for p in pts if not any(np.all(p >= bx[0]) and np.all(p <= bx[1]) and inside(p, b)
                                          for b, bx in others)]
        if len(keep) < len(pts):
            log(f"cage {key}: ignored {len(pts) - len(keep)} HP samples buried inside other parts")
        pts = keep or pts
        lv, lt = mesh_arrays(o.data)
        # HP spots that are occluded from every direction (e.g. under a roof, inside walls) don't need baking
        far_gate = info["diag"] * cfg["bake"].get("max_ray_distance_rel", 0.02) * 0.5
        lbvh = bvh_from(lv, lt)
        keep = []
        for p_ in pts:
            loc = lbvh.find_nearest(Vector(p_))[0]
            if loc is None or (Vector(p_) - loc).length <= far_gate or not occluded(p_, all_lp_bvh, dirs32):
                keep.append(p_)
        if len(keep) < len(pts):
            log(f"cage {key}: ignored {len(pts) - len(keep)} far HP samples that no camera can see")
        pts = keep or pts
        bvh = bvh_from(lv, lt)
        sd = []
        for p in pts:
            loc, nrm, idx, d = bvh.find_nearest(Vector(p))
            if loc is None:
                continue
            sd.append((Vector(p) - loc).dot(nrm))
        sd = np.array(sd) if sd else np.zeros(1)
        outward = float(max(np.percentile(sd, 99.5), 0))
        inward = float(max(-np.percentile(sd, 0.5), 0))
        floor = info["diag"] * 0.002
        m = cfg["bake"]["cage_margin"]
        part_diag = float(np.linalg.norm(lv.max(0) - lv.min(0)))
        cap = max(part_diag * cfg["bake"].get("max_ray_distance_rel", 0.02), floor * 2,
                  float(hp_by_key[key].get("hp2lp_float_height", 0)) * m + floor)
        mx_off, mn_off = outward * m + floor, inward * m + floor
        if max(outward, inward) > cap:
            pts_a = np.array(pts)[: len(sd)]
            far = pts_a[np.abs(sd) > cap / m]
            where = ""
            if len(far):
                c = far.mean(0)
                where = f" around ({c[0]:.2f}, {c[1]:.2f}, {c[2]:.2f}) m"
            warn(f"{key}: highpoly is up to {max(outward, inward) * 100:.1f} cm from the lowpoly{where}; ray distance "
                 f"capped at {cap * 100:.1f} cm (rule: no excessive projection). Detail beyond that won't bake there - "
                 f"add lowpoly geometry or check the HP for stray/floating parts.")
        mx_off, mn_off = min(mx_off, cap), min(mn_off, cap)
        out[key] = dict(max_offset=round(mx_off, 5), min_offset=round(mn_off, 5),
                        hp_outside_p995=round(outward, 5), hp_inside_p995=round(inward, 5))
    log("cage: " + json.dumps(out))
    return out


# ----------------------------------------------------------------------------- export

FBX_COMMON = dict(use_selection=True, object_types={"MESH"}, apply_unit_scale=True,
                  apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y",
                  bake_space_transform=True, use_mesh_modifiers=True, add_leaf_bones=False,
                  bake_anim=False, use_custom_props=False, path_mode="STRIP", embed_textures=False)


def export_all(lp_objs, hp_objs, col_obj, asset, outdir):
    paths = {}
    # bake pair: matching names <asset>_<part>_low / _high -> Toolbag quick-loader bake groups
    for o in lp_objs:
        o.name = f"{asset}_{o['hp2lp_part']}_low"
    for o in hp_objs:
        o.name = f"{asset}_{o['hp2lp_part']}_high"
    select_only(lp_objs)
    paths["bake_low"] = os.path.join(outdir, f"{asset}_bake_low.fbx")
    bpy.ops.export_scene.fbx(filepath=paths["bake_low"], mesh_smooth_type="OFF", use_tspace=True,
                             use_triangles=True, **FBX_COMMON)
    select_only(hp_objs)
    paths["bake_high"] = os.path.join(outdir, f"{asset}_bake_high.fbx")
    bpy.ops.export_scene.fbx(filepath=paths["bake_high"], mesh_smooth_type="OFF", **FBX_COMMON)

    # game asset: all parts joined into one mesh (1 draw call / 1 material) + collision
    dup = []
    for o in lp_objs:
        d = o.copy()
        d.data = o.data.copy()
        bpy.context.scene.collection.objects.link(d)
        dup.append(d)
    select_only(dup)
    bpy.ops.object.join()
    game = bpy.context.view_layer.objects.active
    game.name = asset
    select_only([game, col_obj], active=game)
    paths["game"] = os.path.join(outdir, f"{asset}.fbx")
    bpy.ops.export_scene.fbx(filepath=paths["game"], mesh_smooth_type="OFF", use_tspace=True,
                             use_triangles=True, **FBX_COMMON)
    game_tris = tri_count(game.data)
    bpy.data.objects.remove(game, do_unlink=True)
    return paths, game_tris


# ----------------------------------------------------------------------------- main

def finalize(lp_objs, hp_objs, info, cfg, asset, outdir, rng, extra):
    # the saved .blend keeps HP hidden; hidden objects can't be selected -> the bake FBX would be empty
    for cname in ("HP", "LP"):
        c = bpy.data.collections.get(cname)
        if c:
            c.hide_viewport = False
            c.hide_select = False
    for o in lp_objs + hp_objs:
        o.hide_set(False)
        o.hide_viewport = False
        o.hide_select = False
    keys = {o["hp2lp_part"] for o in lp_objs}
    dropped = [o for o in hp_objs if o["hp2lp_part"] not in keys]
    if dropped:
        decide(f"{len(dropped)} highpoly pieces are completely hidden inside other pieces - no lowpoly and not baked.")
    hp_objs = [o for o in hp_objs if o["hp2lp_part"] in keys]
    hp_by_key = {o["hp2lp_part"]: o for o in hp_objs}
    uv_report = validate_uvs(lp_objs, info, cfg)
    finalize_normals(lp_objs, cfg)
    mat = assign_material(lp_objs, asset)
    old_col = bpy.data.objects.get(f"{asset}_COL")
    if old_col:
        bpy.data.objects.remove(old_col, do_unlink=True)
    col = build_collision(lp_objs, asset, cfg)
    cages = cage_offsets(lp_objs, hp_by_key, info, cfg, rng)
    paths, game_tris = export_all(lp_objs, hp_objs, col, asset, outdir)
    for k in ("bake_low", "bake_high"):
        if os.path.getsize(paths[k]) < 6000:
            raise RuntimeError(f"{os.path.basename(paths[k])} came out empty - nothing to bake. Stopping.")
    if info.get("user_cap") and game_tris > info["user_cap"]:
        warn(f"Final mesh has {game_tris} tris, above your cap of {info['user_cap']}.")
    paths["blend"] = os.path.join(outdir, f"{asset}.blend")
    get_collection("HP").hide_viewport = True
    bpy.ops.wm.save_as_mainfile(filepath=paths["blend"])

    parts = [dict(part=o["hp2lp_part"], tris=tri_count(o.data), hp_tris=tri_count(hp_by_key[o["hp2lp_part"]].data),
                  silhouette_error_pct=round(float(o.get("hp2lp_error", 0)) * 100, 3),
                  method=o.get("hp2lp_method", "?"), low_name=o.name, high_name=hp_by_key[o["hp2lp_part"]].name)
             for o in lp_objs]
    result = dict(asset=asset, info=info, parts=parts, total_tris=game_tris, material_count=1, material=mat,
                  uv=uv_report, cage=cages, paths=paths, collision_tris=tri_count(col.data),
                  decisions=DECISIONS, warnings=WARNINGS, seconds=round(time.time() - T0, 1), **extra)
    with open(os.path.join(outdir, "stage1.json"), "w") as f:
        json.dump(result, f, indent=2)
    log(f"done: {game_tris} tris, {len(WARNINGS)} warnings")


def run_build(job):
    cfg = job["config"]
    rng = np.random.default_rng(1234)
    outdir, asset = job["outdir"], job["asset"]
    ov = job.get("overrides", {})
    hp_objs = import_highpoly(job["input"], float(ov.get("scale") or 1.0))
    info = classify(hp_objs, cfg, ov)
    info["outdir"] = outdir
    info["python_exe"] = job.get("python_exe") or "python"
    hp_objs, floaters, copies = split_pieces(hp_objs, info, cfg, rng)
    info["pieces"] = len(hp_objs) + sum(len(v) for v in floaters.values())
    info["floaters"] = sum(len(v) for v in floaters.values())
    info["copies"] = len(copies)
    if info["pieces"] > cfg["uv"].get("many_pieces", 40) and not ov.get("res"):
        new_res = min(info["res"] * 2, cfg["max_auto_resolution"])
        if new_res > info["res"]:
            decide(f"{info['pieces']} pieces share one texture -> {new_res}px instead of {info['res']}px so small "
                   f"parts keep readable detail (change with Texture size).")
            info["res"] = new_res
    masters = [o for o in hp_objs if o["hp2lp_part"] not in copies]
    log(f"{len(hp_objs)} HP parts ({len(masters)} unique), {info['hp_tris']} tris, class {info['cls']}")

    if info.get("organic"):
        lp_objs, eps = organic_build(masters, copies, info, cfg, rng)
    else:
        parts = build_error_curves(masters, info, cfg, rng)
        n_copies = {}
        for m, *_ in copies.values():
            n_copies[m] = n_copies.get(m, 0) + 1
        for p in parts:
            p.mult = 1 + n_copies.get(p.key, 0)
        chosen, eps = choose_per_part(parts, info, cfg)
        lp_objs = build_lowpoly(parts, chosen, info, cfg, rng)
    lp_objs += make_copies(lp_objs, copies, cfg)
    for host_key, fl in floaters.items():
        h = next(o for o in hp_objs if o["hp2lp_part"] == host_key)
        h["hp2lp_float_height"] = max(float(f.get("hp2lp_float_height", 0)) for f in fl)
    lp_objs, hp_objs = regroup(lp_objs, hp_objs + [f for fl in floaters.values() for f in fl])
    log(f"output: {len(lp_objs)} lowpoly object(s) / bake group(s) for {len(hp_objs)} highpoly object(s)")
    info["chosen_error"] = eps
    shutil.rmtree(os.path.join(outdir, "_remesh_tmp"), ignore_errors=True)

    vis_stats = compute_visibility(lp_objs, info, cfg)
    removed = remove_hidden(lp_objs, vis_stats) if cfg.get("remove_hidden_faces") else 0
    lp_objs = [o for o in lp_objs if len(o.data.polygons)]
    hp_by_key = {o["hp2lp_part"]: o for o in hp_objs}
    hstats = {}
    hard = 0
    for o in lp_objs:
        h = hp_by_key.get(o["hp2lp_part"])
        hb = bvh_from(*mesh_arrays(h.data)) if h else None
        hard += mark_hard_edges(o, cfg, hb, hstats)
    if info.get("organic"):
        decide("Organic: smooth shading everywhere, no hard edges (a sculpt has no hard creases; "
               "UV seams are placed by visibility instead).")
    else:
      decide(f"{hard} hard edges (lowpoly > {cfg['sharp_angle_deg']} deg and a real crease in the highpoly); every "
           f"hard edge is also a UV seam."
           + (f" {hstats['soft']} sharp lowpoly edges stay smooth because the highpoly is rounded there "
              f"(rule: no hard edges on curved surfaces)." if hstats.get("soft") else ""))
    unwrap_all(lp_objs, info, cfg)
    extra = dict(hidden_faces_removed=removed)
    if info.get("organic"):
        extra["topology"] = topology_report(lp_objs, hp_by_key, info)
    finalize(lp_objs, hp_objs, info, cfg, asset, outdir, rng, extra)


def run_reexport(job):
    """After a manual review in Blender: re-validate and re-export what's in the .blend."""
    cfg = job["config"]
    rng = np.random.default_rng(1234)
    bpy.ops.wm.open_mainfile(filepath=job["blend"])
    with open(os.path.join(job["outdir"], "stage1.json")) as f:
        prev = json.load(f)
    info = prev["info"]
    lp_objs = [o for o in bpy.data.collections["LP"].objects if o.type == "MESH"]
    hp_objs = [o for o in bpy.data.collections["HP"].objects if o.type == "MESH"]
    for o in (lp_objs if not info.get("organic") else []):   # user may have edited: ensure triangulated
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3], quad_method="BEAUTY", ngon_method="BEAUTY")
        bm.to_mesh(o.data)
        bm.free()
    decide("Re-exported after manual review in Blender.")
    finalize(lp_objs, hp_objs, info, cfg, job["asset"], job["outdir"], rng,
             dict(hidden_faces_removed=prev.get("hidden_faces_removed", 0), reviewed=True))


if __name__ == "__main__":
    job_path = sys.argv[sys.argv.index("--") + 1]
    with open(job_path) as f:
        job = json.load(f)
    try:
        (run_reexport if job.get("mode") == "reexport" else run_build)(job)
    except Exception:
        import traceback
        traceback.print_exc()
        sys.stdout.flush()
        sys.exit(1)
