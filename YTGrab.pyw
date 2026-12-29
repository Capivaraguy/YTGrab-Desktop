r"""YTGrab Desktop: a small Tkinter front end for yt-dlp (Windows).

What it touches:
  Network    yt-dlp (YouTube; GitHub for its JavaScript solver and updates), title
             and thumbnail previews, a one-time FFmpeg download (checksum verified)
  Disk       %LOCALAPPDATA%\YTGrabDesktop (settings, history, tools) and your download folders
  Registry   HKCU\Software\Classes\ytgrabdesk (link handler for the browser button)
  Processes  yt-dlp, ffmpeg and taskkill, always with argument lists (no shell)
"""
import base64, hashlib, json, os, queue, re, subprocess, sys, threading, urllib.parse, urllib.request, zipfile
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

FROZEN = getattr(sys, "frozen", False)  # True inside the built .exe
ROOT = Path(sys.executable if FROZEN else __file__).resolve().parent
DATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "YTGrabDesktop"
# The .exe keeps its tools in the data folder; from source they sit next to the script
BIN = DATA / "bin" if FROZEN else ROOT / "bin"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
FFMPEG_URL = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip"
FFMPEG_SHA = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"


# ----- Input checks and formatting -----

def clean_url(text):
    """Return a YouTube link (also from a ytgrabdesk:// link), or an empty string."""
    text = (text or "").strip()
    if text.startswith("ytgrabdesk:"):
        text = urllib.parse.parse_qs(urllib.parse.urlparse(text).query).get("url", [""])[0]
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urllib.parse.urlparse(text)
        ok = parts.scheme in ("http", "https") and parts.hostname in HOSTS
    except ValueError:
        return ""
    return text if ok and not any(c.isspace() or c == "\\" for c in text) else ""


BROWSERS = {"Off": "", "Firefox": "firefox", "Chrome": "chrome", "Edge": "edge", "Brave": "brave",
            "Opera": "opera", "Vivaldi": "vivaldi", "Chromium": "chromium", "Whale": "whale",
            "Cookies file (any browser)": "file"}
FILE_HELP = ("1. Install a cookies.txt export extension you trust, such as \"Get cookies.txt LOCALLY\".\n"
             "2. Sign in to YouTube in a private window.\n"
             "3. Export the youtube.com cookies in Netscape format, then close that window.\n"
             "4. Choose that file below.\n\n"
             "Keep the file private: it gives access to your signed-in account.")
COOKIE_HELP = {
    "Off": "No cookies. Most public videos work this way.",
    "Firefox": "1. Sign in to YouTube in Firefox.\n2. Press Test, then Save.",
    "file": FILE_HELP,
    "other": ("1. Sign in to YouTube in this browser.\n2. Close the browser completely.\n3. Press Test.\n\n"
              "On Windows, this browser may block other apps from reading its cookies. "
              "If the test fails, pick \"Cookies file (any browser)\".")}


def cookie_args(source, path):
    code = BROWSERS.get(source, "")
    if code == "file":
        return ["--cookies", path] if path else []
    return ["--cookies-from-browser", code] if code else []


def cookie_problem(text):
    if any(x in text for x in ("DPAPI", "cookie database", "cookies database", "Netscape")):
        return "Couldn't read the cookies. Open Cookies and try the cookies file option."
    return ""


def parse_time(hours, minutes, seconds):
    """Total seconds from the three boxes; None if all are blank. Raises ValueError."""
    parts = [x.strip() for x in (hours, minutes, seconds)]
    if not any(parts):
        return None
    total = 0.0
    for part, pattern in zip(parts, (r"\d*", r"\d*", r"(\d+(\.\d+)?)?")):
        if not re.fullmatch(pattern, part):
            raise ValueError(part)
        total = total * 60 + float(part or 0)
    return total


def clock(seconds):
    hours, rest = divmod(int(seconds), 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


# ----- yt-dlp command -----

def build_command(job):
    playlist = job["kind"] == "playlist"
    name = "%(channel,uploader,artist|Unknown channel).60s - %(title).120s.%(ext)s"
    if playlist:
        name = "%(playlist_title,playlist|Playlist).50s - %(playlist_index)02d - " + name
    trim = job.get("trim")
    if trim:  # a separate name, so a trimmed copy never clashes with the full file
        start, end = trim
        tag = f"{start:g}s-" + ("end" if end is None else f"{end:g}s")
        name = name.replace(".%(ext)s", f" (trim {tag}).%(ext)s")
    # ejs:github lets yt-dlp fetch the script that solves YouTube's JavaScript challenges.
    # The T| P| F| D| prefixes mark the output lines that App.worker reads.
    cmd = [str(BIN / "yt-dlp.exe"), "--ffmpeg-location", str(BIN), "--remote-components", "ejs:github",
           "--encoding", "utf-8", "--windows-filenames", "--newline", "--progress",
           "--replace-in-metadata", "channel,uploader", " - Topic$", "",
           "--progress-template", "download:P|%(progress._percent_str)s",
           "--print", "before_dl:T|%(title)s", "--print", "after_move:F|%(filepath)s",
           "--sleep-requests", "1", "-o", str(Path(job["folder"]) / name)]
    if playlist:  # the pauses keep request rates low
        cmd += ["--yes-playlist", "--ignore-errors", "--playlist-items", job["items"],
                "--sleep-interval", "3", "--max-sleep-interval", "8",
                "--print", "after_move:D|%(playlist_index)d"]  # D| = finished item
    else:
        cmd += ["--no-playlist"]
    cmd += job["cookies"]
    if trim:
        cmd += ["--download-sections", f"*{start:g}-" + ("inf" if end is None else f"{end:g}"),
                "--force-keyframes-at-cuts"]
    if job["audio"]:
        cmd += ["-x", "--audio-format", "mp3", "--embed-metadata"]
    else:
        limit = "" if job["quality"] == "Best" else f"[height<={job['quality'][:-1]}]"
        cmd += ["-f", f"bv*{limit}+ba/b{limit}", "--merge-output-format", "mp4"]
    return cmd + ["--", job["url"]]


# ----- Look and storage -----

# Dracula palette; MUTED is lightened so small text stays readable
BG, PANEL, FIELD, TEXT, MUTED = "#282a36", "#21222c", "#44475a", "#f8f8f2", "#a5afd1"
PURPLE, PINK, GREEN, CYAN = "#bd93f9", "#ff79c6", "#50fa7b", "#8be9fd"
FOLDERS = {"video": "Videos", "audio": "Audio", "playlist": "Playlists"}


def load_json(name, default):
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(name, value):
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / name).write_text(json.dumps(value), encoding="utf-8")


def apply_theme(root):
    root.configure(bg=BG)
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=BG, foreground=TEXT, fieldbackground=FIELD, font=("Segoe UI", 10),
                 bordercolor=FIELD, lightcolor=BG, darkcolor=BG, troughcolor=PANEL, focuscolor=PINK,
                 selectbackground=PURPLE, selectforeground=BG, arrowcolor=TEXT)
    st.configure("TButton", background=FIELD, padding=(12, 5), borderwidth=0)
    st.map("TButton", background=[("active", "#6272a4")])
    st.configure("Go.TButton", background=GREEN, foreground=BG, font=("Segoe UI Semibold", 10))
    st.map("Go.TButton", background=[("active", "#8aff9f")])
    st.configure("Mode.Toolbutton", background=PANEL, foreground=MUTED, padding=(20, 9), anchor="center",
                 font=("Segoe UI Semibold", 11))
    st.map("Mode.Toolbutton", background=[("selected", PURPLE), ("active", FIELD)],
           foreground=[("selected", BG), ("active", TEXT)])
    for w in ("TCheckbutton", "TRadiobutton"):
        st.map(w, background=[("active", BG)], indicatorcolor=[("selected", PINK), ("!selected", FIELD)])
    st.configure("TEntry", insertcolor=TEXT, padding=6)
    st.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)])
    st.configure("Treeview", background=PANEL, fieldbackground=PANEL, rowheight=26, borderwidth=0)
    st.map("Treeview", background=[("selected", FIELD)])
    st.configure("Treeview.Heading", background=FIELD, foreground=PURPLE, borderwidth=0)
    st.configure("TScrollbar", background=FIELD, troughcolor=PANEL, borderwidth=0)
    st.configure("TNotebook", borderwidth=0)
    st.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(14, 5))
    st.map("TNotebook.Tab", background=[("selected", FIELD)], foreground=[("selected", PINK)])
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", PURPLE)
    root.option_add("*TCombobox*Listbox.selectForeground", BG)
    try:  # dark title bar on Windows 10/11
        import ctypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
    except (AttributeError, OSError):
        pass


def make_tree(parent, columns, height):
    box = ttk.Frame(parent)
    tree = ttk.Treeview(box, columns=[c[0] for c in columns], show="headings", height=height)
    for key, text, width in columns:
        tree.heading(key, text=text, anchor="w")
        tree.column(key, width=width, stretch=width > 100)
    scroll = ttk.Scrollbar(box, command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)
    return box, tree


def kill(proc):
    """Stop a yt-dlp process and, with /T, the ffmpeg it started."""
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], creationflags=NO_WINDOW)


class App:
    """The window. Background threads report back through queues that tick() reads."""

    def __init__(self, root):
        self.root, self.jobs, self.events = root, {}, queue.Queue()
        self.pending, self.current, self.last_clip = queue.Queue(), None, ""
        self.entries, self.checked, self.loaded, self.reading = [], set(), None, None
        self.preview_key, self.preview_timer, self.duration = None, None, None
        self.previews = queue.Queue()
        root.title("YTGrab Desktop")
        tall = root.winfo_screenheight() - 80
        root.geometry(f"780x{min(950, tall)}")
        root.minsize(700, min(760, tall))
        apply_theme(root)
        self.url, self.kind = tk.StringVar(), tk.StringVar(value="video")
        self.quality, self.form = tk.StringVar(value="Best"), tk.StringVar(value="video")
        self.status = tk.StringVar(value="Paste or copy a YouTube link.")
        saved = load_json("settings.json", {})
        self.cookie_source = saved.get("cookie_source", "Off")
        self.cookie_file = saved.get("cookie_file", "")
        base = Path.home() / "Downloads" / "YTGrab"
        self.folders = {k: tk.StringVar(value=saved.get(k, str(base / v))) for k, v in FOLDERS.items()}
        self.history = load_json("history.json", [])

        self.build_ui()
        self.url.trace_add("write", lambda *a: (self.forget_playlist(), self.schedule_preview()))
        self.show_files()
        self.refresh()
        threading.Thread(target=self.worker, daemon=True).start()
        self.tick()

    # ----- Window layout -----

    def build_ui(self):
        root = self.root
        main = ttk.Frame(root, padding=16)
        main.pack(fill="both", expand=True)
        header = ttk.Frame(main)
        header.pack(fill="x", pady=(0, 12))
        self.icon = tk.PhotoImage(data=ICON)
        root.iconphoto(True, self.icon)  # window and taskbar icon
        ttk.Label(header, image=self.icon).pack(side="left", padx=(0, 12))
        ttk.Label(header, text="YTGrab Desktop", foreground=PURPLE,
                  font=("Segoe UI Semibold", 20)).pack(side="left")
        modes = ttk.Frame(main)
        modes.pack(fill="x")
        for text, value in (("Single video", "video"), ("Single audio", "audio"), ("Playlist", "playlist")):
            ttk.Radiobutton(modes, text=text, value=value, variable=self.kind, style="Mode.Toolbutton",
                            command=self.refresh).pack(side="left", fill="x", expand=True, padx=(0, 3))

        row = ttk.Frame(main)
        row.pack(fill="x", pady=(14, 8))
        ttk.Entry(row, textvariable=self.url).pack(side="left", fill="x", expand=True)
        self.go = ttk.Button(row, style="Go.TButton", command=self.add)
        self.go.pack(side="left", padx=(8, 0))

        self.opts = opts = ttk.Frame(main)
        opts.pack(fill="x")
        self.form_box = ttk.Frame(opts)
        for text, value in (("Videos", "video"), ("Audio only", "audio")):
            ttk.Radiobutton(self.form_box, text=text, value=value, variable=self.form,
                            command=self.refresh).pack(side="left", padx=(0, 10))
        self.quality_box = ttk.Combobox(opts, textvariable=self.quality, state="readonly", width=7,
                                        values=["Best", "1080p", "720p", "480p"])
        self.cookie_button = ttk.Button(opts, command=self.cookie_setup)
        self.cookie_button.pack(side="right")
        self.show_cookie_source()

        self.trim_start = [tk.StringVar() for _ in range(3)]
        self.trim_end = [tk.StringVar() for _ in range(3)]
        self.trim_box = ttk.Frame(main)
        for col, text in enumerate(("Hour", "Minute", "Second"), 1):
            ttk.Label(self.trim_box, text=text, foreground=MUTED).grid(row=0, column=col)
        for row, (text, group) in enumerate((("Trim start", self.trim_start), ("Trim end", self.trim_end)), 1):
            ttk.Label(self.trim_box, text=text).grid(row=row, column=0, sticky="w", padx=(0, 8))
            for col, var in enumerate(group, 1):
                ttk.Entry(self.trim_box, textvariable=var, width=7, justify="center").grid(row=row, column=col, padx=3, pady=2)
        ttk.Label(self.trim_box, text="Leave blank for the whole thing", foreground=MUTED).grid(row=1, column=4, rowspan=2, padx=8)

        # preview card: thumbnail, title, channel, length
        self.preview = ttk.Frame(main)
        self.thumb = ttk.Label(self.preview)
        self.thumb.pack(side="left", padx=(0, 12))
        self.info = ttk.Label(self.preview, justify="left", wraplength=500)
        self.info.pack(side="left", anchor="w")

        self.picker = ttk.Frame(main)
        tools = ttk.Frame(self.picker)
        tools.pack(fill="x", pady=(0, 4))
        ttk.Button(tools, text="Select all", command=lambda: self.check_all(True)).pack(side="left")
        ttk.Button(tools, text="Select none", command=lambda: self.check_all(False)).pack(side="left", padx=6)
        self.count = ttk.Label(tools, foreground=MUTED)
        self.count.pack(side="right")
        box, self.checklist = make_tree(self.picker, (("on", "", 40), ("n", "#", 45), ("title", "Video", 560)), 6)
        box.pack(fill="both", expand=True)
        self.checklist.bind("<ButtonRelease-1>", self.toggle)
        self.checklist.bind("<space>", self.toggle)

        self.folder_frame = ttk.Frame(main)
        self.folder_frame.pack(fill="x", pady=(14, 8))
        ttk.Label(self.folder_frame, text="Download folders", font=("Segoe UI Semibold", 11)).grid(sticky="w")
        for i, (key, label) in enumerate(FOLDERS.items(), 1):
            ttk.Label(self.folder_frame, text=label, width=10).grid(row=i, column=0, sticky="w")
            ttk.Label(self.folder_frame, textvariable=self.folders[key], foreground=MUTED).grid(row=i, column=1, sticky="w")
            ttk.Button(self.folder_frame, text="Change", command=lambda k=key: self.pick_folder(k)).grid(row=i, column=2, padx=4, pady=1)
            ttk.Button(self.folder_frame, text="Open", command=lambda k=key: self.open_folder(k)).grid(row=i, column=3)
        self.folder_frame.columnconfigure(1, weight=1)

        bottom = ttk.Frame(main)
        bottom.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(bottom, text="Update yt-dlp", command=self.update_ytdlp).pack(side="left")
        ttk.Label(bottom, textvariable=self.status, foreground=CYAN).pack(side="right")

        book = ttk.Notebook(main)
        book.pack(fill="both", expand=True)
        queue_tab, files_tab = ttk.Frame(book, padding=6), ttk.Frame(book, padding=6)
        book.add(queue_tab, text="Queue")
        book.add(files_tab, text="Downloaded files")
        for tab, buttons in ((queue_tab, (("Cancel", self.cancel), ("Retry", self.retry))),
                             (files_tab, (("Open file", self.open_file), ("Clear the list", self.clear_list)))):
            bar = ttk.Frame(tab)
            bar.pack(side="bottom", fill="x", pady=(6, 0))
            for text, command in buttons:
                ttk.Button(bar, text=text, command=command).pack(side="left", padx=(0, 6))
        box, self.tree = make_tree(queue_tab, (("title", "Download", 500), ("status", "Status", 180)), 4)
        box.pack(fill="both", expand=True)
        box, self.files = make_tree(files_tab, (("name", "File", 420), ("folder", "Folder", 260)), 4)
        box.pack(fill="both", expand=True)
        self.files.bind("<Double-1>", lambda e: self.open_file())

    # ----- Mode switching -----

    def is_audio(self):
        return self.kind.get() == "audio" or (self.kind.get() == "playlist" and self.form.get() == "audio")

    def refresh(self):
        self.schedule_preview()
        if self.kind.get() == "playlist":
            self.trim_box.pack_forget()
        else:
            self.trim_box.pack(fill="x", pady=(8, 0), after=self.opts)
        for w in (self.form_box, self.quality_box, self.picker):
            w.pack_forget()
        if self.kind.get() == "playlist":
            self.form_box.pack(side="left")
            self.picker.pack(fill="both", expand=True, pady=(8, 0), before=self.folder_frame)
            self.root.geometry(f"{max(self.root.winfo_width(), 780)}x{max(self.root.winfo_height(), min(880, self.root.winfo_screenheight() - 80))}")
        if not self.is_audio():
            self.quality_box.pack(side="left")
        self.go.config(text="Download selected" if self.loaded and self.kind.get() == "playlist"
                       else "Show videos" if self.kind.get() == "playlist" else "Download")

    # ----- Preview -----

    def schedule_preview(self):
        if self.preview_timer:
            self.root.after_cancel(self.preview_timer)
        self.preview_timer = self.root.after(300, self.load_preview)

    def load_preview(self):
        self.preview_timer = None
        url = clean_url(self.url.get())
        playlist = self.kind.get() == "playlist"
        key = (url, playlist) if url else None
        if key == self.preview_key:
            return
        self.preview_key, self.duration = key, None
        self.thumb.config(image="")
        if not key:
            return self.preview.pack_forget()
        self.info.config(text="Loading preview...")
        self.preview.pack(fill="x", pady=(10, 0), before=self.opts)
        cmd = [str(BIN / "yt-dlp.exe"), "--flat-playlist", "-J", "--encoding", "utf-8",
               *cookie_args(self.cookie_source, self.cookie_file)]
        cmd += ["--yes-playlist", "--playlist-end", "1"] if playlist else ["--no-playlist"]

        self.preview_data, self.photo = {}, None
        previews = self.previews

        def thumbnail(address):
            try:
                with urllib.request.urlopen(address, timeout=20) as reply:
                    data = reply.read(5_000_000)
                # Tk can't show JPG or WebP, so FFmpeg converts and resizes to PNG
                return subprocess.run([str(BIN / "ffmpeg.exe"), "-loglevel", "error", "-i", "pipe:0",
                                       "-vf", "scale=160:-1", "-frames:v", "1", "-c:v", "png",
                                       "-f", "image2pipe", "pipe:1"], input=data, capture_output=True,
                                      creationflags=NO_WINDOW, timeout=30).stdout
            except (OSError, ValueError, TypeError, AttributeError, subprocess.TimeoutExpired):
                return b""

        shown = []  # set once the quick lookup has delivered a thumbnail

        def quick():  # YouTube's lightweight oEmbed lookup: title, channel and thumbnail
            link = url.replace("//music.youtube.com", "//www.youtube.com")
            try:
                query = urllib.parse.urlencode({"url": link, "format": "json"})
                with urllib.request.urlopen("https://www.youtube.com/oembed?" + query, timeout=10) as reply:
                    found = json.load(reply)
                previews.put((key, {"title": found.get("title"), "channel": found.get("author_name")}, b""))
                # the medium size is plenty for a 160 px preview
                image = thumbnail(found.get("thumbnail_url", "").replace("/hqdefault.", "/mqdefault."))
                if image:
                    shown.append(True)
                    previews.put((key, {}, image))
            except (OSError, ValueError, TypeError, AttributeError):
                pass  # private and unusual links are left to yt-dlp
        first = threading.Thread(target=quick, daemon=True)
        first.start()

        def full():  # slower: adds the length, and covers anything the quick lookup missed
            info, image = {}, b""
            try:
                done = subprocess.run(cmd + ["--", url], capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", creationflags=NO_WINDOW, timeout=60)
                info = json.loads(done.stdout)
                info = {"title": info.get("title"), "duration": info.get("duration"),
                        "channel": info.get("channel") or info.get("uploader"),
                        "thumbnail": info.get("thumbnail") or (info.get("thumbnails") or [{}])[-1].get("url")}
            except (OSError, ValueError, TypeError, AttributeError, subprocess.TimeoutExpired):
                info = {}
            first.join()
            if not shown and info.get("thumbnail"):
                image = thumbnail(info["thumbnail"])
            previews.put((key, {**info, "done": True}, image))
        threading.Thread(target=full, daemon=True).start()

    def show_preview(self, key, info, image):
        if key != self.preview_key:  # the link changed while loading
            return
        self.preview_data.update({k: v for k, v in info.items() if v})
        data = self.preview_data
        self.duration = data.get("duration")
        lines = [data.get("title") or ("No preview available." if data.get("done") else "Loading preview...")]
        if not key[1] and data.get("title"):
            lines.append(data.get("channel") or "Unknown channel")
            if self.duration:
                lines.append(f"Length: {clock(self.duration)}")
            else:
                lines.append("Length: unavailable" if data.get("done") else "Length: loading...")
        self.info.config(text="\n".join(lines))
        if image:
            try:
                self.photo = tk.PhotoImage(data=base64.b64encode(image))
                self.thumb.config(image=self.photo)
            except tk.TclError:
                pass

    # ----- Playlist picker -----

    def forget_playlist(self):
        if self.loaded:
            self.loaded, self.entries, self.checked = None, [], set()
            self.draw_checklist()
            self.refresh()

    def draw_checklist(self):
        self.checklist.delete(*self.checklist.get_children())
        for n, title in enumerate(self.entries, 1):
            self.checklist.insert("", "end", iid=str(n), values=("\u2611" if n in self.checked else "\u2610", n, title))
        self.count.config(text=f"{len(self.checked)} of {len(self.entries)} selected" if self.entries else "")

    def toggle(self, event):
        iid = self.checklist.focus() if event.keysym == "space" else self.checklist.identify_row(event.y)
        if iid:
            self.checked ^= {int(iid)}
            self.checklist.set(iid, "on", "\u2611" if int(iid) in self.checked else "\u2610")
            self.count.config(text=f"{len(self.checked)} of {len(self.entries)} selected")

    def check_all(self, on):
        self.checked = set(range(1, len(self.entries) + 1)) if on else set()
        self.draw_checklist()

    def load_playlist(self, url):
        cmd = [str(BIN / "yt-dlp.exe"), "--flat-playlist", "-J", "--yes-playlist", "--playlist-end", "500",
               "--encoding", "utf-8"]
        cmd += cookie_args(self.cookie_source, self.cookie_file)
        typed = self.url.get()
        if typed == self.reading:  # already on it: don't ask YouTube twice
            return
        self.reading = typed

        def run():
            done = None
            try:
                done = subprocess.run(cmd + ["--", url], capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", creationflags=NO_WINDOW, timeout=180)
                info = json.loads(done.stdout)
                titles = [(e or {}).get("title") or "Unavailable video" for e in info["entries"]]
                self.events.put((None, "playlist", (typed, info.get("webpage_url") or url, info.get("title"), titles)))
            except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired):
                self.events.put((None, "playlist_failed", cookie_problem(done.stderr if done else "")
                                 or "No playlist found. Check the link, or set up cookies."))
        self.status.set("Reading the playlist...")
        threading.Thread(target=run, daemon=True).start()

    # ----- Folders and settings -----

    def pick_folder(self, key):
        chosen = filedialog.askdirectory(initialdir=self.folders[key].get())
        if chosen:
            self.folders[key].set(chosen)
            self.save_settings()

    def save_settings(self):
        save_json("settings.json", {**{k: v.get() for k, v in self.folders.items()},
                                    "cookie_source": self.cookie_source, "cookie_file": self.cookie_file})

    # ----- Cookies -----

    def show_cookie_source(self):
        name = "Cookies file" if BROWSERS.get(self.cookie_source) == "file" else self.cookie_source
        self.cookie_button.config(text=f"Cookies: {name}")

    def cookie_setup(self):
        win = tk.Toplevel(self.root, bg=BG)
        win.title("Set up cookies")
        win.transient(self.root)
        win.resizable(False, False)
        box = ttk.Frame(win, padding=16)
        box.pack(fill="both", expand=True)
        source, path = tk.StringVar(value=self.cookie_source), tk.StringVar(value=self.cookie_file)
        result = tk.StringVar()
        ttk.Label(box, text="Cookies let downloads use your YouTube sign-in, for age-restricted or\n"
                  "private videos and bot checks. Heavy use can get an account limited.").pack(anchor="w")
        ttk.Label(box, text="Get cookies from", foreground=PURPLE).pack(anchor="w", pady=(12, 4))
        choice = ttk.Combobox(box, textvariable=source, values=list(BROWSERS), state="readonly", width=32)
        choice.pack(anchor="w")
        steps = ttk.Label(box, wraplength=440, justify="left")
        steps.pack(anchor="w", pady=10)
        file_row = ttk.Frame(box)
        ttk.Entry(file_row, textvariable=path, state="readonly").pack(side="left", fill="x", expand=True)

        def browse():
            chosen = filedialog.askopenfilename(parent=win, filetypes=[("Cookies file", "*.txt"), ("All files", "*.*")])
            if chosen:
                path.set(chosen)
                result.set("")
        ttk.Button(file_row, text="Choose file", command=browse).pack(side="left", padx=(6, 0))

        def changed(*_):
            name = source.get()
            code = BROWSERS.get(name)
            steps.config(text=COOKIE_HELP.get("file" if code == "file" else name, COOKIE_HELP["other"]))
            result.set("")
            if code == "file":
                file_row.pack(fill="x", after=steps)
            else:
                file_row.pack_forget()

        def test():
            args = cookie_args(source.get(), path.get())
            if not args:
                return result.set("Choose a browser or a cookies file first.")
            result.set("Testing...")
            replies = queue.Queue()

            def run():
                try:
                    # loads the cookies locally, without contacting YouTube
                    done = subprocess.run([str(BIN / "yt-dlp.exe"), *args, "--list-impersonate-targets"],
                                          capture_output=True, text=True, errors="replace",
                                          creationflags=NO_WINDOW, timeout=60)
                    ok = done.returncode == 0 and "ERROR" not in done.stderr
                    replies.put("Cookies loaded." if ok else cookie_problem(done.stderr) or "Couldn't read the cookies.")
                except (OSError, subprocess.TimeoutExpired):
                    replies.put("The test couldn't run.")

            def poll():
                if not win.winfo_exists():
                    return
                if replies.empty():
                    win.after(200, poll)
                else:
                    result.set(replies.get())
            threading.Thread(target=run, daemon=True).start()
            poll()

        def save():
            if BROWSERS.get(source.get()) == "file" and not path.get():
                return result.set("Choose a cookies file first.")
            self.cookie_source, self.cookie_file = source.get(), path.get()
            self.save_settings()
            self.show_cookie_source()
            win.destroy()

        ttk.Label(box, textvariable=result, foreground=CYAN, wraplength=440).pack(anchor="w", pady=(8, 8))
        bar = ttk.Frame(box)
        bar.pack(fill="x")
        ttk.Button(bar, text="Save", style="Go.TButton", command=save).pack(side="right")
        ttk.Button(bar, text="Test", command=test).pack(side="right", padx=6)
        choice.bind("<<ComboboxSelected>>", changed)
        changed()

    def open_folder(self, key):
        Path(self.folders[key].get()).mkdir(parents=True, exist_ok=True)
        os.startfile(self.folders[key].get())

    # ----- Downloaded files -----

    def show_files(self):
        self.files.delete(*self.files.get_children())
        for i, path in enumerate(self.history):
            self.files.insert("", "end", iid=str(i), values=(Path(path).name, str(Path(path).parent)))

    def open_file(self):
        for iid in self.files.selection()[:1]:
            path = self.history[int(iid)]
            if os.path.exists(path):
                os.startfile(path)
            else:
                self.status.set("That file was moved or deleted.")

    def clear_list(self):
        self.history = []
        save_json("history.json", self.history)
        self.show_files()
        self.status.set("List cleared. Your files are still on disk.")

    # ----- Download queue -----

    def add(self):
        url, kind = clean_url(self.url.get()), self.kind.get()
        if not url:
            return self.status.set("That isn't a YouTube link.")
        if kind == "playlist" and not self.loaded:
            return self.load_playlist(url)
        if kind == "playlist" and not self.checked:
            return self.status.set("Select at least one video.")
        trim = None
        if kind == "playlist":
            url, title = self.loaded
            label = f"{title} ({len(self.checked)} items)"
        else:
            try:
                start, end = (parse_time(*(v.get() for v in group)) for group in (self.trim_start, self.trim_end))
            except ValueError:
                return self.status.set("Use numbers only in the trim boxes.")
            if end is not None and end <= (start or 0):
                return self.status.set("The trim end must be after the start.")
            length = self.duration if self.preview_key == (url, False) else None
            if length and max(start or 0, end or 0) > length + 1:
                return self.status.set(f"The video is only {clock(length)} long.")
            if start or end is not None:
                trim = (start or 0, end)
            label = f"{url} (trimmed)" if trim else url
        job = {"url": url, "kind": kind, "audio": self.is_audio(), "quality": self.quality.get(),
               "folder": self.folders[kind].get(), "items": ",".join(map(str, sorted(self.checked))),
               "cookies": cookie_args(self.cookie_source, self.cookie_file), "state": "Waiting", "proc": None, "trim": trim}
        iid = self.tree.insert("", 0, values=(label, "Waiting"))
        self.jobs[iid] = job
        self.pending.put(iid)
        self.url.set("")
        for var in self.trim_start + self.trim_end:
            var.set("")
        self.status.set("Added to the queue.")

    def set_state(self, iid, state):
        self.jobs[iid]["state"] = state
        self.events.put((iid, "status", state))

    def worker(self):
        """Downloads one job at a time, to stay gentle with YouTube."""
        while True:
            iid = self.pending.get()
            job = self.jobs[iid]
            if job["state"] != "Waiting":
                continue
            self.current, last_error, code = iid, "", 1
            done, blocked, stale = set(), False, False
            self.set_state(iid, "Starting")
            try:
                job["proc"] = subprocess.Popen(build_command(job), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                               text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
                if job["state"] == "Cancelled":  # cancelled while yt-dlp was starting
                    kill(job["proc"])
                item, number = "", 0
                for line in job["proc"].stdout:
                    line = line.strip()
                    if line.startswith("T|"):
                        number += 1
                        if job["kind"] == "playlist":
                            item = f"{number} of {job['items'].count(',') + 1}: "
                        else:
                            self.events.put((iid, "title", line[2:] + (" (trimmed)" if job["trim"] else "")))
                    elif line.startswith("F|"):
                        self.events.put((None, "file", line[2:]))
                    elif line.startswith("D|"):
                        done.add(line[2:])
                    elif "cookies are no longer valid" in line:
                        stale = True
                    elif line.startswith("P|") and job["state"] != "Cancelled":
                        self.set_state(iid, item + line[2:].strip())
                    elif line.startswith("ERROR"):
                        last_error = line
                        if "not a bot" in line or "rate-limited" in line:
                            # stop now: --ignore-errors would go on to request every remaining video
                            blocked = True
                            kill(job["proc"])
                            break
                code = job["proc"].wait()
            except OSError as exc:
                last_error = str(exc)
            self.current = None
            if job["kind"] == "playlist" and code:  # Retry only what is left
                job["items"] = ",".join(n for n in job["items"].split(",") if n not in done) or job["items"]
            if job["state"] == "Cancelled":
                continue
            if blocked:
                for other, waiting in list(self.jobs.items()):
                    if waiting["state"] == "Waiting":
                        self.set_state(other, "Stopped: bot check")
                last_error = ("Bot check: your cookies have expired. Export them again." if stale
                              else "YouTube bot check. Wait a while before retrying.")
            self.set_state(iid, "Done" if code == 0 else "Failed")
            if code:
                self.events.put((iid, "error", cookie_problem(last_error) or last_error or "Download failed."))

    def cancel(self):
        for iid in self.tree.selection():
            job = self.jobs[iid]
            if job["state"] in ("Done", "Failed"):
                continue
            running = iid == self.current and job["proc"]
            self.set_state(iid, "Cancelled")
            if running and job["proc"].poll() is None:
                kill(job["proc"])

    def retry(self):
        for iid in self.tree.selection():
            if self.jobs[iid]["state"] in ("Failed", "Cancelled", "Stopped: bot check") and iid != self.current:
                self.jobs[iid]["cookies"] = cookie_args(self.cookie_source, self.cookie_file)
                self.set_state(iid, "Waiting")
                self.pending.put(iid)

    # ----- yt-dlp and FFmpeg setup -----

    def background(self, message, work):
        def run():
            try:
                self.events.put((None, "status", work()))
            except Exception as exc:
                self.events.put((None, "status", f"Failed: {exc}"[:90]))
        self.status.set(message)
        threading.Thread(target=run, daemon=True).start()

    def update_ytdlp(self):
        if self.current:
            return self.status.set("Wait for the download to finish.")

        def work():
            done = subprocess.run([str(BIN / "yt-dlp.exe"), "--update-to", "stable@latest"], creationflags=NO_WINDOW, timeout=180)
            return "yt-dlp is up to date." if done.returncode == 0 else "Update failed."
        self.background("Updating yt-dlp...", work)

    def get_ffmpeg(self):
        def work():
            archive = BIN / "ffmpeg.zip"
            urllib.request.urlretrieve(FFMPEG_URL, archive)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != FFMPEG_SHA:
                archive.unlink()
                raise RuntimeError("FFmpeg checksum mismatch")
            with zipfile.ZipFile(archive) as z:
                for name in z.namelist():
                    if name.endswith(("/ffmpeg.exe", "/ffprobe.exe")):
                        (BIN / Path(name).name).write_bytes(z.read(name))
            archive.unlink()
            return "FFmpeg is ready."
        self.background("Downloading FFmpeg...", work)

    # ----- Event loop -----

    def tick(self):
        try:
            self.handle_events()
        finally:  # an error must not stop all further updates
            self.root.after(200, self.tick)

    def handle_events(self):
        while not self.events.empty():
            iid, kind, value = self.events.get()
            if kind == "file":
                self.history = [value] + [p for p in self.history if p != value]
                save_json("history.json", self.history)
                self.show_files()
            elif kind == "playlist_failed":
                self.reading = None
                self.status.set(value)
            elif kind == "playlist":
                self.reading = None
                typed, url, title, titles = value
                if typed == self.url.get():  # ignore if the link changed meanwhile
                    self.loaded, self.entries = (url, title), titles
                    self.check_all(True)
                    self.refresh()
                    self.status.set("Untick anything you don't want.")
            elif iid is None:
                self.status.set(value)
            elif kind == "error":
                self.status.set("Download failed.")
                messagebox.showerror("Download failed", value)
            else:
                self.tree.set(iid, kind, value)
        while not self.previews.empty():
            self.show_preview(*self.previews.get())
        inbox = DATA / "inbox.txt"  # written by a second launch, see main()
        if inbox.exists():
            link = clean_url(inbox.read_text(encoding="utf-8"))
            inbox.unlink()
            if link:
                self.url.set(link)
            self.root.deiconify()
            self.root.lift()
        try:
            clip = self.root.clipboard_get()
        except tk.TclError:
            clip = ""
        if clip != self.last_clip:
            self.last_clip = clip
            if not self.url.get() and clean_url(clip):
                self.url.set(clean_url(clip))


# ----- Windows integration and startup -----

def register(remove=False):
    """Add or remove the ytgrabdesk:// handler for the current user."""
    import winreg
    base = r"Software\Classes\ytgrabdesk"
    if remove:
        for sub in (r"\shell\open\command", r"\shell\open", r"\shell", ""):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, base + sub)
            except FileNotFoundError:
                pass
        return
    windowed = Path(sys.executable).with_name("pythonw.exe")  # no console window
    program = windowed if windowed.exists() else Path(sys.executable)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:YTGrab Desktop")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\shell\open\command") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, f'"{sys.executable}" "%1"' if FROZEN
                          else f'"{program}" "{Path(__file__).resolve()}" "%1"')


def unpack_ytdlp():
    """Copy the yt-dlp bundled inside the .exe on first run; later updates are kept."""
    if FROZEN and not (BIN / "yt-dlp.exe").exists():
        BIN.mkdir(parents=True, exist_ok=True)
        part = BIN / "yt-dlp.part"
        part.write_bytes((Path(sys._MEIPASS) / "bin" / "yt-dlp.exe").read_bytes())
        part.replace(BIN / "yt-dlp.exe")


def main():
    import msvcrt
    if "--unregister" in sys.argv:
        return register(remove=True)
    DATA.mkdir(parents=True, exist_ok=True)
    link = clean_url(sys.argv[1]) if len(sys.argv) > 1 else ""
    lock = open(DATA / "lock", "w")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:  # already open: hand the link to that window
        (DATA / "inbox.txt").write_text(link, encoding="utf-8")
        return
    unpack_ytdlp()
    register()
    root = tk.Tk()
    app = App(root)
    app.url.set(link)
    if not (BIN / "ffmpeg.exe").exists() or not (BIN / "ffprobe.exe").exists():
        if messagebox.askyesno("FFmpeg needed", "Download FFmpeg now? This is needed once (about 100 MB)."):
            app.get_ffmpeg()
    root.mainloop()


# ----- Window and taskbar icon -----

# 64x64 PNG, embedded so the app stays a single file
ICON = (
    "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"
)


if __name__ == "__main__":
    main()
