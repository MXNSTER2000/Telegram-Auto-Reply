import multiprocessing
import os
import re
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import customtkinter as ctk

import autoreply
import engine
import memory
from envutil import APP_VERSION, app_base, is_frozen
from dialogs import (
    AIDialog,
    AIPromptPanel,
    AISourcesPanel,
    AccountDialog,
    CheckDialog,
    DEFAULT_PROMPT,
    EngineEditDialog,
    PROMPT_TEMPLATES,
    SkillsPanel,
    get_account_status,
    read_config,
    read_env,
    save_fields,
    style_treeview,
    write_config,
    write_env_value,
)

BASE = app_base(__file__)
CONFIG_PATH = BASE / "config.json"
ENV_PATH = BASE / ".env"
PID_PATH = BASE / "bot.pid"
GUI_PID_PATH = BASE / "gui.pid"
STOP_PATH = BASE / "bot.stop"
LOG_PATH = BASE / "autoreply.log"

RULE_TYPES = ["keyword", "exact", "contains", "startswith", "regex", "any", "ai"]
RULE_TYPE_HINTS = {
    "keyword": "Cocok jika kata kunci muncul sebagai kata utuh (tidak sensitif huruf besar/kecil).",
    "exact": "Cocok jika seluruh teks pesan persis sama dengan salah satu kata kunci.",
    "contains": "Cocok jika kata kunci terdapat di bagian mana pun dalam teks pesan.",
    "startswith": "Cocok jika pesan diawali oleh salah satu kata kunci.",
    "regex": "Cocok memakai pola Regular Expression (koma tetap dipertahankan utuh).",
    "any": "Cocok untuk semua pesan masuk (kecuali grup). Cocok dipakai sebagai fallback.",
    "ai": "Dijawab oleh AI (LLM). Isi kata kunci jika ingin khusus pemicu tertentu, atau kosongkan untuk semua pesan.",
}

LOG_FILTERS = ["Semua", "Chat (Masuk/Keluar)", "AI", "Error/Peringatan"]
HISTORY_FILTERS = ["Semua", "Perlu Dicek", "Dijawab AI", "Premade"]
THEMES = ["System", "Dark", "Light"]
NAV_PAGES = [
    ("dash", "Dasbor & Log"),
    ("history", "Riwayat Chat"),
    ("rules", "Aturan Balasan"),
    ("ai", "Kelola AI & Pre-Prompt"),
    ("settings", "Pengaturan Bot"),
]


def flags_to_mode(use_premade: bool, use_ai: bool) -> str | None:
    if use_premade and use_ai:
        return "both"
    if use_premade:
        return "premade"
    if use_ai:
        return "ai"
    return None


def mode_to_flags(mode: str, llm_enabled: bool) -> tuple[bool, bool]:
    m = str(mode or "both").strip().lower()
    if m == "premade":
        return True, False
    if m == "ai":
        return False, True
    return True, bool(llm_enabled)


def parse_blacklist(raw: str) -> list[int]:
    """Parse comma/space-separated Telegram user IDs into ints."""
    items: list[int] = []
    for token in re.split(r"[\s,]+", raw.strip()):
        if not token:
            continue
        items.append(int(token))
    return items


def read_pid() -> int:
    try:
        return int(PID_PATH.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def classify_log_line(line: str) -> str | None:
    if "[MASUK]" in line:
        return "log_in"
    if "[ATURAN]" in line:
        return "log_rule"
    if "[AI FAIL]" in line or "[GAGAL]" in line or "  ERROR  " in line:
        return "log_err"
    if "[AI FALLBACK]" in line or "[AI SKIP]" in line or "[LEWATI]" in line or "  WARNING  " in line:
        return "log_warn"
    if "[AI" in line:
        return "log_ai"
    if "[KELUAR]" in line or "[TERKIRIM]" in line:
        return "log_out"
    return None


def filter_log_lines(lines: list[str], mode: str) -> list[str]:
    if mode == "Chat (Masuk/Keluar)":
        return [
            ln for ln in lines
            if any(tag in ln for tag in ("[MASUK]", "[ATURAN]", "[KELUAR]", "[TERKIRIM]", "[LEWATI]"))
        ]
    if mode == "AI":
        return [ln for ln in lines if "[AI" in ln or "AI " in ln]
    if mode == "Error/Peringatan":
        return [
            ln for ln in lines
            if any(tag in ln for tag in ("ERROR", "WARNING", "[GAGAL]", "[AI FAIL]", "[AI FALLBACK]", "[AI SKIP]"))
        ]
    return list(lines)


def simulate_rule(cfg: dict, text: str, in_group: bool = False) -> str:
    """Return a human-readable preview of which rule matches sample text."""
    mode = str(cfg.get("reply_mode") or "both").strip().lower()
    if mode not in ("premade", "ai", "both"):
        mode = "both"
    rule = autoreply.pick_rule(cfg, text, in_group=in_group, mode=mode)
    if not rule:
        return f"Tidak ada aturan cocok (mode={mode}). Pesan tidak akan dibalas."
    kind = rule.get("type", "keyword")
    name = rule.get("name", "?")
    if kind == "ai" or rule.get("ai"):
        llm = cfg.get("llm") or {}
        if llm.get("enabled"):
            return f"Cocok '{name}' ({kind}) -> akan dijawab AI (cadangan: {rule.get('reply') or '-'})"
        return f"Cocok '{name}' ({kind}, LLM nonaktif) -> cadangan: {rule.get('reply') or '-'}"
    return f"Cocok '{name}' ({kind}) -> \"{rule.get('reply', '')}\""


class App:
    def __init__(self, root: ctk.CTk) -> None:
        self.root = root
        self.cfg = read_config()
        self.index: int | None = None
        self.active_page = "dash"
        self._log_cache = ""
        self._log_filter_cache = ""
        self._starting = False
        self._stopping = False
        self._loading_settings = False
        self._loading_rule = False
        self._hist_sig = None
        self._hist_msg_sig = None
        self._loaded_notes_chat: tuple[str, int] | None = None
        self._suppress_hist_select = False
        self._hist_search_after = None
        self.bot_proc: subprocess.Popen | None = None
        self.login_proc: subprocess.Popen | None = None

        theme = str(self.cfg.get("ui_theme") or "System")
        if theme not in THEMES:
            theme = "System"
        ctk.set_appearance_mode(theme)
        ctk.set_default_color_theme("blue")

        root.title(f"Telegram Auto Reply v{APP_VERSION}")
        root.geometry("1120x740")
        root.minsize(920, 640)
        root.bind("<Control-s>", self._on_ctrl_s)

        self.v_theme = tk.StringVar(value=theme)
        self.build()
        self.load_settings()
        self.fill_rules()
        self.refresh_account()
        self.refresh_status()
        self.tail_log()
        self.poll_history()

    def build(self) -> None:
        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(0, weight=1)

        # Shared Tk variables
        self.status = tk.StringVar(value="Memeriksa...")
        self.v_account = tk.StringVar(value="")
        self.v_hdr_summary = tk.StringVar(value="")
        self.v_cooldown = tk.StringVar()
        self.v_dmin = tk.StringVar()
        self.v_dmax = tk.StringVar()
        self.v_groups = tk.BooleanVar()
        self.v_bots = tk.BooleanVar()
        self.v_service = tk.BooleanVar()
        self.v_blacklist = tk.StringVar()
        self.v_premade = tk.BooleanVar()
        self.v_ai = tk.BooleanVar()
        self.v_mode_hint = tk.StringVar(value="")
        self.v_llm_info = tk.StringVar(value="")
        self.v_primary_ai = tk.StringVar(value="")

        # Left Sidebar
        sidebar = ctk.CTkFrame(self.root, width=240, corner_radius=0)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)
        sidebar.grid_rowconfigure(4, weight=1)

        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=16, pady=(18, 12))
        ctk.CTkLabel(
            brand, text="Telegram Auto Reply", font=("Segoe UI", 17, "bold"), anchor="w"
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand, text="Userbot, Bot & AI Assistant", font=("Segoe UI", 11),
            text_color=("gray40", "gray65"), anchor="w"
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand, text=f"Versi {APP_VERSION}", font=("Segoe UI", 10),
            text_color=("gray45", "gray60"), anchor="w"
        ).pack(anchor="w", pady=(1, 0))

        # Status & Control Card
        bot_card = ctk.CTkFrame(sidebar, corner_radius=10)
        bot_card.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 14))
        st_row = ctk.CTkFrame(bot_card, fg_color="transparent")
        st_row.pack(fill="x", padx=12, pady=(10, 8))
        ctk.CTkLabel(st_row, text="Status:", font=("Segoe UI", 12)).pack(side="left")
        self.status_label = ctk.CTkLabel(
            st_row, textvariable=self.status, font=("Segoe UI", 12, "bold")
        )
        self.status_label.pack(side="left", padx=(6, 0))

        btn_row = ctk.CTkFrame(bot_card, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(0, 10))
        btn_row.columnconfigure((0, 1), weight=1)
        self.btn_start = ctk.CTkButton(
            btn_row, text="Mulai", width=88, height=32, fg_color="#1a7f37", hover_color="#136129",
            command=self.start_bot,
        )
        self.btn_start.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.btn_stop = ctk.CTkButton(
            btn_row, text="Berhenti", width=88, height=32, fg_color="#a12622", hover_color="#7d1c19",
            command=self.stop_bot,
        )
        self.btn_stop.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # Navigation Buttons
        nav_wrap = ctk.CTkFrame(sidebar, fg_color="transparent")
        nav_wrap.grid(row=2, column=0, sticky="ew", padx=14)
        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        for key, label in NAV_PAGES:
            btn = ctk.CTkButton(
                nav_wrap,
                text=label,
                height=36,
                corner_radius=8,
                anchor="w",
                font=("Segoe UI", 13),
                command=lambda k=key: self.select_page(k),
            )
            btn.pack(fill="x", pady=3)
            self.nav_buttons[key] = btn

        # Bottom Account + Theme section
        acc_card = ctk.CTkFrame(sidebar, corner_radius=10)
        acc_card.grid(row=5, column=0, sticky="ew", padx=14, pady=(8, 10))
        ctk.CTkLabel(
            acc_card, text="Akun Telegram", font=("Segoe UI", 11), text_color=("gray40", "gray65")
        ).pack(anchor="w", padx=12, pady=(8, 0))
        self.lbl_account = ctk.CTkLabel(
            acc_card, textvariable=self.v_account, font=("Segoe UI", 12, "bold"),
            wraplength=185, justify="left"
        )
        self.lbl_account.pack(anchor="w", padx=12, pady=(2, 8))
        self.btn_account = ctk.CTkButton(
            acc_card, text="Kelola Akun...", width=180, height=30, fg_color="gray40", command=self.open_account
        )
        self.btn_account.pack(fill="x", padx=12, pady=(0, 10))

        theme_row = ctk.CTkFrame(sidebar, fg_color="transparent")
        theme_row.grid(row=6, column=0, sticky="ew", padx=14, pady=(0, 14))
        ctk.CTkLabel(theme_row, text="Tema:", font=("Segoe UI", 12)).pack(side="left")
        ctk.CTkOptionMenu(
            theme_row, variable=self.v_theme, values=THEMES, width=115, command=self._on_theme_change
        ).pack(side="right")

        # Main Area
        main_area = ctk.CTkFrame(self.root, fg_color="transparent")
        main_area.grid(row=0, column=1, sticky="nsew", padx=14, pady=12)
        main_area.grid_rowconfigure(1, weight=1)
        main_area.grid_columnconfigure(0, weight=1)

        top_strip = ctk.CTkFrame(main_area, height=38, corner_radius=8)
        top_strip.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.v_page_title = tk.StringVar(value="Dasbor & Log")
        ctk.CTkLabel(
            top_strip, textvariable=self.v_page_title, font=("Segoe UI", 15, "bold")
        ).pack(side="left", padx=14, pady=6)
        ctk.CTkLabel(
            top_strip, textvariable=self.v_hdr_summary, text_color=("gray35", "gray70"), font=("Segoe UI", 12)
        ).pack(side="right", padx=14, pady=6)

        self.page_host = ctk.CTkFrame(main_area, fg_color="transparent")
        self.page_host.grid(row=1, column=0, sticky="nsew")
        self.page_host.grid_rowconfigure(0, weight=1)
        self.page_host.grid_columnconfigure(0, weight=1)

        self.pages = {
            "dash": ctk.CTkFrame(self.page_host, fg_color="transparent"),
            "history": ctk.CTkFrame(self.page_host, fg_color="transparent"),
            "rules": ctk.CTkFrame(self.page_host, fg_color="transparent"),
            "ai": ctk.CTkFrame(self.page_host, fg_color="transparent"),
            "settings": ctk.CTkFrame(self.page_host, fg_color="transparent"),
        }
        for frame in self.pages.values():
            frame.grid(row=0, column=0, sticky="nsew")

        self._build_dash_page(self.pages["dash"])
        self._build_history_page(self.pages["history"])
        self._build_rules_page(self.pages["rules"])
        self._build_ai_page(self.pages["ai"])
        self._build_settings_page(self.pages["settings"])
        self.select_page("dash")

    def select_page(self, key: str) -> None:
        if key not in self.pages:
            return
        self.active_page = key
        self.pages[key].tkraise()
        title = dict(NAV_PAGES).get(key, key)
        self.v_page_title.set(title)
        for k, btn in self.nav_buttons.items():
            if k == key:
                btn.configure(fg_color=("#1f6feb", "#1f6feb"), text_color="#ffffff")
            else:
                btn.configure(
                    fg_color="transparent",
                    text_color=("gray15", "gray90"),
                    hover_color=("gray82", "gray26"),
                )
        if key == "history":
            self.refresh_history(force=True)

    def _on_theme_change(self, theme: str) -> None:
        ctk.set_appearance_mode(theme)
        style_treeview(self.root)
        self._configure_log_tags()
        self.cfg["ui_theme"] = theme
        save_fields(self.cfg, "ui_theme")

    def _configure_log_tags(self) -> None:
        dark = ctk.get_appearance_mode() == "Dark"
        self.log.tag_config("log_in", foreground="#58a6ff" if dark else "#0969da")
        self.log.tag_config("log_rule", foreground="#8b949e" if dark else "#57606a")
        self.log.tag_config("log_ai", foreground="#bc8cff" if dark else "#8250df")
        self.log.tag_config("log_out", foreground="#3fb950" if dark else "#1a7f37")
        self.log.tag_config("log_warn", foreground="#d29922" if dark else "#9a6700")
        self.log.tag_config("log_err", foreground="#f85149" if dark else "#cf222e")
        if hasattr(self, "txt_hist_chat"):
            self.txt_hist_chat.tag_config("msg_user", foreground="#58a6ff" if dark else "#0969da")
            self.txt_hist_chat.tag_config("msg_bot", foreground="#3fb950" if dark else "#1a7f37")
            self.txt_hist_chat.tag_config("msg_warn", foreground="#d29922" if dark else "#9a6700")
            self.txt_hist_chat.tag_config("msg_meta", foreground="#8b949e" if dark else "#57606a")

    def _build_dash_page(self, tab: ctk.CTkFrame) -> None:
        quick = ctk.CTkFrame(tab, corner_radius=10)
        quick.pack(fill="x")

        r1 = ctk.CTkFrame(quick, fg_color="transparent")
        r1.pack(fill="x", padx=14, pady=(12, 6))
        ctk.CTkLabel(r1, text="Mode cepat:", font=("Segoe UI", 12, "bold")).pack(side="left", padx=(0, 12))
        ctk.CTkSwitch(
            r1, text="Balasan Premade (aturan)", variable=self.v_premade, command=self._quick_save_mode
        ).pack(side="left", padx=(0, 16))
        ctk.CTkSwitch(
            r1, text="Balasan AI (LLM)", variable=self.v_ai, command=self._quick_save_mode
        ).pack(side="left", padx=(0, 14))
        self.lbl_mode_hint = ctk.CTkLabel(r1, textvariable=self.v_mode_hint)
        self.lbl_mode_hint.pack(side="left")

        r2 = ctk.CTkFrame(quick, fg_color="transparent")
        r2.pack(fill="x", padx=14, pady=(4, 12))
        ctk.CTkLabel(r2, text="Sumber AI Utama (#1):").pack(side="left")
        self.cmb_primary_ai = ctk.CTkOptionMenu(
            r2, variable=self.v_primary_ai, values=["-"], width=270, command=self._quick_select_primary_ai
        )
        self.cmb_primary_ai.pack(side="left", padx=(8, 10))
        ctk.CTkButton(
            r2, text="Kelola AI & Pre-Prompt →", width=180, fg_color="gray40",
            command=lambda: self.select_page("ai"),
        ).pack(side="left")
        ctk.CTkButton(r2, text="Cek Sistem", width=100, fg_color="gray40", command=self.open_check).pack(
            side="right"
        )

        logf = ctk.CTkFrame(tab, corner_radius=10)
        logf.pack(fill="both", expand=True, pady=(10, 0))

        log_bar = ctk.CTkFrame(logf, fg_color="transparent")
        log_bar.pack(fill="x", padx=12, pady=(10, 6))
        ctk.CTkLabel(log_bar, text="Log Aktivitas", font=("Segoe UI", 13, "bold")).pack(side="left")
        ctk.CTkLabel(log_bar, text="Filter:", text_color=("gray35", "gray70")).pack(
            side="left", padx=(16, 6)
        )
        self.v_log_filter = tk.StringVar(value="Semua")
        ctk.CTkOptionMenu(
            log_bar,
            variable=self.v_log_filter,
            values=LOG_FILTERS,
            width=175,
            command=lambda _v: self.tail_log(force=True),
        ).pack(side="left", padx=(0, 14))
        self.v_autoscroll = tk.BooleanVar(value=True)
        ctk.CTkSwitch(log_bar, text="Auto-scroll", variable=self.v_autoscroll).pack(side="left")
        ctk.CTkButton(
            log_bar, text="Kosongkan log", width=110, fg_color="gray40", command=self.clear_log
        ).pack(side="right")

        self.log = ctk.CTkTextbox(
            logf, wrap="none", state="disabled", font=("Consolas", 12), corner_radius=8
        )
        self.log.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self._configure_log_tags()

    def _build_history_page(self, tab: ctk.CTkFrame) -> None:
        self._selected_chat: tuple[str, int] | None = None
        tab.grid_columnconfigure(0, weight=4, minsize=360)
        tab.grid_columnconfigure(1, weight=5, minsize=380)
        tab.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(tab, corner_radius=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        right = ctk.CTkFrame(tab, corner_radius=10)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        top_l = ctk.CTkFrame(left, fg_color="transparent")
        top_l.pack(fill="x", padx=10, pady=(10, 6))
        self.v_hist_filter = tk.StringVar(value="Semua")
        ctk.CTkOptionMenu(
            top_l,
            variable=self.v_hist_filter,
            values=HISTORY_FILTERS,
            width=110,
            command=lambda _v: self.refresh_history(force=True),
        ).pack(side="left")
        ctk.CTkButton(
            top_l, text="Segarkan", width=76, fg_color="gray40",
            command=lambda: self.refresh_history(force=True),
        ).pack(side="right")
        self.v_hist_search = tk.StringVar(value="")
        ent_s = ctk.CTkEntry(
            top_l, textvariable=self.v_hist_search, width=80, placeholder_text="Cari nama / ID..."
        )
        ent_s.pack(side="left", fill="x", expand=True, padx=6)
        ent_s.bind("<Return>", lambda _e: self.refresh_history(force=True))
        ent_s.bind("<KeyRelease>", self._on_hist_search_key)

        tree_wrap = ctk.CTkFrame(left, fg_color="transparent")
        tree_wrap.pack(fill="both", expand=True, padx=10)
        style_treeview(tree_wrap)
        self.hist_tree = ttk.Treeview(
            tree_wrap,
            columns=("account", "contact", "status", "count", "last"),
            show="headings",
            height=12,
            style="Modern.Treeview",
        )
        self.hist_tree.heading("account", text="Akun")
        self.hist_tree.heading("contact", text="Kontak")
        self.hist_tree.heading("status", text="Status")
        self.hist_tree.heading("count", text="Jml")
        self.hist_tree.heading("last", text="Terakhir")
        self.hist_tree.column("account", width=72, minwidth=50, anchor="w")
        self.hist_tree.column("contact", width=110, minwidth=75, anchor="w")
        self.hist_tree.column("status", width=68, minwidth=50, anchor="center")
        self.hist_tree.column("count", width=34, minwidth=28, anchor="center", stretch=False)
        self.hist_tree.column("last", width=80, minwidth=68, anchor="w", stretch=False)
        sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.hist_tree.yview)
        self.hist_tree.configure(yscrollcommand=sb.set)
        self.hist_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.hist_tree.bind("<<TreeviewSelect>>", self._on_hist_select)

        bot_l = ctk.CTkFrame(left, fg_color="transparent")
        bot_l.pack(fill="x", padx=10, pady=(6, 10))
        self.v_hist_summary = tk.StringVar(value="Belum ada riwayat chat.")
        ctk.CTkLabel(
            bot_l, textvariable=self.v_hist_summary, text_color=("gray35", "gray70"), anchor="w"
        ).pack(fill="x", pady=(0, 6))
        bot_btns = ctk.CTkFrame(bot_l, fg_color="transparent")
        bot_btns.pack(fill="x")
        ctk.CTkButton(
            bot_btns, text="Hapus Semua", width=98, fg_color="gray40", command=self._hist_delete_all
        ).pack(side="left")
        ctk.CTkButton(
            bot_btns, text="Hapus", width=72, fg_color="#a12622", hover_color="#7d1c19",
            command=self._hist_delete_contact,
        ).pack(side="right")

        # Right pane: conversation + contact memory notes
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)

        hdr_r = ctk.CTkFrame(right, fg_color="transparent")
        hdr_r.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        self.v_hist_header = tk.StringVar(value="Pilih kontak di sebelah kiri")
        ctk.CTkLabel(
            hdr_r, textvariable=self.v_hist_header, font=("Segoe UI", 13, "bold"), anchor="w"
        ).pack(side="left", fill="x", expand=True)
        ctk.CTkButton(
            hdr_r, text="Tandai Selesai", width=105, fg_color="#1a7f37", hover_color="#136129",
            command=self._hist_mark_done,
        ).pack(side="right")
        ctk.CTkButton(
            hdr_r, text="Reset Memori AI", width=110, fg_color="gray40", command=self._hist_clear_chat
        ).pack(side="right", padx=5)
        ctk.CTkButton(
            hdr_r, text="Blacklist", width=75, fg_color="#a12622", hover_color="#7d1c19",
            command=self._hist_add_blacklist,
        ).pack(side="right")

        self.txt_hist_chat = ctk.CTkTextbox(
            right, wrap="word", state="disabled", font=("Segoe UI", 12), corner_radius=8
        )
        self.txt_hist_chat.grid(row=1, column=0, sticky="nsew", padx=12)

        notes_box = ctk.CTkFrame(right, corner_radius=8)
        notes_box.grid(row=2, column=0, sticky="ew", padx=12, pady=10)
        notes_box.columnconfigure(0, weight=1)
        ctk.CTkLabel(
            notes_box,
            text="Catatan / Memori Kontak untuk AI (diingat terus saat membalas kontak ini):",
            font=("Segoe UI", 11, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 4))
        self.txt_hist_notes = ctk.CTkTextbox(notes_box, height=62, wrap="word", font=("Segoe UI", 12))
        self.txt_hist_notes.grid(row=1, column=0, sticky="ew", padx=(10, 8), pady=(0, 10))
        ctk.CTkButton(
            notes_box, text="Simpan Catatan", width=115, command=self._hist_save_notes
        ).grid(row=1, column=1, sticky="s", padx=(0, 10), pady=(0, 10))
        self._configure_log_tags()

    @staticmethod
    def _parse_hist_iid(iid: str) -> tuple[str, int]:
        sess, cid_str = iid.rsplit(":", 1)
        return sess, int(cid_str)

    def _on_hist_search_key(self, _event=None) -> None:
        if self._hist_search_after is not None:
            try:
                self.root.after_cancel(self._hist_search_after)
            except Exception:
                pass
        self._hist_search_after = self.root.after(300, lambda: self.refresh_history(force=False))

    def poll_history(self) -> None:
        if self.active_page == "history":
            self.refresh_history(force=False)
        self.root.after(1500, self.poll_history)

    def refresh_history(self, force: bool = True) -> None:
        f_mode = self.v_hist_filter.get()
        q = self.v_hist_search.get()
        contacts = memory.list_contacts(filter_mode=f_mode, search=q)
        sig = (
            f_mode,
            q,
            tuple(
                (
                    row.get("account_session") or "autoreply",
                    row["chat_id"],
                    row.get("label") or "",
                    row.get("last_status") or "",
                    bool(row.get("needs_attention")),
                    int(row.get("message_count") or 0),
                    row.get("last_message_at") or "",
                    row.get("notes") or "",
                )
                for row in contacts
            ),
        )
        if not force and sig == self._hist_sig:
            return
        self._hist_sig = sig

        prev = self._selected_chat
        self._suppress_hist_select = True
        try:
            self.hist_tree.delete(*self.hist_tree.get_children())
            need_attn = 0
            for row in contacts:
                cid = row["chat_id"]
                sess = row.get("account_session") or "autoreply"
                if row["needs_attention"]:
                    need_attn += 1
                status_map = {
                    "AI": "✓ AI",
                    "PREMADE": "✓ Premade",
                    "CADANGAN": "⚠ Cadangan",
                    "GAGAL": "✗ Gagal",
                    "LEWATI": "• Lewati",
                }
                st_lbl = status_map.get(row["last_status"], row["last_status"] or "-")
                if row["needs_attention"] and row["last_status"] in ("AI", "PREMADE"):
                    st_lbl = "⚠ Cek"
                last_short = (row["last_message_at"] or "")[5:16]
                self.hist_tree.insert(
                    "",
                    "end",
                    iid=f"{sess}:{cid}",
                    values=(sess, row["label"] or str(cid), st_lbl, row["message_count"], last_short),
                )
            self.v_hist_summary.set(
                f"Total: {len(contacts)} kontak  |  Perlu dicek: {need_attn}"
            )
            rows = self.hist_tree.get_children()
            if rows:
                prev_iid = f"{prev[0]}:{prev[1]}" if prev is not None else None
                iid = prev_iid if prev_iid in rows else rows[0]
                self.hist_tree.selection_set(iid)
                self.hist_tree.focus(iid)
                sess, cid = self._parse_hist_iid(iid)
                self._load_hist_chat(sess, cid)
            else:
                self._selected_chat = None
                self._loaded_notes_chat = None
                self._loaded_notes_text = ""
                self._hist_msg_sig = None
                self.v_hist_header.set("Belum ada riwayat chat")
                self.txt_hist_chat.configure(state="normal")
                self.txt_hist_chat.delete("1.0", "end")
                self.txt_hist_chat.configure(state="disabled")
                self.txt_hist_notes.delete("1.0", "end")
        finally:
            self._suppress_hist_select = False

    def _on_hist_select(self, _event=None) -> None:
        if self._suppress_hist_select:
            return
        sel = self.hist_tree.selection()
        if sel:
            sess, cid = self._parse_hist_iid(sel[0])
            self._load_hist_chat(sess, cid)

    def _load_hist_chat(self, account_session: str, chat_id: int) -> None:
        switching = (account_session, chat_id) != self._loaded_notes_chat
        self._selected_chat = (account_session, chat_id)
        contacts = memory.list_contacts(account_session=account_session)
        info = next((c for c in contacts if c["chat_id"] == chat_id), None)
        label = info["label"] if info else str(chat_id)
        self.v_hist_header.set(f"{label}  (ID: {chat_id}  |  Akun: {account_session})")

        msgs = memory.get_chat_messages(chat_id, account_session=account_session)
        msg_sig = (
            account_session,
            chat_id,
            len(msgs),
            msgs[-1]["id"] if msgs else 0,
            msgs[-1]["created_at"] if msgs else "",
        )
        if switching or msg_sig != self._hist_msg_sig:
            self._hist_msg_sig = msg_sig
            y_first, y_last = self.txt_hist_chat._textbox.yview()
            at_bottom = switching or y_last >= 0.98
            self.txt_hist_chat.configure(state="normal")
            self.txt_hist_chat.delete("1.0", "end")
            for m in msgs:
                ts = (m["created_at"] or "")[5:16]
                if m["role"] == "user":
                    self.txt_hist_chat.insert("end", f"[{ts}] MASUK: ", "msg_user")
                    self.txt_hist_chat.insert("end", f"{m['content']}\n")
                    if m["reply_kind"] == "LEWATI":
                        self.txt_hist_chat.insert("end", "   ↳ (Dilewati: tidak cocok aturan)\n\n", "msg_meta")
                else:
                    kind = m["reply_kind"] or "BOT"
                    src = f" - {m['source']}" if m["source"] else ""
                    tag = "msg_warn" if kind in ("CADANGAN", "GAGAL") else "msg_bot"
                    self.txt_hist_chat.insert("end", f"[{ts}] BOT [{kind}{src}]: ", tag)
                    self.txt_hist_chat.insert("end", f"{m['content']}\n\n")
            self.txt_hist_chat.configure(state="disabled")
            if at_bottom:
                self.txt_hist_chat.see("end")
            else:
                self.txt_hist_chat._textbox.yview_moveto(y_first)

        notes_val = (info.get("notes") or "") if info else ""
        loaded_prev = getattr(self, "_loaded_notes_text", "")
        cur_editor = self.txt_hist_notes.get("1.0", "end").strip()
        if switching or (cur_editor == loaded_prev.strip() and notes_val != loaded_prev):
            self.txt_hist_notes.delete("1.0", "end")
            if notes_val:
                self.txt_hist_notes.insert("1.0", notes_val)
            self._loaded_notes_text = notes_val
        self._loaded_notes_chat = (account_session, chat_id)

    def _hist_save_notes(self) -> None:
        if self._selected_chat is None:
            return
        sess, cid = self._selected_chat
        notes = self.txt_hist_notes.get("1.0", "end").strip()
        memory.set_contact_notes(cid, notes, account_session=sess)
        self._loaded_notes_text = notes
        self._hist_sig = None
        self.flash("Catatan memori kontak disimpan.")

    def _hist_mark_done(self) -> None:
        if self._selected_chat is None:
            return
        sess, cid = self._selected_chat
        memory.set_needs_attention(cid, False, account_session=sess)
        self.refresh_history()
        self.flash("Kontak ditandai selesai.")

    def _hist_clear_chat(self) -> None:
        if self._selected_chat is None:
            return
        sess, cid = self._selected_chat
        if not messagebox.askyesno(
            "Reset Memori AI",
            "Hapus riwayat percakapan kontak ini? (Catatan kontak tetap disimpan)",
        ):
            return
        memory.clear_chat_history(cid, keep_notes=True, account_session=sess)
        self.refresh_history()
        self.flash("Riwayat percakapan kontak dihapus.")

    def _hist_delete_contact(self) -> None:
        if self._selected_chat is None:
            return
        sess, cid = self._selected_chat
        if not messagebox.askyesno(
            "Hapus Kontak",
            "Hapus kontak ini beserta seluruh riwayat & catatannya dari daftar?",
        ):
            return
        memory.clear_chat_history(cid, keep_notes=False, account_session=sess)
        self._selected_chat = None
        self.refresh_history()
        self.flash("Kontak dihapus dari daftar.")

    def _hist_delete_all(self) -> None:
        contacts = memory.list_contacts()
        if not contacts:
            return
        if not messagebox.askyesno(
            "Hapus Semua Riwayat",
            f"Hapus semua {len(contacts)} kontak beserta riwayat & catatannya dari daftar?",
        ):
            return
        for row in contacts:
            memory.clear_chat_history(
                row["chat_id"],
                keep_notes=False,
                account_session=row.get("account_session") or "autoreply",
            )
        self._selected_chat = None
        self.refresh_history()
        self.flash("Semua riwayat kontak dihapus.")

    def _hist_add_blacklist(self) -> None:
        if self._selected_chat is None:
            return
        _sess, cid = self._selected_chat
        bl = list(self.cfg.get("blacklist_user_ids") or [])
        if cid in bl:
            messagebox.showinfo("Sudah di Blacklist", f"ID {cid} sudah ada di blacklist.")
            return
        if not messagebox.askyesno("Tambah ke Blacklist", f"Blokir auto-reply untuk ID {cid}?"):
            return
        bl.append(cid)
        self.cfg["blacklist_user_ids"] = bl
        save_fields(self.cfg, "blacklist_user_ids")
        self.load_settings()
        memory.set_needs_attention(cid, False)
        self.refresh_history()
        self.flash(f"ID {cid} ditambahkan ke blacklist.")

    def _build_rules_page(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=2)
        tab.grid_columnconfigure(1, weight=3)
        tab.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(tab, corner_radius=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        right = ctk.CTkFrame(tab, corner_radius=10)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        ctk.CTkLabel(
            left, text="Daftar Aturan (atas → bawah)", font=("Segoe UI", 13, "bold")
        ).pack(anchor="w", padx=12, pady=(10, 6))

        tree_wrap = ctk.CTkFrame(left, fg_color="transparent")
        tree_wrap.pack(fill="both", expand=True, padx=10)
        style_treeview(tree_wrap)
        self.tree = ttk.Treeview(
            tree_wrap, columns=("name", "type", "status"), show="headings", height=12, style="Modern.Treeview"
        )
        self.tree.heading("name", text="Nama aturan")
        self.tree.heading("type", text="Tipe")
        self.tree.heading("status", text="Status")
        self.tree.column("name", width=140, anchor="w")
        self.tree.column("type", width=75, anchor="w")
        self.tree.column("status", width=75, anchor="center")
        sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", lambda _e: self.toggle_selected_rule())

        rbar = ctk.CTkFrame(left, fg_color="transparent")
        rbar.pack(fill="x", padx=10, pady=10)
        ctk.CTkButton(rbar, text="+ Tambah", width=78, command=self.add_rule).pack(side="left")
        ctk.CTkButton(rbar, text="Duplikat", width=72, fg_color="gray40", command=self.duplicate_rule).pack(
            side="left", padx=4
        )
        ctk.CTkButton(
            rbar, text="Hapus", width=65, fg_color="#a12622", hover_color="#7d1c19", command=self.remove_rule
        ).pack(side="left")
        ctk.CTkButton(rbar, text="▼", width=30, fg_color="gray40", command=lambda: self.move_rule(1)).pack(
            side="right"
        )
        ctk.CTkButton(rbar, text="▲", width=30, fg_color="gray40", command=lambda: self.move_rule(-1)).pack(
            side="right", padx=(0, 4)
        )

        # Right pane: Editor + Simulator
        right.columnconfigure(1, weight=1)
        right.rowconfigure(5, weight=1)
        ctk.CTkLabel(right, text="Editor Aturan", font=("Segoe UI", 13, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=12, pady=(10, 6)
        )

        row_top = ctk.CTkFrame(right, fg_color="transparent")
        row_top.grid(row=1, column=0, columnspan=2, sticky="ew", padx=12)
        row_top.columnconfigure(2, weight=1)
        self.v_enabled = tk.BooleanVar()
        ctk.CTkSwitch(
            row_top, text="Aktif", variable=self.v_enabled, width=70, command=self._mark_rule_dirty
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(row_top, text="Nama:").grid(row=0, column=1, sticky="w", padx=(10, 4))
        self.v_rule_name = tk.StringVar()
        ctk.CTkEntry(row_top, textvariable=self.v_rule_name).grid(row=0, column=2, sticky="ew")
        ctk.CTkLabel(row_top, text="Tipe:").grid(row=0, column=3, sticky="w", padx=(10, 4))
        self.v_type = tk.StringVar()
        ctk.CTkOptionMenu(
            row_top,
            variable=self.v_type,
            values=RULE_TYPES,
            width=110,
            command=lambda _v: (self._refresh_rule_labels(), self._mark_rule_dirty()),
        ).grid(row=0, column=4, sticky="w")

        self.v_type_hint = tk.StringVar(value="")
        ctk.CTkLabel(
            right, textvariable=self.v_type_hint, text_color=("gray35", "gray70"), wraplength=490, justify="left"
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=12, pady=(6, 0))

        self.v_pattern_lbl = tk.StringVar(value="Kata kunci (pisah koma):")
        ctk.CTkLabel(right, textvariable=self.v_pattern_lbl).grid(
            row=3, column=0, sticky="w", padx=(12, 0), pady=(8, 0)
        )
        self.v_pattern = tk.StringVar()
        self.ent_pattern = ctk.CTkEntry(right, textvariable=self.v_pattern)
        self.ent_pattern.grid(row=3, column=1, sticky="ew", padx=(8, 12), pady=(8, 0))

        ctk.CTkLabel(right, text="Instruksi AI khusus:").grid(
            row=4, column=0, sticky="w", padx=(12, 0), pady=(8, 0)
        )
        self.v_rule_prompt = tk.StringVar()
        self.ent_rule_prompt = ctk.CTkEntry(right, textvariable=self.v_rule_prompt)
        self.ent_rule_prompt.grid(row=4, column=1, sticky="ew", padx=(8, 12), pady=(8, 0))

        self.v_reply_lbl = tk.StringVar(value="Balasan:")
        ctk.CTkLabel(right, textvariable=self.v_reply_lbl).grid(
            row=5, column=0, sticky="nw", padx=(12, 0), pady=(8, 0)
        )
        self.txt_reply = ctk.CTkTextbox(right, height=110, wrap="word", font=("Segoe UI", 12))
        self.txt_reply.grid(row=5, column=1, sticky="nsew", padx=(8, 12), pady=(8, 0))

        save_row = ctk.CTkFrame(right, fg_color="transparent")
        save_row.grid(row=6, column=0, columnspan=2, sticky="ew", padx=12, pady=(8, 0))
        ctk.CTkButton(save_row, text="Simpan Aturan (Ctrl+S)", command=self.save_rule).pack(side="left")
        self.v_rule_dirty = tk.StringVar(value="")
        self.lbl_rule_dirty = ctk.CTkLabel(save_row, textvariable=self.v_rule_dirty, text_color="#d29922")
        self.lbl_rule_dirty.pack(side="left", padx=(10, 0))

        sim = ctk.CTkFrame(right, corner_radius=8)
        sim.grid(row=7, column=0, columnspan=2, sticky="ew", padx=12, pady=10)
        sim.columnconfigure(1, weight=1)
        ctk.CTkLabel(sim, text="Uji Aturan:", font=("Segoe UI", 12, "bold")).grid(
            row=0, column=0, sticky="w", padx=(10, 0), pady=(8, 0)
        )
        self.v_sim_input = tk.StringVar(value="halo kak, ongkir berapa?")
        ctk.CTkEntry(sim, textvariable=self.v_sim_input).grid(
            row=0, column=1, sticky="ew", padx=8, pady=(8, 0)
        )
        ctk.CTkButton(sim, text="Uji", width=70, command=self.run_rule_sim).grid(
            row=0, column=2, padx=(0, 10), pady=(8, 0)
        )
        self.v_sim_result = tk.StringVar(
            value="Ketik contoh pesan lalu klik Uji untuk melihat aturan mana yang kena."
        )
        ctk.CTkLabel(
            sim, textvariable=self.v_sim_result, text_color=("gray30", "gray75"), wraplength=470, justify="left"
        ).grid(row=1, column=0, columnspan=3, sticky="w", padx=10, pady=(6, 8))

        self.txt_reply.bind("<KeyRelease>", lambda _e: self._mark_rule_dirty())
        for var in (self.v_rule_name, self.v_pattern, self.v_rule_prompt):
            var.trace_add("write", lambda *_: self._mark_rule_dirty())

    def _build_ai_page(self, tab: ctk.CTkFrame) -> None:
        self.ai_tabs = ctk.CTkTabview(tab)
        self.ai_tabs.pack(fill="both", expand=True)
        t_sources = self.ai_tabs.add("1. Sumber AI & Urutan Fallback")
        t_prompt = self.ai_tabs.add("2. Pre-Prompt, Info Usaha & Live Test")
        t_skills = self.ai_tabs.add("3. Skills (skills/*.md)")

        self.ai_sources_panel = AISourcesPanel(
            t_sources, self, prompt_panel_getter=lambda: self.ai_prompt_panel
        )
        self.ai_sources_panel.pack(fill="both", expand=True, padx=6, pady=6)

        self.ai_prompt_panel = AIPromptPanel(
            t_prompt, self, sources_panel_getter=lambda: self.ai_sources_panel
        )
        self.ai_prompt_panel.pack(fill="both", expand=True, padx=6, pady=6)

        self.ai_skills_panel = SkillsPanel(t_skills, self)
        self.ai_skills_panel.pack(fill="both", expand=True, padx=6, pady=6)

    def _build_settings_page(self, tab: ctk.CTkFrame) -> None:
        c_mode = ctk.CTkFrame(tab, corner_radius=10)
        c_mode.pack(fill="x")
        ctk.CTkLabel(c_mode, text="Mode Balasan", font=("Segoe UI", 13, "bold")).pack(
            anchor="w", padx=14, pady=(10, 6)
        )
        ctk.CTkSwitch(
            c_mode,
            text="Balasan Premade (pakai daftar aturan kata kunci/regex)",
            variable=self.v_premade,
            command=self._on_settings_change,
        ).pack(anchor="w", padx=14, pady=3)
        ctk.CTkSwitch(
            c_mode,
            text="Balasan AI (LLM) — dipakai untuk aturan bertipe 'ai'",
            variable=self.v_ai,
            command=self._on_settings_change,
        ).pack(anchor="w", padx=14, pady=3)
        ctk.CTkLabel(
            c_mode, textvariable=self.v_mode_hint, text_color=("gray35", "gray70")
        ).pack(anchor="w", padx=14, pady=(4, 10))

        c_time = ctk.CTkFrame(tab, corner_radius=10)
        c_time.pack(fill="x", pady=(10, 0))
        ctk.CTkLabel(c_time, text="Jeda & Delay Pengiriman", font=("Segoe UI", 13, "bold")).pack(
            anchor="w", padx=14, pady=(10, 6)
        )
        tr = ctk.CTkFrame(c_time, fg_color="transparent")
        tr.pack(fill="x", padx=14, pady=(0, 12))
        ctk.CTkLabel(tr, text="Cooldown per chat (detik):").pack(side="left")
        ctk.CTkEntry(tr, textvariable=self.v_cooldown, width=75).pack(side="left", padx=(6, 20))
        ctk.CTkLabel(tr, text="Delay acak balas (min - maks dtk):").pack(side="left")
        ctk.CTkEntry(tr, textvariable=self.v_dmin, width=55).pack(side="left", padx=(6, 4))
        ctk.CTkLabel(tr, text="s/d").pack(side="left")
        ctk.CTkEntry(tr, textvariable=self.v_dmax, width=55).pack(side="left", padx=(4, 0))

        c_filter = ctk.CTkFrame(tab, corner_radius=10)
        c_filter.pack(fill="x", pady=(10, 0))
        c_filter.columnconfigure(1, weight=1)
        ctk.CTkLabel(c_filter, text="Cakupan, Filter & Blacklist", font=("Segoe UI", 13, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(10, 6)
        )
        ctk.CTkSwitch(
            c_filter, text="Balas juga di grup", variable=self.v_groups, command=self._mark_settings_dirty
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=14, pady=3)
        ctk.CTkSwitch(
            c_filter, text="Abaikan pesan dari bot", variable=self.v_bots, command=self._mark_settings_dirty
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=14, pady=3)
        ctk.CTkSwitch(
            c_filter,
            text="Abaikan pesan servis Telegram (join, leave, pin, dll.)",
            variable=self.v_service,
            command=self._mark_settings_dirty,
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=14, pady=3)

        ctk.CTkLabel(c_filter, text="Blacklist ID user (pisah koma):").grid(
            row=4, column=0, sticky="w", padx=(14, 0), pady=(10, 0)
        )
        ctk.CTkEntry(c_filter, textvariable=self.v_blacklist).grid(
            row=4, column=1, sticky="ew", padx=(8, 14), pady=(10, 0)
        )
        ctk.CTkLabel(
            c_filter,
            text="Contoh: 123456789, 987654321. ID bisa dilihat dari log [MASUK] di sebelah nama pengirim.",
            text_color=("gray35", "gray70"),
        ).grid(row=5, column=0, columnspan=2, sticky="w", padx=14, pady=(4, 12))

        srow = ctk.CTkFrame(tab, fg_color="transparent")
        srow.pack(fill="x", pady=(14, 0))
        ctk.CTkButton(srow, text="Simpan Pengaturan (Ctrl+S)", command=self.save_settings).pack(side="left")
        self.v_settings_dirty = tk.StringVar(value="")
        self.lbl_settings_dirty = ctk.CTkLabel(
            srow, textvariable=self.v_settings_dirty, text_color="#d29922"
        )
        self.lbl_settings_dirty.pack(side="left", padx=(12, 0))

        for var in (self.v_cooldown, self.v_dmin, self.v_dmax, self.v_blacklist):
            var.trace_add("write", lambda *_: self._mark_settings_dirty())

    def _on_ctrl_s(self, _event=None) -> None:
        if self.active_page == "history":
            self._hist_save_notes()
        elif self.active_page == "rules":
            self.save_rule()
        elif self.active_page == "ai":
            if self.ai_tabs.get().startswith("3."):
                self.ai_skills_panel.save_current()
            else:
                self.ai_prompt_panel.save_prompt()
        elif self.active_page == "settings":
            self.save_settings()

    def _mark_settings_dirty(self) -> None:
        if self._loading_settings:
            return
        self.v_settings_dirty.set("● Belum disimpan")
        self.lbl_settings_dirty.configure(text_color="#d29922")

    def _on_settings_change(self) -> None:
        self.update_mode_hint()
        self._mark_settings_dirty()

    def _mark_rule_dirty(self) -> None:
        if self._loading_rule:
            return
        self.v_rule_dirty.set("● Belum disimpan")
        self.lbl_rule_dirty.configure(text_color="#d29922")

    def _quick_save_mode(self) -> None:
        mode = flags_to_mode(bool(self.v_premade.get()), bool(self.v_ai.get()))
        if mode is None:
            messagebox.showwarning(
                "Pilih minimal satu mode",
                "Minimal satu mode (Premade atau AI) harus tetap aktif.",
            )
            llm_enabled = bool((self.cfg.get("llm") or {}).get("enabled", False))
            p, a = mode_to_flags(self.cfg.get("reply_mode", "both"), llm_enabled)
            self._loading_settings = True
            self.v_premade.set(p)
            self.v_ai.set(a)
            self._loading_settings = False
            self.update_mode_hint()
            return
        self.cfg["reply_mode"] = mode
        self.cfg.setdefault("llm", {})["enabled"] = bool(self.v_ai.get())
        save_fields(self.cfg, "reply_mode", "llm")
        self.update_mode_hint()
        self.refresh_llm_info()
        self.flash("Mode balasan diperbarui.")

    def _quick_select_primary_ai(self, chosen: str) -> None:
        if not chosen or chosen == "-":
            return
        engines = list((self.cfg.get("llm") or {}).get("engines") or [])
        target_idx = next(
            (i for i, e in enumerate(engines) if engine.normalize(e)["label"] == chosen), None
        )
        if target_idx is None:
            return
        item = engine.normalize(engines.pop(target_idx))
        item["enabled"] = True
        engines.insert(0, item)
        self.cfg.setdefault("llm", {})["engines"] = engines
        save_fields(self.cfg, "llm")
        if hasattr(self, "ai_sources_panel"):
            self.ai_sources_panel.reload_from_cfg()
        self.refresh_llm_info()
        self.flash(f"AI utama diatur ke {chosen}.")

    def update_mode_hint(self) -> None:
        use_premade = bool(self.v_premade.get())
        use_ai = bool(self.v_ai.get())
        if use_premade and use_ai:
            self.v_mode_hint.set("Aktif: Premade dulu, pesan lain dijawab AI")
            if hasattr(self, "lbl_mode_hint"):
                self.lbl_mode_hint.configure(text_color="#3fb950")
        elif use_premade:
            self.v_mode_hint.set("Aktif: Premade saja (aturan kata kunci)")
            if hasattr(self, "lbl_mode_hint"):
                self.lbl_mode_hint.configure(text_color="#58a6ff")
        elif use_ai:
            self.v_mode_hint.set("Aktif: AI (LLM) saja")
            if hasattr(self, "lbl_mode_hint"):
                self.lbl_mode_hint.configure(text_color="#bc8cff")
        else:
            self.v_mode_hint.set("Pilih minimal satu mode!")
            if hasattr(self, "lbl_mode_hint"):
                self.lbl_mode_hint.configure(text_color="#f85149")

    def load_settings(self) -> None:
        self._loading_settings = True
        try:
            cfg = self.cfg
            self.v_cooldown.set(str(cfg.get("cooldown_seconds", 0)))
            delay = cfg.get("delay_seconds", [1, 3]) or [0, 0]
            low, high = (list(delay) + [0, 0])[:2]
            self.v_dmin.set(str(low))
            self.v_dmax.set(str(high))
            self.v_groups.set(bool(cfg.get("reply_in_groups", False)))
            self.v_bots.set(bool(cfg.get("ignore_bots", True)))
            self.v_service.set(bool(cfg.get("ignore_service_messages", True)))
            bl = cfg.get("blacklist_user_ids") or []
            self.v_blacklist.set(", ".join(str(x) for x in bl))
            llm_enabled = bool((cfg.get("llm") or {}).get("enabled", False))
            use_premade, use_ai = mode_to_flags(cfg.get("reply_mode", "both"), llm_enabled)
            self.v_premade.set(use_premade)
            self.v_ai.set(use_ai)
            self.update_mode_hint()
            self.refresh_llm_info()
            if hasattr(self, "v_settings_dirty"):
                self.v_settings_dirty.set("")
        finally:
            self._loading_settings = False

    def refresh_llm_info(self) -> None:
        llm = self.cfg.get("llm") or {}
        engines = [engine.normalize(item) for item in llm.get("engines") or []]
        labels = [item["label"] for item in engines] or ["-"]
        if hasattr(self, "cmb_primary_ai"):
            self.cmb_primary_ai.configure(values=labels)
        active = [item["label"] for item in engines if item.get("enabled", True)]

        mode = str(self.cfg.get("reply_mode") or "both").strip().lower()
        mode_lbl = {"premade": "Premade", "ai": "AI saja", "both": "Premade + AI"}.get(mode, mode)

        if not llm.get("enabled", False):
            self.v_llm_info.set("AI: nonaktif")
            self.v_primary_ai.set(active[0] if active else labels[0])
            self.v_hdr_summary.set(f"Mode: {mode_lbl}")
            return
        if active:
            self.v_primary_ai.set(active[0])
            extra = f" (+{len(active) - 1} cadangan)" if len(active) > 1 else ""
            self.v_llm_info.set(f"Sumber AI utama: {active[0]}{extra}")
            self.v_hdr_summary.set(f"Mode: {mode_lbl}  |  AI #1: {active[0]}{extra}")
            return
        self.v_primary_ai.set(labels[0])
        self.v_llm_info.set("AI aktif (belum ada sumber aktif)")
        self.v_hdr_summary.set(f"Mode: {mode_lbl}  |  AI: belum ada sumber aktif")

    def open_ai(self, tab: int = 0) -> None:
        self.select_page("ai")

    def open_check(self) -> None:
        CheckDialog(self)

    def is_bot_running(self) -> bool:
        return alive(read_pid())

    def refresh_account(self) -> None:
        st = get_account_status(self.cfg)
        total = st.get("total_count", 0)
        active = st.get("active_count", 0)
        if total > 0:
            name = st["name"] or (f"@{st['username']}" if st["username"] else st["phone"]) or st["session_name"]
            display = f"{st['name']} (@{st['username']})" if (st["username"] and st["name"]) else name
            if total > 1:
                display = f"{display} (+{total - 1}, {active} aktif)"
            elif active == 0:
                display = f"{display} (nonaktif)"
            self.v_account.set(display)
            self.lbl_account.configure(text_color="#3fb950" if active > 0 else "#d29922")
            self.btn_account.configure(text="Kelola Akun...")
        else:
            self.v_account.set("Belum login")
            self.lbl_account.configure(text_color="#f85149")
            self.btn_account.configure(text="Login Telegram...")

    def open_account(self) -> None:
        st = get_account_status(self.cfg)
        if st.get("total_count", 0) > 0 or st["logged_in"]:
            AccountDialog(self)
        else:
            self.open_login_window()

    def open_login_window(self, session_name: str | None = None) -> None:
        if self.login_proc is not None and self.login_proc.poll() is None:
            messagebox.showinfo("Login aktif", "Jendela login Telegram sudah terbuka.")
            return
        self._pending_login_session = session_name
        if self.is_bot_running():
            if not messagebox.askyesno(
                "Bot sedang berjalan",
                "Bot harus berhenti sementara sebelum login agar file sesi tidak bentrok. Hentikan bot sekarang?",
            ):
                return
            self.stop_bot(on_done=self._launch_login_proc)
            return
        self._launch_login_proc()

    def _launch_login_proc(self) -> None:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        if is_frozen():
            cmd = [sys.executable, "--login"]
        else:
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            exe = str(pythonw if pythonw.exists() else sys.executable)
            cmd = [exe, "login_gui.py"]
        sess = getattr(self, "_pending_login_session", None)
        if sess:
            cmd.extend(["--session", sess])
        self.login_proc = subprocess.Popen(cmd, cwd=str(BASE), creationflags=flags)
        self.root.after(500, self._poll_login)

    def _poll_login(self) -> None:
        if self.login_proc is None:
            return
        if self.login_proc.poll() is None:
            self.root.after(500, self._poll_login)
            return
        self.login_proc = None
        self.refresh_account()
        self.refresh_status(reschedule=False)

    def save_settings(self) -> None:
        try:
            cooldown = int(float(self.v_cooldown.get()))
            low = float(self.v_dmin.get())
            high = float(self.v_dmax.get())
            if cooldown < 0 or low < 0 or high < low:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Nilai tidak valid",
                "Isi angka yang benar. Pastikan delay maks >= delay min.",
            )
            return
        try:
            blacklist = parse_blacklist(self.v_blacklist.get())
        except ValueError:
            messagebox.showerror(
                "Blacklist tidak valid",
                "Blacklist ID user harus berisi angka ID Telegram dipisah koma (contoh: 123456, 789012).",
            )
            return
        mode = flags_to_mode(bool(self.v_premade.get()), bool(self.v_ai.get()))
        if mode is None:
            messagebox.showerror(
                "Pilih mode balasan",
                "Centang minimal satu mode: Balasan Premade atau Balasan AI (LLM).",
            )
            return
        use_ai = bool(self.v_ai.get())
        self.cfg["cooldown_seconds"] = cooldown
        self.cfg["delay_seconds"] = [low, high]
        self.cfg["reply_in_groups"] = bool(self.v_groups.get())
        self.cfg["ignore_bots"] = bool(self.v_bots.get())
        self.cfg["ignore_service_messages"] = bool(self.v_service.get())
        self.cfg["blacklist_user_ids"] = blacklist
        self.cfg["reply_mode"] = mode
        self.cfg.setdefault("llm", {})["enabled"] = use_ai
        save_fields(
            self.cfg,
            "cooldown_seconds",
            "delay_seconds",
            "reply_in_groups",
            "ignore_bots",
            "ignore_service_messages",
            "blacklist_user_ids",
            "llm",
            "reply_mode",
        )
        self.load_settings()
        self.v_settings_dirty.set("✓ Tersimpan")
        self.lbl_settings_dirty.configure(text_color="#3fb950")
        self.flash("Pengaturan disimpan.")

    def flash(self, text: str) -> None:
        if not self._starting and not self._stopping:
            self.status.set(text)
            self.status_label.configure(text_color="#58a6ff")
            self.root.after(2500, lambda: self.refresh_status(reschedule=False))

    def _refresh_rule_labels(self) -> None:
        kind = self.v_type.get() or "keyword"
        self.v_type_hint.set(RULE_TYPE_HINTS.get(kind, ""))
        if kind == "regex":
            self.v_pattern_lbl.set("Pola Regex (utuh):")
            self.v_reply_lbl.set("Balasan:")
        elif kind == "ai":
            self.v_pattern_lbl.set("Kata kunci (kosong = semua):")
            self.v_reply_lbl.set("Balasan cadangan:")
        elif kind == "any":
            self.v_pattern_lbl.set("Kata kunci (diabaikan):")
            self.v_reply_lbl.set("Balasan:")
        else:
            self.v_pattern_lbl.set("Kata kunci (pisah koma):")
            self.v_reply_lbl.set("Balasan:")
        self.ent_rule_prompt.configure(state="normal" if kind == "ai" else "disabled")

    def fill_rules(self, select: int | None = 0) -> None:
        self.tree.delete(*self.tree.get_children())
        for i, rule in enumerate(self.cfg.get("rules", [])):
            self.tree.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    rule.get("name", "?"),
                    rule.get("type", "keyword"),
                    "Aktif" if rule.get("enabled", True) else "Nonaktif",
                ),
            )
        rows = self.tree.get_children()
        if rows:
            iid = str(select) if select is not None and str(select) in rows else rows[0]
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.load_rule(int(iid))
        else:
            self._loading_rule = True
            self.index = None
            self.v_rule_name.set("")
            self.v_pattern.set("")
            self.v_rule_prompt.set("")
            self.txt_reply.delete("1.0", "end")
            self.v_rule_dirty.set("")
            self._loading_rule = False

    def on_select(self, _event=None) -> None:
        sel = self.tree.selection()
        if sel:
            self.load_rule(int(sel[0]))

    def load_rule(self, index: int) -> None:
        rules = self.cfg.get("rules", [])
        if not (0 <= index < len(rules)):
            return
        self._loading_rule = True
        try:
            rule = rules[index]
            self.index = index
            self.v_enabled.set(bool(rule.get("enabled", True)))
            self.v_rule_name.set(str(rule.get("name", "")))
            self.v_type.set(rule.get("type", "keyword"))
            pattern = rule.get("pattern", [])
            if isinstance(pattern, str):
                pattern = [pattern]
            self.v_pattern.set(", ".join(str(p) for p in pattern))
            self.v_rule_prompt.set(str(rule.get("prompt", "")))
            self.txt_reply.delete("1.0", "end")
            self.txt_reply.insert("1.0", rule.get("reply", ""))
            self._refresh_rule_labels()
            self.v_rule_dirty.set("")
        finally:
            self._loading_rule = False

    def toggle_selected_rule(self) -> None:
        if self.index is None:
            return
        rules = self.cfg.get("rules", [])
        if not (0 <= self.index < len(rules)):
            return
        rules[self.index]["enabled"] = not rules[self.index].get("enabled", True)
        save_fields(self.cfg, "rules")
        self.fill_rules(self.index)
        self.flash("Status aturan diubah.")

    def add_rule(self) -> None:
        rules = self.cfg.setdefault("rules", [])
        new_rule = {
            "name": f"aturan-{len(rules) + 1}",
            "enabled": True,
            "type": "keyword",
            "pattern": ["kata1", "kata2"],
            "reply": "Terima kasih atas pesannya.",
        }
        rules.append(new_rule)
        save_fields(self.cfg, "rules")
        self.fill_rules(len(rules) - 1)
        self.flash("Aturan baru ditambahkan.")

    def duplicate_rule(self) -> None:
        if self.index is None:
            return
        rules = self.cfg.get("rules", [])
        if not (0 <= self.index < len(rules)):
            return
        copy_rule = dict(rules[self.index])
        if isinstance(copy_rule.get("pattern"), list):
            copy_rule["pattern"] = list(copy_rule["pattern"])
        copy_rule["name"] = f"{copy_rule.get('name', 'aturan')}-salinan"
        rules.insert(self.index + 1, copy_rule)
        save_fields(self.cfg, "rules")
        self.fill_rules(self.index + 1)
        self.flash("Aturan diduplikasi.")

    def remove_rule(self) -> None:
        if self.index is None:
            return
        rules = self.cfg.get("rules", [])
        if not (0 <= self.index < len(rules)):
            return
        name = rules[self.index].get("name", "?")
        if not messagebox.askyesno("Hapus aturan", f"Hapus aturan '{name}'?"):
            return
        del rules[self.index]
        save_fields(self.cfg, "rules")
        next_idx = min(self.index, len(rules) - 1) if rules else None
        self.fill_rules(next_idx)
        self.flash("Aturan dihapus.")

    def move_rule(self, delta: int) -> None:
        if self.index is None:
            return
        rules = self.cfg.get("rules", [])
        target = self.index + delta
        if not (0 <= target < len(rules)):
            return
        rules[self.index], rules[target] = rules[target], rules[self.index]
        save_fields(self.cfg, "rules")
        self.fill_rules(target)
        self.flash("Urutan aturan diperbarui.")

    def save_rule(self) -> None:
        if self.index is None:
            return
        rules = self.cfg.get("rules", [])
        rule = rules[self.index]
        name = self.v_rule_name.get().strip()
        if not name:
            messagebox.showerror("Nama kosong", "Nama aturan tidak boleh kosong.")
            return
        rule_type = self.v_type.get() or "keyword"
        raw_pattern = self.v_pattern.get().strip()
        if rule_type == "regex" and raw_pattern:
            try:
                re.compile(raw_pattern)
            except re.error as exc:
                messagebox.showerror("Regex tidak valid", f"Pola regex salah: {exc}")
                return
            pattern = [raw_pattern]
        elif rule_type == "regex":
            pattern = []
        else:
            pattern = [p.strip() for p in raw_pattern.split(",") if p.strip()]
        reply = self.txt_reply.get("1.0", "end").strip()
        if not reply and rule_type != "ai":
            messagebox.showerror("Balasan kosong", "Teks balasan tidak boleh kosong.")
            return
        rule["name"] = name
        rule["enabled"] = bool(self.v_enabled.get())
        rule["type"] = rule_type
        rule["pattern"] = pattern
        rule["reply"] = reply
        if rule_type == "ai":
            rule["prompt"] = self.v_rule_prompt.get().strip()
        else:
            rule.pop("prompt", None)
        save_fields(self.cfg, "rules")
        self.fill_rules(self.index)
        self.v_rule_dirty.set("✓ Tersimpan")
        self.lbl_rule_dirty.configure(text_color="#3fb950")
        self.flash("Aturan disimpan.")

    def run_rule_sim(self) -> None:
        text = self.v_sim_input.get()
        self.v_sim_result.set(simulate_rule(self.cfg, text, in_group=False))

    def refresh_status(self, reschedule: bool = True) -> None:
        if not self._starting and not self._stopping:
            running = alive(read_pid())
            self.status.set("● Berjalan" if running else "● Berhenti")
            self.status_label.configure(text_color="#3fb950" if running else "#f85149")
            self.btn_start.configure(
                state="disabled" if running else "normal",
                fg_color="gray35" if running else "#1a7f37",
            )
            self.btn_stop.configure(
                state="normal" if running else "disabled",
                fg_color="#a12622" if running else "gray35",
            )
        if reschedule:
            self.root.after(1500, self.refresh_status)

    def start_bot(self) -> None:
        if self._starting or alive(read_pid()):
            return
        st = get_account_status(self.cfg)
        if not st["has_creds"]:
            messagebox.showerror(
                "Belum login",
                "API_ID / API_HASH di .env belum diisi. Klik 'Login Telegram...' dulu.",
            )
            return
        if st.get("total_count", 0) > 0 and st.get("active_count", 0) == 0:
            messagebox.showerror(
                "Semua akun nonaktif",
                "Aktifkan minimal satu akun di 'Kelola Akun...' sebelum menyalakan bot.",
            )
            return
        if not st["has_session"]:
            messagebox.showerror(
                "Sesi belum ada",
                f"File sesi {st['session_name']}.session belum ditemukan. Klik 'Login Telegram...' dulu.",
            )
            return
        STOP_PATH.unlink(missing_ok=True)
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        self._starting = True
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="disabled")
        self.status.set("● Menyalakan...")
        self.status_label.configure(text_color="#d29922")
        bot_cmd = [sys.executable, "--worker"] if is_frozen() else [sys.executable, "autoreply.py"]
        self.bot_proc = subprocess.Popen(
            bot_cmd,
            cwd=str(BASE),
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.root.after(400, lambda: self.check_started(0))

    def check_started(self, tries: int = 0) -> None:
        if alive(read_pid()):
            self._starting = False
            self.refresh_status(reschedule=False)
            self.refresh_account()
            return
        exited = self.bot_proc is not None and self.bot_proc.poll() is not None
        if exited or tries >= 35:
            self._starting = False
            self.refresh_status(reschedule=False)
            tail = ""
            try:
                lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
                tail = "\n".join(lines[-4:])
            except OSError:
                pass
            detail = f"\n\nLog terakhir:\n{tail}" if tail else ""
            messagebox.showerror(
                "Gagal menyalakan",
                f"Bot tidak berjalan. Cek tab Dasbor & Log.{detail}",
            )
            return
        self.root.after(400, lambda: self.check_started(tries + 1))

    def stop_bot(self, on_done=None) -> None:
        pid = read_pid()
        if not alive(pid):
            self._stopping = False
            self.refresh_status(reschedule=False)
            if on_done:
                on_done()
            return
        self._stopping = True
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="disabled")
        STOP_PATH.write_text("stop", encoding="utf-8")
        self.status.set("● Menghentikan...")
        self.status_label.configure(text_color="#d29922")
        self.root.after(300, lambda: self.wait_stop(pid, 0, on_done))

    def wait_stop(self, pid: int, tries: int, on_done=None) -> None:
        if not alive(pid):
            STOP_PATH.unlink(missing_ok=True)
            PID_PATH.unlink(missing_ok=True)
            self._stopping = False
            self.refresh_status(reschedule=False)
            if on_done:
                on_done()
            return
        if tries >= 20:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F"],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    capture_output=True,
                )
            STOP_PATH.unlink(missing_ok=True)
            PID_PATH.unlink(missing_ok=True)
            self._stopping = False
            self.refresh_status(reschedule=False)
            if on_done:
                on_done()
            return
        self.root.after(300, lambda: self.wait_stop(pid, tries + 1, on_done))

    def clear_log(self) -> None:
        if not messagebox.askyesno("Kosongkan log", "Hapus isi file autoreply.log?"):
            return
        try:
            LOG_PATH.write_text("", encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("Gagal", f"Tidak bisa mengosongkan log: {exc}")
            return
        self._log_cache = ""
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def tail_log(self, force: bool = False) -> None:
        try:
            text = LOG_PATH.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        filter_mode = self.v_log_filter.get()
        raw_lines = text.splitlines()[-500:]
        lines = filter_log_lines(raw_lines, filter_mode)[-300:]
        body = "\n".join(lines)
        if force or body != self._log_cache or filter_mode != self._log_filter_cache:
            self._log_cache = body
            self._log_filter_cache = filter_mode
            y_first, _ = self.log._textbox.yview()
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            for idx, line in enumerate(lines):
                if idx > 0:
                    self.log.insert("end", "\n")
                tag = classify_log_line(line)
                if tag:
                    self.log.insert("end", line, tag)
                else:
                    self.log.insert("end", line)
            self.log.configure(state="disabled")
            if self.v_autoscroll.get():
                self.log.see("end")
            else:
                self.log._textbox.yview_moveto(y_first)

        if not force:
            self.root.after(2000, self.tail_log)


def read_gui_pid() -> int:
    try:
        return int(GUI_PID_PATH.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def main() -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    existing = read_gui_pid()
    if existing and existing != os.getpid() and alive(existing):
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo("Sudah berjalan", "Aplikasi Telegram Auto Reply sudah terbuka.")
        root.destroy()
        return
    GUI_PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
    try:
        root = ctk.CTk()
        App(root)
        root.mainloop()
    finally:
        try:
            if GUI_PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
                GUI_PID_PATH.unlink(missing_ok=True)
        except OSError:
            pass


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if "--worker" in sys.argv:
        autoreply.main()
    elif "--login" in sys.argv:
        import login_gui

        login_gui.main()
    else:
        main()
