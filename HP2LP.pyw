"""HP2LP desktop app - pick a highpoly FBX, press Run.

Double-click this file (or the desktop shortcut). You can also drop an .fbx onto the window,
onto this file, or onto the shortcut.
The heavy lifting is run.py (Blender -> Toolbag -> validation -> report); this is the front end.
"""
import glob
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")
STATE = os.path.join(HERE, "gui_state.json")
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

TIERS = ["1 - Hero", "2 - Standard", "3 - Background"]
KINDS = ["Hard-surface (props, buildings)", "Organic (sculpt)"]
SCALES = ["x1 (as imported)", "x0.1 (10x too big)", "x0.01 (cm read as m)", "x0.001 (mm read as m)",
          "x10 (10x too small)", "x100 (m read as cm)"]
RES = ["Auto", "512", "1024", "2048", "4096"]
MAPS = [("normal", "Normal"), ("ao", "Ambient occlusion"), ("curvature", "Curvature"),
        ("thickness", "Thickness"), ("position", "Position"), ("world_normal", "World-space normal"),
        ("id", "Object ID")]


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def python_console_exe():
    exe = sys.executable
    cand = os.path.join(os.path.dirname(exe), "python.exe")
    return cand if os.path.basename(exe).lower() == "pythonw.exe" and os.path.exists(cand) else exe


def detect_blender(current):
    if current and os.path.isfile(current):
        return current
    pats = [r"C:\Program Files\Blender Foundation\*\blender.exe",
            r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe",
            r"?:\SteamLibrary\steamapps\common\Blender\blender.exe",
            r"?:\Program Files\Blender Foundation\*\blender.exe"]
    hits = [h for p in pats for h in glob.glob(p)]
    return sorted(hits)[-1] if hits else current


def detect_toolbag(current):
    if current and os.path.isfile(current):
        return current
    hits = glob.glob(r"C:\Program Files\Marmoset\Toolbag *\toolbag.exe") + \
        glob.glob(r"?:\Program Files\Marmoset\Toolbag *\toolbag.exe")
    return sorted(hits)[-1] if hits else current


def asset_name(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    s = "".join(c if c.isalnum() else "_" for c in stem).strip("_").lower()
    for suf in ("_highpoly", "_high", "_hp", "_hi"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return s or "asset"


def enable_file_drop(widget, callback):
    """Native Windows drag & drop of files onto a Tk window (WM_DROPFILES), no extra packages."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32, shell32 = ctypes.windll.user32, ctypes.windll.shell32
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallWindowProcW.restype = LRESULT
        user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        user32.SetWindowLongPtrW.restype = ctypes.c_void_p
        shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_wchar_p, wintypes.UINT]
        shell32.DragFinish.argtypes = [ctypes.c_void_p]
        shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        hwnd = widget.winfo_id()
        GWLP_WNDPROC, WM_DROPFILES = -4, 0x0233
        old = None

        def proc(h, msg, wp, lp):
            if msg == WM_DROPFILES:
                n = shell32.DragQueryFileW(wp, 0xFFFFFFFF, None, 0)
                files = []
                for i in range(n):
                    ln = shell32.DragQueryFileW(wp, i, None, 0) + 1
                    buf = ctypes.create_unicode_buffer(ln)
                    shell32.DragQueryFileW(wp, i, buf, ln)
                    files.append(buf.value)
                shell32.DragFinish(wp)
                widget.after(0, callback, files)
                return 0
            if old is None:
                return user32.DefWindowProcW(h, msg, wp, lp)
            return user32.CallWindowProcW(old, h, msg, wp, lp)

        new_proc = WNDPROC(proc)
        widget._hp2lp_dropproc = new_proc          # keep alive
        shell32.DragAcceptFiles(hwnd, True)
        old = user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(new_proc, ctypes.c_void_p))
        return True
    except Exception:
        return False


class App(tk.Tk):
    def __init__(self, initial_fbx=None):
        super().__init__()
        self.title("HP2LP - Highpoly to Game-Ready Lowpoly")
        self.geometry("900x760")
        self.minsize(760, 620)
        self.cfg = load_json(CONFIG, {})
        self.state_ = load_json(STATE, {})
        self.proc = None
        self.q = queue.Queue()
        self.out_auto = True
        self.last_out = None

        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Big.TButton", font=("Segoe UI", 11, "bold"), padding=8)
        style.configure("Head.TLabel", font=("Segoe UI", 10, "bold"))

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.run_tab = ttk.Frame(nb, padding=10)
        self.set_tab = ttk.Frame(nb, padding=10)
        nb.add(self.run_tab, text="  Run  ")
        nb.add(self.set_tab, text="  Settings  ")
        self.build_run_tab()
        self.build_settings_tab()

        self.drop_ok = enable_file_drop(self, self.on_drop)
        if initial_fbx:
            self.set_fbx(initial_fbx)
        self.after(100, self.poll)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.check_tools(show=False)

    # ------------------------------------------------------------------ UI
    def build_run_tab(self):
        f = self.run_tab
        f.columnconfigure(1, weight=1)
        ttk.Label(f, text="Highpoly mesh (.fbx)", style="Head.TLabel").grid(row=0, column=0, sticky="w")
        self.fbx = tk.StringVar()
        ttk.Entry(f, textvariable=self.fbx).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(f, text="Browse...", command=self.browse_fbx).grid(row=0, column=2)

        ttk.Label(f, text="Output folder", style="Head.TLabel").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.out = tk.StringVar()
        e = ttk.Entry(f, textvariable=self.out)
        e.grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 0))
        e.bind("<Key>", lambda ev: setattr(self, "out_auto", False))
        ttk.Button(f, text="Browse...", command=self.browse_out).grid(row=1, column=2, pady=(6, 0))
        self.hint = ttk.Label(f, text="Tip: drag an .fbx file onto this window.", foreground="#666")
        self.hint.grid(row=2, column=1, sticky="w", padx=6)

        opt = ttk.LabelFrame(f, text="Options", padding=8)
        opt.grid(row=3, column=0, columnspan=3, sticky="ew", pady=8)
        types = ["Auto (by size)"] + sorted(self.cfg.get("asset_types", {}).keys())
        self.type_ = tk.StringVar(value=self.state_.get("type", types[0]))
        self.tier = tk.StringVar(value=self.state_.get("tier", TIERS[1]))
        self.res = tk.StringVar(value=self.state_.get("res", "Auto"))
        ttk.Label(opt, text="Model kind").grid(row=3, column=0, sticky="w", pady=(8, 0))
        self.kind = tk.StringVar(value=self.state_.get("kind", KINDS[0]))
        ttk.Combobox(opt, textvariable=self.kind, values=KINDS, state="readonly", width=22).grid(
            row=3, column=1, padx=6, pady=(8, 0), sticky="w")
        ttk.Label(opt, text="Organic = sculpts/characters: quad retopo, mirror symmetry, smooth shading",
                  foreground="#666").grid(row=3, column=2, columnspan=4, sticky="w", pady=(8, 0))
        ttk.Label(opt, text="Asset type").grid(row=0, column=0, sticky="w")
        ttk.Combobox(opt, textvariable=self.type_, values=types, state="readonly", width=22).grid(row=0, column=1, padx=6, sticky="w")
        ttk.Label(opt, text="Quality tier").grid(row=0, column=2, sticky="w", padx=(12, 0))
        ttk.Combobox(opt, textvariable=self.tier, values=TIERS, state="readonly", width=16).grid(row=0, column=3, padx=6, sticky="w")
        ttk.Label(opt, text="Texture size").grid(row=0, column=4, sticky="w", padx=(12, 0))
        ttk.Combobox(opt, textvariable=self.res, values=RES, state="readonly", width=8).grid(row=0, column=5, padx=6, sticky="w")

        ttk.Label(opt, text="Triangle count").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.max_tris = tk.StringVar(value=self.state_.get("max_tris", ""))
        vcmd = (self.register(lambda v: v == "" or v.isdigit()), "%P")
        ttk.Entry(opt, textvariable=self.max_tris, width=10, validate="key", validatecommand=vcmd).grid(
            row=1, column=1, padx=6, pady=(8, 0), sticky="w")
        ttk.Label(opt, text="empty = automatic; a number = used as the target", foreground="#666").grid(row=1, column=2, sticky="w", pady=(8, 0))
        ttk.Label(opt, text="Scale correction").grid(row=1, column=3, sticky="w", padx=(12, 0), pady=(8, 0))
        self.scale = tk.StringVar(value=self.state_.get("scale", SCALES[0]))
        ttk.Combobox(opt, textvariable=self.scale, values=SCALES, state="readonly", width=22).grid(
            row=1, column=4, columnspan=2, padx=6, pady=(8, 0), sticky="w")

        ttk.Label(opt, text="UV shell gap").grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.uv_gap = tk.StringVar(value=self.state_.get("uv_gap", str(self.cfg.get("uv", {}).get("gap_uv", 0.001))))
        ttk.Entry(opt, textvariable=self.uv_gap, width=10).grid(row=2, column=1, padx=6, pady=(8, 0), sticky="w")
        ttk.Label(opt, text="fraction of the UV square (0.001 = 1px at 1024, 2px at 2048)",
                  foreground="#666").grid(row=2, column=2, columnspan=4, sticky="w", pady=(8, 0))

        ttk.Label(opt, text="Bake maps").grid(row=4, column=0, sticky="nw", pady=(8, 0))
        mf = ttk.Frame(opt)
        mf.grid(row=4, column=1, columnspan=5, sticky="w", pady=(8, 0))
        saved = self.state_.get("maps", self.cfg.get("bake", {}).get("maps", ["normal", "ao"]))
        self.map_vars = {}
        for i, (key, label) in enumerate(MAPS):
            v = tk.BooleanVar(value=key in saved)
            self.map_vars[key] = v
            ttk.Checkbutton(mf, text=label, variable=v).grid(row=i // 4, column=i % 4, sticky="w", padx=(0, 14))

        self.review = tk.BooleanVar(value=self.state_.get("review", False))
        self.preview = tk.BooleanVar(value=self.state_.get("preview", True))
        ttk.Checkbutton(opt, text="Review lowpoly in Blender before baking (edit, save, close Blender to continue)",
                        variable=self.review).grid(row=5, column=0, columnspan=6, sticky="w", pady=(8, 0))
        ttk.Checkbutton(opt, text="Open Marmoset Toolbag preview when the bake is done",
                        variable=self.preview).grid(row=6, column=0, columnspan=6, sticky="w")

        bar = ttk.Frame(f)
        bar.grid(row=4, column=0, columnspan=3, sticky="ew")
        bar.columnconfigure(2, weight=1)
        self.run_btn = ttk.Button(bar, text="Run", style="Big.TButton", command=self.start)
        self.run_btn.grid(row=0, column=0)
        self.stop_btn = ttk.Button(bar, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.grid(row=0, column=1, padx=6)
        self.stage = ttk.Label(bar, text="Ready.")
        self.stage.grid(row=0, column=2, sticky="w", padx=8)
        self.pb = ttk.Progressbar(f, mode="indeterminate")
        self.pb.grid(row=5, column=0, columnspan=3, sticky="ew", pady=6)

        self.log = ScrolledText(f, height=14, font=("Consolas", 9), wrap="word", state="disabled")
        self.log.grid(row=6, column=0, columnspan=3, sticky="nsew")
        self.log.tag_config("warn", foreground="#b25b00")
        self.log.tag_config("err", foreground="#c00000")
        self.log.tag_config("stage", foreground="#0050a0", font=("Consolas", 9, "bold"))
        f.rowconfigure(6, weight=1)

        res = ttk.LabelFrame(f, text="Result", padding=8)
        res.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        res.columnconfigure(0, weight=1)
        self.summary = ttk.Label(res, text="-", justify="left")
        self.summary.grid(row=0, column=0, sticky="w")
        bf = ttk.Frame(res)
        bf.grid(row=0, column=1, sticky="e")
        self.b_report = ttk.Button(bf, text="Open report", command=self.open_report, state="disabled")
        self.b_folder = ttk.Button(bf, text="Open output folder", command=self.open_folder, state="disabled")
        self.b_tb = ttk.Button(bf, text="Open in Toolbag", command=self.open_toolbag, state="disabled")
        self.b_blend = ttk.Button(bf, text="Open in Blender", command=self.open_blend, state="disabled")
        for i, b in enumerate((self.b_report, self.b_folder, self.b_tb, self.b_blend)):
            b.grid(row=0, column=i, padx=3)

    def build_settings_tab(self):
        f = self.set_tab
        f.columnconfigure(1, weight=1)
        self.blender = tk.StringVar(value=detect_blender(self.cfg.get("blender_path", "")))
        self.toolbag = tk.StringVar(value=detect_toolbag(self.cfg.get("toolbag_path", "")))
        for r, (label, var, ft) in enumerate([("Blender (blender.exe)", self.blender, "blender.exe"),
                                             ("Marmoset Toolbag (toolbag.exe)", self.toolbag, "toolbag.exe")]):
            ttk.Label(f, text=label, style="Head.TLabel").grid(row=r, column=0, sticky="w", pady=4)
            ttk.Entry(f, textvariable=var).grid(row=r, column=1, sticky="ew", padx=6)
            ttk.Button(f, text="Browse...", command=lambda v=var, n=ft: self.browse_exe(v, n)).grid(row=r, column=2)
        bf = ttk.Frame(f)
        bf.grid(row=2, column=1, sticky="w", padx=6, pady=8)
        ttk.Button(bf, text="Auto-detect", command=self.autodetect).grid(row=0, column=0)
        ttk.Button(bf, text="Save", command=self.save_settings).grid(row=0, column=1, padx=6)
        self.tool_status = ttk.Label(f, text="", justify="left")
        self.tool_status.grid(row=3, column=0, columnspan=3, sticky="w")
        ttk.Label(f, foreground="#666", justify="left", text=(
            "All thresholds (budgets, error limits, padding, cage margin, sharp angle...) live in config.json\n"
            f"next to this app:  {CONFIG}\n\n"
            "The pipeline runs its own background Blender - your open Blender scenes are never touched.")
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(16, 0))

    # ------------------------------------------------------------------ actions
    def set_fbx(self, path):
        self.fbx.set(os.path.abspath(path))
        if self.out_auto or not self.out.get():
            self.out.set(os.path.join(os.path.dirname(os.path.abspath(path)), asset_name(path) + "_lowpoly"))
            self.out_auto = True

    def on_drop(self, files):
        fbx = [p for p in files if p.lower().endswith(".fbx")]
        if fbx:
            self.set_fbx(fbx[0])
        else:
            messagebox.showwarning("HP2LP", "Drop an .fbx file.")

    def browse_fbx(self):
        p = filedialog.askopenfilename(title="Highpoly FBX", filetypes=[("FBX", "*.fbx")],
                                       initialdir=self.state_.get("last_dir") or os.path.expanduser("~"))
        if p:
            self.state_["last_dir"] = os.path.dirname(p)
            self.set_fbx(p)

    def browse_out(self):
        p = filedialog.askdirectory(title="Output folder")
        if p:
            self.out.set(os.path.abspath(p))
            self.out_auto = False

    def browse_exe(self, var, name):
        p = filedialog.askopenfilename(title=name, filetypes=[(name, name), ("Programs", "*.exe")])
        if p:
            var.set(os.path.abspath(p))

    def autodetect(self):
        self.blender.set(detect_blender(""))
        self.toolbag.set(detect_toolbag(""))
        self.check_tools(show=True)

    def save_settings(self):
        self.cfg["blender_path"] = self.blender.get().replace("\\", "/")
        self.cfg["toolbag_path"] = self.toolbag.get().replace("\\", "/")
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, indent=2)
        self.check_tools(show=True)

    def check_tools(self, show):
        ok_b, ok_t = os.path.isfile(self.blender.get()), os.path.isfile(self.toolbag.get())
        self.tool_status.config(text=f"Blender: {'found' if ok_b else 'NOT FOUND'}     Toolbag: {'found' if ok_t else 'NOT FOUND'}",
                                foreground="#207020" if ok_b and ok_t else "#c00000")
        if show and not (ok_b and ok_t):
            messagebox.showwarning("HP2LP", "Set the Blender and Toolbag paths in Settings.")
        return ok_b and ok_t

    def append(self, text, tag=None):
        self.log.config(state="normal")
        self.log.insert("end", text + "\n", tag)
        self.log.see("end")
        self.log.config(state="disabled")

    def start(self):
        fbx, out = self.fbx.get().strip(), self.out.get().strip()
        if not fbx or not os.path.isfile(fbx):
            messagebox.showerror("HP2LP", "Choose a highpoly .fbx file first.")
            return
        if not out:
            messagebox.showerror("HP2LP", "Choose an output folder.")
            return
        if not self.check_tools(show=True):
            return
        maps = [k for k, v in self.map_vars.items() if v.get()]
        if not maps:
            messagebox.showerror("HP2LP", "Select at least one bake map.")
            return
        # tool paths must be in config.json for run.py
        if self.cfg.get("blender_path") != self.blender.get().replace("\\", "/") or \
                self.cfg.get("toolbag_path") != self.toolbag.get().replace("\\", "/"):
            self.save_settings()

        cmd = [python_console_exe(), "-u", os.path.join(HERE, "run.py"), fbx, "--out", out,
               "--tier", self.tier.get()[0], "--maps", ",".join(maps)]
        if not self.type_.get().startswith("Auto"):
            cmd += ["--type", self.type_.get()]
        if self.res.get() != "Auto":
            cmd += ["--res", self.res.get()]
        mt = self.max_tris.get().strip()
        if mt:
            if int(mt) < 12:
                messagebox.showerror("HP2LP", "Triangle count must be at least 12 (or empty for automatic).")
                return
            cmd += ["--max-tris", mt]
        try:
            gap = float(self.uv_gap.get())
            assert 0 <= gap < 0.1
        except Exception:
            messagebox.showerror("HP2LP", "UV shell gap must be a number between 0 and 0.1 (e.g. 0.001).")
            return
        cmd += ["--uv-gap", repr(gap)]
        sc = self.scale.get().split()[0].lstrip("x")
        if sc not in ("1", "None"):
            cmd += ["--scale", sc]
        if self.kind.get().startswith("Organic"):
            cmd.append("--organic")
        if self.review.get():
            cmd.append("--review")
        if not self.preview.get():
            cmd.append("--no-preview")

        self.state_.update(type=self.type_.get(), tier=self.tier.get(), res=self.res.get(), maps=maps,
                           max_tris=self.max_tris.get().strip(), scale=self.scale.get(), uv_gap=self.uv_gap.get(), kind=self.kind.get(),
                           review=self.review.get(), preview=self.preview.get())
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(self.state_, f, indent=2)

        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")
        for b in (self.b_report, self.b_folder, self.b_tb, self.b_blend):
            b.config(state="disabled")
        self.summary.config(text="-")
        self.last_out = out
        self.run_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.stage.config(text="Starting...")
        self.pb.start(12)
        self.proc = subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        threading.Thread(target=self.reader, args=(self.proc,), daemon=True).start()

    def reader(self, proc):
        for line in proc.stdout:
            self.q.put(("line", line.rstrip("\n")))
        proc.wait()
        self.q.put(("done", proc.returncode))

    def poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "line":
                    tag = None
                    s = val.strip()
                    if s.startswith("=="):
                        tag = "stage"
                        self.stage.config(text=s.strip("= "))
                    elif s.startswith("!") or "WARNING" in s:
                        tag = "warn"
                    elif "Traceback" in s or "failed" in s.lower() or s.startswith("Error"):
                        tag = "err"
                    self.append(val, tag)
                else:
                    self.finish(val)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def finish(self, code):
        self.pb.stop()
        self.run_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.proc = None
        rep = os.path.join(self.last_out or "", "report.json")
        if code == 0 and os.path.exists(rep):
            r = load_json(rep, {})
            s1, tb = r.get("stage1", {}), r.get("toolbag", {})
            n_issue = len(r.get("unresolved", []))
            self.summary.config(text=(
                f"{s1.get('total_tris')} triangles  |  {s1.get('material_count')} material  |  "
                f"{tb.get('resolution')}px {', '.join(tb.get('files', {}))}\n"
                + ("No unresolved issues." if not n_issue else f"{n_issue} unresolved issue(s) - see report.")),
                foreground="#207020" if not n_issue else "#b25b00")
            self.stage.config(text="Done.")
            for b in (self.b_report, self.b_folder, self.b_tb, self.b_blend):
                b.config(state="normal")
        elif code == 0:
            self.stage.config(text="Finished, but no report was written.")
        else:
            self.stage.config(text=f"Failed (exit {code}) - see the log above.")
            self.summary.config(text="Failed - details in the log and in log.txt in the output folder.", foreground="#c00000")
            if self.last_out and os.path.isdir(self.last_out):
                self.b_folder.config(state="normal")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            subprocess.call(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], creationflags=NO_WINDOW)
            self.append("Stopped by user.", "err")

    def _find(self, pattern):
        hits = glob.glob(os.path.join(self.last_out or "", pattern))
        return hits[0] if hits else None

    def open_report(self):
        p = self._find("report.html") or self._find("report.md")
        if p:
            os.startfile(p)

    def open_folder(self):
        if self.last_out:
            os.startfile(self.last_out)

    def open_toolbag(self):
        p = self._find("*.tbscene")
        if p:
            subprocess.Popen([self.toolbag.get(), p])

    def open_blend(self):
        p = self._find("*.blend")
        if p:
            subprocess.Popen([self.blender.get(), p])

    def on_close(self):
        if self.proc and self.proc.poll() is None:
            if not messagebox.askyesno("HP2LP", "A run is in progress. Stop it and quit?"):
                return
            self.stop()
        self.destroy()


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    app = App(args[0] if args else None)
    if "--smoke" in sys.argv:          # self-test: build the window, then close
        app.after(1500, app.destroy)
    if "--autorun" in sys.argv:        # self-test: run immediately, close when done
        def auto():
            app.start()
            def wait():
                if app.proc is None and str(app.run_btn["state"]) == "normal":
                    with open(os.path.join(HERE, "_autorun_result.txt"), "w") as f:
                        f.write(app.stage.cget("text") + "\n" + str(app.summary.cget("text")))
                    app.destroy()
                else:
                    app.after(500, wait)
            app.after(1000, wait)
        app.after(500, auto)
    app.mainloop()
