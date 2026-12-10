"""One-time setup on a new PC (run from the cloned folder):

    python install.py

1. checks Python (3.11+, with tkinter)
2. downloads the quad remeshers into vendor/ (setup_vendor.py)
3. finds Blender and Marmoset Toolbag, saves them to local_paths.json (per PC, not in git)
4. creates an 'HP2LP' shortcut on the Desktop
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def step(msg):
    print(f"\n== {msg}")


def main():
    step("Python")
    if sys.version_info < (3, 11):
        sys.exit(f"Python 3.11+ needed, this is {sys.version.split()[0]}")
    try:
        import tkinter  # noqa: F401
    except ImportError:
        sys.exit("tkinter is missing - reinstall Python from python.org with 'tcl/tk and IDLE' ticked")
    print(f"ok: {sys.executable} ({sys.version.split()[0]})")

    step("Quad remeshers (vendor/)")
    subprocess.call([sys.executable, os.path.join(HERE, "setup_vendor.py")])

    step("Blender and Marmoset Toolbag")
    from tool_paths import detect_blender, detect_toolbag, load_local, save_local
    loc = load_local()
    b = detect_blender(loc.get("blender_path", ""))
    t = detect_toolbag(loc.get("toolbag_path", ""))
    print(f"Blender: {b or 'NOT FOUND'}")
    print(f"Toolbag: {t or 'NOT FOUND'}")
    save_local(b, t)
    if not (os.path.isfile(b) and os.path.isfile(t)):
        print("-> set the missing path in the app: Settings tab, then Save (stored in local_paths.json).")

    step("Desktop shortcut")
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.isfile(pyw):
        pyw = sys.executable
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\\HP2LP.lnk');"
        f"$s.TargetPath='{pyw}';$s.Arguments='\"{os.path.join(HERE, 'HP2LP.pyw')}\"';"
        f"$s.WorkingDirectory='{HERE}';"
        + (f"$s.IconLocation='{t.replace('/', chr(92))},0';" if os.path.isfile(t) else "")
        + "$s.Save()"
    )
    rc = subprocess.call(["powershell", "-NoProfile", "-Command", ps])
    print("ok: Desktop\\HP2LP.lnk" if rc == 0 else "could not create the shortcut - start HP2LP.pyw directly")

    print("\nDone. Start the app from the Desktop shortcut (or double-click HP2LP.pyw).")


if __name__ == "__main__":
    main()
