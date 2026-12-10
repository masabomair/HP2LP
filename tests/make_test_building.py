"""Generate a hard-surface test highpoly: a small stylized house (~6 m), bevelled + subdivided,
with plaster noise, inset windows/door, roof with overhang, chimney.

  blender -b --factory-startup --python make_test_building.py -- <out.fbx>
"""
import sys
import bpy
import bmesh

out = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else "house_high.fbx"
bpy.ops.wm.read_factory_settings(use_empty=True)
plaster = bpy.data.textures.new("plaster", type="CLOUDS")
plaster.noise_scale = 0.15


def finish(o, bevel=0.03, levels=2, disp=0.0):
    b = o.modifiers.new("b", "BEVEL")
    b.width, b.segments, b.limit_method = bevel, 3, "ANGLE"
    s = o.modifiers.new("s", "SUBSURF")
    s.levels = s.render_levels = levels
    if disp:
        d = o.modifiers.new("d", "DISPLACE")
        d.texture, d.strength = plaster, disp
    bpy.context.view_layer.objects.active = o
    for m in list(o.modifiers):
        bpy.ops.object.modifier_apply(modifier=m.name)
    bpy.ops.object.shade_smooth()


def box(name, loc, size):
    bpy.ops.mesh.primitive_cube_add(location=loc)
    o = bpy.context.active_object
    o.name = name
    o.scale = [x / 2 for x in size]
    bpy.ops.object.transform_apply(scale=True)
    return o


# walls: box with inset windows + door (edit-mode insets so the HP has real recesses)
walls = box("walls", (0, 0, 1.5), (5, 4, 3))
bpy.ops.object.mode_set(mode="EDIT")
bm = bmesh.from_edit_mesh(walls.data)
bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=3, use_grid_fill=True)
bmesh.update_edit_mesh(walls.data)
bpy.ops.mesh.select_all(action="DESELECT")
bm.faces.ensure_lookup_table()
targets = [f for f in bm.faces if abs(f.normal.z) < 0.1 and 0.9 < f.calc_center_median().z < 2.4]
for f in targets[::3]:
    f.select = True
bmesh.update_edit_mesh(walls.data)
bpy.ops.mesh.inset(thickness=0.12, use_individual=True)
bpy.ops.mesh.extrude_region_shrink_fatten(TRANSFORM_OT_shrink_fatten={"value": -0.15})
bpy.ops.object.mode_set(mode="OBJECT")
bpy.ops.mesh.customdata_custom_splitnormals_clear() if False else None
finish(walls, bevel=0.04, levels=2, disp=0.01)

# roof: prism with overhang
bpy.ops.mesh.primitive_cylinder_add(vertices=3, radius=3.3, depth=5.6, location=(0, 0, 3.9), rotation=(1.5708, 0, 1.5708))
roof = bpy.context.active_object
roof.name = "roof"
roof.scale = (1, 0.62, 1)
bpy.ops.object.transform_apply(rotation=True, scale=True)
finish(roof, bevel=0.05, levels=2, disp=0.008)

chim = box("chimney", (1.4, 0.9, 4.6), (0.6, 0.6, 1.6))
finish(chim, bevel=0.03, levels=2, disp=0.006)

tris = sum(sum(len(p.vertices) - 2 for p in o.data.polygons) for o in bpy.data.objects if o.type == "MESH")
print(f"HP_TRIS {tris}")
bpy.ops.export_scene.fbx(filepath=out, object_types={"MESH"}, mesh_smooth_type="FACE")
print(f"WROTE {out}")
