"""Draw the UV island map of a result .blend as a PNG (one colour per island).

    blender -b <out>/<asset>.blend --python tools/uv_layout.py -- <out.png> [size]
"""
import os
import sys
import bpy
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import blender_stage as bs  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:]
out, R = args[0], int(args[1]) if len(args) > 1 else 1024
objs = [o for o in bpy.data.collections["LP"].objects if o.type == "MESH"]
lab, _ = bs.raster_islands(objs, R)
cols = np.random.default_rng(1).uniform(0.3, 0.9, (int(lab.max()) + 2, 3))
img = np.ones((R, R, 4), np.float32)
m = lab >= 0
img[..., :3][m] = cols[lab[m] % len(cols)]
im = bpy.data.images.new("uv", R, R)
im.pixels.foreach_set(img.ravel())
im.filepath_raw, im.file_format = out, "PNG"
im.save()
print("SAVED", out)
