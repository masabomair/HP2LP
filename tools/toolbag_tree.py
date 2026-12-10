"""Print the object tree of a saved Toolbag scene (bake groups, High/Low folders, visibility).

    set TB_SCENE=<out>\<asset>.tbscene & set TB_OUT=tree.txt & toolbag.exe tools\toolbag_tree.py
"""
import os
import mset

mset.loadScene(os.environ["TB_SCENE"])
lines = []


def walk(o, d):
    extra = " visible=%s" % getattr(o, "visible", "?") if isinstance(o, mset.MeshObject) else ""
    lines.append("  " * d + "%s [%s]%s" % (o.name, type(o).__name__, extra))
    for c in o.getChildren():
        walk(c, d + 1)


for o in mset.getAllObjects():
    if o.parent is None:
        walk(o, 0)
open(os.environ["TB_OUT"], "w").write("\n".join(lines))
mset.quit()
