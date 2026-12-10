"""HP2LP - highpoly FBX in, game-ready lowpoly + bakes + report out.

    python run.py path/to/thing_high.fbx
    python run.py thing_high.fbx --type chair --tier 1 --maps normal,ao,curvature --review

Stages:
  1. Blender (background): analyze, error-driven retopo, hidden-face removal, hard edges/seams,
     UVs, texel density, packing, UV validation, weighted normals, collision, cage distances, export
  2. (--review) Blender opens the result; edit, save, close -> re-validated and re-exported
  3. Marmoset Toolbag: per-part bake groups, measured cages, bake, preview on the lowpoly
  4. Blender (background): bake validation
  5. report.md + report.json in output/<asset>/
"""
import argparse
import json
import os
import subprocess
import sys
import time

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
HERE = os.path.dirname(os.path.abspath(__file__))


def load_config(path):
    from tool_paths import apply_local
    with open(path) as f:
        cfg = json.load(f)
    cfg = apply_local(cfg)        # per-PC Blender/Toolbag paths (local_paths.json or auto-detect)
    for k in ("blender_path", "toolbag_path"):
        if not os.path.isfile(cfg.get(k, "")):
            sys.exit(f"{k} not found ({cfg.get(k)!r}). Run 'python install.py' or set it in the app's Settings tab.")
    return cfg


def asset_name(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    s = "".join(c if c.isalnum() else "_" for c in stem).strip("_").lower()
    for suf in ("_highpoly", "_high", "_hp", "_hi"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return s or "asset"


def run_blender(cfg, args, log_path, label):
    cmd = [cfg["blender_path"], "-b", "--factory-startup"] + args
    print(f"\n== {label}")
    t = time.time()
    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n===== {label}: {' '.join(cmd)}\n")
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        for line in p.stdout:
            log.write(line)
            if line.startswith("[hp2lp") and ("DECISION" in line or "WARNING" in line or "done" in line):
                print("  " + line.split("] ", 1)[-1].rstrip())
            elif "Traceback" in line or line.startswith("Error"):
                print("  " + line.rstrip())
        p.wait()
    if p.returncode != 0:
        sys.exit(f"{label} failed (exit {p.returncode}) - see {log_path}")
    print(f"  ({time.time() - t:.0f}s)")


def run_toolbag(cfg, job, outdir, keep_open, log_path):
    print("\n== Marmoset Toolbag: bake + preview")
    tb_job = dict(stage1=os.path.join(outdir, "stage1.json"), outdir=outdir,
                  texture_dir=os.path.join(outdir, "textures"), result_path=os.path.join(outdir, "tb_result.json"),
                  bake=cfg["bake"], maps=job["maps"], keep_open=keep_open)
    tb_job_path = os.path.join(outdir, "tb_job.json")
    with open(tb_job_path, "w") as f:
        json.dump(tb_job, f, indent=2)
    if os.path.exists(tb_job["result_path"]):
        os.remove(tb_job["result_path"])
    env = dict(os.environ, HP2LP_TB_JOB=tb_job_path)
    t = time.time()
    p = subprocess.Popen([cfg["toolbag_path"], os.path.join(HERE, "toolbag_stage.py")], env=env)
    while not os.path.exists(tb_job["result_path"]):
        if p.poll() is not None and not os.path.exists(tb_job["result_path"]):
            sys.exit("Toolbag exited without a result - check Toolbag's log")
        if time.time() - t > 3600:
            sys.exit("Toolbag bake timed out (1h)")
        time.sleep(1)
    time.sleep(0.5)
    with open(tb_job["result_path"]) as f:
        r = json.load(f)
    with open(log_path, "a", encoding="utf-8") as log:
        log.write("\n===== Toolbag\n" + "\n".join(r.get("log", [])) + "\n")
    for line in r.get("log", []):
        print("  " + line)
    if not r.get("ok"):
        sys.exit("Toolbag stage failed:\n" + r.get("error", "?"))
    print(f"  baked {', '.join(r['files'])} in {r.get('bake_seconds')}s"
          + (" - Toolbag left open with the preview" if keep_open else ""))
    return r


def md_table(rows, head):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def md_to_html(md, title):
    """Tiny markdown -> HTML for the report (headings, tables, lists, bold, code, images)."""
    import html
    import re

    def inline(t):
        t = html.escape(t)
        t = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r'<img alt="\1" src="\2">', t)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        t = re.sub(r"\*(.+?)\*", r"<i>\1</i>", t)
        t = re.sub(r"`(.+?)`", r"<code>\1</code>", t)
        return t

    out, lines, i = [], md.split("\n"), 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("#"):
            n = len(ln) - len(ln.lstrip("#"))
            out.append(f"<h{n}>{inline(ln[n:].strip())}</h{n}>")
        elif ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                if not set(lines[i].replace("|", "").strip()) <= set("-: "):
                    rows.append([c.strip() for c in lines[i].strip("|").split("|")])
                i += 1
            i -= 1
            cls = lambda c: ' class="fail"' if c.startswith("FAIL") else (' class="warn"' if c.startswith("WARN") else "")
            out.append("<table>" + "".join(
                "<tr>" + "".join(f"<th>{inline(c)}</th>" if r is rows[0] and any(rows[0]) else f"<td{cls(c)}>{inline(c)}</td>"
                                 for c in r) + "</tr>" for r in rows) + "</table>")
        elif ln.startswith("- "):
            items = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append(f"<li>{inline(lines[i][2:])}</li>")
                i += 1
            i -= 1
            out.append("<ul>" + "".join(items) + "</ul>")
        elif ln.strip():
            out.append(f"<p>{inline(ln.rstrip())}</p>")
        i += 1
    css = ("body{font-family:Segoe UI,Arial,sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;color:#222}"
           "table{border-collapse:collapse;margin:8px 0}td,th{border:1px solid #ddd;padding:4px 10px;text-align:left;vertical-align:top}"
           "th{background:#f3f3f3}td.fail{color:#c00;font-weight:bold}td.warn{color:#b25b00}code{background:#f3f3f3;padding:0 3px}"
           "img{max-width:100%;border:1px solid #ddd}h1{border-bottom:2px solid #333}")
    return f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{title}</title><style>{css}</style></head><body>{''.join(out)}</body></html>"


def write_report(outdir, job):
    s1 = json.load(open(os.path.join(outdir, "stage1.json")))
    tb = json.load(open(os.path.join(outdir, "tb_result.json")))
    va = json.load(open(os.path.join(outdir, "validate.json")))
    info, uv = s1["info"], s1["uv"]
    unresolved = s1["warnings"] + va["warnings"]
    a = s1["asset"]
    budget_lo, budget_hi = info["budget_range"]

    L = [f"# {a} - lowpoly report", ""]
    L += [f"Source: `{job['input']}`  ", f"Class: **{info['cls']}**, tier **{info['tier']}**, "
          f"size {' x '.join(f'{d:.2f}' for d in info['dims'])} m", ""]
    L += ["## Summary", "", md_table([
        ["Triangles", f"**{s1['total_tris']}** (budget {budget_lo}-{budget_hi}, target {info['budget']}"
                      + (f", your cap {info['user_cap']}" if info.get("user_cap") else "") + f"; HP {info['hp_tris']})"],
        ["Silhouette error", f"{info.get('chosen_error', 0) * 100:.2f}% of {info['diag']:.2f} m diagonal"],
        ["Material slots", f"{s1['material_count']} (`{s1['material']}`)"],
        ["Textures", f"{tb['resolution']}x{tb['resolution']} - " + ", ".join(tb["files"])],
        ["Normal map", f"{tb['normal_convention']}, {tb['tangent_space']} tangents"],
        ["Collision", f"`{a}_COL` convex hull, {s1['collision_tris']} tris"],
        ["UV", f"{uv['islands']} islands, {uv['utilization'] * 100:.0f}% used, {uv['padding_px']}px padding, "
               f"texel {uv['texel_density_px_per_m']['median']} px/m (spread {uv['texel_density_px_per_m']['spread']}x)"],
        ["Hidden faces removed", s1.get("hidden_faces_removed", 0)],
        ["Unresolved issues", len(unresolved)],
    ], ["", ""]), ""]

    L += ["## Parts", "", md_table([[p["part"], p["hp_tris"], p["tris"], f"{p['silhouette_error_pct']}%", p["method"],
                                     f"{s1['cage'][p['part']]['min_offset'] * 1000:.1f} / {s1['cage'][p['part']]['max_offset'] * 1000:.1f} mm"]
                                    for p in s1["parts"]],
                                   ["part", "HP tris", "LP tris", "error", "method", "cage in / out"]), ""]

    L += ["## Decisions", ""] + [f"- {d}" for d in s1["decisions"]] + [""]

    L += ["## Validation", "", md_table(
        [["UV overlaps", "OK" if not uv["overlap_px"] else f"FAIL {uv['overlap_px']}px"],
         ["UVs inside 0-1", "OK" if not uv["out_of_bounds"] else f"FAIL {uv['out_of_bounds']} islands"],
         ["UV padding", "OK" if uv["padding_ok"] else "FAIL"],
         ["UV stretch", "OK" if not uv["stretch_bad"] else f"WARN {uv['stretch_bad']} islands"],
         ["Tiny islands", "OK" if not uv["tiny_islands"] else f"WARN {uv['tiny_islands']}"],
         ["Hard edges on UV seams", "OK" if not uv["hard_edges_not_split"] else f"FAIL {uv['hard_edges_not_split']}"]]
        + [[c["check"], ("OK - " if c["ok"] else "FAIL - ") + c["detail"]] for c in va["checks"]],
        ["check", "result"]), ""]

    L += ["## Unresolved issues", ""]
    L += [f"- {w}" for w in unresolved] if unresolved else ["- none detected automatically"]
    L += ["", "## Still needs a human (rule: never trust the bake app alone)", "",
          "- Look at the asset at real gameplay camera distance in Unity.",
          "- Unity import: normal map texture -> *Texture Type: Normal map*; AO -> *sRGB off*. "
          "Model: *Normals: Import*, *Tangents: Calculate Mikktspace*.",
          "- Inspect UV seams and hard edges on the lit model in Unity.",
          "- Add the `_COL` mesh as a convex MeshCollider (or replace with primitive colliders).", ""]

    files = [s1["paths"]["game"], s1["paths"]["bake_low"], s1["paths"]["bake_high"], s1["paths"]["blend"]]
    files += list(tb["files"].values()) + [tb.get("scene", ""), tb.get("preview_image", "")]
    L += ["## Files", ""] + [f"- `{os.path.relpath(f, outdir)}`" for f in files if f] + [""]
    if tb.get("preview_image"):
        L += [f"![preview]({os.path.relpath(tb['preview_image'], outdir).replace(os.sep, '/')})", ""]

    with open(os.path.join(outdir, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    with open(os.path.join(outdir, "report.html"), "w", encoding="utf-8") as f:
        f.write(md_to_html("\n".join(L), f"{a} - HP2LP report"))
    with open(os.path.join(outdir, "report.json"), "w") as f:
        json.dump(dict(stage1=s1, toolbag=tb, validation=va, unresolved=unresolved), f, indent=2)
    return s1, tb, va, unresolved


def main():
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Highpoly FBX -> game-ready lowpoly + Toolbag bake")
    ap.add_argument("input", help="highpoly .fbx")
    ap.add_argument("--type", help="asset type from config asset_types (e.g. chair, table, door, tree)")
    ap.add_argument("--tier", type=int, choices=[1, 2, 3], help="1 hero, 2 standard, 3 background")
    ap.add_argument("--res", type=int, help="force texture resolution")
    ap.add_argument("--max-tris", type=int, help="triangle count for the lowpoly: used as the target, never exceeded")
    ap.add_argument("--organic", action="store_true",
                    help="organic sculpt mode: quad retopo, mirror symmetry, smooth shading, topology report")
    ap.add_argument("--uv-gap", type=float, help="gap between UV shells as a fraction of the UV square (0.001 = 0.1%%)")
    ap.add_argument("--scale", type=float, default=1.0,
                    help="scale correction for wrong FBX units, e.g. 0.01 if the model came in 100x too big")
    ap.add_argument("--maps", help="comma list: normal,ao,curvature,thickness,position,world_normal,id")
    ap.add_argument("--review", action="store_true", help="open the lowpoly in Blender before baking")
    ap.add_argument("--no-preview", action="store_true", help="close Toolbag after baking")
    ap.add_argument("--out", help="output folder (default output/<asset>)")
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    a = ap.parse_args()

    cfg = load_config(a.config)
    if a.uv_gap is not None:
        cfg["uv"]["gap_uv"] = a.uv_gap
    if a.organic:
        cfg.update(cfg["organic"]["overrides"])   # hard-surface settings stay untouched otherwise
    src = os.path.abspath(a.input)
    if not os.path.exists(src):
        sys.exit(f"Input not found: {src}")
    if a.type and a.type not in cfg["asset_types"]:
        sys.exit(f"Unknown --type {a.type}. Known: {', '.join(cfg['asset_types'])}")
    asset = asset_name(src)
    outdir = os.path.abspath(a.out or os.path.join(HERE, cfg["output_root"], asset))
    os.makedirs(outdir, exist_ok=True)
    log_path = os.path.join(outdir, "log.txt")
    open(log_path, "w").close()

    maps = a.maps.split(",") if a.maps else cfg["bake"]["maps"]
    job = dict(mode="build", input=src, outdir=outdir, asset=asset, config=cfg, maps=maps,
               python_exe=sys.executable.replace("pythonw.exe", "python.exe"),
               overrides=dict(type=a.type, tier=a.tier, res=a.res, max_tris=a.max_tris, scale=a.scale, organic=a.organic))
    job_path = os.path.join(outdir, "job.json")
    with open(job_path, "w") as f:
        json.dump(job, f, indent=2)

    t0 = time.time()
    print(f"HP2LP: {src}\n -> {outdir}")
    run_blender(cfg, ["--python", os.path.join(HERE, "blender_stage.py"), "--", job_path], log_path,
                "Blender: retopo, UVs, export")

    if a.review:
        blend = os.path.join(outdir, f"{asset}.blend")
        print(f"\n== Review: Blender is open with {blend}. Edit the LP collection if needed, SAVE, then close Blender.")
        subprocess.call([cfg["blender_path"], blend])
        job.update(mode="reexport", blend=blend)
        with open(job_path, "w") as f:
            json.dump(job, f, indent=2)
        run_blender(cfg, ["--python", os.path.join(HERE, "blender_stage.py"), "--", job_path], log_path,
                    "Blender: re-validate + re-export after review")

    run_toolbag(cfg, job, outdir, keep_open=not a.no_preview, log_path=log_path)
    run_blender(cfg, [os.path.join(outdir, f"{asset}.blend"), "--python", os.path.join(HERE, "validate_stage.py"),
                      "--", job_path], log_path, "Blender: bake validation")

    s1, tb, va, unresolved = write_report(outdir, job)
    print(f"\n== Done in {time.time() - t0:.0f}s")
    print(f"  {s1['total_tris']} tris | {s1['material_count']} material | {tb['resolution']}px "
          f"{', '.join(tb['files'])} | {len(unresolved)} unresolved issue(s)")
    for w in unresolved:
        print("  ! " + w)
    print(f"  report: {os.path.join(outdir, 'report.md')}")


if __name__ == "__main__":
    main()
