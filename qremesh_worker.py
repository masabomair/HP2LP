"""Run QRemeshify's QuadWild pipeline outside Blender (native DLLs isolated in their own process).

    python -I qremesh_worker.py <mesh.obj> <scaleFact> <sharpAngle>

Input: triangulated OBJ + optional <mesh>_rem.sharp next to it (written by blender_stage.py).
Prints "RESULT <path to quad OBJ>" on success. Any crash/timeout only loses this candidate.
"""
import os
import sys

import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
# load vendor/QRemeshify/lib as a package by path (its folder has an operator.py that would
# shadow the stdlib 'operator' module if put on sys.path)
_lib = os.path.join(HERE, "vendor", "QRemeshify", "lib")
_spec = importlib.util.spec_from_file_location("qw_lib", os.path.join(_lib, "__init__.py"),
                                               submodule_search_locations=[_lib])
_mod = importlib.util.module_from_spec(_spec)
sys.modules["qw_lib"] = _mod
_spec.loader.exec_module(_mod)
Quadwild = _mod.Quadwild


def main():
    mesh, scale, sharp_angle = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    hard_parity = (sys.argv[4] != "0") if len(sys.argv) > 4 else True
    qw = Quadwild(mesh)
    qw.remeshAndField(remesh=True, enableSharp=sharp_angle > 0, sharpAngle=sharp_angle)
    if not qw.trace():
        print("FAIL trace")
        return 2
    qw.quadrangulate(
        True, scale, 1,                      # smoothing, scaleFact, fixedChartClusters
        0.005, "LEASTSQUARES", 20, 0.0, 0.4,   # alpha, ilp, timeLimit (s), gapLimit, minimumGap
        True, True, True, 0.9, True, 0.1,     # isometry, regularity quads/non-quads(+w), align sing.(+w)
        True, False, False, True, hard_parity,  # repeat losing constraints x4, hard parity
        "SIMPLE", "DEFAULT",
        [1.0, 2.0, 3.0, 5.0, 8.0, 10.0, 15.0, 20.0],
        [0.005, 0.02, 0.05, 0.10, 0.15, 0.20, 0.25, 0.3],
    )
    out = qw.output_smoothed_path if os.path.exists(qw.output_smoothed_path) else qw.output_path
    if not os.path.exists(out):
        print("FAIL no output")
        return 3
    print("RESULT " + out, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
