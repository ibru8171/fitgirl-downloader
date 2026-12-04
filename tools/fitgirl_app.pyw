"""
FitGirl Downloader - one window that downloads, extracts and cleans up.

DOWNLOADING uses exactly the same process as the Fistgirl FDM add-on in this repo:
  * paste link  -> parser.js logic: fetch the paste JSON, decrypt it with the same
                   decryption API, pick fuckingfast.co links with the same regex / filters,
                   same file names (getFileNameFromUrl) and game title (extractGameTitle)
  * single link -> msparser.js logic (fuckingfast.co page links)
  * direct link -> runs the repo's own add-on/get_ff_link.py, like FDM's launchPythonScript
  * the direct link is then downloaded (FDM's job in the add-on; done here, resumable)

ADDED on top: after all downloads finish, each game is extracted one by one with 7-Zip
and its archives are permanently deleted (kept if 7-Zip reports an error).
"""

import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import requests

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS_DIR)
import fitgirl_autoextract as fx  # noqa: E402  (shared archive-set / 7-Zip helpers)

APP = "FitGirl Downloader"
CONF_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "FitGirlDL")
SETTINGS_FILE = os.path.join(CONF_DIR, "settings.json")
QUEUE_FILE = os.path.join(CONF_DIR, "queue.json")
LOG_FILE = os.path.join(CONF_DIR, "app.log")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")
TMP_EXT = ".fgpart"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
MAX_ATTEMPTS = 8

# The add-on's own files (this app lives in <repo>/tools, the add-on in <repo>/add-on)
ADDON_DIR = os.path.join(os.path.dirname(TOOLS_DIR), "add-on")
GET_FF_LINK = os.path.join(ADDON_DIR, "get_ff_link.py")

DONE_STATES = ("Downloaded", "Extracted")


# =========================================================================== add-on logic (ported 1:1)
# parser.js / msparser.js from the Fistgirl add-on, translated to Python.

DECRYPT_API = "https://privatebin-decrypt-api-kappa.vercel.app/api/decrypt"   # parser.js decryptPaste
PLAYLIST_LINK_RE = re.compile(r"https?://fuckingfast\.co/[^\s\"']+")          # parser.js parseContent
MAX_LINKS = 200                                                                 # parser.js validLinkCount


def is_paste_source(url):
    """parser.js isSupportedSource"""
    return re.match(r"^https://paste\.fitgirl-repacks\.site/\?", url) is not None


def is_ff_source(url):
    """msparser.js isSupportedSource"""
    return re.match(r"^https://(?:dl\.)?fuckingfast\.co/.+", url) is not None and "/dl/" not in url


def split_url(url):
    """parser.js splitUrl"""
    paste_id = key = None
    if "#" in url:
        key = url[url.index("#") + 1:]
    m1 = re.search(r"[?&]pasteid=([a-f0-9]+)", url)
    m2 = re.search(r"[?&]([a-f0-9]{16,32})", url)
    if m1:
        paste_id = m1.group(1)
    elif m2:
        paste_id = m2.group(1)
    return paste_id, key


def is_valid_url(url):
    """parser.js isValidUrl"""
    if not url or not re.match(r"^https?://", url):
        return False
    if not re.match(r"^https?://[^\s/$.?#].[^\s]*$", url):
        return False
    if not re.search(r"/fuckingfast\.co/", url) or re.search(r"/fuckingfast\.co/dl/", url):
        return False
    return True


def _clean_name(filename):
    try:
        filename = unquote(filename, errors="strict")        # decodeURIComponent
    except UnicodeDecodeError:
        pass
    filename = re.sub(r'[<>:"/\\|?*]', "_", filename)
    if not filename:
        return "download"
    return filename[:255]


def playlist_file_name(url):
    """parser.js getFileNameFromUrl"""
    return _clean_name(url[url.index("#") + 1:]) if "#" in url else "download"


def single_file_name(url):
    """msparser.js getFileNameFromUrl"""
    if "#" in url:
        return _clean_name(url[url.index("#") + 1:])
    m = re.search(r"/([^/?#]+)(?:\?|#|$)", url)
    return _clean_name(m.group(1)) if m else "download"


def extract_game_title(url):
    """parser.js extractGameTitle"""
    if not url or "#" not in url:
        return "FitGirl Download"
    filename = url[url.index("#") + 1:]
    filename = re.sub(r"_--_fitgirl-repacks\.site_--_.*$", "", filename)
    t = filename.replace("_", " ")
    t = re.sub(r"\s+v?\d+(\.\d+)*\s*$", "", t, count=1, flags=re.I)
    t = re.sub(r"\s+part\d+.*$", "", t, count=1, flags=re.I)
    t = re.sub(r"\s+\d+\s*$", "", t, count=1)
    t = t.strip()
    if t:
        return re.sub(r"\b\w", lambda m: m.group(0).upper(), t, flags=re.ASCII)
    return "FitGirl Download"


def decrypt_paste(session, json_data, key):
    """parser.js decryptPaste - same payload to the same decryption API."""
    data = json_data.get("adata")[0] if json_data.get("adata") else None
    cipher = json_data.get("ct") or ""
    if not data or not cipher:
        raise RuntimeError("Invalid paste data structure")
    payload = json.dumps({"key": key, "data": [data, "markdown", 0, 0], "cipherMessage": cipher})
    r = session.post(DECRYPT_API, data=payload, headers={"Content-Type": "application/json"}, timeout=60)
    body = r.json()
    if body.get("success") and body.get("decryptedText"):
        return body["decryptedText"]
    if body.get("error"):
        raise RuntimeError("API error: " + str(body["error"]))
    raise RuntimeError("API did not return decrypted text or success flag")


def parse_paste(session, url):
    """parser.js parse + parseContent -> (game_title, [(file_name, fuckingfast_link)])"""
    r = session.get(url, headers={"X-Requested-With": "JSONHttpRequest"}, timeout=30)
    try:
        json_data = r.json()
    except ValueError:
        raise RuntimeError("Invalid JSON from server")
    paste_id, key = split_url(url)
    if not paste_id or not key:
        raise RuntimeError("Invalid FitGirl paste URL (missing id or key).")
    plaintext = decrypt_paste(session, json_data, key)
    matches = PLAYLIST_LINK_RE.findall(plaintext)
    if not matches:
        raise RuntimeError("No links found in decrypted paste.")
    entries = []
    for link in matches:
        if len(entries) >= MAX_LINKS:
            break
        if is_valid_url(link):
            entries.append((playlist_file_name(link) or f"download_{len(entries) + 1}", link))
    if not entries:
        raise RuntimeError("No valid links found after filtering.")
    return extract_game_title(matches[0]), entries


def links_from_input(text, session):
    """Paste links go through parser.js logic, fuckingfast.co links through msparser.js logic."""
    title, out = None, []
    for token in text.split():
        if is_paste_source(token):
            t, entries = parse_paste(session, token)
            title = title or t
            out += entries
        elif is_ff_source(token):
            out.append((single_file_name(token), token))
            title = title or extract_game_title(token)
    # the same file listed twice would be written twice at once - keep the first
    seen, unique = set(), []
    for name, link in out:
        if name.lower() not in seen:
            seen.add(name.lower())
            unique.append((name, link))
    return title or "FitGirl Download", unique


def folder_name(title):
    return re.sub(r'[<>:"/\\|?*]', "_", title).strip(" .") or "FitGirl Download"


# =========================================================================== file host

def python_console_exe():
    """FDM runs scripts with python.exe; under pythonw use the python.exe next to it."""
    exe = sys.executable
    alt = os.path.join(os.path.dirname(exe), "python.exe")
    return alt if os.path.basename(exe).lower() == "pythonw.exe" and os.path.isfile(alt) else exe


def resolve_direct(session, link):
    """msparser.js extractFuckingFastDirectLink: run the add-on's get_ff_link.py <url>."""
    if not os.path.isfile(GET_FF_LINK):
        raise RuntimeError(f"add-on script not found: {GET_FF_LINK}")
    p = subprocess.run([python_console_exe(), GET_FF_LINK, link], capture_output=True, text=True,
                       timeout=120, cwd=ADDON_DIR, creationflags=NO_WINDOW)
    out = (p.stdout or "").strip()
    if p.returncode == 0 and out:
        return out
    err = (p.stderr or out or "").strip().splitlines()
    raise RuntimeError("get_ff_link.py failed" + (": " + err[-1] if err else ""))


def new_session():
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.5"})
    return s


# =========================================================================== model

class Item:
    def __init__(self, game, name, link, selected=True):
        self.game, self.name, self.link, self.selected = game, name, link, selected
        self.size = 0
        self.done = 0
        self.status = "Queued"
        self.speed = 0.0
        self._last = (0, time.time())
        self.iid = None

    @property
    def path(self):
        return os.path.join(self.game.folder, self.name)

    def refresh_from_disk(self):
        if self.status == "Extracted":
            return
        if os.path.isfile(self.path):
            self.status, self.done = "Downloaded", os.path.getsize(self.path)
            self.size = self.size or self.done
        elif os.path.isfile(self.path + TMP_EXT):
            self.done = os.path.getsize(self.path + TMP_EXT)
            self.status = "Partial"
        elif self.status not in ("Queued",):
            self.status, self.done = "Queued", 0


class Game:
    def __init__(self, title, folder):
        self.title, self.folder = title, folder
        self.items = []
        self.iid = None
        self.note = ""


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit not in ("B",) else f"{int(n)} B"
        n /= 1024.0


def hms(sec):
    sec = int(sec)
    return f"{sec // 3600:d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def bar(frac, width=12):
    frac = max(0.0, min(1.0, frac))
    full = int(round(frac * width))
    return "█" * full + "░" * (width - full) + f" {frac * 100:5.1f}%"


# =========================================================================== app

class App:
    BG, PANEL, FG, MUTED, ACCENT, OK, BAD = "#17181c", "#22242a", "#e8e8ea", "#9a9ca5", "#ff7a2f", "#4ade80", "#f87171"

    def __init__(self, root):
        self.root = root
        self.games = []
        self.logq = queue.Queue()
        self.running = False
        self.stop_ev = threading.Event()
        self.pause_ev = threading.Event()
        self.proc = None
        self.extract_pct = 0.0
        self.extract_label = ""
        self.lock = threading.Lock()
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96.0)   # Windows display zoom

        os.makedirs(CONF_DIR, exist_ok=True)
        st = self._load_json(SETTINGS_FILE, {})
        self.v_dest = tk.StringVar(value=st.get("dest", os.path.join(os.path.expanduser("~"), "Downloads", "FitGirl")))
        self.v_par = tk.IntVar(value=st.get("parallel", 3))
        self.v_extract = tk.BooleanVar(value=st.get("extract", True))
        self.v_delete = tk.BooleanVar(value=st.get("delete", True))
        self.v_replace = tk.BooleanVar(value=st.get("replace", True))

        self._style()
        self._build()
        self._restore_queue()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(300, self.tick)
        seven = fx.find_7z(None)
        self.log(f"Ready. 7-Zip: {seven or 'NOT FOUND - install from https://www.7-zip.org/'}")

    # ------------------------------------------------------------------ UI
    def _style(self):
        r, s = self.root, ttk.Style()
        s.theme_use("clam")
        r.configure(bg=self.BG)
        base = ("Segoe UI", 10)
        s.configure(".", background=self.BG, foreground=self.FG, fieldbackground=self.PANEL,
                    bordercolor="#33363e", lightcolor=self.PANEL, darkcolor=self.PANEL, font=base)
        s.configure("Card.TFrame", background=self.PANEL)
        s.configure("Card.TLabel", background=self.PANEL, foreground=self.FG)
        s.configure("Muted.TLabel", background=self.PANEL, foreground=self.MUTED)
        s.configure("Title.TLabel", background=self.BG, foreground=self.FG, font=("Segoe UI Semibold", 18))
        s.configure("Sub.TLabel", background=self.BG, foreground=self.MUTED)
        s.configure("TButton", background="#30333b", foreground=self.FG, padding=(12, 6), borderwidth=0)
        s.map("TButton", background=[("active", "#3a3e48"), ("disabled", "#26282e")],
              foreground=[("disabled", "#666")])
        s.configure("Accent.TButton", background=self.ACCENT, foreground="#111", font=("Segoe UI Semibold", 10))
        s.map("Accent.TButton", background=[("active", "#ff9152"), ("disabled", "#5a3a28")])
        s.configure("TCheckbutton", background=self.PANEL, foreground=self.FG,
                    indicatorbackground="#1b1d22", indicatorforeground=self.ACCENT)
        s.map("TCheckbutton", background=[("active", self.PANEL)],
              indicatorbackground=[("selected", "#1b1d22")])
        s.configure("TEntry", fieldbackground="#1b1d22", foreground=self.FG, insertcolor=self.FG, padding=5)
        s.configure("TSpinbox", fieldbackground="#1b1d22", foreground=self.FG, arrowcolor=self.FG, padding=3)
        s.configure("Treeview", background="#1b1d22", fieldbackground="#1b1d22", foreground=self.FG,
                    rowheight=self.px(26), borderwidth=0)
        s.configure("Treeview.Heading", background="#2a2d34", foreground=self.MUTED, relief="flat",
                    font=("Segoe UI Semibold", 9))
        s.map("Treeview", background=[("selected", "#3a3021")], foreground=[("selected", self.FG)])
        s.configure("Horizontal.TProgressbar", troughcolor="#1b1d22", background=self.ACCENT,
                    bordercolor=self.PANEL, lightcolor=self.ACCENT, darkcolor=self.ACCENT, thickness=self.px(14))
        s.configure("X.Horizontal.TProgressbar", troughcolor="#1b1d22", background=self.OK,
                    bordercolor=self.PANEL, lightcolor=self.OK, darkcolor=self.OK, thickness=self.px(14))

    def _card(self, parent, **grid):
        f = ttk.Frame(parent, style="Card.TFrame", padding=12)
        f.grid(sticky="nsew", padx=14, pady=(0, 10), **grid)
        return f

    def _build(self):
        r = self.root
        r.title(APP)
        r.geometry(f"{self.px(1180)}x{self.px(800)}")
        r.minsize(self.px(940), self.px(640))
        r.columnconfigure(0, weight=1)
        r.rowconfigure(3, weight=1)

        head = ttk.Frame(r, padding=(14, 12, 14, 8))
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text=APP, style="Title.TLabel").pack(side="left")
        ttk.Label(head, text="   download  →  extract  →  delete archives", style="Sub.TLabel").pack(side="left", pady=(8, 0))

        # --- input card
        c = self._card(r, row=1, column=0)
        c.columnconfigure(0, weight=1)
        ttk.Label(c, text="Paste a FitGirl paste link (paste.fitgirl-repacks.site/?…#…) or fuckingfast.co links",
                  style="Muted.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        self.inp = tk.Text(c, height=3, bg="#1b1d22", fg=self.FG, insertbackground=self.FG, relief="flat",
                           font=("Consolas", 10), wrap="char", highlightthickness=1,
                           highlightbackground="#33363e", highlightcolor=self.ACCENT)
        self.inp.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        btns = ttk.Frame(c, style="Card.TFrame")
        btns.grid(row=1, column=1, sticky="ns", padx=(10, 0), pady=(6, 0))
        ttk.Button(btns, text="Paste", command=self.paste_clip).pack(fill="x")
        self.b_add = ttk.Button(btns, text="Add to queue", style="Accent.TButton", command=self.add_links)
        self.b_add.pack(fill="x", pady=(6, 0))
        ttk.Button(btns, text="+  New game…", command=self.new_game_dialog).pack(fill="x", pady=(6, 0))

        # --- options card
        o = self._card(r, row=2, column=0)
        o.columnconfigure(1, weight=1)
        ttk.Label(o, text="Save to", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Entry(o, textvariable=self.v_dest).grid(row=0, column=1, sticky="ew", padx=8)
        ttk.Button(o, text="Browse…", command=self.browse).grid(row=0, column=2)
        opts = ttk.Frame(o, style="Card.TFrame")
        opts.grid(row=1, column=0, columnspan=3, sticky="w", pady=(10, 0))
        ttk.Label(opts, text="Parallel downloads", style="Card.TLabel").pack(side="left")
        ttk.Spinbox(opts, from_=1, to=8, width=4, textvariable=self.v_par).pack(side="left", padx=(6, 22))
        ttk.Checkbutton(opts, text="Extract when downloads finish", variable=self.v_extract).pack(side="left")
        ttk.Checkbutton(opts, text="Permanently delete archives after a successful extract",
                        variable=self.v_delete).pack(side="left", padx=(22, 0))
        ttk.Checkbutton(opts, text="New game clears the old list", variable=self.v_replace,
                        command=self.save_settings).pack(side="left", padx=(22, 0))

        # --- queue card
        q = self._card(r, row=3, column=0)
        q.columnconfigure(0, weight=1)
        q.rowconfigure(0, weight=1)
        cols = ("sel", "name", "size", "progress", "speed", "status")
        self.tree = ttk.Treeview(q, columns=cols, show="headings", selectmode="extended")
        for col, text, w, anchor, stretch in (
                ("sel", "", 34, "center", False), ("name", "File", 420, "w", True),
                ("size", "Size", 90, "e", False), ("progress", "Progress", 215, "w", False),
                ("speed", "Speed", 95, "e", False), ("status", "Status", 230, "w", True)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=self.px(w), anchor=anchor, stretch=stretch)
        self.tree.tag_configure("game", font=("Segoe UI Semibold", 10), background="#262932")
        self.tree.tag_configure("off", foreground="#6b6e76")
        self.tree.tag_configure("err", foreground=self.BAD)
        self.tree.tag_configure("ok", foreground=self.OK)
        sb = ttk.Scrollbar(q, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<space>", lambda e: self.toggle(self.tree.selection()))
        self.tree.bind("<Delete>", lambda e: self.remove_selected())

        sel = ttk.Frame(q, style="Card.TFrame")
        sel.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        for text, cmd in (("Select all", lambda: self.set_all(True)), ("Select none", lambda: self.set_all(False)),
                          ("Skip optional files", self.main_only), ("Remove", self.remove_selected),
                          ("Open folder", self.open_folder), ("Clear list", self.clear_list)):
            ttk.Button(sel, text=text, command=cmd).pack(side="left", padx=(0, 6))
        self.sel_lbl = ttk.Label(sel, text="", style="Muted.TLabel")
        self.sel_lbl.pack(side="right")

        # --- progress + controls card
        p = self._card(r, row=4, column=0)
        p.columnconfigure(1, weight=1)
        ttk.Label(p, text="Download", style="Card.TLabel", width=9).grid(row=0, column=0, sticky="w")
        self.pb_dl = ttk.Progressbar(p, maximum=1000)
        self.pb_dl.grid(row=0, column=1, sticky="ew", padx=8)
        self.lbl_dl = ttk.Label(p, text="Idle", style="Muted.TLabel", width=46)
        self.lbl_dl.grid(row=0, column=2, sticky="w")
        ttk.Label(p, text="Extract", style="Card.TLabel", width=9).grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.pb_x = ttk.Progressbar(p, maximum=1000, style="X.Horizontal.TProgressbar")
        self.pb_x.grid(row=1, column=1, sticky="ew", padx=8, pady=(8, 0))
        self.lbl_x = ttk.Label(p, text="—", style="Muted.TLabel", width=46)
        self.lbl_x.grid(row=1, column=2, sticky="w", pady=(8, 0))

        ctl = ttk.Frame(p, style="Card.TFrame")
        ctl.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        self.b_start = ttk.Button(ctl, text="▶  Start", style="Accent.TButton", command=self.start)
        self.b_pause = ttk.Button(ctl, text="❚❚  Pause", command=self.toggle_pause, state="disabled")
        self.b_stop = ttk.Button(ctl, text="■  Stop", command=self.stop, state="disabled")
        self.b_local = ttk.Button(ctl, text="Extract local files…", command=self.extract_local)
        for b in (self.b_start, self.b_pause, self.b_stop):
            b.pack(side="left", padx=(0, 6))
        self.b_local.pack(side="right")

        # --- log
        lg = ttk.Frame(r, padding=(14, 0, 14, 12))
        lg.grid(row=5, column=0, sticky="ew")
        lg.columnconfigure(0, weight=1)
        self.logw = tk.Text(lg, height=7, bg="#121316", fg="#b9bcc6", relief="flat", font=("Consolas", 9),
                            state="disabled", highlightthickness=0, wrap="word")
        self.logw.grid(row=0, column=0, sticky="ew")

    # ------------------------------------------------------------------ helpers
    def px(self, n):
        return int(round(n * self.scale))

    @staticmethod
    def _load_json(path, default):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def save_settings(self):
        try:
            par = max(1, min(8, int(self.v_par.get())))
        except (tk.TclError, ValueError):
            par = 3
        data = {"dest": self.v_dest.get(), "parallel": par,
                "extract": self.v_extract.get(), "delete": self.v_delete.get(),
                "replace": self.v_replace.get()}
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    def save_queue(self):
        data = [{"title": g.title, "folder": g.folder,
                 "items": [{"name": i.name, "link": i.link, "selected": i.selected, "size": i.size,
                            "status": "Extracted" if i.status == "Extracted" else ""} for i in g.items]}
                for g in self.games]
        tmp = QUEUE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, QUEUE_FILE)

    def _restore_queue(self):
        for gd in self._load_json(QUEUE_FILE, []):
            g = Game(gd["title"], gd["folder"])
            for idd in gd["items"]:
                it = Item(g, idd["name"], idd["link"], idd.get("selected", True))
                it.size = idd.get("size", 0)
                if idd.get("status") == "Extracted":
                    it.status = "Extracted"
                it.refresh_from_disk()
                g.items.append(it)
            self.games.append(g)
            self._insert_game(g)
        if self.games:
            self.log(f"Restored {len(self.games)} game(s) from the last session. Click Start to resume.")

    def log(self, msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        self.logq.put(line)
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d ") + line + "\n")
        except OSError:
            pass

    def ui(self, fn, *a):
        """Run fn on the Tk thread."""
        self.root.after(0, lambda: fn(*a))

    # ------------------------------------------------------------------ queue tree
    def _insert_game(self, g):
        g.iid = self.tree.insert("", "end", values=("", g.title, "", "", "", ""), open=True, tags=("game",))
        for it in g.items:
            it.iid = self.tree.insert(g.iid, "end", values=("", "   " + it.name, "", "", "", ""))
        self.refresh_rows()

    def find(self, iid):
        for g in self.games:
            if g.iid == iid:
                return g, None
            for it in g.items:
                if it.iid == iid:
                    return g, it
        return None, None

    def on_click(self, e):
        if self.tree.identify_region(e.x, e.y) == "cell" and self.tree.identify_column(e.x) == "#1":
            row = self.tree.identify_row(e.y)
            if row:
                self.toggle([row])
                return "break"

    def toggle(self, iids):
        for iid in iids:
            g, it = self.find(iid)
            if it:
                it.selected = not it.selected
            elif g:
                new = not all(i.selected for i in g.items)
                for i in g.items:
                    i.selected = new
        self.refresh_rows()
        self.save_queue()

    def set_all(self, value):
        for g in self.games:
            for it in g.items:
                it.selected = value
        self.refresh_rows()
        self.save_queue()

    def main_only(self):
        for g in self.games:
            for it in g.items:
                if it.name.lower().startswith("fg-"):
                    it.selected = False
        self.refresh_rows()
        self.save_queue()

    def remove_selected(self):
        if self.running:
            messagebox.showinfo(APP, "Stop the queue before removing items.")
            return
        sel = self.tree.selection()
        if not sel:
            return
        for iid in sel:
            g, it = self.find(iid)
            if it and g in self.games:
                g.items.remove(it)
                self.tree.delete(iid)
            elif g and g in self.games:
                self.games.remove(g)
                self.tree.delete(g.iid)
        self.games = [g for g in self.games if g.items]
        self.refresh_rows()
        self.save_queue()

    def refresh_rows(self):
        total_sel = 0
        for g in self.games:
            gsize = gdone = 0
            nsel = 0
            states = []
            for it in g.items:
                speed = f"{human(it.speed)}/s" if it.status == "Downloading" and it.speed > 1 else ""
                prog = bar(it.done / it.size) if it.size else ("" if not it.done else human(it.done))
                if it.status in DONE_STATES:
                    prog = bar(1.0)
                tags = ()
                if not it.selected:
                    tags = ("off",)
                elif it.status.startswith("Error"):
                    tags = ("err",)
                elif it.status in DONE_STATES:
                    tags = ("ok",)
                self.tree.item(it.iid, values=("☑" if it.selected else "☐", "   " + it.name,
                                               human(it.size) if it.size else "", prog, speed, it.status),
                               tags=tags)
                if it.selected:
                    nsel += 1
                    gsize += it.size
                    gdone += it.size if it.status in DONE_STATES else it.done
                    states.append(it.status)
            total_sel += nsel
            nd = sum(1 for s in states if s in DONE_STATES)
            status = g.note or (f"{nd}/{nsel} files ready" if nsel else "nothing selected")
            mark = "☑" if nsel == len(g.items) else ("☐" if nsel == 0 else "◪")
            self.tree.item(g.iid, values=(mark, f"{g.title}   ({len(g.items)} files)",
                                          human(gsize) if gsize else "",
                                          bar(gdone / gsize, 9) if gsize else "", "", status))
        self.sel_lbl.configure(text=f"{total_sel} file(s) selected")

    # ------------------------------------------------------------------ actions
    def paste_clip(self):
        try:
            self.inp.insert("end", self.root.clipboard_get().strip() + "\n")
        except tk.TclError:
            pass

    def browse(self):
        d = filedialog.askdirectory(initialdir=self.v_dest.get() or os.path.expanduser("~"))
        if d:
            self.v_dest.set(os.path.normpath(d))
            self.save_settings()

    def open_folder(self):
        sel = self.tree.selection()
        g = self.find(sel[0])[0] if sel else (self.games[0] if self.games else None)
        path = g.folder if g and os.path.isdir(g.folder) else self.v_dest.get()
        if os.path.isdir(path):
            os.startfile(path)

    def new_game_dialog(self):
        """'New game' window: the game's link plus its own save folder."""
        d = tk.Toplevel(self.root)
        d.title("New game")
        d.configure(bg=self.PANEL)
        d.transient(self.root)
        d.resizable(True, False)
        f = ttk.Frame(d, style="Card.TFrame", padding=self.px(16))
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)

        ttk.Label(f, text="New game", style="Card.TLabel", font=("Segoe UI Semibold", 13)).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        ttk.Label(f, text="Game link", style="Card.TLabel").grid(row=1, column=0, sticky="nw", pady=(4, 0))
        txt = tk.Text(f, height=3, width=72, bg="#1b1d22", fg=self.FG, insertbackground=self.FG, relief="flat",
                      font=("Consolas", 10), wrap="char", highlightthickness=1,
                      highlightbackground="#33363e", highlightcolor=self.ACCENT)
        txt.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(8, 0))
        try:
            clip = self.root.clipboard_get().strip()
            if is_paste_source(clip) or is_ff_source(clip):
                txt.insert("1.0", clip)          # link already copied? pre-fill it
        except tk.TclError:
            pass
        ttk.Label(f, text="paste.fitgirl-repacks.site/?…#…  or  fuckingfast.co links",
                  style="Muted.TLabel").grid(row=2, column=1, columnspan=2, sticky="w", padx=(8, 0))

        ttk.Label(f, text="Save to", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=(14, 0))
        v_folder = tk.StringVar(value=self.v_dest.get())
        ttk.Entry(f, textvariable=v_folder).grid(row=3, column=1, sticky="ew", padx=8, pady=(14, 0))

        def browse():
            p = filedialog.askdirectory(parent=d, initialdir=v_folder.get() or os.path.expanduser("~"))
            if p:
                v_folder.set(os.path.normpath(p))
        ttk.Button(f, text="Browse…", command=browse).grid(row=3, column=2, pady=(14, 0))
        ttk.Label(f, text="The game gets its own sub-folder here:  <Save to>\\<Game Title>",
                  style="Muted.TLabel").grid(row=4, column=1, columnspan=2, sticky="w", padx=8)

        v_start = tk.BooleanVar(value=True)
        ttk.Checkbutton(f, text="Start downloading right away", variable=v_start).grid(
            row=5, column=1, columnspan=2, sticky="w", padx=8, pady=(12, 0))

        bf = ttk.Frame(f, style="Card.TFrame")
        bf.grid(row=6, column=0, columnspan=3, sticky="e", pady=(16, 0))

        def ok(_e=None):
            text = txt.get("1.0", "end").strip()
            folder = v_folder.get().strip()
            if not text:
                messagebox.showwarning(APP, "Paste the game's link first.", parent=d)
                return
            if not folder:
                messagebox.showwarning(APP, "Choose where to save the game.", parent=d)
                return
            d.destroy()
            self.add_links(text=text, dest=folder, start=v_start.get(), from_box=False)
        ttk.Button(bf, text="Cancel", command=d.destroy).pack(side="right")
        ttk.Button(bf, text="Add game", style="Accent.TButton", command=ok).pack(side="right", padx=(0, 8))
        d.bind("<Escape>", lambda e: d.destroy())
        d.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - d.winfo_width()) // 2
        y = self.root.winfo_rooty() + self.px(120)
        d.geometry(f"+{max(0, x)}+{max(0, y)}")
        d.grab_set()
        txt.focus_set()

    def add_links(self, text=None, dest=None, start=False, from_box=True):
        if text is None:
            text = self.inp.get("1.0", "end").strip()
        if not text:
            return
        dest = (dest or self.v_dest.get()).strip()
        if not dest:
            messagebox.showwarning(APP, "Choose a 'Save to' folder first.")
            return
        self.save_settings()
        self.b_add.configure(state="disabled", text="Reading…")
        self.log("Reading links…")

        def work():
            try:
                title, links = links_from_input(text, new_session())
            except Exception as e:  # noqa: BLE001
                self.log(f"Could not read the link: {e}")
                self.ui(self._added, None, None)
                return
            self.ui(self._added, links, dest, title, start, from_box)

        threading.Thread(target=work, daemon=True).start()

    def _when_idle(self, fn):
        """Run fn once the queue has fully stopped."""
        if self.running:
            self.root.after(300, lambda: self._when_idle(fn))
        else:
            fn()

    def discard_games(self, games):
        """Remove games from the list and delete their unfinished-download cache (*.fgpart).
        Finished archives and extracted games on disk are never touched."""
        for g in games:
            if g in self.games:
                self.games.remove(g)
            if g.iid and self.tree.exists(g.iid):
                self.tree.delete(g.iid)
            n = freed = 0
            for it in g.items:
                tmp = it.path + TMP_EXT
                if os.path.isfile(tmp):
                    try:
                        freed += os.path.getsize(tmp)
                        os.remove(tmp)
                        n += 1
                    except OSError as e:
                        self.log(f"  could not delete {os.path.basename(tmp)}: {e}")
            try:
                os.rmdir(g.folder)          # only if it is now empty
            except OSError:
                pass
            self.log(f"Removed '{g.title}' from the list"
                     + (f"; deleted {n} unfinished download(s), freed {human(freed)}." if n else "."))
        self.refresh_rows()
        self.save_queue()

    def unfinished_summary(self, games):
        lines = []
        for g in games:
            part = sum(os.path.getsize(it.path + TMP_EXT) for it in g.items
                       if os.path.isfile(it.path + TMP_EXT))
            if part:
                lines.append(f"  • {g.title}  ({human(part)} downloaded, in {g.folder})")
        return lines

    def clear_list(self):
        if not self.games:
            self.clear_log()
            return
        lines = self.unfinished_summary(self.games)
        msg = "Remove every game from the list and clear the cache?"
        if lines:
            msg += "\n\nUnfinished downloads will be deleted:\n" + "\n".join(lines)
        msg += "\n\nFinished downloads and extracted games stay on disk."
        if not messagebox.askyesno(APP, msg):
            return

        def go():
            self.discard_games(list(self.games))
            self.clear_log()
        if self.running:
            self.stop()
        self._when_idle(go)

    def clear_log(self):
        self.logw.configure(state="normal")
        self.logw.delete("1.0", "end")
        self.logw.configure(state="disabled")
        try:
            open(LOG_FILE, "w", encoding="utf-8").close()
        except OSError:
            pass

    def _added(self, links, dest, title=None, start=False, from_box=True, _replaced=False):
        self.b_add.configure(state="normal", text="Add to queue")
        if links is None:
            messagebox.showerror(APP, "Could not read that link. See the log at the bottom for details.")
            return
        if not links:
            self.log("No supported links found (paste.fitgirl-repacks.site or fuckingfast.co).")
            messagebox.showwarning(APP, "No paste.fitgirl-repacks.site or fuckingfast.co links were found.")
            return
        title = title or extract_game_title(links[0][1])
        folder = os.path.join(dest, folder_name(title))
        others = [x for x in self.games if os.path.normcase(x.folder) != os.path.normcase(folder)]
        if self.v_replace.get() and others and not _replaced:
            lines = self.unfinished_summary(others)
            if lines and not messagebox.askyesno(
                    APP, f"Start '{title}' and clear the old list?\n\nThese unfinished downloads will be "
                         "deleted:\n" + "\n".join(lines) + "\n\nYes = clear them and start the new game\n"
                         "No = keep them and add the new game to the list"):
                _replaced = True                     # keep the old games, just add this one
            else:
                def go():
                    self.discard_games(others)
                    self._added(links, dest, title, True, from_box, _replaced=True)
                if self.running:
                    self.log("Stopping the current queue to start the new game…")
                    self.stop()
                self._when_idle(go)
                return
        g = next((x for x in self.games if os.path.normcase(x.folder) == os.path.normcase(folder)), None)
        if g is None:
            g = Game(title, folder)
            self.games.append(g)
            g.iid = None
        known = {i.name for i in g.items}
        new = [Item(g, n, l) for n, l in links if n not in known]
        for it in new:
            it.refresh_from_disk()
        if g.iid is None:
            g.items = new
            self._insert_game(g)
        else:
            for it in new:
                g.items.append(it)
                it.iid = self.tree.insert(g.iid, "end", values=("", "   " + it.name, "", "", "", ""))
            self.refresh_rows()
        if from_box:
            self.inp.delete("1.0", "end")
        self.save_queue()
        self.log(f"Added '{title}': {len(new)} file(s) → {folder}")
        self.tree.selection_set(g.iid)
        self.tree.see(g.iid)
        if start:
            if self.running:
                self.log(f"'{title}' will download as part of the running queue.")
            else:
                self.start()

    # ------------------------------------------------------------------ engine
    def set_running(self, on):
        self.running = on
        self.b_start.configure(state="disabled" if on else "normal")
        self.b_pause.configure(state="normal" if on else "disabled", text="❚❚  Pause")
        self.b_stop.configure(state="normal" if on else "disabled")
        self.b_local.configure(state="disabled" if on else "normal")
        self.b_add.configure(state="normal")

    def start(self):
        if self.running:
            return
        if not any(it.selected for g in self.games for it in g.items):
            messagebox.showinfo(APP, "Add a link and tick at least one file first.")
            return
        self.save_settings()
        self.stop_ev.clear()
        self.pause_ev.clear()
        self.set_running(True)
        threading.Thread(target=self.run_queue, daemon=True).start()

    def toggle_pause(self):
        if self.pause_ev.is_set():
            self.pause_ev.clear()
            self.b_pause.configure(text="❚❚  Pause")
            self.log("Resumed.")
        else:
            self.pause_ev.set()
            self.b_pause.configure(text="▶  Resume")
            self.log("Paused (downloads will continue from where they stopped).")

    def stop(self):
        self.stop_ev.set()
        self.pause_ev.clear()
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        self.log("Stopping… (partial downloads are kept and resume next time)")

    def keep_awake(self, on):
        if os.name == "nt":
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))
            except Exception:  # noqa: BLE001
                pass

    def run_queue(self):
        self.keep_awake(True)
        try:
            par = max(1, min(8, int(self.v_par.get())))
        except (tk.TclError, ValueError):
            par = 3
        try:
            attempted = set()

            def pending():
                # games added while the queue runs are picked up here too
                return [it for g in list(self.games) for it in list(g.items)
                        if it.selected and it.status not in DONE_STATES and id(it) not in attempted]

            while True:
                todo = pending()
                while todo and not self.stop_ev.is_set():
                    attempted.update(id(it) for it in todo)
                    self.log(f"Downloading {len(todo)} file(s), {par} at a time…")
                    with ThreadPoolExecutor(max_workers=par) as ex:
                        list(ex.map(self.download, todo))
                    todo = pending()
                if self.stop_ev.is_set():
                    self.log("Stopped.")
                    return
                failed = [it for g in self.games for it in g.items
                          if it.selected and it.status.startswith("Error")]
                if failed:
                    self.log(f"{len(failed)} file(s) failed to download; their games will not be extracted. "
                             "Click Start to retry.")
                else:
                    self.log("All downloads finished.")
                if self.v_extract.get():
                    self.extract_games()
                if self.stop_ev.is_set() or not pending():
                    break
        except Exception as e:  # noqa: BLE001
            self.log(f"Unexpected error: {e}")
        finally:
            self.keep_awake(False)
            self.extract_label = ""
            self.ui(self.set_running, False)
            self.ui(self.save_queue)

    def _sleep(self, sec):
        end = time.time() + sec
        while time.time() < end and not self.stop_ev.is_set():
            time.sleep(0.25)

    def download(self, it):
        if self.stop_ev.is_set() or not it.selected:
            return
        os.makedirs(it.game.folder, exist_ok=True)
        final, tmp = it.path, it.path + TMP_EXT
        if os.path.isfile(final):
            it.status, it.done = "Downloaded", os.path.getsize(final)
            it.size = it.size or it.done
            return
        sess = new_session()
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if self.stop_ev.is_set():
                it.status = "Stopped"
                return
            try:
                it.status = "Getting link…" if attempt == 1 else f"Retry {attempt}/{MAX_ATTEMPTS}…"
                direct = resolve_direct(sess, it.link)
                have = os.path.getsize(tmp) if os.path.isfile(tmp) else 0
                hdrs = {"Referer": it.link}
                if have:
                    hdrs["Range"] = f"bytes={have}-"
                with sess.get(direct, headers=hdrs, stream=True, timeout=(30, 90)) as r:
                    if r.status_code == 416 and have:       # already have all bytes
                        os.replace(tmp, final)
                        it.status, it.done = "Downloaded", have
                        it.size = it.size or have
                        return
                    r.raise_for_status()
                    if have and r.status_code != 206:      # server ignored the range
                        have = 0
                    cr = r.headers.get("Content-Range", "")
                    if "/" in cr and cr.rsplit("/", 1)[1].isdigit():
                        it.size = int(cr.rsplit("/", 1)[1])
                    elif r.headers.get("Content-Length", "").isdigit():
                        it.size = int(r.headers["Content-Length"]) + have
                    it.done = have
                    it.status = "Downloading"
                    with open(tmp, "ab" if have else "wb") as f:
                        for chunk in r.iter_content(1 << 20):
                            if self.stop_ev.is_set():
                                it.status = "Stopped"
                                return
                            if self.pause_ev.is_set():
                                it.status = "Paused"
                                while self.pause_ev.is_set() and not self.stop_ev.is_set():
                                    time.sleep(0.25)
                                it.status = "Downloading"
                            if chunk:
                                f.write(chunk)
                                it.done += len(chunk)
                got = os.path.getsize(tmp)
                if it.size and got < it.size:
                    raise IOError(f"connection ended early ({human(got)} of {human(it.size)})")
                os.replace(tmp, final)
                it.size = it.size or got
                it.done = it.size
                it.status = "Downloaded"
                return
            except Exception as e:  # noqa: BLE001
                if self.stop_ev.is_set():
                    it.status = "Stopped"
                    return
                wait = min(60, 5 * attempt)
                self.log(f"{it.name}: {e} - retrying in {wait}s")
                it.status = f"Waiting to retry ({attempt}/{MAX_ATTEMPTS})"
                self._sleep(wait)
        it.status = "Error: download failed"
        self.log(f"{it.name}: gave up after {MAX_ATTEMPTS} attempts.")

    # ------------------------------------------------------------------ extraction
    def extract_games(self):
        seven = fx.find_7z(None)
        if not seven:
            self.log("7-Zip not found - cannot extract. Install it from https://www.7-zip.org/")
            return
        for g in list(self.games):
            if self.stop_ev.is_set():
                return
            chosen = [it for it in g.items if it.selected]
            if not chosen or all(it.status == "Extracted" for it in chosen):
                continue
            if any(it.status.startswith("Error") or it.status not in DONE_STATES for it in chosen):
                g.note = "Not extracted: some files missing / failed"
                self.log(f"Skipping extraction of '{g.title}': not every selected file is downloaded.")
                continue
            names = {it.name for it in chosen if it.status == "Downloaded"}
            sizes = {}
            for n in names:
                p = os.path.join(g.folder, n)
                if os.path.isfile(p):
                    sizes[p] = (os.path.getsize(p), 0)
            sets = fx.collect_sets(sizes, include_all=True)
            ok_all = True
            for s in sets:
                if self.stop_ev.is_set():
                    return
                ok = self.extract_set(seven, s, g.folder, f"{g.title}")
                ok_all &= ok
                if ok:
                    base_files = {os.path.basename(f) for f in s["files"]}
                    for it in g.items:
                        if it.name in base_files:
                            it.status = "Extracted"
                    self.ui(self.save_queue)
            g.note = "Extracted ✓" if ok_all else "Extraction failed - archives kept"

    def extract_set(self, seven, s, dest, label):
        name = s["base"]
        if s["missing"]:
            self.log(f"{name}: missing part(s) {fx.fmt_parts(s['missing'])} - cannot extract.")
            return False
        self.extract_label = f"Checking {label}…"
        done_in = fx.already_extracted(seven, s, [dest])
        if done_in:
            self.log(f"{name}: already extracted in {done_in}.")
        else:
            self.extract_pct = 0.0
            self.extract_label = f"{label}  ({len(s['files'])} part(s))"
            self.log(f"Extracting {name} ({len(s['files'])} part(s)) → {dest}")
            os.makedirs(dest, exist_ok=True)
            t0 = time.time()
            self.proc = subprocess.Popen([seven, "x", s["first"], f"-o{dest}", "-y", "-aoa",
                                          "-bsp1", "-bso0", "-bse1"],
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         creationflags=NO_WINDOW)
            tail = ""
            while True:
                chunk = self.proc.stdout.read1(4096)
                if not chunk:
                    break
                text = chunk.decode("utf-8", "replace")
                tail = (tail + text)[-3000:]
                pcts = re.findall(r"(\d{1,3})%", text)
                if pcts:
                    self.extract_pct = min(100, int(pcts[-1])) / 100.0
            rc = self.proc.wait()
            self.proc = None
            if self.stop_ev.is_set():
                self.log(f"{name}: extraction stopped - archives kept.")
                return False
            if rc != 0:
                errs = [ln.strip() for ln in tail.replace("\b", "").splitlines()
                        if "ERROR" in ln.upper() or "Wrong password" in ln or "CRC" in ln]
                self.log(f"{name}: extraction FAILED (7-Zip code {rc}) - archives kept. "
                         + (errs[-1] if errs else ""))
                return False
            self.extract_pct = 1.0
            self.log(f"{name}: extracted in {hms(time.time() - t0)}.")
        if self.v_delete.get():
            removed = 0
            for f in s["files"]:
                try:
                    os.remove(f)
                    removed += 1
                except OSError as e:
                    self.log(f"  could not delete {os.path.basename(f)}: {e}")
            self.log(f"{name}: permanently deleted {removed} archive file(s).")
        return True

    def extract_local(self):
        if self.running:
            return
        paths = filedialog.askopenfilenames(
            title="Select archives (any part of a game selects the whole set)",
            initialdir=self.v_dest.get() if os.path.isdir(self.v_dest.get()) else os.path.expanduser("~"),
            filetypes=[("Archives", "*.rar *.zip *.7z"), ("All files", "*.*")])
        if not paths:
            return
        seven = fx.find_7z(None)
        if not seven:
            messagebox.showerror(APP, "7-Zip not found. Install it from https://www.7-zip.org/")
            return
        chosen = {fx.norm(p) for p in paths}
        sets = []
        for folder in sorted({os.path.dirname(p) for p in paths}):
            for s in fx.collect_sets(fx.snapshot(folder, 1)[1], include_all=True):
                if any(fx.norm(f) in chosen for f in s["files"]):
                    sets.append(s)
        if not sets:
            messagebox.showinfo(APP, "No .rar / .zip / .7z archives in the selection.")
            return
        lines, plan = [], []
        for s in sets:
            dest = fx.destination(s, sets, None, {})
            if fx.already_extracted(seven, s, [dest, s["dir"]]):
                lines.append(f"• {s['base']}: already extracted → delete leftover archives")
                plan.append((s, s["dir"], True))
            elif s["missing"]:
                lines.append(f"• {s['base']}: SKIP - missing part(s) {fx.fmt_parts(s['missing'])}")
            else:
                lines.append(f"• {s['base']}: extract {len(s['files'])} part(s) → {dest}")
                plan.append((s, dest, False))
        if not plan:
            messagebox.showinfo(APP, "Nothing can be extracted:\n\n" + "\n".join(lines))
            return
        delete = self.v_delete.get()
        msg = "\n".join(lines) + ("\n\nArchives will be PERMANENTLY deleted after a successful extract."
                                  if delete else "\n\nArchives will be kept.")
        if not messagebox.askyesno(APP, msg + "\n\nContinue?"):
            return
        self.stop_ev.clear()
        self.set_running(True)
        self.b_pause.configure(state="disabled")

        def work():
            try:
                for s, dest, _ in plan:
                    if self.stop_ev.is_set():
                        break
                    self.extract_set(seven, s, dest, s["base"])
                self.log("Local extraction finished.")
            finally:
                self.extract_label = ""
                self.ui(self.set_running, False)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ periodic UI refresh
    def tick(self):
        now = time.time()
        total = done = speed = 0
        unknown = 0
        for g in self.games:
            for it in g.items:
                last_done, last_t = it._last
                dt = now - last_t
                if dt >= 0.9:
                    inst = max(0, it.done - last_done) / dt
                    it.speed = inst if it.speed == 0 else 0.6 * it.speed + 0.4 * inst
                    if it.status != "Downloading":
                        it.speed = 0
                    it._last = (it.done, now)
                if not it.selected:
                    continue
                speed += it.speed
                if it.size:
                    total += it.size
                    done += it.size if it.status in DONE_STATES else it.done
                elif it.status not in DONE_STATES:
                    unknown += 1
        self.refresh_rows()

        if total:
            self.pb_dl["value"] = 1000 * done / total
            txt = f"{human(done)} of {human(total)}" + (f" (+{unknown} not started)" if unknown else "")
            if speed > 1 and self.running:
                txt += f"  ·  {human(speed)}/s"
                if not unknown:
                    txt += f"  ·  ETA {hms((total - done) / speed)}"
            self.lbl_dl.configure(text=txt)
        else:
            self.pb_dl["value"] = 0
            self.lbl_dl.configure(text="Running…" if self.running else "Idle")
        if self.extract_label:
            self.pb_x["value"] = 1000 * self.extract_pct
            self.lbl_x.configure(text=f"{self.extract_label}  {self.extract_pct * 100:.0f}%")
        else:
            self.lbl_x.configure(text="—")
            if not self.running:
                self.pb_x["value"] = 0

        lines = []
        while not self.logq.empty():
            lines.append(self.logq.get_nowait())
        if lines:
            self.logw.configure(state="normal")
            self.logw.insert("end", "\n".join(lines) + "\n")
            self.logw.delete("1.0", "end-400l")
            self.logw.see("end")
            self.logw.configure(state="disabled")
        self.root.title(f"{APP} - {self.pb_dl['value'] / 10:.0f}%" if self.running and total else APP)
        self.root.after(500, self.tick)

    def on_close(self):
        if self.running and not messagebox.askyesno(
                APP, "Downloads/extraction are running.\n\nStop and exit? Partial downloads resume next time."):
            return
        self.stop()
        try:
            self.save_settings()
            self.save_queue()
        except OSError:
            pass
        self.root.destroy()


def main():
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FitGirlDL.App")
        except Exception:  # noqa: BLE001
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
