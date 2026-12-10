"""Split UV overlap into 'inside one island' vs 'between islands'.

    blender -b <out>/<asset>.blend --python tools/uv_overlap.py -- [resolution]
"""
import os
import sys
import bpy
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import blender_stage as bs  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
R = int(args[0]) if args else 2048
total, selfov = np.zeros((R, R), np.int16), 0
for o in [o for o in bpy.data.collections["LP"].objects if o.type == "MESH"]:
    me = o.data
    me.calc_loop_triangles()
    uv = me.uv_layers.active.data
    f2i = {f: k for k, i in enumerate(bs.island_stats(o)) for f in i["faces"]}
    by = {}
    for lt in me.loop_triangles:
        by.setdefault(f2i[lt.polygon_index], []).append(tuple(tuple(uv[li].uv) for li in lt.loops))
    for tris in by.values():
        c, _ = bs.raster_tris(tris, R)
        selfov += int((c > 1).sum())
        total += (c > 0)
print("SELF_PX", selfov, "BETWEEN_ISLANDS_PX", int((total > 1).sum()))
