import ctypes
from ctypes.wintypes import DWORD, RECT
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import keyboard

APP_VERSION = "9.0.2"
# Where the update files live (must end with /). It holds script.py and version.json.
UPDATE_BASE_URL = "https://raw.githubusercontent.com/Siamislam0098/ginger-launcher/refs/heads/main/"
TARGET_EXE = "ginger-2025.exe"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPT_PATH = os.path.abspath(__file__)
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
ACCOUNTS_FILE = os.path.join(BASE_DIR, "accounts.json")
LAYOUT_FILE = os.path.join(BASE_DIR, "layout.json")
LOG_FILE = os.path.join(BASE_DIR, "launcher.log")

ROLES = ["Labeler", "Checker", "Judger"]
ROLE_COLORS = {
    "Labeler": "#22c55e",
    "Checker": "#a855f7",
    "Judger": "#3b82f6",
}

MIN_COOLDOWN = 1.0
MAX_COOLDOWN = 10.0
DEFAULT_COOLDOWN = 4.0

# Popup window titles (lowercase) that the launcher answers with Yes.
# If a new popup blocks the launcher, add its title here.
POPUP_TITLES = ("warning", "task lost")

# Seconds to wait before acting again on a popup that is still open
RETRY_AFTER = 8
# Minimum seconds without progress before giving up on an account
MIN_WAIT = 90

logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
SW_RESTORE = 9
BM_CLICK = 0x00F5
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
VK_RETURN = 0x0D
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


# ================= FILE HELPERS =================

def load_json(filepath, default):
    if not os.path.exists(filepath):
        return default
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logging.error(f"Failed to read {os.path.basename(filepath)}: {e}")
        return default


def save_json(filepath, data):
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        logging.error(f"Failed to save {os.path.basename(filepath)}: {e}")


def clamp_cooldown(value):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return DEFAULT_COOLDOWN
    return max(MIN_COOLDOWN, min(MAX_COOLDOWN, round(num * 2) / 2.0))


def find_ginger_exe(folder_path):
    if not folder_path:
        return None

    clean_path = os.path.normpath(folder_path.strip().strip('"'))

    if os.path.isfile(clean_path) and os.path.basename(clean_path).lower() == TARGET_EXE.lower():
        return clean_path

    if not os.path.isdir(clean_path):
        return None

    direct_match = os.path.join(clean_path, TARGET_EXE)
    if os.path.isfile(direct_match):
        return direct_match

    base_depth = clean_path.rstrip(os.sep).count(os.sep)
    for root, dirs, files in os.walk(clean_path):
        current_depth = root.rstrip(os.sep).count(os.sep) - base_depth
        if current_depth > 2:
            dirs[:] = []
            continue
        for fname in files:
            if fname.lower() == TARGET_EXE.lower():
                return os.path.join(root, fname)

    return None


# ================= CLOUD UPDATER =================

def parse_version(text):
    return tuple(int(x) for x in str(text).strip().lstrip("v").split("."))


def fetch(url, timeout=8):
    if not url.startswith("https://"):
        raise ValueError("Update address must start with https://")
    req = urllib.request.Request(f"{url}?t={int(time.time())}", headers={"User-Agent": "GingerLauncher"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()


def check_for_update():
    """Return the update info if a newer version is online, otherwise None. Never raises."""
    if not UPDATE_BASE_URL or "YOUR_" in UPDATE_BASE_URL:
        return None
    try:
        info = json.loads(fetch(UPDATE_BASE_URL + "version.json").decode("utf-8"))
        if parse_version(info["version"]) > parse_version(APP_VERSION):
            return info
    except Exception as e:
        logging.info(f"Update check skipped: {e}")
    return None


def install_update(info):
    """Download the new script, check it, keep a backup of the old one, then replace it."""
    data = fetch(UPDATE_BASE_URL + "script.py", timeout=30).replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest().lower() != str(info["sha256"]).lower():
        raise ValueError("The download is damaged (checksum does not match).")
    text = data.decode("utf-8")
    compile(text, "script.py", "exec")  # must be valid Python
    if f'APP_VERSION = "{info["version"]}"' not in text:
        raise ValueError("The downloaded file does not match the announced version.")
    new_path = SCRIPT_PATH + ".new"
    with open(new_path, "wb") as f:
        f.write(data)
    shutil.copy2(SCRIPT_PATH, SCRIPT_PATH + ".bak")
    os.replace(new_path, SCRIPT_PATH)
    logging.info(f"Updated {APP_VERSION} -> {info['version']} (old copy saved as script.py.bak)")


# ================= LAUNCHER GUI =================

def _rounded_points(x1, y1, x2, y2, r):
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


def _mix(c1, c2, t=0.5):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def _icon_pixels(size=64):
    """Orange rounded square with a 'play' triangle. None = transparent pixel."""
    r = size * 0.22
    x1, y1, x2, y2, x3, y3 = size * .38, size * .27, size * .38, size * .73, size * .74, size * .5

    def in_round(x, y):
        cx = min(max(x, r), size - r)
        cy = min(max(y, r), size - r)
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

    def in_tri(x, y):
        d1 = (x - x2) * (y1 - y2) - (x1 - x2) * (y - y2)
        d2 = (x - x3) * (y2 - y3) - (x2 - x3) * (y - y3)
        d3 = (x - x1) * (y3 - y1) - (x3 - x1) * (y - y1)
        return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))

    rows = []
    for j in range(size):
        row = []
        for i in range(size):
            x, y = i + 0.5, j + 0.5
            row.append(None if not in_round(x, y) else ("#1A1004" if in_tri(x, y) else "#FF8A1F"))
        rows.append(row)
    return rows


class RoundedButton(tk.Canvas):
    def __init__(self, parent, text, command, width, height, fill, hover, fg, parent_bg,
                 font, radius=10, border=None):
        super().__init__(parent, width=width, height=height, bg=parent_bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._bw, self._bh, self._br = width, height, radius
        self._fill, self._hover, self._fg = fill, hover, fg
        self._font, self._border, self._text, self._cmd = font, border, text, command
        self._pbg = parent_bg
        self._draw(self._fill)
        self.bind("<Enter>", lambda e: self._draw(self._hover))
        self.bind("<Leave>", lambda e: self._draw(self._fill))
        self.bind("<Button-1>", lambda e: self._cmd())

    def _draw(self, fill):
        self.delete("all")
        self.create_polygon(
            _rounded_points(1, 1, self._bw - 1, self._bh - 1, self._br),
            smooth=True, fill=fill, outline=self._border or _mix(fill, self._pbg),
        )
        self.create_text(self._bw // 2, self._bh // 2, text=self._text, fill=self._fg, font=self._font)

    def set_text(self, text):
        self._text = text
        self._draw(self._fill)


class Check(tk.Canvas):
    def __init__(self, parent, checked, command, bg, accent, inner, border, size=18):
        super().__init__(parent, width=size, height=size, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._s, self._cmd = size, command
        self._accent, self._inner, self._border = accent, inner, border
        self.checked = bool(checked)
        self._draw()
        self.bind("<Button-1>", lambda e: self.toggle())

    def _draw(self):
        s = self._s
        self.delete("all")
        pts = _rounded_points(1, 1, s - 1, s - 1, 4)
        if self.checked:
            self.create_polygon(pts, smooth=True, fill=self._accent, outline=self._accent)
            self.create_line(5, 9.5, 8, 12.5, 13, 6, fill="#1A1004", width=2,
                             capstyle="round", joinstyle="round")
        else:
            self.create_polygon(pts, smooth=True, fill=self._inner, outline=self._border)

    def set(self, value):
        self.checked = bool(value)
        self._draw()

    def toggle(self):
        self.set(not self.checked)
        self._cmd(self.checked)


class Slider(tk.Canvas):
    def __init__(self, parent, lo, hi, step, value, on_change, on_release, width, bg,
                 track, fill, thumb):
        super().__init__(parent, width=width, height=30, bg=bg, highlightthickness=0,
                         bd=0, cursor="hand2")
        self._lo, self._hi, self._step = lo, hi, step
        self._bw, self._pad = width, 10
        self._on_change, self._on_release = on_change, on_release
        self._track, self._fill, self._thumb, self.value = track, fill, thumb, value
        self._draw()
        self.bind("<Button-1>", self._drag)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", lambda e: self._on_release())

    def _x(self, v):
        span = self._bw - 2 * self._pad
        return self._pad + span * (v - self._lo) / (self._hi - self._lo)

    def _drag(self, event):
        span = self._bw - 2 * self._pad
        ratio = min(1.0, max(0.0, (event.x - self._pad) / span))
        raw = self._lo + ratio * (self._hi - self._lo)
        self.value = round(raw / self._step) * self._step
        self._draw()
        self._on_change(self.value)

    def _draw(self):
        self.delete("all")
        y, x = 15, self._x(self.value)
        self.create_line(self._pad, y, self._bw - self._pad, y, fill=self._track, width=5, capstyle="round")
        self.create_line(self._pad, y, x, y, fill=self._fill, width=5, capstyle="round")
        self.create_oval(x - 9, y - 9, x + 9, y + 9, fill=self._thumb, outline=self._fill, width=3)


class LauncherGUI:
    BG = "#0B0D12"
    CARD = "#12151C"
    CARD_ALT = "#0E1117"
    HOVER = "#191D27"
    BORDER = "#232936"
    TEXT = "#E8EAF0"
    MUTED = "#7B8394"
    ACCENT = "#FF8A1F"
    ACCENT_HOVER = "#FFA040"
    DANGER = "#EF4444"

    W, H, PAD = 480, 700, 24
    MAX_LIST = 300
    INNER = 432

    F_TITLE = ("Segoe UI Semibold", 18)
    F_BODY = ("Segoe UI", 10)
    F_SMALL = ("Segoe UI", 9)
    F_SEMI = ("Segoe UI Semibold", 10)
    F_LABEL = ("Segoe UI Semibold", 8)
    F_MONO = ("Consolas", 10)

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Ginger Launcher")
        x = max(0, (self.root.winfo_screenwidth() - self.W) // 2)
        y = max(10, (self.root.winfo_screenheight() - self.H) // 2 - 20)
        self.root.geometry(f"{self.W}x{self.H}+{x}+{y}")
        self.root.resizable(False, False)
        self.root.configure(bg=self.BG)

        self.launch_payload = None
        self.restart_requested = False
        self.config = load_json(CONFIG_FILE, {
            "ginger_folder": "",
            "cooldown_seconds": DEFAULT_COOLDOWN,
            "window_timeout_seconds": 35,
            "collapsed_roles": [],
        })
        raw_accounts = load_json(ACCOUNTS_FILE, [])
        self.accounts = []
        for acc in raw_accounts:
            role = acc.get("role", "Labeler")
            if role not in ROLES:
                role = "Labeler"
            self.accounts.append({
                "id": acc["id"],
                "password": acc["password"],
                "role": role,
                "enabled": bool(acc.get("enabled", True)),
            })

        self.collapsed_roles = set(
            r for r in self.config.get("collapsed_roles", []) if r in ROLES
        )
        self.header_checks = {}
        self.row_checks = {}
        self._role_menu = None

        initial_cd = clamp_cooldown(
            self.config.get("cooldown_seconds", self.config.get("delay_min_seconds", DEFAULT_COOLDOWN))
        )
        self.cooldown_var = tk.DoubleVar(value=initial_cd)

        self._setup_styles()
        self._make_icon()
        self._build_ui()
        self._render_accounts()
        self._fit_window(recenter=True)
        self._bring_to_front()
        for ms in (60, 300, 800):
            self.root.after(ms, self._dark_titlebar)
        self._start_update_check()

    # ---------- window polish ----------

    def _setup_styles(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.layout("Dark.Vertical.TScrollbar", [
            ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
                ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})
        ])
        style.configure("Dark.Vertical.TScrollbar", background=self.BORDER, troughcolor=self.CARD,
                        bordercolor=self.CARD, lightcolor=self.BORDER, darkcolor=self.BORDER,
                        gripcount=0, width=6)
        style.map("Dark.Vertical.TScrollbar", background=[("active", self.MUTED)])

    def _dark_titlebar(self):
        try:
            self.root.update_idletasks()
            hwnd = user32.GetParent(self.root.winfo_id())
            dwm = ctypes.windll.dwmapi

            def set_attr(attr, value):
                v = ctypes.c_int(value)
                return dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

            if set_attr(20, 1) != 0:       # dark mode (Windows 10 older builds use 19)
                set_attr(19, 1)
            set_attr(35, 0x00120D0B)       # title bar color = window background (Windows 11)
            set_attr(36, 0x00F0EAE8)       # title text color
            set_attr(34, 0x00362923)       # window border color
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x37)   # force the title bar to repaint
        except Exception:
            pass

    def _make_icon(self):
        try:
            size = 64
            img = tk.PhotoImage(width=size, height=size)
            for j, row in enumerate(_icon_pixels(size)):
                img.put("{" + " ".join(c or "#000000" for c in row) + "}", to=(0, j))
                for i, c in enumerate(row):
                    if c is None:
                        img.transparency_set(i, j, True)
            self.root.iconphoto(True, img)
            self._icon = img
        except Exception:
            logging.exception("Could not create window icon")

    def _fit_window(self, recenter=False):
        """Size the window to its content so no account row is ever cut off."""
        try:
            self.root.update_idletasks()
            content = self.list_frame.winfo_reqheight() + 6
            fixed = self.root.winfo_reqheight() - int(float(self.canvas.cget("height")))
            room = self.root.winfo_screenheight() - 110 - fixed
            self.canvas.config(height=max(110, min(content, self.MAX_LIST, room)))
            self.root.update_idletasks()
            h = self.root.winfo_reqheight()
            if recenter:
                x = max(0, (self.root.winfo_screenwidth() - self.W) // 2)
                y = max(10, (self.root.winfo_screenheight() - h) // 2 - 20)
                self.root.geometry(f"{self.W}x{h}+{x}+{y}")
            else:
                self.root.geometry(f"{self.W}x{h}")
        except Exception:
            logging.exception("Could not fit window")

    def _bring_to_front(self):
        def raise_win():
            try:
                self.root.deiconify()
                self.root.lift()
                self.root.attributes("-topmost", True)
                self.root.after(200, lambda: self.root.attributes("-topmost", False))
                self.root.focus_force()
            except Exception:
                pass

        self.root.after(50, raise_win)

    # ---------- small builders ----------

    def _card(self, parent):
        return tk.Frame(parent, bg=self.CARD, highlightthickness=1,
                        highlightbackground=self.BORDER, highlightcolor=self.BORDER)

    def _section(self, parent, text, top, side="top"):
        tk.Label(parent, text=text.upper(), bg=self.BG, fg=self.MUTED,
                 font=self.F_LABEL).pack(anchor="w", pady=(top, 6), side=side)

    def _make_entry(self, parent, var, placeholder, is_password):
        wrap = tk.Frame(parent, bg=self.CARD_ALT, highlightthickness=1,
                        highlightbackground=self.BORDER, highlightcolor=self.ACCENT)
        entry = tk.Entry(wrap, textvariable=var, bg=self.CARD_ALT, fg=self.TEXT,
                         insertbackground=self.TEXT, relief="flat", bd=0,
                         font=self.F_BODY, width=9)
        entry.pack(fill="x", padx=10, pady=7)
        self._placeholder(entry, placeholder, is_password)
        entry.bind("<FocusIn>", lambda e: wrap.config(highlightbackground=self.ACCENT), add="+")
        entry.bind("<FocusOut>", lambda e: wrap.config(highlightbackground=self.BORDER), add="+")
        return wrap, entry

    def _placeholder(self, entry, text, is_password=False):
        def show():
            entry.delete(0, "end")
            entry.insert(0, text)
            entry.config(fg=self.MUTED, show="")

        def on_in(_):
            if entry.get() == text and entry.cget("fg") == self.MUTED:
                entry.delete(0, "end")
                entry.config(fg=self.TEXT, show="*" if is_password else "")

        def on_out(_):
            if not entry.get():
                show()

        show()
        entry.bind("<FocusIn>", on_in, add="+")
        entry.bind("<FocusOut>", on_out, add="+")
        entry.reset_placeholder = show

    def _short_path(self, path):
        return path if len(path) <= 40 else "…" + path[-39:]

    # ---------- layout ----------

    def _build_ui(self):
        outer = tk.Frame(self.root, bg=self.BG)
        outer.pack(fill="both", expand=True, padx=self.PAD, pady=(20, 20))
        self._outer = outer

        # Header
        head = tk.Frame(outer, bg=self.BG)
        head.pack(fill="x")
        self._head = head
        left = tk.Frame(head, bg=self.BG)
        left.pack(side="left")
        tk.Label(left, text="Ginger Launcher", bg=self.BG, fg=self.TEXT,
                 font=self.F_TITLE).pack(anchor="w")
        tk.Label(left, text="Open all your accounts in one click", bg=self.BG,
                 fg=self.MUTED, font=self.F_SMALL).pack(anchor="w")
        self.pill = tk.Label(head, text="0 selected", bg=self.CARD, fg=self.ACCENT,
                             font=self.F_SEMI, padx=12, pady=5, highlightthickness=1,
                             highlightbackground=self.BORDER)
        self.pill.pack(side="right", pady=(4, 0))

        # Folder
        self._section(outer, "Ginger folder", 18)
        folder_card = self._card(outer)
        folder_card.pack(fill="x")
        row = tk.Frame(folder_card, bg=self.CARD)
        row.pack(fill="x", padx=14, pady=10)
        self.folder_var = tk.StringVar(value=self.config.get("ginger_folder", ""))
        self.folder_lbl = tk.Label(row, text="", bg=self.CARD, fg=self.TEXT,
                                   font=self.F_BODY, anchor="w")
        self.folder_lbl.pack(side="left", fill="x", expand=True)
        RoundedButton(row, "Browse", self._browse_folder, 84, 32, self.HOVER, self.BORDER,
                      self.TEXT, self.CARD, self.F_SEMI, radius=6,
                      border=self.BORDER).pack(side="right")
        self.folder_var.trace_add("write", lambda *_: self._refresh_folder_label())
        self._refresh_folder_label()

        # Launch
        self.launch_btn = RoundedButton(outer, "Launch accounts", self._on_launch, self.INNER, 46,
                                        self.ACCENT, self.ACCENT_HOVER, "#1A1004", self.BG,
                                        ("Segoe UI Semibold", 11), radius=8)
        self.launch_btn.pack(side="bottom", pady=(18, 0))

        # Cooldown
        cd_card = self._card(outer)
        cd_card.pack(fill="x", side="bottom")
        self._section(outer, "Launch cooldown", 16, "bottom")
        top = tk.Frame(cd_card, bg=self.CARD)
        top.pack(fill="x", padx=14, pady=(12, 0))
        tk.Label(top, text="Pause between accounts", bg=self.CARD, fg=self.MUTED,
                 font=self.F_BODY).pack(side="left")
        self.cooldown_lbl = tk.Label(top, text=f"{self.cooldown_var.get():.1f}s", bg=self.CARD,
                                     fg=self.ACCENT, font=("Consolas", 11, "bold"))
        self.cooldown_lbl.pack(side="right")
        Slider(cd_card, MIN_COOLDOWN, MAX_COOLDOWN, 0.5, self.cooldown_var.get(),
               self._on_cooldown_change, self._save_state, 402, self.CARD,
               self.BORDER, self.ACCENT, "#FFFFFF").pack(padx=14, pady=(4, 12))

        # Add account
        add_card = self._card(outer)
        add_card.pack(fill="x", side="bottom")
        self._section(outer, "Add account", 16, "bottom")
        add_row = tk.Frame(add_card, bg=self.CARD)
        add_row.pack(fill="x", padx=12, pady=12)
        self.new_id_var = tk.StringVar()
        self.new_pw_var = tk.StringVar()
        self.new_role_var = tk.StringVar(value=ROLES[0])
        id_wrap, self.id_entry = self._make_entry(add_row, self.new_id_var, "User ID", False)
        id_wrap.pack(side="left", fill="x", expand=True)
        pw_wrap, self.pw_entry = self._make_entry(add_row, self.new_pw_var, "Password", True)
        pw_wrap.pack(side="left", fill="x", expand=True, padx=8)
        self.role_btn = RoundedButton(add_row, f"{ROLES[0]}  ▾", self._open_role_menu, 98, 34,
                                      self.CARD_ALT, self.HOVER, self.TEXT, self.CARD,
                                      self.F_BODY, radius=6, border=self.BORDER)
        self.role_btn.pack(side="left", padx=(0, 8))
        RoundedButton(add_row, "Add", self._add_account, 56, 34, self.ACCENT, self.ACCENT_HOVER,
                      "#1A1004", self.CARD, self.F_SEMI, radius=6).pack(side="left")

        # Accounts list
        self._section(outer, "Accounts", 16)
        list_card = self._card(outer)
        list_card.pack(fill="both", expand=True)
        list_card.grid_rowconfigure(0, weight=1)
        list_card.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(list_card, bg=self.CARD, highlightthickness=0, bd=0, height=100)
        self.scrollbar = ttk.Scrollbar(list_card, orient="vertical", command=self.canvas.yview,
                                       style="Dark.Vertical.TScrollbar")
        self.list_frame = tk.Frame(self.canvas, bg=self.CARD)
        self._list_win = self.canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self.list_frame.bind("<Configure>",
                             lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>",
                         lambda e: self.canvas.itemconfig(self._list_win, width=e.width))
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._on_wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    # ---------- cloud update ----------

    def _start_update_check(self):
        self._update_result = {"done": False, "info": None}

        def work():
            self._update_result["info"] = check_for_update()
            self._update_result["done"] = True

        threading.Thread(target=work, daemon=True).start()
        self.root.after(400, self._poll_update)

    def _poll_update(self):
        if not self._update_result["done"]:
            self.root.after(400, self._poll_update)
        elif self._update_result["info"]:
            self._show_update_banner(self._update_result["info"])

    def _show_update_banner(self, info):
        self._update_info = info
        bar = tk.Frame(self._outer, bg=self.CARD, highlightthickness=1,
                       highlightbackground=self.ACCENT)
        bar.pack(fill="x", pady=(14, 0), after=self._head)
        left = tk.Frame(bar, bg=self.CARD)
        left.pack(side="left", fill="x", expand=True, padx=14, pady=10)
        tk.Label(left, text=f"Update available: v{info['version']}", bg=self.CARD, fg=self.TEXT,
                 font=self.F_SEMI, anchor="w").pack(anchor="w")
        if info.get("notes"):
            tk.Label(left, text=info["notes"], bg=self.CARD, fg=self.MUTED, font=self.F_SMALL,
                     anchor="w", justify="left", wraplength=260).pack(anchor="w")
        self._upd_btn = RoundedButton(bar, "Update", self._apply_update, 84, 32, self.ACCENT,
                                      self.ACCENT_HOVER, "#1A1004", self.CARD, self.F_SEMI, radius=6)
        self._upd_btn.pack(side="right", padx=12)
        self._fit_window()

    def _apply_update(self):
        self._upd_btn.set_text("Updating…")
        self.root.update_idletasks()
        try:
            install_update(self._update_info)
        except Exception as e:
            logging.exception("Update failed")
            messagebox.showerror("Update failed",
                                 f"Could not update:\n{e}\n\nYour current version was not changed.")
            self._upd_btn.set_text("Update")
            return
        self.restart_requested = True
        self.root.destroy()

    # ---------- scrolling ----------

    def _on_scroll(self, lo, hi):
        self.scrollbar.set(lo, hi)
        if float(lo) <= 0.0 and float(hi) >= 1.0:
            self.scrollbar.grid_remove()
        else:
            self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 2), pady=2)

    def _on_wheel(self, event):
        lo, hi = self.canvas.yview()
        if lo <= 0.0 and hi >= 1.0:
            return
        self.canvas.yview_scroll(int(-event.delta / 120), "units")

    # ---------- actions ----------

    def _refresh_folder_label(self):
        path = self.folder_var.get().strip()
        if path:
            self.folder_lbl.config(text=self._short_path(path), fg=self.TEXT)
        else:
            self.folder_lbl.config(text="Choose your Ginger folder…", fg=self.MUTED)

    def _refresh_summary(self):
        n = sum(1 for a in self.accounts if a.get("enabled"))
        self.pill.config(text=f"{n} selected")
        if n == 0:
            self.launch_btn.set_text("Launch accounts")
        else:
            self.launch_btn.set_text(f"Launch {n} account{'s' if n != 1 else ''}")

    def _on_cooldown_change(self, value):
        snapped = clamp_cooldown(value)
        self.cooldown_var.set(snapped)
        self.cooldown_lbl.config(text=f"{snapped:.1f}s")

    def _open_role_menu(self):
        if self._role_menu is None:
            menu = tk.Menu(
                self.root, tearoff=0, bg=self.CARD, fg=self.TEXT,
                activebackground=self.ACCENT, activeforeground="#1A1004",
                bd=0, relief="flat", font=self.F_BODY
            )
            for r in ROLES:
                menu.add_command(label=f"  {r}  ", command=lambda chosen=r: self._select_role(chosen))
            self._role_menu = menu
        x = self.role_btn.winfo_rootx()
        y = self.role_btn.winfo_rooty() + self.role_btn.winfo_height() + 4
        self._role_menu.tk_popup(x, y)

    def _select_role(self, role):
        self.new_role_var.set(role)
        self.role_btn.set_text(f"{role}  ▾")

    def _browse_folder(self):
        selected = filedialog.askdirectory(title="Select Ginger 2025 Folder")
        if selected:
            self.folder_var.set(selected)
            self._save_state()

    def _toggle_role_collapse(self, role):
        if role in self.collapsed_roles:
            self.collapsed_roles.remove(role)
        else:
            self.collapsed_roles.add(role)
        self._save_state()
        self._render_accounts()

    def _toggle_role_accounts(self, role, value):
        for acc in self.accounts:
            if acc["role"] == role:
                acc["enabled"] = bool(value)
        for idx, chk in self.row_checks.items():
            if self.accounts[idx]["role"] == role:
                chk.set(value)
        self._save_state()
        self._refresh_summary()

    def _on_account_toggle(self, idx, value):
        self.accounts[idx]["enabled"] = bool(value)
        role = self.accounts[idx]["role"]
        members = [a for a in self.accounts if a["role"] == role]
        if role in self.header_checks:
            self.header_checks[role].set(all(a["enabled"] for a in members))
        self._save_state()
        self._refresh_summary()

    # ---------- account list ----------

    def _render_accounts(self):
        for widget in self.list_frame.winfo_children():
            widget.destroy()
        self.header_checks.clear()
        self.row_checks.clear()

        if not self.accounts:
            tk.Label(self.list_frame, text="No accounts yet\nAdd your first one below.",
                     bg=self.CARD, fg=self.MUTED, font=self.F_BODY,
                     justify="center").pack(pady=40, padx=20)
            self._refresh_summary()
            self._fit_window()
            return

        for role in ROLES:
            items = [(i, a) for i, a in enumerate(self.accounts) if a["role"] == role]
            if items:
                self._render_role(role, items)
        self.canvas.yview_moveto(0)
        self._refresh_summary()
        self._fit_window()

    def _render_role(self, role, items):
        color = ROLE_COLORS.get(role, self.ACCENT)
        collapsed = role in self.collapsed_roles
        head = tk.Frame(self.list_frame, bg=self.CARD_ALT, cursor="hand2")
        head.pack(fill="x", padx=8, pady=(8, 2))

        chk = Check(head, all(a["enabled"] for _, a in items),
                    lambda v, r=role: self._toggle_role_accounts(r, v),
                    self.CARD_ALT, self.ACCENT, self.CARD, self.BORDER)
        chk.pack(side="left", padx=(12, 10), pady=9)
        self.header_checks[role] = chk

        dot = tk.Canvas(head, width=10, height=10, bg=self.CARD_ALT, highlightthickness=0)
        dot.create_oval(1, 1, 9, 9, fill=color, outline=color)
        dot.pack(side="left", padx=(0, 8))
        name = tk.Label(head, text=role, bg=self.CARD_ALT, fg=self.TEXT, font=self.F_SEMI)
        name.pack(side="left")
        count = tk.Label(head, text=str(len(items)), bg=self.CARD_ALT, fg=self.MUTED,
                         font=self.F_SMALL)
        count.pack(side="left", padx=8)
        arrow = tk.Label(head, text="▸" if collapsed else "▾", bg=self.CARD_ALT,
                         fg=self.MUTED, font=self.F_BODY)
        arrow.pack(side="right", padx=14)
        for w in (head, dot, name, count, arrow):
            w.bind("<Button-1>", lambda e, r=role: self._toggle_role_collapse(r))

        if not collapsed:
            for idx, acc in items:
                self._render_row(idx, acc)

    def _render_row(self, idx, acc):
        row = tk.Frame(self.list_frame, bg=self.CARD)
        row.pack(fill="x", padx=8, pady=1)
        chk = Check(row, acc["enabled"], lambda v, i=idx: self._on_account_toggle(i, v),
                    self.CARD, self.ACCENT, self.CARD_ALT, self.BORDER)
        chk.pack(side="left", padx=(26, 12), pady=8)
        self.row_checks[idx] = chk
        lbl = tk.Label(row, text=acc["id"], bg=self.CARD, fg=self.TEXT, font=self.F_MONO,
                       anchor="w", cursor="hand2")
        lbl.pack(side="left", fill="x", expand=True)
        lbl.bind("<Button-1>", lambda e, c=chk: c.toggle())
        rm = tk.Label(row, text="✕", bg=self.CARD, fg=self.MUTED, font=self.F_BODY,
                      cursor="hand2", padx=12)
        rm.pack(side="right")
        rm.bind("<Button-1>", lambda e, i=idx: self._remove_account(i))
        rm.bind("<Enter>", lambda e: rm.config(fg=self.DANGER), add="+")
        rm.bind("<Leave>", lambda e: rm.config(fg=self.MUTED), add="+")

        def tint(color):
            for w in (row, lbl, rm, chk):
                w.config(bg=color)

        for w in (row, lbl, rm):
            w.bind("<Enter>", lambda e: tint(self.HOVER), add="+")
            w.bind("<Leave>", lambda e: tint(self.CARD), add="+")

    # ---------- data ----------

    def _add_account(self):
        acc_id = self.new_id_var.get().strip()
        acc_pw = self.new_pw_var.get().strip()
        role = self.new_role_var.get().strip()
        if role not in ROLES:
            role = "Labeler"

        if not acc_id or acc_id == "User ID" or not acc_pw or acc_pw == "Password":
            messagebox.showwarning("Missing Info", "Enter both User ID and Password.")
            return

        if any(a["id"] == acc_id for a in self.accounts):
            messagebox.showwarning("Duplicate ID", f"Account {acc_id} is already in the list.")
            return

        self.collapsed_roles.discard(role)
        self.accounts.append({"id": acc_id, "password": acc_pw, "role": role, "enabled": True})
        self._save_state()
        self._render_accounts()
        self.id_entry.reset_placeholder()
        self.pw_entry.reset_placeholder()
        self.root.focus_set()

    def _remove_account(self, index):
        if 0 <= index < len(self.accounts):
            self.accounts.pop(index)
            self._save_state()
            self._render_accounts()

    def _save_state(self):
        self.config["ginger_folder"] = self.folder_var.get().strip()
        self.config["cooldown_seconds"] = clamp_cooldown(self.cooldown_var.get())
        self.config["collapsed_roles"] = sorted(self.collapsed_roles)
        save_json(CONFIG_FILE, self.config)
        save_json(ACCOUNTS_FILE, self.accounts)

    def _on_launch(self):
        self._save_state()
        folder = self.folder_var.get().strip()
        ginger_exe = find_ginger_exe(folder)

        if not ginger_exe:
            messagebox.showerror(
                "Ginger Not Found",
                f"Could not find {TARGET_EXE} inside:\n{folder or '(empty)'}\n\nSelect the correct Ginger folder."
            )
            return

        selected = [acc for acc in self.accounts if acc.get("enabled", False)]
        if not selected:
            messagebox.showwarning("No Accounts Selected", "Check at least one account to launch.")
            return

        self.launch_payload = {
            "ginger_exe": ginger_exe,
            "accounts": selected,
            "cooldown": clamp_cooldown(self.cooldown_var.get()),
            "timeout": int(self.config.get("window_timeout_seconds", 35)),
        }
        self.root.destroy()

    def run(self):
        self.root.mainloop()
        return self.launch_payload


# ================= WINDOW & PROCESS HELPERS =================

def get_window_title(hwnd):
    if not hwnd or not user32.IsWindow(hwnd):
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length == 0:
        return ""
    buff = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buff, length + 1)
    return buff.value


def get_window_full_text(hwnd):
    if not hwnd or not user32.IsWindow(hwnd):
        return ""
    parts = []
    title = get_window_title(hwnd)
    if title:
        parts.append(title)

    def child_cb(child_hwnd, _):
        txt = get_window_title(child_hwnd)
        if txt:
            parts.append(txt)
        return True

    user32.EnumChildWindows(hwnd, WNDENUMPROC(child_cb), 0)
    return " | ".join(parts)


def get_window_process_name(hwnd):
    if not hwnd or not user32.IsWindow(hwnd):
        return ""
    pid = DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not hproc:
        return ""
    try:
        size = DWORD(1024)
        buff = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(hproc, 0, buff, ctypes.byref(size)):
            return os.path.basename(buff.value).lower()
    finally:
        kernel32.CloseHandle(hproc)
    return ""


def get_window_rect(hwnd):
    rect = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return [rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top]


def is_ginger_process_window(hwnd):
    # Judge by the program that owns the window, never by its title
    return "ginger" in get_window_process_name(hwnd)


def ginger_windows():
    found = []

    def callback(hwnd, _):
        if user32.IsWindowVisible(hwnd) and is_ginger_process_window(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return found


def all_visible_windows():
    found = []

    def callback(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return found


def is_open(hwnd):
    return bool(user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd))


# ================= INPUT HELPERS =================

def has_focus(hwnd):
    return user32.GetForegroundWindow() == hwnd


def force_focus_window(hwnd, retries=5):
    """Returns True only if the window really is in front."""
    for _ in range(retries):
        if not hwnd or not user32.IsWindow(hwnd):
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.1)

        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)
        cur_tid = kernel32.GetCurrentThreadId()

        attached_fg = False
        attached_target = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if target_tid and target_tid != cur_tid:
                attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached_target:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)

        time.sleep(0.2)
        if has_focus(hwnd):
            return True
    return False


def send_key(hwnd, key):
    """Press a key only if the target window is in front."""
    if not has_focus(hwnd):
        return False
    keyboard.send(key)
    return True


def clear_and_type(hwnd, text):
    if not force_focus_window(hwnd):
        return False
    keyboard.send("ctrl+a")
    time.sleep(0.1)
    keyboard.send("backspace")
    time.sleep(0.1)
    if not has_focus(hwnd):
        return False
    keyboard.write(text, delay=0.03)
    time.sleep(0.15)
    return True


def press_named_button(hwnd, names):
    """Press a real Win32 button by name. Needs no mouse and no focus."""
    found = False

    def child_cb(child_hwnd, _):
        nonlocal found
        if get_window_title(child_hwnd).strip().lower() in names:
            user32.PostMessageW(child_hwnd, BM_CLICK, 0, 0)
            found = True
            return False
        return True

    user32.EnumChildWindows(hwnd, WNDENUMPROC(child_cb), 0)
    return found


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


# Total seconds spent waiting for the user to stop typing (so timeouts can be extended)
_idle_waited = [0.0]


def idle_seconds():
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 999.0
    return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def wait_until_idle(need=1.2, max_wait=90, watch=None):
    """Before using the real keyboard, wait until the user has paused for a moment.
    If 'watch' is given and that window closes meanwhile, stop waiting."""
    if idle_seconds() >= need:
        return True
    logging.info("Waiting for you to pause typing/mouse before using the keyboard...")
    start = time.time()
    while time.time() - start < max_wait:
        if watch is not None and not is_open(watch):
            break
        if idle_seconds() >= need:
            _idle_waited[0] += time.time() - start
            return True
        time.sleep(0.3)
    _idle_waited[0] += time.time() - start
    return False


def post_enter(hwnd):
    """Send an Enter key press straight to a window. Works without focus if the window allows it."""
    user32.PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0x001C0001)
    time.sleep(0.05)
    user32.PostMessageW(hwnd, WM_KEYUP, VK_RETURN, 0xC01C0001)


def close_popup(hwnd, button_names, label):
    """Try, in order: press the real button, send Enter straight to the window (a few
    times), and only then use the real keyboard after the user has paused.
    No mouse, never the space key."""
    if press_named_button(hwnd, button_names):
        time.sleep(0.5)
    for _ in range(3):
        if not is_open(hwnd):
            break
        post_enter(hwnd)
        time.sleep(0.8)
    if is_open(hwnd):
        wait_until_idle(watch=hwnd)
        if is_open(hwnd):
            if force_focus_window(hwnd):
                send_key(hwnd, "enter")
                time.sleep(0.5)
            else:
                logging.warning(f"{label}: could not bring window to front. Will retry.")
    logging.info(f"{label}: {'still open' if is_open(hwnd) else 'closed'}")


def clear_popups(account_id, seconds=4):
    """Close known popups that show up right after the main window opens."""
    end = time.time() + seconds
    while time.time() < end:
        for hwnd in ginger_windows():
            title = get_window_title(hwnd).strip().lower()
            if title in POPUP_TITLES:
                logging.info(f"[{account_id}] Popup '{title}': '{get_window_full_text(hwnd)}'")
                close_popup(hwnd, ("yes", "&yes", "ok", "&ok"), f"Popup '{title}'")
                end = time.time() + 2  # another one may follow
        time.sleep(0.4)


def type_login(hwnd, account_id, password):
    wait_until_idle(watch=hwnd)
    if not is_open(hwnd):
        return False
    if not clear_and_type(hwnd, account_id):
        return False
    if not send_key(hwnd, "tab"):
        return False
    time.sleep(0.15)
    if not clear_and_type(hwnd, password):
        return False
    return send_key(hwnd, "enter")


# ================= LOGIN FLOW =================

def launch_and_login(ginger_exe, account_id, password, timeout):
    """Watch Ginger's own windows and react to whatever is on screen."""
    old = set(ginger_windows())
    old_all = set(all_visible_windows())
    try:
        subprocess.Popen([ginger_exe], cwd=os.path.dirname(ginger_exe))
    except Exception as e:
        logging.error(f"Failed to launch Ginger: {e}")
        return None

    wait = max(timeout, MIN_WAIT)
    deadline = time.time() + wait
    last_try = {}
    logged_in = set()
    seen = set()
    last_progress = time.time()
    reported_idle = False

    while time.time() < deadline:
        if not reported_idle and time.time() - last_progress > 20:
            reported_idle = True
            others = sorted({get_window_process_name(h) for h in all_visible_windows()
                             if h not in old_all and not is_ginger_process_window(h)})
            logging.info(f"[{account_id}] Idle 20s. New windows from other programs: {others}")
        for hwnd in ginger_windows():
            if hwnd in old:
                continue
            title = get_window_title(hwnd).strip().lower()

            if (hwnd, title) not in seen:
                seen.add((hwnd, title))
                last_progress = time.time()
                reported_idle = False
                deadline = time.time() + wait  # something changed, so keep waiting
                logging.info(f"[{account_id}] Saw: '{title}' ({get_window_process_name(hwnd)})")

            if title.startswith("ginger-2025") and "user:" in title:
                logging.info(f"[{account_id}] Logged in.")
                clear_popups(account_id)
                return hwnd
            if "software update" in title:
                deadline = time.time() + wait  # still downloading
                continue
            if time.time() - last_try.get(hwnd, 0) < RETRY_AFTER:
                continue

            waited_before = _idle_waited[0]
            if title in POPUP_TITLES or "restart" in title:
                logging.info(f"[{account_id}] Popup text: '{get_window_full_text(hwnd)}'")
                close_popup(hwnd, ("yes", "&yes", "ok", "&ok"), "Update popup")
            elif title == "dialog":
                close_popup(hwnd, ("agree", "&agree", "accept", "&accept"), "Agreement")
            elif title.startswith("login") and hwnd not in logged_in:
                if type_login(hwnd, account_id, password):
                    logged_in.add(hwnd)
                    logging.info(f"[{account_id}] Submitted login.")
                else:
                    logging.warning(f"[{account_id}] Lost focus while typing. Will retry.")
            else:
                continue

            last_try[hwnd] = time.time()
            deadline += _idle_waited[0] - waited_before
        time.sleep(0.4)

    logging.error(f"[{account_id}] Timed out. Check the 'Saw:' lines above.")
    return None


# ================= LAYOUT =================

def apply_layout(windows):
    layout = load_json(LAYOUT_FILE, {})
    if not layout:
        logging.info("No layout.json found yet. Arrange windows to save layout.")
        return

    try:
        for _ in range(2):
            for i, hwnd in enumerate(windows):
                key = f"win_{i + 1}"
                if key in layout and user32.IsWindow(hwnd) and is_ginger_process_window(hwnd):
                    x, y, w, h = layout[key]
                    user32.ShowWindow(hwnd, SW_RESTORE)
                    user32.MoveWindow(hwnd, x, y, w, h, True)
            time.sleep(1.5)
        logging.info(f"Applied saved layout for {len(windows)} window(s).")
    except Exception as e:
        logging.error(f"Failed to apply layout: {e}")


def watch_and_save_layout(windows):
    saved_layout = load_json(LAYOUT_FILE, {})
    while True:
        alive = [hwnd for hwnd in windows if user32.IsWindow(hwnd)]
        if not alive:
            logging.info("All Ginger windows closed. Exiting.")
            break

        updated = dict(saved_layout)
        for i, hwnd in enumerate(windows):
            if user32.IsWindow(hwnd) and not user32.IsIconic(hwnd) and is_ginger_process_window(hwnd):
                updated[f"win_{i + 1}"] = get_window_rect(hwnd)

        if updated != saved_layout:
            save_json(LAYOUT_FILE, updated)
            saved_layout = updated

        time.sleep(2)


def main():
    logging.info(f"Starting Ginger Launcher v{APP_VERSION}...")
    try:
        gui = LauncherGUI()
        payload = gui.run()
    except Exception:
        logging.exception("The launcher window failed to start")
        try:
            user32.MessageBoxW(0, "The launcher crashed. Details are in launcher.log.", "Ginger Launcher", 0x10)
        except Exception:
            pass
        raise

    if gui.restart_requested:
        logging.info("Restarting after update...")
        subprocess.Popen([sys.executable, SCRIPT_PATH], cwd=BASE_DIR)
        sys.exit(0)

    if not payload:
        sys.exit(0)

    logging.info(f"Launching {len(payload['accounts'])} selected account(s)...")
    opened_windows = []

    for index, acc in enumerate(payload["accounts"]):
        if index > 0:
            pause = payload["cooldown"]
            logging.info(f"Waiting {pause:.1f}s before opening next window...")
            time.sleep(pause)

        win = launch_and_login(
            payload["ginger_exe"],
            acc["id"],
            acc["password"],
            payload["timeout"],
        )
        if win:
            opened_windows.append(win)

    if opened_windows:
        time.sleep(1.5)
        apply_layout(opened_windows)
        watch_and_save_layout(opened_windows)
    else:
        logging.warning("No Ginger windows were captured.")


if __name__ == "__main__":
    main()