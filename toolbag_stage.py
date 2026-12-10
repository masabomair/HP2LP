"""HP2LP - Marmoset Toolbag stage.

Launched by run.py:  toolbag.exe toolbag_stage.py   (env HP2LP_TB_JOB = path to tb_job.json)
  - quick-loads <asset>_bake_low.fbx / _bake_high.fbx -> one bake group per part (matching names)
  - per-group cage offsets measured in the Blender stage (never one global value)
  - bakes only the maps the job asks for, OpenGL (Y+) normals, Mikk tangents
  - writes tb_result.json, renders a preview, saves a .tbscene
  - preview mode: leaves Toolbag open with the baked maps on the lowpoly and the highpoly hidden
"""
import mset
import os
import json
import time
import traceback

# job map name -> Toolbag map suffix
MAP_SUFFIX = {
    "normal": "normal",
    "world_normal": "normalobj",
    "ao": "ao",
    "curvature": "curve",
    "thickness": "thickness",
    "position": "position",
    "height": "height",
    "id": "objid",
    "material_id": "matid",
}

job = json.load(open(os.environ["HP2LP_TB_JOB"]))
result = {"ok": False, "files": {}, "log": []}


def log(msg):
    result["log"].append(msg)
    mset.log("[hp2lp] " + msg + "\n")


def write_result():
    with open(job["result_path"], "w") as f:
        json.dump(result, f, indent=2)


try:
    s1 = json.load(open(job["stage1"]))
    asset = s1["asset"]
    bcfg = job["bake"]
    res = s1["info"]["res"]
    tex_dir = job["texture_dir"]
    os.makedirs(tex_dir, exist_ok=True)

    mset.newScene()
    baker = mset.BakerObject()
    baker.name = asset + " Bake"
    baker.importModel(s1["paths"]["bake_low"])
    baker.importModel(s1["paths"]["bake_high"])

    # ---- per-group cage / ray distances + tangent space
    groups = 0
    for o in mset.getAllObjects():
        if isinstance(o, mset.BakerTargetObject):
            group = o.parent.name if o.parent else ""
            part = group[len(asset) + 1:] if group.startswith(asset + "_") else group
            cage = s1["cage"].get(part)
            if cage:
                o.maxOffset = float(cage["max_offset"])
                o.minOffset = -float(cage["min_offset"])
                log("group %s: cage min %.4f m / max %.4f m" % (group, o.minOffset, o.maxOffset))
            else:
                o.estimateOffset()
                log("group %s: no measured cage, Toolbag estimate used" % group)
            groups += 1
        if isinstance(o, mset.MeshObject):
            try:
                o.tangentSpace = bcfg["tangent_space"]
            except Exception as e:
                log("tangent space not set on %s: %s" % (o.name, e))
    log("%d bake groups (matched by name: <part>_low / <part>_high)" % groups)

    # ---- output settings
    baker.outputPath = os.path.join(tex_dir, asset + ".png")
    baker.outputSinglePsd = False
    baker.outputBits = 8
    baker.outputSamples = int(bcfg["samples"])
    baker.outputWidth = res
    baker.outputHeight = res
    baker.outputSoften = 0.0
    baker.edgePadding = "Extreme"        # fill all background -> no bleed at any mip level
    baker.smoothCage = True               # cage ignores hard edges -> no gaps at hard-edge splits
    baker.ignoreBackfaces = True
    baker.ignoreTransforms = False
    baker.useHiddenMeshes = True
    baker.fixMirroredTangents = False

    wanted = [m for m in job["maps"] if m in MAP_SUFFIX]
    for m in baker.getAllMaps():
        m.enabled = False
    for name in wanted:
        m = baker.getMap({"normal": "Normals", "ao": "Ambient Occlusion"}.get(name, "")) if name in ("normal", "ao") else None
        if m is None:
            m = next((x for x in baker.getAllMaps() if x.suffix == MAP_SUFFIX[name]), None)
        if m is None:
            log("map %s not available in this Toolbag version" % name)
            continue
        m.enabled = True
        if name == "normal":
            m.flipY = bool(bcfg["normal_flip_y"])     # False = OpenGL / Y+ (Unity)
            m.flipX = False
            m.dither = True
        if name == "ao":
            m.rayCount = int(bcfg["ao_rays"])
            m.ignoreGroups = True                     # contact shadows between parts (legs into seat)
            m.floorOcclusion = False
            m.twoSided = False
            m.dither = True
    log("maps: " + ", ".join(wanted))

    t = time.time()
    baker.bake()
    result["bake_seconds"] = round(time.time() - t, 2)
    for name in wanted:
        p = os.path.join(tex_dir, "%s_%s.png" % (asset, MAP_SUFFIX[name]))
        if os.path.exists(p):
            result["files"][name] = p
        else:
            log("expected output missing: " + p)
    result["normal_convention"] = "DirectX (Y-)" if bcfg["normal_flip_y"] else "OpenGL (Y+)"
    result["tangent_space"] = bcfg["tangent_space"]
    result["resolution"] = res
    result["samples"] = int(bcfg["samples"])

    # ---- preview: baked maps on the lowpoly, highpoly hidden
    baker.applyPreviewMaterial()
    for o in mset.getAllObjects():
        if type(o).__name__ == "SceneObject" and o.name == "High":
            o.visible = False
    try:   # 3/4 view from above, like a builder-game camera
        import math
        bs = [o.getBounds() for o in mset.getAllObjects()
              if isinstance(o, mset.MeshObject) and o.name.endswith("_low")]
        bs = [b for b in bs if b]
        bmin = [min(b[0][i] for b in bs) for i in range(3)]
        bmax = [max(b[1][i] for b in bs) for i in range(3)]
        c = [(a + b) / 2 for a, b in zip(bmin, bmax)]
        d = max(b - a for a, b in zip(bmin, bmax)) * 2.2
        off = (d * 0.62, d * 0.55, d * 0.62)
        cam = mset.CameraObject()
        cam.name = "hp2lp_preview_cam"
        cam.position = [c[0] + off[0], c[1] + off[1], c[2] + off[2]]
        yaw = math.degrees(math.atan2(off[0], off[2]))
        pitch = -math.degrees(math.atan2(off[1], math.hypot(off[0], off[2])))
        cam.rotation = [pitch, yaw, 0.0]
        mset.setCamera(cam)
    except Exception as e:
        log("preview camera setup failed: %s" % e)
        mset.frameObject(baker)
    try:
        prev = os.path.join(job["outdir"], asset + "_toolbag_preview.png")
        mset.renderCamera(prev, 1280, 800)
        result["preview_image"] = prev
    except Exception as e:
        log("preview render failed: %s" % e)
    scene = os.path.join(job["outdir"], asset + ".tbscene")
    mset.saveScene(scene)
    result["scene"] = scene
    result["ok"] = True
except Exception:
    result["error"] = traceback.format_exc()
    mset.log(result["error"])

write_result()
if not job.get("keep_open"):
    mset.quit()
