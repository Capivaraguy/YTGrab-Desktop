import base64, hashlib, json, os, queue, re, subprocess, sys, threading, urllib.parse, urllib.request, zipfile
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

FROZEN = getattr(sys, "frozen", False)  # True inside the built .exe
ROOT = Path(sys.executable if FROZEN else __file__).resolve().parent
DATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "YTGrabDesktop"
# the .exe keeps its tools in the user's data folder, so it works as a single file
BIN = DATA / "bin" if FROZEN else ROOT / "bin"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
FFMPEG_URL = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip"
FFMPEG_SHA = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"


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
             "2. Sign in to YouTube (a private window keeps the export valid longer).\n"
             "3. Export the youtube.com cookies in Netscape format.\n"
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
    cmd = [str(BIN / "yt-dlp.exe"), "--ffmpeg-location", str(BIN), "--remote-components", "ejs:github",
           "--encoding", "utf-8", "--windows-filenames", "--newline", "--progress",
           "--replace-in-metadata", "channel,uploader", " - Topic$", "",
           "--progress-template", "download:P|%(progress._percent_str)s",
           "--print", "before_dl:T|%(title)s", "--print", "after_move:F|%(filepath)s",
           "--sleep-requests", "1", "-o", str(Path(job["folder"]) / name)]
    if playlist:
        cmd += ["--yes-playlist", "--ignore-errors", "--playlist-items", job["items"],
                "--sleep-interval", "3", "--max-sleep-interval", "8"]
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


# Dracula palette (MUTED is a lighter "comment" tone so small text stays readable)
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


# the capybara icon (64x64 PNG), kept here so the app stays a single file
ICON = (
    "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")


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


class App:
    def __init__(self, root):
        self.root, self.jobs, self.events = root, {}, queue.Queue()
        self.pending, self.current, self.last_clip = queue.Queue(), None, ""
        self.entries, self.checked, self.loaded = [], set(), None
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

        opts = ttk.Frame(main)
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

        self.opts = opts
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
        self.preview_key, self.preview_timer, self.duration = None, None, None
        self.previews = queue.Queue()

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

        self.url.trace_add("write", lambda *a: (self.forget_playlist(), self.schedule_preview()))
        self.show_files()
        self.refresh()
        threading.Thread(target=self.worker, daemon=True).start()
        self.tick()

    def is_audio(self):
        return self.kind.get() == "audio" or (self.kind.get() == "playlist" and self.form.get() == "audio")

    def schedule_preview(self):
        if self.preview_timer:
            self.root.after_cancel(self.preview_timer)
        self.preview_timer = self.root.after(300, self.load_preview)

    def load_preview(self):
        self.preview_timer = None
        url = clean_url(self.url.get()) if self.url.get().strip() else ""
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

        def run():
            done = None
            try:
                done = subprocess.run(cmd + ["--", url], capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", creationflags=NO_WINDOW, timeout=180)
                info = json.loads(done.stdout)
                titles = [(e or {}).get("title") or "Unavailable video" for e in info["entries"]]
                self.events.put((None, "playlist", (typed, info.get("webpage_url") or url, info.get("title"), titles)))
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
                self.events.put((None, "status", cookie_problem(done.stderr if done else "")
                                 or "No playlist found. Check the link, or set up cookies."))
        self.status.set("Reading the playlist...")
        threading.Thread(target=run, daemon=True).start()

    def pick_folder(self, key):
        chosen = filedialog.askdirectory(initialdir=self.folders[key].get())
        if chosen:
            self.folders[key].set(chosen)
            self.save_settings()

    def save_settings(self):
        save_json("settings.json", {**{k: v.get() for k, v in self.folders.items()},
                                    "cookie_source": self.cookie_source, "cookie_file": self.cookie_file})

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

    def add(self):
        url, kind = clean_url(self.url.get()), self.kind.get()
        if not url:
            return self.status.set("That isn't a YouTube link.")
        if kind == "playlist" and not self.loaded:
            return self.load_playlist(url)
        if kind == "playlist" and not self.checked:
            return self.status.set("Select at least one video.")
        label, trim = url, None
        if kind != "playlist":
            try:
                start, end = (parse_time(*(v.get() for v in group)) for group in (self.trim_start, self.trim_end))
            except ValueError:
                return self.status.set("Use numbers only in the trim boxes.")
            if end is not None and end <= (start or 0):
                return self.status.set("The trim end must be after the start.")
            if self.duration and max(start or 0, end or 0) > self.duration + 1:
                return self.status.set(f"The video is only {clock(self.duration)} long.")
            if start or end is not None:
                trim = (start or 0, end)
                label = f"{url} (trimmed)"
        if kind == "playlist":
            url, title = self.loaded
            label = f"{title} ({len(self.checked)} items)"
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
            self.set_state(iid, "Starting")
            try:
                job["proc"] = subprocess.Popen(build_command(job), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                               text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
                item, number = "", 0
                for line in job["proc"].stdout:
                    line = line.strip()
                    if line.startswith("T|"):
                        number += 1
                        if job["kind"] == "playlist":
                            item = f"{number} of {job['items'].count(',') + 1}: "
                        else:
                            self.events.put((iid, "title", line[2:]))
                    elif line.startswith("F|"):
                        self.events.put((None, "file", line[2:]))
                    elif line.startswith("P|") and job["state"] != "Cancelled":
                        self.set_state(iid, item + line[2:].strip())
                    elif line.startswith("ERROR"):
                        last_error = line
                code = job["proc"].wait()
            except OSError as exc:
                last_error = str(exc)
            self.current = None
            if job["state"] == "Cancelled":
                continue
            if "not a bot" in last_error:
                for other, waiting in list(self.jobs.items()):
                    if waiting["state"] == "Waiting":
                        self.set_state(other, "Stopped: bot check")
                last_error = "YouTube bot check. Wait, or set up cookies."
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
            if running and job["proc"].poll() is None:  # /T also stops ffmpeg
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(job["proc"].pid)], creationflags=NO_WINDOW)

    def retry(self):
        for iid in self.tree.selection():
            if self.jobs[iid]["state"] in ("Failed", "Cancelled", "Stopped: bot check") and iid != self.current:
                self.jobs[iid]["cookies"] = cookie_args(self.cookie_source, self.cookie_file)
                self.set_state(iid, "Waiting")
                self.pending.put(iid)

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

    def tick(self):
        while not self.events.empty():
            iid, kind, value = self.events.get()
            if kind == "file":
                self.history = [value] + [p for p in self.history if p != value]
                save_json("history.json", self.history)
                self.show_files()
            elif kind == "playlist":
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
        inbox = DATA / "inbox.txt"
        if inbox.exists():
            self.url.set(clean_url(inbox.read_text(encoding="utf-8")))
            inbox.unlink()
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
        self.root.after(200, self.tick)


def register(remove=False):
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


if __name__ == "__main__":
    main()
