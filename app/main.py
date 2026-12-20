from __future__ import annotations
import os, threading, time, io, subprocess, shutil, sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

from .config import APP_NAME, APP_VERSION, GENERATED_DIR
from .library import ClipLibrary
from .models import TimelineItem
from .media import import_document, media_duration_ms, probe_clip
from .tts import list_voices, languages, synthesize_audio, create_srt, FALLBACK_VOICES, character_name
from .exporter import export_fast, export_exact, ExportCancelled
from .utils import atomic_json_save, load_json, ms_to_time, ffmpeg_path, run_command

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = ImageTk = None

VIDEO_EXTS = ("*.mp4", "*.mkv", "*.mov", "*.avi", "*.webm", "*.m4v", "*.ts")
AUDIO_EXTS = ("*.mp3", "*.wav", "*.m4a", "*.aac", "*.flac", "*.ogg")

BG = "#0b0f15"
PANEL = "#111720"
PANEL2 = "#151d28"
BORDER = "#263242"
TEXT = "#edf3fb"
MUTED = "#8795a8"
ACCENT = "#5b8cff"
ACCENT2 = "#2f6fed"
GREEN = "#48c78e"
RED = "#ef6675"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"AudioVerse  •  {APP_VERSION}")
        self.geometry("1500x920")
        self.minsize(1180, 700)
        self.configure(bg=BG)

        # Application branding: use the supplied AudioVerse logo for the
        # window icon and the header. The bundled asset is available both
        # during development and inside a PyInstaller one-dir build.
        self._app_logo = None
        if Image is not None and ImageTk is not None:
            try:
                base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
                logo_path = base_dir / "assets" / "audioverse_icon.png"
                logo = Image.open(logo_path).convert("RGBA")
                self._app_logo = ImageTk.PhotoImage(logo.resize((44, 44), Image.LANCZOS))
                self.iconphoto(True, self._app_logo)
            except Exception:
                self._app_logo = None

        self.library = ClipLibrary()
        self.timeline: list[TimelineItem] = []
        self.audio_path = ""
        self.srt_path = ""
        # Audio placement: default is 1 second from the beginning to the end of the video.
        self.audio_start_var = tk.StringVar(value="1")
        self.audio_end_var = tk.StringVar(value="0")
        # Export audio mix controls: 100% keeps the original/source sound unchanged.
        self.original_volume_var = tk.IntVar(value=100)
        self.added_volume_var = tk.IntVar(value=100)
        self.tts_job = None
        self.playhead_ms = 0
        self.preview_photo = None
        self.preview_job = None
        self.playing = False
        self.drag_index = None
        self.drag_source = None
        self.drag_start_x = 0
        self.drag_handle = None
        self.drag_item_index = None
        self.drag_item_start_ms = 0
        self._timeline_rects = []
        self._preview_token = 0
        self._preview_thread = None
        self._preview_proc = None
        self._preview_lock = threading.Lock()
        self._preview_latest = None
        self._preview_latest_token = 0
        self._preview_ui_job = None
        self._preview_last_ui_time = 0.0
        self._preview_frame_w = 640
        self._preview_frame_h = 360
        self._preview_fps = 30
        self.export_window = None
        self.export_cancel_event = None
        self.export_started_at = None
        self.export_last_progress = 0
        self.import_in_progress = False
        self.import_started_at = None

        self.voices = FALLBACK_VOICES
        self.voice_map = {}
        self.voice_search_var = tk.StringVar()
        self.tts_settings = load_json(
            Path(os.environ.get("APPDATA", Path.home())) / APP_NAME / "settings.json",
            {"language": "English", "voice": "en-US-AriaNeural", "rate": 0, "pitch": 0, "favorites": []},
        )
        self._theme_name = self.tts_settings.get("theme", "dark")
        self._set_palette(self._theme_name)
        self._style()
        self._build()
        self._refresh_library()
        self._refresh_tts_languages()
        self._refresh_timeline()
        threading.Thread(target=self._load_voices, daemon=True).start()

    # ---------- UI ----------
    def _set_palette(self, mode):
        global BG, PANEL, PANEL2, BORDER, TEXT, MUTED, ACCENT, ACCENT2, GREEN, RED
        if mode == "light":
            BG, PANEL, PANEL2, BORDER = "#f4f7fb", "#ffffff", "#eef2f7", "#d7dee9"
            TEXT, MUTED, ACCENT, ACCENT2 = "#172033", "#667085", "#5b4bdb", "#4f46e5"
            GREEN, RED = "#159f68", "#d6455d"
            self._theme_name = "light"
        else:
            BG, PANEL, PANEL2, BORDER = "#0b0f15", "#111720", "#151d28", "#263242"
            TEXT, MUTED, ACCENT, ACCENT2 = "#edf3fb", "#8795a8", "#6d5dfc", "#5145e5"
            GREEN, RED = "#48c78e", "#ef6675"
            self._theme_name = "dark"

    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure("TFrame", background=BG)
        s.configure("Panel.TFrame", background=PANEL)
        s.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 9))
        s.configure("Panel.TLabel", background=PANEL, foreground=TEXT)
        s.configure("Muted.TLabel", background=BG, foreground=MUTED)
        s.configure("Title.TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 20, "bold"))
        s.configure("Section.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 10, "bold"))
        s.configure("TButton", padding=(11, 7), background=PANEL2, foreground=TEXT, bordercolor=BORDER, relief="flat")
        s.map("TButton", background=[("active", ACCENT), ("pressed", ACCENT2)], foreground=[("active", "white")])
        s.configure("Accent.TButton", padding=(13, 8), background=ACCENT2, foreground="white", bordercolor=ACCENT2, relief="flat")
        s.map("Accent.TButton", background=[("active", ACCENT)])
        s.configure("Danger.TButton", background="#5a2630" if self._theme_name == "dark" else "#fde7eb", foreground="#ffdbe0" if self._theme_name == "dark" else "#a51d35", bordercolor=BORDER)
        s.configure("TEntry", fieldbackground=PANEL2, foreground=TEXT, insertcolor=TEXT, bordercolor=BORDER)
        s.configure("TCombobox", fieldbackground=PANEL2, foreground=TEXT, arrowcolor=TEXT)
        s.map("TCombobox", fieldbackground=[("readonly", PANEL2)], foreground=[("readonly", TEXT)])
        s.configure("Horizontal.TScale", background=PANEL)
        s.configure("TProgressbar", troughcolor=PANEL2, background=ACCENT, bordercolor=BORDER, lightcolor=ACCENT, darkcolor=ACCENT)

    def _mk_panel(self, parent, **kwargs):
        return tk.Frame(parent, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, bd=0, **kwargs)

    def _section_title(self, parent, icon, title, right=None):
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(12, 8))
        tk.Label(row, text=icon, bg=PANEL, fg=ACCENT, font=("Segoe UI Symbol", 13)).pack(side="left")
        tk.Label(row, text=title, bg=PANEL, fg=TEXT, font=("Segoe UI", 11, "bold")).pack(side="left", padx=(8, 0))
        if right:
            tk.Label(row, text=right, bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(side="right")
        return row

    def _build(self):
        self.project_name_var = tk.StringVar(value="Horror Story 01")
        self.theme_button = None

        header = tk.Frame(self, bg=BG, height=66)
        header.pack(fill="x", padx=18, pady=(10, 4))
        header.pack_propagate(False)

        brand = tk.Frame(header, bg=BG)
        brand.pack(side="left", fill="y")
        if self._app_logo is not None:
            tk.Label(brand, image=self._app_logo, bg=BG, bd=0).pack(side="left", padx=(0, 9), pady=10)
        else:
            tk.Label(brand, text="A", bg=ACCENT2, fg="white", width=2, font=("Segoe UI", 15, "bold"), relief="flat").pack(side="left", padx=(0, 9), pady=13)
        tk.Label(brand, text="AudioVerse", bg=BG, fg=TEXT, font=("Segoe UI", 19, "bold")).pack(side="left", pady=11)

        project = tk.Frame(header, bg=PANEL2, highlightbackground=BORDER, highlightthickness=1)
        project.pack(side="left", padx=(28, 0), pady=10)
        tk.Label(project, text="Project:", bg=PANEL2, fg=MUTED, font=("Segoe UI", 9)).pack(side="left", padx=(11, 4))
        tk.Entry(project, textvariable=self.project_name_var, bg=PANEL2, fg=TEXT, insertbackground=TEXT, relief="flat", width=20, font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 4), ipady=5)
        tk.Button(project, text="✎", command=self.rename_project, bg=PANEL2, fg=MUTED, activebackground=PANEL2, activeforeground=TEXT, relief="flat", bd=0, font=("Segoe UI", 11)).pack(side="left", padx=(0, 6))

        top_actions = tk.Frame(header, bg=BG)
        top_actions.pack(side="right", fill="y")
        self._top_button(top_actions, "＋  New", self.new_project)
        self._top_button(top_actions, "▱  Open", self.open_project)
        self._top_button(top_actions, "▣  Save", self.save_project)
        self.theme_button = self._top_button(top_actions, "☾  Theme", self.toggle_theme)
        self._top_button(top_actions, "⚙  Settings", self.open_settings)
        self._top_button(top_actions, "⚡  Export", self.export, accent=True)

        root = tk.PanedWindow(self, orient="horizontal", bg=BG, sashwidth=7, bd=0, relief="flat")
        root.pack(fill="both", expand=True, padx=10, pady=6)
        left = self._mk_panel(root, width=315)
        center = self._mk_panel(root)
        right = self._mk_panel(root, width=335)
        root.add(left, minsize=245, width=315)
        root.add(center, minsize=560)
        root.add(right, minsize=300, width=335)
        self._build_library(left)
        self._build_editor(center)
        self._build_audio(right)

        footer = tk.Frame(self, bg=PANEL2, height=31)
        footer.pack(fill="x", padx=10, pady=(4, 0))
        footer.pack_propagate(False)
        self.status = tk.Label(footer, text="Ready", bg=PANEL2, fg=MUTED, anchor="w", font=("Segoe UI", 8))
        self.status.pack(side="left", padx=12)
        self.export_progress = ttk.Progressbar(footer, orient="horizontal", mode="determinate", maximum=100, length=180)
        self.export_progress.pack(side="right", padx=(8, 12), pady=10)
        self.export_percent = tk.Label(footer, text="0%", bg=PANEL2, fg=TEXT, width=4, anchor="e", font=("Segoe UI", 8, "bold"))
        self.export_percent.pack(side="right")
        tk.Label(footer, text="● Ready  ·  Local processing", bg=PANEL2, fg=GREEN, font=("Segoe UI", 8, "bold")).pack(side="right", padx=18)

    def _top_button(self, parent, text, command, accent=False):
        btn = tk.Button(parent, text=text, command=command, bg=ACCENT2 if accent else PANEL2, fg="white" if accent else TEXT,
                        activebackground=ACCENT, activeforeground="white", relief="flat", bd=0,
                        padx=13, pady=7, font=("Segoe UI", 9, "bold" if accent else "normal"))
        btn.pack(side="left", padx=4, pady=8)
        return btn

    def _build_library(self, parent):
        self._section_title(parent, "▣", "Media Library", "+ Add media")
        controls = tk.Frame(parent, bg=PANEL); controls.pack(fill="x", padx=12)
        ttk.Button(controls, text="＋  Import Media", style="Accent.TButton", command=self.add_clips).pack(fill="x", pady=(0, 6))
        row = tk.Frame(controls, bg=PANEL); row.pack(fill="x")
        ttk.Button(row, text="▱  Add Folder", command=self.add_folder).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="＋ Add to Editor", command=self.add_selected).pack(side="left", fill="x", expand=True, padx=(6, 0))

        search = tk.Frame(parent, bg=PANEL2, highlightbackground=BORDER, highlightthickness=1)
        search.pack(fill="x", padx=12, pady=10)
        tk.Label(search, text="⌕", bg=PANEL2, fg=MUTED, font=("Segoe UI", 14)).pack(side="left", padx=(8, 3))
        self.library_search_var = tk.StringVar()
        self.library_search_var.trace_add("write", lambda *_: self._refresh_library())
        tk.Entry(search, textvariable=self.library_search_var, bg=PANEL2, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 9)).pack(side="left", fill="x", expand=True, padx=(0, 8), ipady=6)

        tabs = tk.Frame(parent, bg=PANEL); tabs.pack(fill="x", padx=12, pady=(0, 6))
        for label in ("All", "Video", "Audio", "Image"):
            tk.Label(tabs, text=label, bg=ACCENT2 if label == "All" else PANEL2, fg="white" if label == "All" else MUTED, padx=12, pady=5, font=("Segoe UI", 8, "bold")).pack(side="left", padx=(0, 5))

        self.lib = tk.Listbox(parent, bg=PANEL2, fg=TEXT, selectbackground=ACCENT2, selectforeground="white", relief="flat", borderwidth=0,
                              activestyle="none", font=("Segoe UI", 9), highlightthickness=1, highlightbackground=BORDER,
                              selectmode="extended", exportselection=False)
        self.lib.pack(fill="both", expand=True, padx=12, pady=(2, 8))
        remove_row = tk.Frame(parent, bg=PANEL); remove_row.pack(fill="x", padx=12, pady=(0, 7))
        ttk.Button(remove_row, text="▣  Remove Imported Media", style="Danger.TButton", command=self.remove_library).pack(fill="x")
        self.lib.bind("<Double-1>", lambda e: self.add_selected())
        self.lib.bind("<ButtonPress-1>", self._library_press)
        self.lib.bind("<B1-Motion>", self._library_drag)
        self.lib.bind("<ButtonRelease-1>", self._library_release)
        tk.Label(parent, text="Select media and add it to the editor, or drag a clip onto the timeline.", bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=270, justify="left").pack(anchor="w", padx=14, pady=(0, 10))

    def _build_editor(self, parent):
        self._section_title(parent, "▣", "Preview", "640×360 • LOW RAM")
        player = tk.Frame(parent, bg="#05070a", highlightbackground=BORDER, highlightthickness=1)
        player.pack(fill="x", padx=12)
        self.preview = tk.Canvas(player, bg="#05070a", highlightthickness=0, height=350)
        self.preview.pack(fill="x")
        self.preview.bind("<Button-1>", self._preview_seek)
        # VLC-style player controls: seek bar + transport + volume/fullscreen.
        self.player_bar = tk.Frame(player, bg="#0a0d12", height=46)
        self.player_bar.pack(fill="x")
        self.player_bar.pack_propagate(False)
        self.play_btn = ttk.Button(self.player_bar, text="▶", width=3, style="Accent.TButton", command=self.toggle_play); self.play_btn.pack(side="left", padx=(8,3), pady=7)
        ttk.Button(self.player_bar, text="■", width=3, command=lambda: self.seek(0)).pack(side="left", padx=2, pady=7)
        ttk.Button(self.player_bar, text="−5", width=4, command=lambda: self.seek(self.playhead_ms-5000)).pack(side="left", padx=2, pady=7)
        ttk.Button(self.player_bar, text="+5", width=4, command=lambda: self.seek(self.playhead_ms+5000)).pack(side="left", padx=2, pady=7)
        self.time_label = tk.Label(self.player_bar, text="00:00:00 / 00:00:00", bg="#0a0d12", fg=TEXT, font=("Consolas", 9, "bold")); self.time_label.pack(side="left", padx=10)
        tk.Label(self.player_bar, text="🔊", bg="#0a0d12", fg=TEXT).pack(side="right", padx=(3,2))
        self.volume_var = tk.IntVar(value=100)
        tk.Scale(self.player_bar, from_=0, to=100, orient="horizontal", variable=self.volume_var, showvalue=False, length=80, bg="#0a0d12", fg=TEXT, troughcolor=BORDER, highlightthickness=0, command=lambda v: None).pack(side="right")
        ttk.Button(self.player_bar, text="⛶", width=3, command=self._fullscreen_preview).pack(side="right", padx=5)
        ttk.Button(self.player_bar, text="↻", width=3, command=lambda: self.seek(self.playhead_ms)).pack(side="right", padx=2)
        self.scrubber = tk.Canvas(player, bg="#0a0d12", height=16, highlightthickness=0); self.scrubber.pack(fill="x", padx=8, pady=(0,6))
        self.scrubber.bind("<Button-1>", self._scrubber_click); self.scrubber.bind("<B1-Motion>", self._scrubber_click)
        ttk.Button(parent, text="✂ Split at playhead", command=self.split_at_playhead).pack(anchor="w", padx=12, pady=(6,4))

        timeline_head = tk.Frame(parent, bg=PANEL); timeline_head.pack(fill="x", padx=12, pady=(6, 4))
        tk.Label(timeline_head, text="Timeline", bg=PANEL, fg=TEXT, font=("Segoe UI", 11, "bold")).pack(side="left")
        self.total_label = tk.Label(timeline_head, text="00:00:00", bg=PANEL, fg=MUTED, font=("Consolas", 8)); self.total_label.pack(side="left", padx=10)
        for text, cmd in (("✂ Split", self.split_at_playhead), ("⧉ Duplicate", self.duplicate), ("▣ Delete", self.delete_timeline)):
            ttk.Button(timeline_head, text=text, command=cmd, style="Danger.TButton" if "Delete" in text else "TButton").pack(side="right", padx=(4,0))
        ttk.Button(timeline_head, text="♪ Fit to Audio", style="Accent.TButton", command=self.fit_to_audio).pack(side="right", padx=4)

        self.timeline_canvas = tk.Canvas(parent, bg=PANEL2, highlightthickness=1, highlightbackground=BORDER, height=175)
        self.timeline_canvas.pack(fill="both", expand=True, padx=12, pady=(0, 7))
        self.timeline_canvas.bind("<Configure>", lambda e: self._draw_timeline())
        self.timeline_canvas.bind("<ButtonPress-1>", self._timeline_press); self.timeline_canvas.bind("<B1-Motion>", self._timeline_motion); self.timeline_canvas.bind("<ButtonRelease-1>", self._timeline_release); self.timeline_canvas.bind("<Double-1>", self._timeline_double)
        self.timeline_canvas.bind("<Delete>", lambda e: self.delete_timeline()); self.timeline_canvas.bind("<BackSpace>", lambda e: self.delete_timeline())
        self.bind("<Delete>", lambda e: self.delete_timeline()); self.bind("<Left>", lambda e: self.seek(self.playhead_ms-100)); self.bind("<Right>", lambda e: self.seek(self.playhead_ms+100)); self.bind("<Shift-Left>", lambda e: self.seek(self.playhead_ms-1000)); self.bind("<Shift-Right>", lambda e: self.seek(self.playhead_ms+1000))

        edit = tk.Frame(parent, bg=PANEL2, highlightbackground=BORDER, highlightthickness=1); edit.pack(fill="x", padx=12, pady=(0, 8))
        top = tk.Frame(edit, bg=PANEL2); top.pack(fill="x", padx=10, pady=(7, 3))
        tk.Label(top, text="Selected clip", bg=PANEL2, fg=MUTED).pack(side="left")
        self.sel_label = tk.Label(top, text="None", bg=PANEL2, fg=TEXT, anchor="w"); self.sel_label.pack(side="left", padx=8, fill="x", expand=True)
        fields = tk.Frame(edit, bg=PANEL2); fields.pack(fill="x", padx=10, pady=(0, 8))
        tk.Label(fields, text="In ms", bg=PANEL2, fg=MUTED).pack(side="left"); self.in_var=tk.StringVar(value="0"); self.out_var=tk.StringVar(value="0")
        ttk.Entry(fields, textvariable=self.in_var, width=8).pack(side="left", padx=(4,8)); tk.Label(fields, text="Out ms", bg=PANEL2, fg=MUTED).pack(side="left"); ttk.Entry(fields, textvariable=self.out_var, width=8).pack(side="left", padx=(4,8))
        ttk.Button(fields, text="Apply Trim", command=self.apply_trim).pack(side="left", padx=3); ttk.Button(fields, text="◀ Move", command=lambda:self.move_selected(-1)).pack(side="right", padx=2); ttk.Button(fields, text="Move ▶", command=lambda:self.move_selected(1)).pack(side="right", padx=2)
        self.delete_audio_btn = ttk.Button(fields, text="Delete Audio", style="Danger.TButton", command=self.delete_audio, state="disabled"); self.delete_audio_btn.pack(side="right", padx=2)

    def _build_audio(self, parent):
        self._section_title(parent, "♫", "Audio / Narration / AI Voice")
        import_box = tk.Frame(parent, bg=PANEL2, highlightbackground=BORDER, highlightthickness=1); import_box.pack(fill="x", padx=12, pady=(0, 8))
        tk.Label(import_box, text="Import Audio", bg=PANEL2, fg=TEXT, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=10, pady=(8,4))
        ttk.Button(import_box, text="⇧  Import Audio File", command=self.import_audio).pack(fill="x", padx=10, pady=(0,8))
        self.audio_label = tk.Label(import_box, text="No audio attached", bg=PANEL2, fg=MUTED, anchor="w", justify="left", wraplength=290); self.audio_label.pack(fill="x", padx=10, pady=(0,7))
        ar=tk.Frame(import_box,bg=PANEL2); ar.pack(fill="x", padx=10, pady=(0,9)); self.listen_audio_btn=ttk.Button(ar,text="▶ Listen",style="Accent.TButton",command=self.listen_imported_audio,state="disabled"); self.listen_audio_btn.pack(side="left",fill="x",expand=True); self.stop_audio_btn=ttk.Button(ar,text="■ Stop",command=self._stop_preview_audio,state="disabled"); self.stop_audio_btn.pack(side="left",padx=4); self.remove_audio_btn=ttk.Button(ar,text="▣ Delete",style="Danger.TButton",command=self.delete_audio,state="disabled"); self.remove_audio_btn.pack(side="left")

        timing_box=tk.Frame(parent,bg=PANEL2,highlightbackground=BORDER,highlightthickness=1); timing_box.pack(fill="x",padx=12,pady=(0,8)); tk.Label(timing_box,text="Audio Timing",bg=PANEL2,fg=TEXT,font=("Segoe UI",9,"bold")).pack(anchor="w",padx=10,pady=(8,4)); tr=tk.Frame(timing_box,bg=PANEL2); tr.pack(fill="x",padx=10); tk.Label(tr,text="Start (sec)",bg=PANEL2,fg=MUTED).pack(side="left"); ttk.Entry(tr,textvariable=self.audio_start_var,width=7).pack(side="left",padx=(5,10)); tk.Label(tr,text="End (sec)",bg=PANEL2,fg=MUTED).pack(side="left"); ttk.Entry(tr,textvariable=self.audio_end_var,width=7).pack(side="left",padx=(5,5)); ttk.Button(tr,text="Apply",command=self.apply_audio_timing).pack(side="right"); self.audio_timing_info=tk.Label(timing_box,text="Start: 1s · End: 0s",bg=PANEL2,fg=MUTED,font=("Segoe UI",8),anchor="w",justify="left"); self.audio_timing_info.pack(fill="x",padx=10,pady=(5,8))

        volume_box=tk.Frame(parent,bg=PANEL2,highlightbackground=BORDER,highlightthickness=1); volume_box.pack(fill="x",padx=12,pady=(0,8)); tk.Label(volume_box,text="Audio Mix",bg=PANEL2,fg=TEXT,font=("Segoe UI",9,"bold")).pack(anchor="w",padx=10,pady=(8,4)); self._slider_row(volume_box,"Video sound %",self.original_volume_var,0,200); self._slider_row(volume_box,"Added voice %",self.added_volume_var,0,200)

        tts=tk.Frame(parent,bg=PANEL2,highlightbackground=BORDER,highlightthickness=1); tts.pack(fill="both",expand=True,padx=12,pady=(0,8)); tk.Label(tts,text="AI Voice / TTS",bg=PANEL2,fg=TEXT,font=("Segoe UI",9,"bold")).pack(anchor="w",padx=10,pady=(8,4))
        tabs=tk.Frame(tts,bg=PANEL2); tabs.pack(fill="x",padx=10); tk.Label(tabs,text="Text Input",bg=ACCENT2,fg="white",padx=12,pady=5,font=("Segoe UI",8,"bold")).pack(side="left"); tk.Label(tabs,text="Document Import",bg=PANEL,fg=MUTED,padx=12,pady=5,font=("Segoe UI",8)).pack(side="left",padx=2)
        self.text=ScrolledText(tts,height=5,bg=PANEL,fg=TEXT,insertbackground=TEXT,selectbackground=ACCENT2,wrap="word",relief="flat",borderwidth=0,font=("Segoe UI",9)); self.text.pack(fill="both",expand=True,padx=10,pady=7)
        self.lang_var=tk.StringVar(); self.voice_var=tk.StringVar(); self.rate=tk.IntVar(value=int(self.tts_settings.get("rate",0))); self.pitch=tk.IntVar(value=int(self.tts_settings.get("pitch",0))); self.lang_combo=self._combo_row(tts,"Language",self.lang_var,20,self.refresh_voices)
        sr=tk.Frame(tts,bg=PANEL2); sr.pack(fill="x",padx=10,pady=3); tk.Label(sr,text="Search",bg=PANEL2,fg=MUTED,width=10,anchor="w").pack(side="left"); self.voice_search=tk.Entry(sr,textvariable=self.voice_search_var,bg=PANEL,fg=TEXT,insertbackground=TEXT,relief="flat"); self.voice_search.pack(side="left",fill="x",expand=True,ipady=5); self.voice_search.bind("<KeyRelease>",self._filter_voices)
        self.voice_combo=self._combo_row(tts,"Voice",self.voice_var,28,None); self._slider_row(tts,"Speed",self.rate,-50,50); self._slider_row(tts,"Pitch",self.pitch,-20,20)
        actions=tk.Frame(tts,bg=PANEL2); actions.pack(fill="x",padx=10,pady=(5,9)); buttons=[("Type Audio",self.open_direct_audio,False),("Create Audio",self.create_tts,True),("Create .SRT",self.create_srt_file,False),("Download SRT",self.download_srt,False),("Favorite",self.favorite_voice,False),("Fit Timeline",self.fit_to_audio,False)]
        for col,(label,cmd,accent) in enumerate(buttons): ttk.Button(actions,text=label,command=cmd,style="Accent.TButton" if accent else "TButton").grid(row=col//3,column=col%3,sticky="ew",padx=2,pady=2)
        for col in range(3): actions.columnconfigure(col,weight=1)

    def _combo_row(self,parent,label,var,width,callback):
        row=tk.Frame(parent,bg=parent.cget("bg")); row.pack(fill="x",padx=10,pady=3); tk.Label(row,text=label,bg=parent.cget("bg"),fg=MUTED,width=10,anchor="w").pack(side="left"); combo=ttk.Combobox(row,textvariable=var,state="readonly",width=width); combo.pack(side="right",fill="x",expand=True); 
        if callback: combo.bind("<<ComboboxSelected>>",callback)
        return combo

    def _slider_row(self,parent,label,var,lo,hi):
        row=tk.Frame(parent,bg=parent.cget("bg")); row.pack(fill="x",padx=10,pady=2); tk.Label(row,text=label,bg=parent.cget("bg"),fg=MUTED,width=10,anchor="w").pack(side="left"); ttk.Scale(row,from_=lo,to=hi,variable=var,orient="horizontal").pack(side="left",fill="x",expand=True); tk.Label(row,textvariable=var,bg=parent.cget("bg"),fg=TEXT,width=5,anchor="e").pack(side="right")

    def _apply_theme_recursive(self, widget):
        try:
            cls = widget.winfo_class()
            if cls in ("Frame", "Labelframe"):
                widget.configure(bg=PANEL if widget.master != self else BG)
            elif cls == "Label":
                widget.configure(bg=widget.master.cget("bg"), fg=TEXT if widget.cget("fg") not in (MUTED, GREEN, RED) else widget.cget("fg"))
            elif cls == "Entry":
                widget.configure(bg=PANEL2, fg=TEXT, insertbackground=TEXT)
            elif cls == "Text":
                widget.configure(bg=PANEL2, fg=TEXT, insertbackground=TEXT, selectbackground=ACCENT2)
            elif cls == "Listbox":
                widget.configure(bg=PANEL2, fg=TEXT, selectbackground=ACCENT2, selectforeground="white", highlightbackground=BORDER)
            elif cls == "Canvas":
                widget.configure(bg=PANEL2 if widget != self.preview else ("#05070a" if self._theme_name == "dark" else "#dfe6ef"), highlightbackground=BORDER)
            elif cls == "Button":
                # Preserve the export accent button and danger buttons where possible.
                txt = str(widget.cget("text"))
                if "Export" in txt or "Create Audio" in txt or "Play" in txt:
                    widget.configure(bg=ACCENT2, fg="white", activebackground=ACCENT)
                else:
                    widget.configure(bg=PANEL2, fg=TEXT, activebackground=ACCENT, activeforeground="white")
        except Exception:
            pass
        for child in widget.winfo_children():
            self._apply_theme_recursive(child)

    def toggle_theme(self):
        self._theme_name = "light" if self._theme_name == "dark" else "dark"
        self._set_palette(self._theme_name)
        self._style()
        self.configure(bg=BG)
        self._apply_theme_recursive(self)
        if self.theme_button:
            self.theme_button.configure(text="☀  Theme" if self._theme_name == "dark" else "☾  Theme")
        self._draw_timeline(); self._draw_scrubber(sum(i.duration_ms for i in self.timeline)); self._update_preview()
        self.status.config(text=f"Switched to {self._theme_name} mode.")
        self._save_ui_settings()

    def _save_ui_settings(self):
        self.tts_settings["theme"] = self._theme_name
        try:
            atomic_json_save(Path(os.environ.get("APPDATA", Path.home())) / APP_NAME / "settings.json", self.tts_settings)
        except Exception:
            pass

    def open_settings(self):
        win=tk.Toplevel(self); win.title("AudioVerse Settings"); win.geometry("460x300"); win.resizable(False,False); win.configure(bg=PANEL); win.transient(self)
        tk.Label(win,text="Settings",bg=PANEL,fg=TEXT,font=("Segoe UI",16,"bold")).pack(anchor="w",padx=22,pady=(20,5)); tk.Label(win,text="Appearance and project preferences",bg=PANEL,fg=MUTED).pack(anchor="w",padx=22)
        box=tk.Frame(win,bg=PANEL2,highlightbackground=BORDER,highlightthickness=1); box.pack(fill="x",padx=22,pady=18)
        tk.Label(box,text="Appearance",bg=PANEL2,fg=TEXT,font=("Segoe UI",10,"bold")).pack(anchor="w",padx=12,pady=(10,5))
        mode=tk.StringVar(value=self._theme_name)
        for value,label in (("dark","Dark mode"),("light","Light mode")):
            tk.Radiobutton(box,text=label,variable=mode,value=value,bg=PANEL2,fg=TEXT,selectcolor=ACCENT2,activebackground=PANEL2,activeforeground=TEXT).pack(anchor="w",padx=12,pady=2)
        def apply():
            if mode.get()!=self._theme_name: self.toggle_theme()
            win.destroy()
        ttk.Button(win,text="Apply",style="Accent.TButton",command=apply).pack(side="right",padx=22,pady=8); ttk.Button(win,text="Close",command=win.destroy).pack(side="right",pady=8)

    def rename_project(self):
        self.project_name_var.set(self.project_name_var.get().strip() or "Untitled Project"); self.status.config(text=f"Project name: {self.project_name_var.get()}")

    def new_project(self):
        if (self.timeline or self.audio_path) and not messagebox.askyesno("New project", "Clear the current project and start a new one?"): return
        self.timeline=[]; self.audio_path=""; self.srt_path=""; self.selected_index=None; self.playhead_ms=0; self.project_name_var.set("Untitled Project"); self.audio_label.config(text="No audio attached"); self.listen_audio_btn.config(state="disabled"); self.stop_audio_btn.config(state="disabled"); self.remove_audio_btn.config(state="disabled"); self.delete_audio_btn.config(state="disabled"); self._refresh_library(); self._refresh_timeline(); self.status.config(text="New project created.")

    def open_project(self):
        p=filedialog.askopenfilename(filetypes=[("AudioVerse Project","*.json"),("All files","*.*")])
        if not p: return
        try:
            data=load_json(Path(p),{})
            self.timeline=[TimelineItem(**{**x, "repeat_count": int(x.get("repeat_count", 0) or 0)}) for x in data.get("timeline",[])]; self.audio_path=data.get("audio_path",""); self.srt_path=data.get("srt_path",""); self.audio_start_var.set(str(data.get("audio_start_sec","1"))); self.audio_end_var.set(str(data.get("audio_end_sec","0"))); self.project_name_var.set(data.get("project_name") or Path(p).stem)
            self.selected_index=0 if self.timeline else None
            if self.audio_path and Path(self.audio_path).exists(): self._attach_audio(self.audio_path)
            else: self.audio_label.config(text="No audio attached")
            self._refresh_timeline(); self.status.config(text=f"Opened project: {Path(p).name}")
        except Exception as e: messagebox.showerror("Open project",str(e))

    # ---------- library ----------
    def _refresh_library(self):
        self.lib.delete(0, "end")
        query = getattr(self, "library_search_var", tk.StringVar()).get().strip().lower() if hasattr(self, "library_search_var") else ""
        for c in self.library.clips:
            if query and query not in c.name.lower():
                continue
            icon = "♪" if Path(c.path).suffix.lower() in AUDIO_EXTS else "▣"
            self.lib.insert("end", f"{icon}  {c.name}\n     {ms_to_time(c.duration_ms)}  ·  {c.width or 0}×{c.height or 0}")

    def _import_videos_async(self, paths, source_label="Import"):
        if self.import_in_progress:
            messagebox.showinfo("Import in progress", "Please wait for the current video import to finish.")
            return
        # De-duplicate before probing so a large final export is not unnecessarily scanned twice.
        existing = {str(Path(c.path).resolve()).lower() for c in self.library.clips}
        unique = []
        seen = set(existing)
        for raw in paths:
            p = str(Path(raw).resolve())
            if Path(p).suffix.lower() not in {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts"}:
                continue
            if p.lower() in seen:
                continue
            seen.add(p.lower()); unique.append(p)
        if not unique:
            self.status.config(text="No new video clips to import.")
            return

        self.import_in_progress = True
        self.import_started_at = time.time()
        self.export_progress.configure(mode="determinate", maximum=100)
        self._set_export_progress(0)
        self.status.config(text=f"{source_label}: preparing 0%")

        def worker():
            results = []
            errors = []
            total = len(unique)
            for n, path in enumerate(unique, 1):
                try:
                    # probe_clip is intentionally kept off the Tk main thread. Final exported
                    # videos can be large and ffprobe may take several seconds.
                    clip = probe_clip(path)
                    if clip.duration_ms <= 0:
                        raise RuntimeError("Video has no readable duration.")
                    results.append(clip)
                except Exception as e:
                    errors.append(f"{Path(path).name}: {e}")
                pct = int(n * 100 / total)
                elapsed = time.time() - self.import_started_at
                def update(pct=pct, n=n, total=total, elapsed=elapsed):
                    self._set_export_progress(pct)
                    self.status.config(text=f"{source_label}: reading {n}/{total} · {pct}% · {self._format_seconds(elapsed)}")
                self.after(0, update)

            def finish():
                self.import_in_progress = False
                self._set_export_progress(100 if results else 0)
                if results:
                    self.library.clips.extend(results)
                    self.library.save()
                    self._refresh_library()
                elapsed = time.time() - self.import_started_at
                if errors and results:
                    messagebox.showwarning("Import finished with warnings",
                        f"Imported {len(results)} of {len(unique)} video(s).\n\n" + "\n".join(errors[:8]))
                elif errors and not results:
                    messagebox.showerror("Import failed", "No video could be imported.\n\n" + "\n".join(errors[:8]))
                self.status.config(text=f"Imported {len(results)} video(s) · took {self._format_seconds(elapsed)}" if results else "Video import failed.")
            self.after(0, finish)

        threading.Thread(target=worker, daemon=True).start()

    def add_clips(self):
        paths = filedialog.askopenfilenames(title="Choose video clips", filetypes=[("Video", " ".join(VIDEO_EXTS)), ("All files", "*.*")])
        if paths:
            self._import_videos_async(paths, "Importing clips")

    def add_folder(self):
        d = filedialog.askdirectory(title="Choose a video folder")
        if not d: return
        paths = [str(p) for p in Path(d).iterdir() if p.is_file() and p.suffix.lower() in {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts"}]
        self._import_videos_async(paths, "Scanning folder")

    def remove_library(self):
        indices = list(self.lib.curselection())
        if not indices:
            return
        # Remove the imported video from AudioVerse's library and from the
        # current timeline. The original video file on disk is never deleted.
        removed_clips = [self.library.clips[i] for i in indices if 0 <= i < len(self.library.clips)]
        removed_paths = {c.path for c in removed_clips}
        if not removed_clips:
            return
        for clip in removed_clips:
            self.library.remove(clip)
        self.timeline = [item for item in self.timeline if item.path not in removed_paths]
        self.selected_index = None
        self.playhead_ms = min(self.playhead_ms, sum(x.duration_ms for x in self.timeline))
        self._refresh_library()
        self._refresh_timeline()
        self.status.config(text=f"Removed {len(removed_clips)} imported video(s) from AudioVerse. Source files were kept.")

    def add_selected(self):
        indices = list(self.lib.curselection())
        if not indices:
            return
        added = 0
        first_index = len(self.timeline)
        for idx in indices:
            if 0 <= idx < len(self.library.clips):
                c = self.library.clips[idx]
                if c.duration_ms > 0:
                    self.timeline.append(TimelineItem(c.path, c.name, 0, c.duration_ms, c.duration_ms))
                    added += 1
        if added:
            self._refresh_timeline(select=first_index + added - 1)
            self.status.config(text=f"Added {added} clip(s) to the timeline.")

    def _library_press(self, event):
        self.drag_source = "library"
        self.drag_index = self.lib.nearest(event.y)

    def _library_drag(self, event):
        if self.drag_source == "library":
            self.status.config(text="Release over the timeline to add this clip.")

    def _library_release(self, event):
        if self.drag_source != "library": return
        x, y = self.winfo_pointerx(), self.winfo_pointery()
        target = self.winfo_containing(x, y)
        if target is not None and (target == self.timeline_canvas or str(target).startswith(str(self.timeline_canvas))):
            i = self.drag_index
            if 0 <= i < len(self.library.clips):
                c = self.library.clips[i]
                insert_at = self._timeline_index_from_x(self.timeline_canvas.canvasx(self.timeline_canvas.winfo_pointerx()))
                item = TimelineItem(c.path, c.name, 0, c.duration_ms, c.duration_ms)
                self.timeline.insert(max(0, min(insert_at, len(self.timeline))), item)
                self._refresh_timeline(select=max(0, min(insert_at, len(self.timeline)-1)))
        self.drag_source = None

    # ---------- timeline ----------
    def _refresh_timeline(self, select=None):
        self._draw_timeline()
        total = sum(x.duration_ms for x in self.timeline)
        self.total_label.config(text=ms_to_time(total))
        if select is not None and self.timeline:
            self.selected_index = select
        elif not self.timeline:
            self.selected_index = None
        self._update_selected_fields()
        self._update_preview()

    def _timeline_geometry(self):
        total = max(1, sum(x.duration_ms for x in self.timeline))
        width = max(400, self.timeline_canvas.winfo_width() - 24)
        x0 = 12
        rects = []
        x = x0
        for i, it in enumerate(self.timeline):
            w = max(52, width * it.duration_ms / total)
            rects.append((i, x, x+w, it.duration_ms, total))
            x += w + 3
        return rects, total

    def _draw_timeline(self):
        if not hasattr(self, "timeline_canvas"): return
        c = self.timeline_canvas; c.delete("all")
        rects, total = self._timeline_geometry(); self._timeline_rects = rects
        c.create_text(12, 12, anchor="w", text="VIDEO", fill=MUTED, font=("Segoe UI", 8, "bold"))
        y1, y2 = 34, 98
        for i, x1, x2, dur, _ in rects:
            selected = i == getattr(self, "selected_index", None)
            fill = "#244b88" if selected else "#1a2b40"
            outline = ACCENT if selected else BORDER
            c.create_rectangle(x1, y1, x2, y2, fill=fill, outline=outline, width=2 if selected else 1)
            name = self.timeline[i].name
            c.create_text((x1+x2)/2, 52, text=name[:22], fill=TEXT, font=("Segoe UI", 8, "bold"))
            c.create_text((x1+x2)/2, 75, text=ms_to_time(dur), fill="#b8c6d8", font=("Consolas", 8))
            if selected:
                c.create_rectangle(x1, y1, min(x1+7, x2), y2, fill=ACCENT, outline="")
                c.create_rectangle(max(x2-7, x1), y1, x2, y2, fill=ACCENT, outline="")

        c.create_text(12, 111, anchor="w", text="AUDIO", fill=MUTED, font=("Segoe UI", 8, "bold"))
        ax1, ax2 = 12, max(12, c.winfo_width()-12)
        c.create_rectangle(ax1, 124, ax2, 160, fill="#18231f" if self.audio_path else "#151b24", outline="#2c483b" if self.audio_path else BORDER)
        if self.audio_path:
            c.create_text((ax1+ax2)/2, 142, text=Path(self.audio_path).name, fill=GREEN, font=("Segoe UI", 8, "bold"))
        else:
            c.create_text((ax1+ax2)/2, 142, text="Attach narration audio", fill=MUTED, font=("Segoe UI", 8))

        if total:
            px = 12 + (self.playhead_ms / total) * max(1, c.winfo_width()-24)
            c.create_line(px, 20, px, 170, fill=RED, width=2)
            c.create_polygon(px-5, 20, px+5, 20, px, 28, fill=RED, outline="")

    def _timeline_index_from_x(self, x):
        for i, x1, x2, *_ in self._timeline_rects:
            if x <= x2: return i
        return len(self.timeline)

    def _timeline_hit(self, x, y):
        for i, x1, x2, *_ in self._timeline_rects:
            if x1 <= x <= x2 and 30 <= y <= 105:
                if i == getattr(self, "selected_index", None):
                    if abs(x-x1) < 9: return i, "left"
                    if abs(x-x2) < 9: return i, "right"
                return i, "body"
        return None, None

    def _timeline_press(self, event):
        x = self.timeline_canvas.canvasx(event.x); y = self.timeline_canvas.canvasy(event.y)
        i, handle = self._timeline_hit(x, y)
        if i is None:
            self._seek_from_timeline_x(x); return
        self.selected_index = i; self.drag_handle = handle; self.drag_item_index = i
        self.drag_start_x = x
        self.drag_item_start_ms = self.playhead_ms
        self._update_selected_fields(); self._draw_timeline()

    def _timeline_motion(self, event):
        if self.drag_item_index is None: return
        x = self.timeline_canvas.canvasx(event.x)
        rects, total = self._timeline_geometry()
        i = self.drag_item_index
        if self.drag_handle in ("left", "right"):
            delta = int((x-self.drag_start_x) / max(1, self.timeline_canvas.winfo_width()-24) * total)
            it = self.timeline[i]
            if self.drag_handle == "left":
                it.in_ms = max(0, min(it.out_ms-40, it.in_ms+delta))
            else:
                it.out_ms = min(it.source_duration_ms, max(it.in_ms+40, it.out_ms+delta))
            self.drag_start_x = x
            self._refresh_timeline(select=i)
            return
        if self.drag_handle == "body":
            target = self._timeline_index_from_x(x)
            if target != i and 0 <= target <= len(self.timeline)-1:
                item = self.timeline.pop(i); self.timeline.insert(target, item); self.selected_index = target; self.drag_item_index = target; self._refresh_timeline(select=target)

    def _timeline_release(self, event):
        self.drag_item_index = None; self.drag_handle = None

    def move_selected(self, direction):
        """Move the selected video clip one position left or right in the timeline."""
        i = getattr(self, "selected_index", None)
        if i is None or not self.timeline:
            return
        target = i + direction
        if target < 0 or target >= len(self.timeline):
            return
        item = self.timeline.pop(i)
        self.timeline.insert(target, item)
        self.selected_index = target
        self.status.config(text=f"Moved clip to position {target + 1} of {len(self.timeline)}.")
        self._refresh_timeline(select=target)

    def _timeline_double(self, event):
        x = self.timeline_canvas.canvasx(event.x); y = self.timeline_canvas.canvasy(event.y)
        i, _ = self._timeline_hit(x, y)
        if i is not None:
            self.selected_index = i
            self._update_selected_fields()

    def _seek_from_timeline_x(self, x):
        total = sum(i.duration_ms for i in self.timeline)
        if total <= 0: return
        self.playhead_ms = max(0, min(total, int((x-12) / max(1, self.timeline_canvas.winfo_width()-24) * total)))
        self._update_preview()

    # ---------- preview ----------
    def _preview_seek(self, event):
        if not self.timeline: return
        total = sum(i.duration_ms for i in self.timeline)
        self.playhead_ms = max(0, min(total, int(event.x / max(1, self.preview.winfo_width()) * total)))
        self._update_preview()

    def _scrubber_click(self, event):
        total = sum(i.duration_ms for i in self.timeline)
        if total:
            self.playhead_ms = max(0, min(total, int(event.x / max(1, self.scrubber.winfo_width()) * total)))
            self._update_preview()

    def _find_at_timeline_time(self, ms):
        """Map a timeline timestamp to exactly one clip.

        The old <= boundary check selected the previous clip at an exact clip
        boundary and then asked FFmpeg for a frame at that clip's duration.
        That timestamp is already past the last decodable frame, which caused
        the preview to go blank between clips. Boundaries now belong to the
        following clip (except at the absolute end of the timeline).
        """
        pos = 0
        for i, it in enumerate(self.timeline):
            end = pos + it.duration_ms
            if ms < end or i == len(self.timeline) - 1:
                local = max(0, min(it.duration_ms, ms - pos))
                if it.duration_ms > 1:
                    local = min(local, it.duration_ms - 1)
                return i, it, local
            pos = end
        return None, None, 0

    def _stop_preview_decoder(self):
        """Stop the persistent preview decoder without touching source files."""
        with getattr(self, "_preview_lock", threading.Lock()):
            proc = self._preview_proc
            self._preview_proc = None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=0.35)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if getattr(self, "_preview_ui_job", None) is not None:
            try: self.after_cancel(self._preview_ui_job)
            except Exception: pass
            self._preview_ui_job = None
        with self._preview_lock:
            self._preview_latest = None

    def _preview_command(self, item, local_ms, realtime):
        """Build a low-memory continuous decoder command.

        Preview is deliberately only 640x360 RGB frames at 30 fps. The source
        file is never modified and export still uses the original source.
        """
        ffmpeg = ffmpeg_path()
        source_ms = max(0, item.in_ms + local_ms)
        remaining_ms = max(1, item.duration_ms - local_ms)
        args = [ffmpeg, "-hide_banner", "-loglevel", "error"]
        if realtime:
            # Do not throttle FFmpeg with -re. The UI consumes the newest decoded
            # frame at a steady rate; -re can make seeking/clip transitions appear
            # to stop and start on slower machines.
            pass
        args += [
            "-ss", f"{source_ms / 1000.0:.3f}",
            "-i", item.path,
            "-t", f"{remaining_ms / 1000.0:.3f}",
            "-an", "-sn", "-dn",
            "-vf", "scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2,fps=30",
            "-pix_fmt", "rgb24",
            "-f", "rawvideo",
            "pipe:1",
        ]
        if not realtime:
            # For a paused seek, only decode the first requested frame.
            args[-1:-1] = ["-frames:v", "1"]
        return args

    def _show_raw_preview_frame(self, raw, token):
        if token != self._preview_token or not self.winfo_exists():
            return
        try:
            img = Image.frombytes("RGB", (self._preview_frame_w, self._preview_frame_h), raw)
            maxw = max(200, self.preview.winfo_width() - 8)
            maxh = max(150, self.preview.winfo_height() - 8)
            img.thumbnail((maxw, maxh), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            self.preview_photo = photo
            self.preview.delete("all")
            self.preview.create_image(self.preview.winfo_width()/2, self.preview.winfo_height()/2, image=photo, anchor="center")
        except Exception as exc:
            self._show_preview_error(str(exc), token)

    def _preview_paused_worker(self, item, local, token):
        try:
            proc = subprocess.Popen(
                self._preview_command(item, local, False),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                bufsize=0,
            )
            with self._preview_lock:
                self._preview_proc = proc
            frame_size = self._preview_frame_w * self._preview_frame_h * 3
            raw = proc.stdout.read(frame_size)
            if token == self._preview_token and raw and len(raw) == frame_size:
                self.after(0, lambda r=raw, t=token: self._show_raw_preview_frame(r, t))
            err = proc.stderr.read().decode("utf-8", "replace").strip()
            proc.wait(timeout=1)
            if token == self._preview_token and not raw and err:
                self.after(0, lambda e=err, t=token: self._show_preview_error(e[-500:], t))
        except Exception as exc:
            if token == self._preview_token:
                self.after(0, lambda e=str(exc), t=token: self._show_preview_error(e, t))
        finally:
            with self._preview_lock:
                if 'proc' in locals() and self._preview_proc is proc:
                    self._preview_proc = None

    def _preview_play_worker(self, item, local, token, timeline_start_ms):
        proc = None
        try:
            proc = subprocess.Popen(
                self._preview_command(item, local, True),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                bufsize=0,
            )
            with self._preview_lock:
                self._preview_proc = proc
            frame_size = self._preview_frame_w * self._preview_frame_h * 3
            frame_ms = 1000.0 / self._preview_fps
            frame_index = 0
            # Do not queue hundreds of Tk callbacks. Keep only the newest frame;
            # the UI consumes it at a steady display rate. This removes the
            # stop-by-stop playback caused by an overloaded Tk event queue.
            while self.playing and token == self._preview_token:
                raw = proc.stdout.read(frame_size)
                if not raw or len(raw) != frame_size:
                    break
                timeline_ms = int(timeline_start_ms + local + frame_index * frame_ms)
                frame_index += 1
                with self._preview_lock:
                    self._preview_latest = (raw, timeline_ms)
                    self._preview_latest_token = token
            try:
                proc.wait(timeout=0.5)
            except Exception:
                pass
            if self.playing and token == self._preview_token:
                self.after(0, self._advance_to_next_clip)
        except Exception as exc:
            if token == self._preview_token and self.playing:
                self.after(0, lambda e=str(exc), t=token: self._show_preview_error(e, t))
        finally:
            with self._preview_lock:
                if self._preview_proc is proc:
                    self._preview_proc = None

    def _preview_ui_tick(self):
        if not getattr(self, "playing", False):
            self._preview_ui_job = None
            return
        with self._preview_lock:
            latest = self._preview_latest if self._preview_latest_token == self._preview_token else None
            self._preview_latest = None
        if latest:
            raw, timeline_ms = latest
            self._accept_preview_frame(raw, self._preview_token, timeline_ms)
        self._preview_ui_job = self.after(15, self._preview_ui_tick)

    def _accept_preview_frame(self, raw, token, timeline_ms):
        if token != self._preview_token or not self.playing:
            return
        total = sum(i.duration_ms for i in self.timeline)
        self.playhead_ms = max(0, min(total, timeline_ms))
        self.time_label.config(text=f"{ms_to_time(self.playhead_ms)} / {ms_to_time(total)}")
        self._draw_timeline(); self._draw_scrubber(total)
        self._show_raw_preview_frame(raw, token)

    def _advance_to_next_clip(self):
        if not self.playing or not self.timeline:
            return
        total = sum(i.duration_ms for i in self.timeline)
        if self.playhead_ms >= total - 1:
            self.playing = False
            self.play_btn.config(text="▶  Play")
            self.playhead_ms = total
            self._update_preview()
            return
        i, item, local = self._find_at_timeline_time(self.playhead_ms + 1)
        if item is None:
            self.playing = False
            self.play_btn.config(text="▶  Play")
            return
        # Recalculate the exact timeline start of this clip.
        start = sum(x.duration_ms for x in self.timeline[:i])
        self.playhead_ms = max(start, self.playhead_ms)
        self._start_preview_decoder(i, item, local, start)

    def _start_preview_decoder(self, index, item, local, timeline_start):
        self._stop_preview_decoder()
        self._preview_token += 1
        token = self._preview_token
        with self._preview_lock:
            self._preview_latest = None
            self._preview_latest_token = token
        if self._preview_ui_job is not None:
            try: self.after_cancel(self._preview_ui_job)
            except Exception: pass
            self._preview_ui_job = None
        self.status.config(text=f"Preview · {item.name} · source {ms_to_time(item.in_ms + local)} · 640×360")
        if self.playing:
            self._preview_thread = threading.Thread(
                target=self._preview_play_worker,
                args=(item, local, token, timeline_start),
                daemon=True,
            )
        else:
            self._preview_thread = threading.Thread(
                target=self._preview_paused_worker,
                args=(item, local, token),
                daemon=True,
            )
        self._preview_thread.start()
        if self.playing:
            self._preview_ui_job = self.after(15, self._preview_ui_tick)

    def _update_preview(self):
        if not hasattr(self, "preview"): return
        self._stop_preview_decoder()
        total = sum(i.duration_ms for i in self.timeline)
        self.time_label.config(text=f"{ms_to_time(self.playhead_ms)} / {ms_to_time(total)}")
        self._draw_timeline(); self._draw_scrubber(total)
        if not self.timeline:
            self._preview_token += 1
            self.preview.delete("all")
            self.preview.create_text(self.preview.winfo_width()/2, self.preview.winfo_height()/2, text="Add a clip to preview", fill=MUTED, font=("Segoe UI", 13))
            return
        i, item, local = self._find_at_timeline_time(self.playhead_ms)
        if item is None: return
        start = sum(x.duration_ms for x in self.timeline[:i])
        self._start_preview_decoder(i, item, local, start)

    def _show_preview_error(self, msg, token):
        if token != self._preview_token: return
        self.preview.delete("all")
        self.preview.create_text(self.preview.winfo_width()/2, self.preview.winfo_height()/2, text="Preview unavailable\n" + msg[:160], fill="#f3a7ae", justify="center")

    def _draw_scrubber(self, total):
        c = self.scrubber; c.delete("all")
        w = max(1, c.winfo_width()); y = 10
        c.create_line(0, y, w, y, fill=BORDER, width=5)
        if total:
            x = w * self.playhead_ms / total
            c.create_line(0, y, x, y, fill=ACCENT, width=5)
            c.create_oval(x-5, y-5, x+5, y+5, fill=ACCENT, outline="")

    def toggle_play(self):
        if not self.timeline: return
        self.playing = not self.playing
        self.play_btn.config(text="❚❚  Pause" if self.playing else "▶  Play")
        self._stop_preview_decoder()
        self._preview_token += 1
        if self.playing:
            i, item, local = self._find_at_timeline_time(self.playhead_ms)
            if item is not None:
                start = sum(x.duration_ms for x in self.timeline[:i])
                self._start_preview_decoder(i, item, local, start)
        else:
            self._update_preview()

    def seek(self, ms):
        self.playhead_ms = max(0, min(sum(i.duration_ms for i in self.timeline), int(ms)))
        self._stop_preview_decoder()
        self._preview_token += 1
        self._update_preview()

    # ---------- editing ----------
    def _update_selected_fields(self):
        i = getattr(self, "selected_index", None)
        if i is None or i >= len(self.timeline):
            self.sel_label.config(text="None"); return
        it = self.timeline[i]
        self.sel_label.config(text=it.name)
        self.in_var.set(str(it.in_ms)); self.out_var.set(str(it.out_ms))
        if hasattr(self, "repeat_var"):
            self.repeat_var.set(bool(getattr(it, "repeat", False)))
            self.repeat_count_var.set(max(0, int(getattr(it, "repeat_count", 0) or 0)))

    def toggle_selected_repeat(self):
        i = getattr(self, "selected_index", None)
        if i is None or not (0 <= i < len(self.timeline)):
            return
        self.timeline[i].repeat = bool(self.repeat_var.get())
        if not self.timeline[i].repeat:
            self.timeline[i].repeat_count = 0
            self.repeat_count_var.set(0)
        self._draw_timeline()
        state = "allowed to repeat" if self.timeline[i].repeat else "will NOT repeat"
        count = getattr(self.timeline[i], "repeat_count", 0)
        self.status.config(text=f"{self.timeline[i].name}: {state} · max {count} extra copies when fitting to audio.")

    def apply_repeat_count(self):
        i = getattr(self, "selected_index", None)
        if i is None or not (0 <= i < len(self.timeline)):
            return
        try:
            count = max(0, min(999, int(self.repeat_count_var.get())))
        except Exception:
            count = 0
            self.repeat_count_var.set(0)
        self.timeline[i].repeat_count = count
        self.timeline[i].repeat = count > 0
        self.repeat_var.set(self.timeline[i].repeat)
        self._draw_timeline()
        self.status.config(text=f"{self.timeline[i].name}: {count} extra repeat(s) allowed when fitting to audio.")

    def apply_trim(self):
        i = getattr(self, "selected_index", None)
        if i is None: return
        try: a, b = int(self.in_var.get()), int(self.out_var.get())
        except ValueError: return messagebox.showerror("Trim", "In/Out must be integer milliseconds.")
        it = self.timeline[i]
        if a < 0 or b <= a or b > it.source_duration_ms:
            return messagebox.showerror("Trim", "Invalid trim range.")
        it.in_ms, it.out_ms = a, b; self._refresh_timeline(select=i)

    def split_at_playhead(self):
        i, it, local = self._find_at_timeline_time(self.playhead_ms)
        if it is None:
            return
        if local <= 40 or local >= it.duration_ms - 40:
            self.status.config(text="Move the playhead inside a clip before splitting.")
            return
        cut = it.in_ms + local
        left = TimelineItem(it.path, it.name + " [A]", it.in_ms, cut, it.source_duration_ms)
        right = TimelineItem(it.path, it.name + " [B]", cut, it.out_ms, it.source_duration_ms)
        self.timeline[i:i+1] = [left, right]
        self._refresh_timeline(select=i+1)
        self.status.config(text=f"Split '{it.name}' into two clips. Select either part and use Delete selected.")

    def duplicate(self):
        i = getattr(self, "selected_index", None)
        if i is not None:
            self.timeline.insert(i+1, TimelineItem(**self.timeline[i].to_dict())); self._refresh_timeline(select=i+1)

    def delete_timeline(self):
        i = getattr(self, "selected_index", None)
        if i is None or not (0 <= i < len(self.timeline)):
            return
        removed = self.timeline.pop(i)
        new_index = min(i, len(self.timeline) - 1) if self.timeline else None
        self._refresh_timeline(select=new_index)
        self.status.config(text=f"Deleted timeline clip: {removed.name}")

    def fit_to_audio(self, prompt=False):
        """Ask which existing clips may repeat, then build a visible finite queue.
        Original timeline order is preserved. Allowed repeat clips are cycled between
        the original clips; the final original clip remains the final clip whenever possible.
        """
        if not self.audio_path:
            return messagebox.showwarning("Fit to Audio", "Import an audio file first.")
        if not self.timeline:
            return messagebox.showwarning("Fit to Audio", "Add videos to the timeline first.")
        try:
            start_ms, end_ms = self.get_audio_timing_ms()
        except ValueError as e:
            return messagebox.showerror("Audio timing", str(e))
        audio_duration = media_duration_ms(self.audio_path)
        target = start_ms + audio_duration + end_ms
        if target <= 0: return

        # If already longer, trim from the end only; no repeat dialog is needed.
        current = sum(x.duration_ms for x in self.timeline)
        if current >= target:
            excess = current - target
            for idx in range(len(self.timeline)-1, -1, -1):
                if excess <= 0: break
                it = self.timeline[idx]
                if it.duration_ms <= excess:
                    excess -= it.duration_ms; self.timeline.pop(idx)
                else:
                    it.out_ms -= excess; excess = 0
            self._refresh_timeline()
            self._show_queue_popup("Timeline Queue", self.timeline)
            return

        selected = self._ask_repeat_clips()
        if selected is None:
            self.status.config(text="Fit to Audio cancelled. Timeline unchanged.")
            return

        originals = [TimelineItem(**x.to_dict()) for x in self.timeline]
        repeat_sources = [originals[i] for i in selected if 0 <= i < len(originals)]
        needed = target - current
        queue = list(originals)
        if repeat_sources:
            # Insert repeat copies immediately before the final original clip.
            insert_at = max(0, len(queue)-1)
            r = 0
            while needed > 0:
                src = repeat_sources[r % len(repeat_sources)]
                copy = TimelineItem(**src.to_dict())
                copy.repeat = False; copy.repeat_count = 0
                if copy.duration_ms <= needed:
                    queue.insert(insert_at, copy); insert_at += 1; needed -= copy.duration_ms
                else:
                    copy.out_ms = copy.in_ms + needed
                    if copy.duration_ms > 0:
                        queue.insert(insert_at, copy)
                    needed = 0
                r += 1
        self.timeline = queue
        self.playhead_ms = min(self.playhead_ms, sum(x.duration_ms for x in self.timeline))
        self._refresh_timeline()
        self._show_queue_popup("Fit to Audio • New Queue", self.timeline)
        self.status.config(text=f"Fit complete: {len(self.timeline)} clips in queue · {ms_to_time(sum(x.duration_ms for x in self.timeline))}")

    def _ask_repeat_clips(self):
        """Return selected original clip indexes, or None on cancel."""
        win = tk.Toplevel(self); win.title("Fit to Audio • Choose Repeat Clips"); win.geometry("520x520"); win.configure(bg=PANEL); win.transient(self); win.grab_set()
        tk.Label(win, text="Which clips may repeat?", bg=PANEL, fg=TEXT, font=("Segoe UI", 16, "bold")).pack(anchor="w", padx=20, pady=(18,4))
        tk.Label(win, text="The clips you select below are the ONLY clips AudioVerse may repeat. Every original clip stays in the queue once.", bg=PANEL, fg=MUTED, wraplength=470, justify="left").pack(anchor="w", padx=20, pady=(0,14))
        body=tk.Frame(win,bg=PANEL2,highlightbackground=BORDER,highlightthickness=1); body.pack(fill="both",expand=True,padx=20,pady=(0,12))
        vars=[]
        for i,it in enumerate(self.timeline):
            v=tk.BooleanVar(value=True); vars.append(v)
            tk.Checkbutton(body,text=f"Clip {i+1}  •  {it.name}  •  {ms_to_time(it.duration_ms)}",variable=v,bg=PANEL2,fg=TEXT,selectcolor=ACCENT2,activebackground=PANEL2,activeforeground=TEXT,anchor="w",font=("Segoe UI",9)).pack(fill="x",padx=12,pady=7)
        result=[None]
        def all_on():
            for v in vars: v.set(True)
        def none_on():
            for v in vars: v.set(False)
        def go():
            result[0]=[i for i,v in enumerate(vars) if v.get()]
            win.grab_release(); win.destroy()
        buttons=tk.Frame(win,bg=PANEL); buttons.pack(fill="x",padx=20,pady=(0,18))
        ttk.Button(buttons,text="Select All",command=all_on).pack(side="left")
        ttk.Button(buttons,text="Clear",command=none_on).pack(side="left",padx=6)
        ttk.Button(buttons,text="Cancel",command=lambda:(win.grab_release(),win.destroy())).pack(side="right")
        ttk.Button(buttons,text="Build Queue",style="Accent.TButton",command=go).pack(side="right",padx=6)
        self.wait_window(win)
        return result[0]

    def _show_queue_popup(self, title, queue):
        win=tk.Toplevel(self); win.title(title); win.geometry("560x620"); win.configure(bg=PANEL); win.transient(self); win.grab_set()
        tk.Label(win,text="New Playback Queue",bg=PANEL,fg=TEXT,font=("Segoe UI",16,"bold")).pack(anchor="w",padx=20,pady=(18,4))
        tk.Label(win,text="This is the exact clip order used by the timeline/export.",bg=PANEL,fg=MUTED).pack(anchor="w",padx=20,pady=(0,12))
        frame=tk.Frame(win,bg=PANEL2,highlightbackground=BORDER,highlightthickness=1); frame.pack(fill="both",expand=True,padx=20,pady=(0,18))
        lb=tk.Listbox(frame,bg=PANEL2,fg=TEXT,selectbackground=ACCENT2,selectforeground="white",relief="flat",font=("Segoe UI",10),activestyle="none",borderwidth=0)
        sb=tk.Scrollbar(frame,command=lb.yview); lb.configure(yscrollcommand=sb.set); sb.pack(side="right",fill="y"); lb.pack(fill="both",expand=True,padx=4,pady=4)
        for n,it in enumerate(queue,1): lb.insert("end",f"{n:02d}   {it.name}   •   {ms_to_time(it.duration_ms)}")
        # Intentionally no edit/delete/duplicate controls in this queue view.
        ttk.Button(win,text="Close",command=lambda:(win.grab_release(),win.destroy())).pack(pady=(0,18))
        win.protocol("WM_DELETE_WINDOW",lambda:(win.grab_release(),win.destroy()))

    def _fullscreen_preview(self):
        win=tk.Toplevel(self); win.title("AudioVerse Preview"); win.configure(bg="#05070a"); win.attributes("-fullscreen", True)
        c=tk.Canvas(win,bg="#05070a",highlightthickness=0); c.pack(fill="both",expand=True)
        tk.Label(win,text="Press Esc to exit fullscreen",bg="#05070a",fg="#9aa8ba").place(relx=.5,rely=.96,anchor="center")
        def draw():
            try:
                if self.preview_photo:
                    c.delete("all"); c.create_image(c.winfo_width()/2,c.winfo_height()/2,image=self.preview_photo,anchor="center")
            except Exception: pass
        win.bind("<Escape>",lambda e: win.destroy()); win.bind("<Configure>",lambda e: draw()); self.after(30,draw)

    # ---------- audio / tts ----------
    # ---------- audio / tts ----------
    def get_audio_timing_ms(self):
        """Return non-negative audio start/end padding in milliseconds."""
        def parse(value, label):
            raw = str(value).strip()
            if raw == "":
                return 0
            try:
                sec = float(raw)
            except ValueError:
                raise ValueError(f"{label} timing must be a number of seconds.")
            if sec < 0:
                raise ValueError(f"{label} timing cannot be negative.")
            return int(round(sec * 1000))
        return parse(self.audio_start_var.get(), "Start"), parse(self.audio_end_var.get(), "End")

    def _update_audio_timing_info(self):
        try:
            start_ms, end_ms = self.get_audio_timing_ms()
        except ValueError:
            self.audio_timing_info.config(text="Enter valid non-negative seconds for Start and End.")
            return
        if not self.audio_path or not Path(self.audio_path).exists():
            self.audio_timing_info.config(text=f"Start: {start_ms/1000:g}s · End: {end_ms/1000:g}s")
            return
        dur = media_duration_ms(self.audio_path)
        total = start_ms + dur + end_ms
        self.audio_timing_info.config(
            text=f"Start: {start_ms/1000:g}s · End: {end_ms/1000:g}s · Audio span: {ms_to_time(dur)} · Video target: {ms_to_time(total)}"
        )

    def apply_audio_timing(self):
        if not self.audio_path:
            return messagebox.showwarning("Audio timing", "Attach or create an audio track first.")
        try:
            start_ms, end_ms = self.get_audio_timing_ms()
        except ValueError as e:
            return messagebox.showerror("Audio timing", str(e))
        self._update_audio_timing_info()
        if not self.timeline:
            self.status.config(text=f"Audio timing set: starts at {start_ms/1000:g}s, ends {end_ms/1000:g}s after audio.")
            return
        target = start_ms + media_duration_ms(self.audio_path) + end_ms
        current = sum(x.duration_ms for x in self.timeline)
        if current != target:
            if messagebox.askyesno(
                "Fit timeline to audio timing?",
                f"Audio duration: {ms_to_time(media_duration_ms(self.audio_path))}\n"
                f"Start delay: {start_ms/1000:g}s\n"
                f"End padding: {end_ms/1000:g}s\n\n"
                f"Target video length: {ms_to_time(target)}\n"
                f"Current timeline: {ms_to_time(current)}\n\n"
                "Fit the clips to this exact length now?\n"
                "The final clip is preserved as the ending clip whenever possible."
            ):
                self.fit_to_audio()
            else:
                self.status.config(text="Audio timing changed. Timeline was left unchanged.")
        else:
            self.status.config(text=f"Audio timing applied. Video target: {ms_to_time(target)}")

    def _attach_audio(self, path: str):
        """Attach audio immediately. Importing audio never changes the timeline automatically.
        Fit-to-audio is an explicit user action and opens the repeat-selection dialog."""
        duration = media_duration_ms(path)
        self.audio_path = path
        self.srt_path = ""
        self.audio_label.config(text=f"Audio: {Path(path).name}\nDuration: {ms_to_time(duration)}")
        if hasattr(self, "listen_audio_btn"): self.listen_audio_btn.config(state="normal")
        if hasattr(self, "stop_audio_btn"): self.stop_audio_btn.config(state="disabled")
        if hasattr(self, "remove_audio_btn"): self.remove_audio_btn.config(state="normal")
        if hasattr(self, "delete_audio_btn"): self.delete_audio_btn.config(state="normal")
        self._update_audio_timing_info()
        self._draw_timeline()
        self.status.config(text=f"Audio added: {Path(path).name}. Click Fit to Audio when you want to build the repeat queue.")

    def open_direct_audio(self):
        """Open a dedicated text box for creating narration directly by typing."""
        win = tk.Toplevel(self)
        win.title("Type Audio")
        win.geometry("560x430")
        win.configure(bg=PANEL)
        win.transient(self)
        tk.Label(win, text="Type your narration", bg=PANEL, fg=TEXT, font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16, pady=(14, 4))
        tk.Label(win, text="Enter text directly, then create the audio. Subtitles can be created separately later.", bg=PANEL, fg=MUTED).pack(anchor="w", padx=16, pady=(0, 8))
        box = ScrolledText(win, bg="#0e141d", fg=TEXT, insertbackground="white", selectbackground="#254b8f", wrap="word", relief="flat", font=("Segoe UI", 10))
        box.pack(fill="both", expand=True, padx=16, pady=8)
        box.insert("1.0", self.text.get("1.0", "end").strip())
        def use_text():
            value = box.get("1.0", "end").strip()
            if not value:
                return messagebox.showwarning("Type Audio", "Enter some text first.", parent=win)
            self.text.delete("1.0", "end")
            self.text.insert("1.0", value)
            win.destroy()
            self.create_tts()
        btns = tk.Frame(win, bg=PANEL)
        btns.pack(fill="x", padx=16, pady=(4, 14))
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right")
        ttk.Button(btns, text="Create Audio", style="Accent.TButton", command=use_text).pack(side="right", padx=6)
        box.focus_set()

    def listen_imported_audio(self):
        """Play the currently attached imported/generated project audio."""
        if not self.audio_path or not Path(self.audio_path).exists():
            messagebox.showwarning("Listen", "Import or create an audio track first.")
            return
        try:
            self._play_preview_audio(self.audio_path)
            self.status.config(text=f"Playing audio preview: {Path(self.audio_path).name}")
        except Exception as e:
            messagebox.showerror("Audio preview", str(e))

    def delete_audio(self):
        """Remove the attached audio track from the project/timeline without deleting the source file."""
        if not self.audio_path:
            return
        name = Path(self.audio_path).name
        if not messagebox.askyesno(
            "Remove audio",
            f"Remove '{name}' from the timeline?\n\nThe original audio file on your computer will NOT be deleted."
        ):
            return
        self._stop_preview_audio()
        self.audio_path = ""
        self.srt_path = ""
        if hasattr(self, "listen_audio_btn"):
            self.listen_audio_btn.config(state="disabled")
        if hasattr(self, "stop_audio_btn"):
            self.stop_audio_btn.config(state="disabled")
        if hasattr(self, "remove_audio_btn"):
            self.remove_audio_btn.config(state="disabled")
        if hasattr(self, "delete_audio_btn"):
            self.delete_audio_btn.config(state="disabled")
        self.audio_label.config(text="No audio attached")
        self._update_audio_timing_info()
        self._draw_timeline()
        self.status.config(text=f"Removed audio from timeline: {name}. Source file was kept.")

    def import_audio(self):
        p = filedialog.askopenfilename(
            filetypes=[("Audio", " ".join(AUDIO_EXTS)), ("All", "*.*")]
        )
        if not p:
            return
        try:
            self._attach_audio(p)
        except Exception as e:
            messagebox.showerror("Import audio", str(e))

    def import_text(self):
        p = filedialog.askopenfilename(filetypes=[("Documents", "*.txt *.md *.pdf *.docx *.csv *.rtf"), ("All", "*.*")])
        if not p: return
        try:
            self.text.delete("1.0", "end"); self.text.insert("1.0", import_document(p)); self.status.config(text=f"Loaded {Path(p).name} into the narration editor.")
        except Exception as e: messagebox.showerror("Import document", str(e))

    def _load_voices(self):
        try: self.voices = list_voices()
        except Exception: self.voices = FALLBACK_VOICES
        self.after(0, self._refresh_tts_languages)

    def _refresh_tts_languages(self):
        ls = languages(self.voices); names = sorted(set(ls.values())); self.lang_combo["values"] = names
        wanted = self.tts_settings.get("language", "English"); self.lang_var.set(wanted if wanted in names else (names[0] if names else "English")); self.refresh_voices()

    def refresh_voices(self, _=None):
        wanted = self.lang_var.get()
        locs = [v for v in self.voices if languages([v]).get(v.get("Locale", "").split("-")[0]) == wanted]
        self.voice_map = {}
        for v in locs:
            name = character_name(v)
            # Keep the visible character name clean; disambiguate duplicate names internally.
            key = name
            if key in self.voice_map:
                key = f"{name} ({len([x for x in self.voice_map if x.startswith(name)]) + 1})"
            self.voice_map[key] = v.get("ShortName")
        self._filter_voices()
        current = self.tts_settings.get("voice", "")
        self.voice_var.set(next((n for n,v in self.voice_map.items() if v == current), next(iter(self.voice_map), "")))

    def _filter_voices(self, _=None):
        query = self.voice_search_var.get().strip().lower() if hasattr(self, "voice_search_var") else ""
        fav = set(self.tts_settings.get("favorites", []))
        names = [n for n in self.voice_map if not query or query in n.lower()]
        names = sorted(names, key=lambda x: (0 if self.voice_map[x] in fav else 1, x.lower()))
        self.voice_combo["values"] = names
        if self.voice_var.get() not in names:
            self.voice_var.set(names[0] if names else "")

    def favorite_voice(self):
        v = self.voice_map.get(self.voice_var.get())
        if not v: return
        fav = set(self.tts_settings.get("favorites", [])); fav.remove(v) if v in fav else fav.add(v); self.tts_settings["favorites"] = sorted(fav); self._save_tts_settings(); self.refresh_voices(); self.status.config(text="Favorite voice saved locally.")

    def _save_tts_settings(self):
        self.tts_settings.update(language=self.lang_var.get(), voice=self.voice_map.get(self.voice_var.get(), self.voice_var.get()), rate=int(self.rate.get()), pitch=int(self.pitch.get()))
        atomic_json_save(Path(os.environ.get("APPDATA", Path.home())) / APP_NAME / "settings.json", self.tts_settings)

    def _play_preview_audio(self, path):
        """Play a generated narration without attaching it to the project yet."""
        player = getattr(self, "_preview_player", None)
        if player is not None and player.poll() is None:
            return
        ffplay = Path(ffmpeg_path()).with_name("ffplay.exe")
        if ffplay.exists():
            self._preview_player = subprocess.Popen(
                [str(ffplay), "-nodisp", "-autoexit", "-loglevel", "error", path],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if hasattr(self, "listen_audio_btn"):
                self.listen_audio_btn.config(state="disabled")
            if hasattr(self, "stop_audio_btn"):
                self.stop_audio_btn.config(state="normal")
            return
        # Fallback to the operating system's default audio player.
        try:
            if os.name == "nt":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as e:
            raise RuntimeError("No audio player is available. Install FFmpeg with ffplay or set a default audio player.") from e

    def _stop_preview_audio(self):
        player = getattr(self, "_preview_player", None)
        if player is not None and player.poll() is None:
            try:
                player.terminate()
                player.wait(timeout=1)
            except Exception:
                try: player.kill()
                except Exception: pass
        self._preview_player = None
        if hasattr(self, "listen_audio_btn") and self.audio_path:
            self.listen_audio_btn.config(state="normal")
        if hasattr(self, "stop_audio_btn"):
            self.stop_audio_btn.config(state="disabled")

    def _show_generated_audio_preview(self, audio):
        """Preview fast-generated narration before attaching it to the project."""
        win = tk.Toplevel(self)
        win.title("Preview Generated Audio")
        win.geometry("560x300")
        win.resizable(False, False)
        win.configure(bg=PANEL)
        win.transient(self)
        win.grab_set()

        duration = media_duration_ms(audio)
        tk.Label(win, text="Preview generated audio", bg=PANEL, fg=TEXT, font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=20, pady=(18, 4))
        tk.Label(win, text=f"Duration: {ms_to_time(duration)}", bg=PANEL, fg=MUTED).pack(anchor="w", padx=20)
        tk.Label(win, text="Audio is ready. Create the .SRT separately when you need subtitles. This keeps normal audio generation faster.", bg=PANEL, fg=MUTED, wraplength=510, justify="left").pack(anchor="w", padx=20, pady=(8, 14))

        controls = tk.Frame(win, bg=PANEL)
        controls.pack(fill="x", padx=20, pady=8)
        def play():
            try:
                self._play_preview_audio(audio)
                self.status.config(text="Previewing generated audio…")
            except Exception as e:
                messagebox.showerror("Audio preview", str(e), parent=win)
        ttk.Button(controls, text="▶  Listen", style="Accent.TButton", command=play).pack(side="left", padx=(0, 8))
        ttk.Button(controls, text="■  Stop", command=self._stop_preview_audio).pack(side="left")

        def use_audio():
            self._stop_preview_audio()
            win.grab_release()
            win.destroy()
            self._attach_audio(audio)
            self.srt_path = ""
            self.audio_label.config(text=f"Audio: {Path(audio).name}\nSRT: Not created\nDuration: {ms_to_time(media_duration_ms(audio))}")
            self.status.config(text="Generated audio accepted and attached. Create .SRT when needed.")

        def cancel():
            self._stop_preview_audio()
            win.grab_release()
            win.destroy()
            self.status.config(text="Audio preview closed. Audio was not added to the video.")

        bottom = tk.Frame(win, bg=PANEL)
        bottom.pack(fill="x", padx=20, pady=(16, 18))
        ttk.Button(bottom, text="Use This Audio", style="Accent.TButton", command=use_audio).pack(side="right")
        ttk.Button(bottom, text="Change / Generate Again", command=cancel).pack(side="right", padx=8)
        win.protocol("WM_DELETE_WINDOW", cancel)

    def download_srt(self, source_path=None):
        source = Path(source_path or self.srt_path) if (source_path or self.srt_path) else None
        if source is None or not source.exists():
            return messagebox.showwarning("Download SRT", "Create the .SRT file first using Create .SRT. SRT generation is separate from video export for maximum export speed.")
        out = filedialog.asksaveasfilename(
            title="Download SRT subtitle file",
            defaultextension=".srt",
            initialfile=source.name,
            filetypes=[("SubRip subtitles", "*.srt"), ("All files", "*.*")],
        )
        if not out:
            return
        try:
            shutil.copy2(source, out)
            self.status.config(text=f"SRT downloaded: {Path(out).name}")
            messagebox.showinfo("SRT downloaded", f"Saved to:\n{out}")
        except Exception as e:
            messagebox.showerror("Download SRT", str(e))

    def create_tts(self):
        text = self.text.get("1.0", "end").strip(); voice = self.voice_map.get(self.voice_var.get())
        if not text or not voice:
            return messagebox.showwarning("Text-to-Speech", "Enter text and select a character.")
        self._save_tts_settings()
        stamp = Path(GENERATED_DIR) / ("narration_%d" % int(time.time()))
        audio = str(stamp.with_suffix(".mp3"))
        self.srt_path = ""
        self.tts_job = {"text": text, "voice": voice, "rate": int(self.rate.get()), "pitch": int(self.pitch.get()), "audio": audio}
        self.status.config(text="Creating audio… Estimated 0%")
        self._set_export_progress(0)
        started = time.time()
        def progress(pct):
            self.after(0, lambda p=pct: (self._set_export_progress(p), self.status.config(text=f"Creating audio… Estimated {p}%")))
        def worker():
            try:
                synthesize_audio(text, voice, int(self.rate.get()), int(self.pitch.get()), audio, progress_callback=progress)
                elapsed = time.time() - started
                self.after(0, lambda: self._set_export_progress(100))
                self.after(0, lambda: self._show_generated_audio_preview(audio))
                self.after(0, lambda: self.status.config(text=f"Audio ready in {self._format_seconds(elapsed)}. Create .SRT separately if needed."))
            except Exception as e:
                self.after(0, lambda: self._set_export_progress(0))
                self.after(0, lambda: messagebox.showerror("TTS", str(e)))
                self.after(0, lambda: self.status.config(text="TTS failed."))
        threading.Thread(target=worker, daemon=True).start()

    def create_srt_file(self, silent=False, output_path=None):
        job = self.tts_job
        if not job or not Path(job.get("audio", "")).exists():
            if not silent:
                messagebox.showwarning("Create .SRT", "Create an Edge TTS audio track first. Imported audio cannot automatically produce timed subtitles here.")
            return None
        out = output_path or str(Path(job["audio"]).with_suffix(".srt"))
        try:
            audio_start_ms, _audio_end_ms = self.get_audio_timing_ms()
        except ValueError:
            audio_start_ms = 0
        self.status.config(text="Creating .SRT timing data…")
        started = time.time()
        def worker():
            try:
                create_srt(job["text"], job["voice"], job["rate"], job["pitch"], out, offset_ms=audio_start_ms)
                elapsed = time.time() - started
                def done():
                    self.srt_path = out
                    self.audio_label.config(text=f"Audio: {Path(job['audio']).name}\nSRT: {Path(out).name}\nDuration: {ms_to_time(media_duration_ms(job['audio']))}")
                    self.status.config(text=f".SRT created in {self._format_seconds(elapsed)}: {Path(out).name}")
                    if not silent:
                        messagebox.showinfo("SRT created", f"Saved to:\n{out}\n\nYou can use Download SRT to save a copy anywhere.")
                self.after(0, done)
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Create .SRT", str(e)))
                self.after(0, lambda: self.status.config(text="SRT creation failed."))
        threading.Thread(target=worker, daemon=True).start()
        return out

    # ---------- project/export ----------
    def save_project(self):
        p = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("AudioVerse Project", "*.json")])
        if not p: return
        atomic_json_save(Path(p), {"version": 4, "project_name": self.project_name_var.get(), "audio_path": self.audio_path, "srt_path": self.srt_path, "audio_start_sec": self.audio_start_var.get(), "audio_end_sec": self.audio_end_var.get(), "timeline": [x.to_dict() for x in self.timeline], "tts": self.tts_settings}); self.status.config(text="Project saved.")

    def _set_export_progress(self, value):
        value = int(max(0, min(100, value)))
        self.export_progress["value"] = value
        self.export_percent.config(text=f"{value}%")
        if getattr(self, "export_window", None) is not None and self.export_window.winfo_exists():
            self.export_window_progress["value"] = value
            self.export_window_percent.config(text=f"{value}%")

    def _format_seconds(self, seconds):
        if seconds is None or seconds < 0:
            return "--:--"
        seconds = int(round(seconds))
        h, rem = divmod(seconds, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

    def _open_export_progress(self):
        win = tk.Toplevel(self)
        self.export_window = win
        win.title("Exporting video")
        win.geometry("520x250")
        win.resizable(False, False)
        win.configure(bg=PANEL)
        win.transient(self)
        tk.Label(win, text="Exporting video", bg=PANEL, fg=TEXT, font=("Segoe UI", 16, "bold")).pack(anchor="w", padx=22, pady=(20, 4))
        self.export_window_percent = tk.Label(win, text="0%", bg=PANEL, fg=TEXT, font=("Segoe UI", 24, "bold"))
        self.export_window_percent.pack(anchor="e", padx=22)
        self.export_window_progress = ttk.Progressbar(win, orient="horizontal", mode="determinate", maximum=100)
        self.export_window_progress.pack(fill="x", padx=22, pady=(4, 10))
        self.export_window_status = tk.Label(win, text="Preparing export…", bg=PANEL, fg=MUTED, anchor="w")
        self.export_window_status.pack(fill="x", padx=22)
        timing = tk.Frame(win, bg=PANEL)
        timing.pack(fill="x", padx=22, pady=(10, 8))
        self.export_elapsed_label = tk.Label(timing, text="Elapsed: 00:00", bg=PANEL, fg=TEXT, anchor="w")
        self.export_elapsed_label.pack(side="left", fill="x", expand=True)
        self.export_eta_label = tk.Label(timing, text="Estimated total: calculating…", bg=PANEL, fg=TEXT, anchor="e")
        self.export_eta_label.pack(side="right")
        self.export_cancel_btn = ttk.Button(win, text="Cancel Export", style="Danger.TButton", command=self.cancel_export)
        self.export_cancel_btn.pack(fill="x", padx=22, pady=(2, 16))
        win.protocol("WM_DELETE_WINDOW", self.cancel_export)
        win.grab_set()
        self._set_export_progress(0)

    def _close_export_progress(self):
        win = getattr(self, "export_window", None)
        if win is not None and win.winfo_exists():
            try: win.grab_release()
            except Exception: pass
            win.destroy()
        self.export_window = None

    def cancel_export(self):
        if self.export_cancel_event is None or self.export_cancel_event.is_set():
            return
        if not messagebox.askyesno("Cancel export?", "Are you sure you want to cancel the export?\n\nThe partially exported file will be removed."):
            return
        self.export_cancel_event.set()
        if getattr(self, "export_cancel_btn", None) is not None and self.export_cancel_btn.winfo_exists():
            self.export_cancel_btn.config(state="disabled", text="Cancelling…")
        if getattr(self, "export_window_status", None) is not None:
            self.export_window_status.config(text="Cancelling export…")

    def _update_export_timing(self, value):
        if not self.export_started_at:
            return
        elapsed = max(0.0, time.time() - self.export_started_at)
        self.export_elapsed_label.config(text=f"Elapsed: {self._format_seconds(elapsed)}")
        if value > 0:
            estimated_total = elapsed * 100.0 / value
            self.export_eta_label.config(text=f"Estimated total: {self._format_seconds(estimated_total)}")
        else:
            self.export_eta_label.config(text="Estimated total: calculating…")

    def export(self):
        if not self.timeline: return messagebox.showwarning("Export", "Add at least one clip to the timeline.")
        if not self.audio_path: return messagebox.showwarning("Export", "Attach or create an audio track first.")
        out = filedialog.asksaveasfilename(defaultextension=".mp4", filetypes=[("MP4 video", "*.mp4")])
        if not out: return
        try:
            audio_start_ms, audio_end_ms = self.get_audio_timing_ms()
        except ValueError as e:
            return messagebox.showerror("Audio timing", str(e))
        target_duration = audio_start_ms + media_duration_ms(self.audio_path) + audio_end_ms
        current_duration = sum(x.duration_ms for x in self.timeline)
        if current_duration != target_duration:
            if messagebox.askyesno(
                "Timeline does not match audio timing",
                f"Audio duration: {ms_to_time(media_duration_ms(self.audio_path))}\n"
                f"Start: {audio_start_ms/1000:g}s · End: {audio_end_ms/1000:g}s\n"
                f"Required video length: {ms_to_time(target_duration)}\n"
                f"Current timeline: {ms_to_time(current_duration)}\n\n"
                "Fit the timeline automatically before export?"
            ):
                self.fit_to_audio()
                current_duration = sum(x.duration_ms for x in self.timeline)
            if current_duration != target_duration:
                return messagebox.showwarning("Export", "The timeline length must match the requested audio timing before export.")

        exact = messagebox.askyesno(
            "Export mode",
            "Use EXACT millisecond/frame cuts?\n\n"
            "Yes = frame-accurate export (slow).\n"
            "No = ⚡ ULTRA-FAST stream-copy mux (recommended).\n\n"
            "Ultra-fast mode does not re-encode video and is designed for long videos and old PCs. "
            "Cuts may move to nearby keyframes."
        )
        self.export_cancel_event = threading.Event()
        self.export_started_at = time.time()
        self.export_last_progress = 0
        self._open_export_progress()
        self.status.config(text=f"Preparing export… 0% · audio starts at {audio_start_ms/1000:g}s · ends {audio_end_ms/1000:g}s after")

        def on_progress(value):
            def update():
                self.export_last_progress = value
                self._set_export_progress(value)
                self._update_export_timing(value)
                self.status.config(text=f"Exporting… {value}%")
                if getattr(self, "export_window", None) is not None and self.export_window.winfo_exists():
                    self.export_window_status.config(text=f"Exporting… {value}%")
            self.after(0, update)

        def worker():
            try:
                # SRT generation is deliberately NOT part of export.
                # Create/download it separately so the fastest export path never waits
                # for Edge TTS subtitle timing metadata.
                (export_exact if exact else export_fast)(self.timeline, self.audio_path, out, on_progress, self.export_cancel_event, audio_start_ms=audio_start_ms, audio_end_ms=audio_end_ms, original_volume=self.original_volume_var.get()/100.0, added_volume=self.added_volume_var.get()/100.0)
                elapsed = time.time() - self.export_started_at
                def done():
                    self._set_export_progress(100)
                    self.status.config(text=f"Export complete: {Path(out).name} · took {self._format_seconds(elapsed)}")
                    self._close_export_progress()
                    srt_note = "\n\nTip: Use Create .SRT and Download SRT separately if subtitles are needed."
                    messagebox.showinfo("Export complete", f"Saved to:\n{out}\n\nExport time: {self._format_seconds(elapsed)}{srt_note}")
                    self.export_cancel_event = None
                self.after(0, done)
            except ExportCancelled:
                try:
                    if os.path.exists(out): os.remove(out)
                except Exception:
                    pass
                elapsed = time.time() - self.export_started_at
                def cancelled():
                    self._close_export_progress()
                    self.status.config(text=f"Export cancelled after {self._format_seconds(elapsed)}")
                    self._set_export_progress(0)
                    self.export_cancel_event = None
                self.after(0, cancelled)
            except Exception as e:
                try:
                    if os.path.exists(out): os.remove(out)
                except Exception:
                    pass
                def failed():
                    self._close_export_progress()
                    messagebox.showerror("Export failed", str(e))
                    self.status.config(text="Export failed.")
                    self._set_export_progress(0)
                    self.export_cancel_event = None
                self.after(0, failed)
        threading.Thread(target=worker, daemon=True).start()


if __name__ == "__main__":
    App().mainloop()
