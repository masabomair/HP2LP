"""Generate a test highpoly asset (stylized wooden stool) and export it as FBX.

Usage:
  blender -b --factory-startup --python make_test_highpoly.py -- <out.fbx>
"""
import sys
import math
import bpy

out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else "stool_high.fbx"

bpy.ops.wm.read_factory_settings(use_empty=True)

wood_tex = bpy.data.textures.new("grain", type="WOOD")
wood_tex.wood_type = "BANDNOISE"
wood_tex.noise_scale = 0.08
wood_tex.turbulence = 4.0
dent_tex = bpy.data.textures.new("dents", type="CLOUDS")
dent_tex.noise_scale = 0.03


def finish(obj, levels=3, bevel=0.012, disp=0.0, tex=None):
    if bevel > 0:
        bv = obj.modifiers.new("bevel", "BEVEL")
        bv.width = bevel
        bv.segments = 2
        bv.limit_method = "ANGLE"
    ss = obj.modifiers.new("subd", "SUBSURF")
    ss.levels = levels
    ss.render_levels = levels
    if disp and tex:
        d = obj.modifiers.new("detail", "DISPLACE")
        d.texture = tex
        d.strength = disp
        d.texture_coords = "LOCAL"
    bpy.context.view_layer.objects.active = obj
    for m in list(obj.modifiers):
        bpy.ops.object.modifier_apply(modifier=m.name)
    bpy.ops.object.shade_smooth()


# Seat: chunky disc with sculpted grain
bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=0.2, depth=0.05, location=(0, 0, 0.45))
seat = bpy.context.active_object
seat.name = "seat"
finish(seat, levels=4, bevel=0.01, disp=0.002, tex=wood_tex)

# Legs: tapered, splayed
for i in range(4):
    a = math.radians(45 + 90 * i)
    bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.022, depth=0.46,
                                        location=(math.cos(a) * 0.12, math.sin(a) * 0.12, 0.22))
    leg = bpy.context.active_object
    leg.name = f"leg_{i}"
    # taper bottom
    for v in leg.data.vertices:
        if v.co.z < 0:
            v.co.x *= 0.7
            v.co.y *= 0.7
    leg.rotation_euler = (math.radians(8) * -math.sin(a), math.radians(8) * math.cos(a), 0)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)
    finish(leg, levels=3, bevel=0.004, disp=0.0012, tex=dent_tex)

# Brace ring between legs
bpy.ops.mesh.primitive_torus_add(major_radius=0.128, minor_radius=0.011, major_segments=48,
                                 minor_segments=12, location=(0, 0, 0.18))
ring = bpy.context.active_object
ring.name = "brace"
finish(ring, levels=2, bevel=0.0, disp=0.0008, tex=dent_tex)

tris = sum(sum(len(p.vertices) - 2 for p in o.data.polygons) for o in bpy.data.objects if o.type == "MESH")
print(f"HP_TRIS {tris}")
bpy.ops.export_scene.fbx(filepath=out, use_selection=False, object_types={"MESH"},
                         mesh_smooth_type="FACE", apply_unit_scale=True)
print(f"WROTE {out}")
