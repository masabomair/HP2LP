"""Generate an organic test sculpt: a symmetric four-legged creature (~1.2 m) with a head, snout,
ears, tail and two separate eyeballs, voxel-remeshed into one surface with mirrored sculpt noise.

  blender -b --factory-startup --python make_test_creature.py -- <out.fbx>
"""
import sys
import bpy

out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else "creature_high.fbx"
bpy.ops.wm.read_factory_settings(use_empty=True)


def blob(kind, loc, scale, rot=(0, 0, 0)):
    if kind == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, location=loc, rotation=rot)
    else:
        bpy.ops.mesh.primitive_cylinder_add(vertices=32, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.scale = scale
    return o


parts = [
    blob("sphere", (0, 0, 0.55), (0.22, 0.45, 0.22)),                 # body
    blob("sphere", (0, -0.52, 0.78), (0.15, 0.17, 0.15)),             # head
    blob("sphere", (0, -0.68, 0.72), (0.08, 0.10, 0.07)),             # snout
    blob("cyl", (0, 0.5, 0.65), (0.04, 0.04, 0.25), (1.1, 0, 0)),     # tail
]
for sx in (1, -1):
    parts.append(blob("cyl", (0.12 * sx, -0.25, 0.25), (0.06, 0.06, 0.25)))          # front leg
    parts.append(blob("cyl", (0.12 * sx, 0.28, 0.25), (0.07, 0.07, 0.25)))           # back leg
    parts.append(blob("sphere", (0.10 * sx, -0.48, 0.95), (0.035, 0.02, 0.08), (0, 0.4 * sx, 0)))  # ear

bpy.ops.object.select_all(action="DESELECT")
for o in parts:
    o.select_set(True)
bpy.context.view_layer.objects.active = parts[0]
bpy.ops.object.join()
body = bpy.context.active_object
body.name = "creature_body"
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
r = body.modifiers.new("vox", "REMESH")
r.mode, r.voxel_size = "VOXEL", 0.012
bpy.ops.object.modifier_apply(modifier="vox")

# sculpt noise on one half, mirrored -> symmetric sculpt
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.bisect(plane_co=(0, 0, 0), plane_no=(1, 0, 0), clear_inner=True)
bpy.ops.object.mode_set(mode="OBJECT")
sub = body.modifiers.new("sub", "SUBSURF")
sub.levels = 1
tex = bpy.data.textures.new("skin", type="VORONOI")
tex.noise_scale = 0.06
d = body.modifiers.new("d", "DISPLACE")
d.texture, d.strength, d.texture_coords = tex, 0.008, "OBJECT"
m = body.modifiers.new("m", "MIRROR")
m.use_clip, m.use_mirror_merge, m.merge_threshold = True, True, 0.002
sm = body.modifiers.new("s", "SMOOTH")
sm.factor, sm.iterations = 0.5, 2
for mod in list(body.modifiers):
    bpy.ops.object.modifier_apply(modifier=mod.name)
bpy.ops.object.shade_smooth()

# eyeballs: separate pieces inside the same object, mirrored copies
eyes = []
for sx in (1, -1):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=0.03, location=(0.075 * sx, -0.62, 0.84))
    e = bpy.context.active_object
    if sx < 0:
        e.scale.x = -1
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    eyes.append(e)
bpy.ops.object.select_all(action="DESELECT")
for o in [body] + eyes:
    o.select_set(True)
bpy.context.view_layer.objects.active = body
bpy.ops.object.join()

tris = sum(len(p.vertices) - 2 for p in body.data.polygons)
print(f"HP_TRIS {tris}")
bpy.ops.export_scene.fbx(filepath=out, object_types={"MESH"}, mesh_smooth_type="FACE")
print(f"WROTE {out}")
