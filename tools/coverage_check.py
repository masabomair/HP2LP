"""List highpoly pieces that the lowpoly does not cover (finds 'missing parts').

    blender -b <out>/<asset>.blend --python tools/coverage_check.py
Prints the 25 worst pieces: median distance HP->LP, piece size, face count, position.
"""
import os
import sys
import bpy
import bmesh
import numpy as np
from mathutils import Vector

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import blender_stage as bs  # noqa: E402

lps = [o for o in bpy.data.collections["LP"].objects if o.type == "MESH"]
hps = [o for o in bpy.data.collections["HP"].objects if o.type == "MESH"]
v, t, off = [], [], 0
for o in lps:
    a, b = bs.mesh_arrays(o.data)
    v.append(a)
    t.append(b + off)
    off += len(a)
lbvh = bs.bvh_from(np.concatenate(v), np.concatenate(t))
rng = np.random.default_rng(0)
rows = []
for hp in hps:
    bm = bmesh.new()
    bm.from_mesh(hp.data)
    seen = set()
    for f in bm.faces:
        if f.index in seen:
            continue
        st, comp = [f], []
        seen.add(f.index)
        while st:
            g = st.pop()
            comp.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h.index not in seen:
                        seen.add(h.index)
                        st.append(h)
        cs = np.array([tuple(x.calc_center_median()) for x in comp])
        pick = cs[rng.choice(len(cs), min(200, len(cs)), replace=False)]
        d = np.array([(Vector(p) - lbvh.find_nearest(Vector(p))[0]).length for p in pick])
        size = float(np.linalg.norm(cs.max(0) - cs.min(0)))
        rows.append((float(np.median(d)), size, len(comp), cs.mean(0), hp.name))
    bm.free()
rows.sort(key=lambda r: -r[0] / max(r[1], 1e-6))
print(f"PIECES {len(rows)}")
for r in rows[:25]:
    print("dist=%.2fcm size=%.1fcm faces=%d at (%.2f %.2f %.2f) in %s" % (r[0] * 100, r[1] * 100, r[2], *r[3], r[4]))
