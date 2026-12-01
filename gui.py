import os
import re
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import autoreply
import engine
from dialogs import (
    AIDialog,
    AIPromptPanel,
    AISourcesPanel,
    AccountDialog,
    CheckDialog,
    DEFAULT_PROMPT,
    EngineEditDialog,
    PROMPT_TEMPLATES,
    get_account_status,
    read_config,
    read_env,
    save_fields,
    write_config,
    write_env_value,
)

BASE = Path(__file__).resolve().parent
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
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.cfg = read_config()
        self.index: int | None = None
        self._log_cache = ""
        self._log_filter_cache = ""
        self._starting = False
        self._stopping = False
        self._loading_settings = False
        self._loading_rule = False
        self.bot_proc: subprocess.Popen | None = None
        self.login_proc: subprocess.Popen | None = None

        root.title("Telegram Auto Reply")
        root.geometry("1040x730")
        root.minsize(880, 620)
        root.bind("<Control-s>", self._on_ctrl_s)

        self.build()
        self.load_settings()
        self.fill_rules()
        self.refresh_account()
        self.refresh_status()
        self.tail_log()

    def build(self) -> None:
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        # Persistent Header Bar
        hdr = ttk.Frame(outer)
        hdr.pack(fill="x", pady=(0, 8))
        ttk.Label(hdr, text="Status:", font=("Segoe UI", 10)).pack(side="left")
        self.status = tk.StringVar(value="Memeriksa...")
        self.status_label = ttk.Label(hdr, textvariable=self.status, font=("Segoe UI", 10, "bold"))
        self.status_label.pack(side="left", padx=(6, 14))
        self.btn_start = ttk.Button(hdr, text="Mulai", command=self.start_bot)
        self.btn_start.pack(side="left")
        self.btn_stop = ttk.Button(hdr, text="Berhenti", command=self.stop_bot)
        self.btn_stop.pack(side="left", padx=(6, 16))

        self.v_hdr_summary = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self.v_hdr_summary, foreground="#555555").pack(side="left")

        self.btn_account = ttk.Button(hdr, text="Kelola Akun...", command=self.open_account)
        self.btn_account.pack(side="right")
        self.v_account = tk.StringVar(value="")
        self.lbl_account = ttk.Label(hdr, textvariable=self.v_account, font=("Segoe UI", 9, "bold"))
        self.lbl_account.pack(side="right", padx=(0, 10))
        ttk.Label(hdr, text="Akun:", font=("Segoe UI", 9)).pack(side="right", padx=(0, 4))

        # Shared Tk variables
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

        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill="both", expand=True)

        self.tab_dash = ttk.Frame(self.notebook, padding=10)
        self.tab_rules = ttk.Frame(self.notebook, padding=10)
        self.tab_ai = ttk.Frame(self.notebook, padding=6)
        self.tab_settings = ttk.Frame(self.notebook, padding=10)

        self.notebook.add(self.tab_dash, text="Dasbor & Log")
        self.notebook.add(self.tab_rules, text="Aturan Balasan")
        self.notebook.add(self.tab_ai, text="Kelola AI & Pre-Prompt")
        self.notebook.add(self.tab_settings, text="Pengaturan Bot")

        self._build_dash_tab()
        self._build_rules_tab()
        self._build_ai_tab()
        self._build_settings_tab()

    def _build_dash_tab(self) -> None:
        tab = self.tab_dash

        quick = ttk.LabelFrame(tab, text="Kontrol Cepat (otomatis tersimpan)", padding=10)
        quick.pack(fill="x")

        r1 = ttk.Frame(quick)
        r1.pack(fill="x")
        ttk.Label(r1, text="Mode aktif:", font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(
            r1, text="Balasan Premade (aturan)", variable=self.v_premade, command=self._quick_save_mode
        ).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(
            r1, text="Balasan AI (LLM)", variable=self.v_ai, command=self._quick_save_mode
        ).pack(side="left", padx=(0, 14))
        self.lbl_mode_hint = ttk.Label(r1, textvariable=self.v_mode_hint, foreground="#555555")
        self.lbl_mode_hint.pack(side="left")

        r2 = ttk.Frame(quick)
        r2.pack(fill="x", pady=(8, 0))
        ttk.Label(r2, text="Sumber AI Utama (#1):").pack(side="left")
        self.cmb_primary_ai = ttk.Combobox(
            r2, textvariable=self.v_primary_ai, state="readonly", width=36
        )
        self.cmb_primary_ai.pack(side="left", padx=(6, 12))
        self.cmb_primary_ai.bind("<<ComboboxSelected>>", self._quick_select_primary_ai)
        ttk.Button(r2, text="Kelola AI & Pre-Prompt →", command=lambda: self.notebook.select(2)).pack(
            side="left"
        )
        ttk.Button(r2, text="Cek Sistem", command=self.open_check).pack(side="right")

        logf = ttk.LabelFrame(tab, text="Log Aktivitas (Input / Aturan / AI / Output)", padding=8)
        logf.pack(fill="both", expand=True, pady=(10, 0))

        log_bar = ttk.Frame(logf)
        log_bar.pack(fill="x", pady=(0, 6))
        ttk.Label(log_bar, text="Filter:").pack(side="left")
        self.v_log_filter = tk.StringVar(value="Semua")
        fbox = ttk.Combobox(
            log_bar, textvariable=self.v_log_filter, values=LOG_FILTERS, state="readonly", width=22
        )
        fbox.pack(side="left", padx=(6, 16))
        fbox.bind("<<ComboboxSelected>>", lambda _e: self.tail_log(force=True))
        self.v_autoscroll = tk.BooleanVar(value=True)
        ttk.Checkbutton(log_bar, text="Auto-scroll", variable=self.v_autoscroll).pack(side="left")
        ttk.Button(log_bar, text="Kosongkan log", command=self.clear_log).pack(side="right")

        log_body = ttk.Frame(logf)
        log_body.pack(fill="both", expand=True)
        self.log = tk.Text(log_body, wrap="none", state="disabled", font=("Consolas", 9))
        sb = ttk.Scrollbar(log_body, orient="vertical", command=self.log.yview)
        sbx = ttk.Scrollbar(log_body, orient="horizontal", command=self.log.xview)
        self.log.configure(yscrollcommand=sb.set, xscrollcommand=sbx.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        sbx.grid(row=1, column=0, sticky="ew")
        log_body.columnconfigure(0, weight=1)
        log_body.rowconfigure(0, weight=1)

        self.log.tag_configure("log_in", foreground="#0969da")
        self.log.tag_configure("log_rule", foreground="#57606a")
        self.log.tag_configure("log_ai", foreground="#8250df")
        self.log.tag_configure("log_out", foreground="#1a7f37")
        self.log.tag_configure("log_warn", foreground="#9a6700")
        self.log.tag_configure("log_err", foreground="#cf222e")

    def _build_rules_tab(self) -> None:
        paned = ttk.PanedWindow(self.tab_rules, orient="horizontal")
        paned.pack(fill="both", expand=True)

        left = ttk.LabelFrame(paned, text="Daftar Aturan (urutan prioritas atas → bawah)", padding=8)
        right = ttk.LabelFrame(paned, text="Editor Aturan", padding=8)
        paned.add(left, weight=2)
        paned.add(right, weight=3)

        tree_wrap = ttk.Frame(left)
        tree_wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tree_wrap, columns=("name", "type", "status"), show="headings", height=12)
        self.tree.heading("name", text="Nama aturan")
        self.tree.heading("type", text="Tipe")
        self.tree.heading("status", text="Status")
        self.tree.column("name", width=150, anchor="w")
        self.tree.column("type", width=80, anchor="w")
        self.tree.column("status", width=80, anchor="center")
        sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", lambda _e: self.toggle_selected_rule())

        rbar = ttk.Frame(left)
        rbar.pack(fill="x", pady=(8, 0))
        ttk.Button(rbar, text="+ Tambah", command=self.add_rule).pack(side="left")
        ttk.Button(rbar, text="Duplikat", command=self.duplicate_rule).pack(side="left", padx=4)
        ttk.Button(rbar, text="Hapus", command=self.remove_rule).pack(side="left")
        ttk.Button(rbar, text="Naik", command=lambda: self.move_rule(-1)).pack(side="right")
        ttk.Button(rbar, text="Turun", command=lambda: self.move_rule(1)).pack(side="right", padx=(0, 4))

        right.columnconfigure(1, weight=1)
        right.rowconfigure(4, weight=1)

        row_top = ttk.Frame(right)
        row_top.grid(row=0, column=0, columnspan=2, sticky="ew")
        row_top.columnconfigure(2, weight=1)
        self.v_enabled = tk.BooleanVar()
        ttk.Checkbutton(
            row_top, text="Aktif", variable=self.v_enabled, command=self._mark_rule_dirty
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(row_top, text="Nama:").grid(row=0, column=1, sticky="w", padx=(10, 4))
        self.v_rule_name = tk.StringVar()
        ttk.Entry(row_top, textvariable=self.v_rule_name, width=20).grid(row=0, column=2, sticky="ew")
        ttk.Label(row_top, text="Tipe:").grid(row=0, column=3, sticky="w", padx=(10, 4))
        self.v_type = tk.StringVar()
        type_box = ttk.Combobox(row_top, textvariable=self.v_type, values=RULE_TYPES, state="readonly", width=11)
        type_box.grid(row=0, column=4, sticky="w")
        type_box.bind("<<ComboboxSelected>>", lambda _e: (self._refresh_rule_labels(), self._mark_rule_dirty()))

        self.v_type_hint = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.v_type_hint, foreground="#555555", wraplength=480).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(6, 0)
        )

        self.v_pattern_lbl = tk.StringVar(value="Kata kunci (pisah koma):")
        ttk.Label(right, textvariable=self.v_pattern_lbl).grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.v_pattern = tk.StringVar()
        self.ent_pattern = ttk.Entry(right, textvariable=self.v_pattern)
        self.ent_pattern.grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=(8, 0))

        ttk.Label(right, text="Instruksi AI khusus:").grid(row=3, column=0, sticky="w", pady=(8, 0))
        self.v_rule_prompt = tk.StringVar()
        self.ent_rule_prompt = ttk.Entry(right, textvariable=self.v_rule_prompt)
        self.ent_rule_prompt.grid(row=3, column=1, sticky="ew", padx=(8, 0), pady=(8, 0))

        self.v_reply_lbl = tk.StringVar(value="Balasan:")
        ttk.Label(right, textvariable=self.v_reply_lbl).grid(row=4, column=0, sticky="nw", pady=(8, 0))
        self.txt_reply = tk.Text(right, height=5, wrap="word", font=("Segoe UI", 9))
        self.txt_reply.grid(row=4, column=1, sticky="nsew", padx=(8, 0), pady=(8, 0))

        save_row = ttk.Frame(right)
        save_row.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Button(save_row, text="Simpan Aturan (Ctrl+S)", command=self.save_rule).pack(side="left")
        self.v_rule_dirty = tk.StringVar(value="")
        self.lbl_rule_dirty = ttk.Label(save_row, textvariable=self.v_rule_dirty, foreground="#9a6700")
        self.lbl_rule_dirty.pack(side="left", padx=(10, 0))

        sim = ttk.LabelFrame(right, text="Uji Aturan Cepat", padding=8)
        sim.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        sim.columnconfigure(1, weight=1)
        ttk.Label(sim, text="Pesan contoh:").grid(row=0, column=0, sticky="w")
        self.v_sim_input = tk.StringVar(value="halo kak, ongkir berapa?")
        ttk.Entry(sim, textvariable=self.v_sim_input).grid(row=0, column=1, sticky="ew", padx=(6, 6))
        ttk.Button(sim, text="Uji", command=self.run_rule_sim).grid(row=0, column=2)
        self.v_sim_result = tk.StringVar(value="Ketik contoh pesan lalu klik Uji untuk melihat aturan mana yang kena.")
        ttk.Label(sim, textvariable=self.v_sim_result, foreground="#444444", wraplength=480).grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(6, 0)
        )

        self.txt_reply.bind("<KeyRelease>", lambda _e: self._mark_rule_dirty())
        for var in (self.v_rule_name, self.v_pattern, self.v_rule_prompt):
            var.trace_add("write", lambda *_: self._mark_rule_dirty())

    def _build_ai_tab(self) -> None:
        paned = ttk.PanedWindow(self.tab_ai, orient="horizontal")
        paned.pack(fill="both", expand=True)

        left = ttk.LabelFrame(paned, text="Sumber AI & Urutan Fallback", padding=4)
        right = ttk.LabelFrame(paned, text="Pre-Prompt, Info Usaha & Parameter", padding=4)
        paned.add(left, weight=1)
        paned.add(right, weight=1)

        self.ai_sources_panel = AISourcesPanel(
            left, self, prompt_panel_getter=lambda: self.ai_prompt_panel
        )
        self.ai_sources_panel.pack(fill="both", expand=True)

        self.ai_prompt_panel = AIPromptPanel(
            right, self, sources_panel_getter=lambda: self.ai_sources_panel
        )
        self.ai_prompt_panel.pack(fill="both", expand=True)

    def _build_settings_tab(self) -> None:
        tab = self.tab_settings

        c_mode = ttk.LabelFrame(tab, text="Mode Balasan", padding=10)
        c_mode.pack(fill="x")
        mr = ttk.Frame(c_mode)
        mr.pack(fill="x")
        ttk.Checkbutton(
            mr,
            text="Balasan Premade (pakai daftar aturan kata kunci/regex)",
            variable=self.v_premade,
            command=self._on_settings_change,
        ).pack(anchor="w")
        ttk.Checkbutton(
            mr,
            text="Balasan AI (LLM) — dipakai untuk aturan bertipe 'ai'",
            variable=self.v_ai,
            command=self._on_settings_change,
        ).pack(anchor="w", pady=(4, 0))
        ttk.Label(c_mode, textvariable=self.v_mode_hint, foreground="#555555").pack(anchor="w", pady=(6, 0))

        c_time = ttk.LabelFrame(tab, text="Jeda & Delay Pengiriman", padding=10)
        c_time.pack(fill="x", pady=(10, 0))
        tr = ttk.Frame(c_time)
        tr.pack(fill="x")
        ttk.Label(tr, text="Cooldown per chat (detik):").pack(side="left")
        ttk.Entry(tr, textvariable=self.v_cooldown, width=8).pack(side="left", padx=(6, 20))
        ttk.Label(tr, text="Delay acak sebelum balas (min - maks detik):").pack(side="left")
        ttk.Entry(tr, textvariable=self.v_dmin, width=6).pack(side="left", padx=(6, 4))
        ttk.Label(tr, text="s/d").pack(side="left")
        ttk.Entry(tr, textvariable=self.v_dmax, width=6).pack(side="left", padx=(4, 0))

        c_filter = ttk.LabelFrame(tab, text="Cakupan, Filter & Blacklist", padding=10)
        c_filter.pack(fill="x", pady=(10, 0))
        c_filter.columnconfigure(1, weight=1)
        ttk.Checkbutton(
            c_filter, text="Balas juga di grup", variable=self.v_groups, command=self._mark_settings_dirty
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(
            c_filter, text="Abaikan pesan dari bot", variable=self.v_bots, command=self._mark_settings_dirty
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Checkbutton(
            c_filter,
            text="Abaikan pesan servis Telegram (join, leave, pin, dll.)",
            variable=self.v_service,
            command=self._mark_settings_dirty,
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

        ttk.Label(c_filter, text="Blacklist ID user (pisah koma):").grid(row=3, column=0, sticky="w", pady=(10, 0))
        ttk.Entry(c_filter, textvariable=self.v_blacklist).grid(
            row=3, column=1, sticky="ew", padx=(8, 0), pady=(10, 0)
        )
        ttk.Label(
            c_filter,
            text="Contoh: 123456789, 987654321. ID bisa dilihat dari log [MASUK] di sebelah nama pengirim.",
            foreground="#555555",
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))

        srow = ttk.Frame(tab)
        srow.pack(fill="x", pady=(14, 0))
        ttk.Button(srow, text="Simpan Pengaturan (Ctrl+S)", command=self.save_settings).pack(side="left")
        self.v_settings_dirty = tk.StringVar(value="")
        self.lbl_settings_dirty = ttk.Label(srow, textvariable=self.v_settings_dirty, foreground="#9a6700")
        self.lbl_settings_dirty.pack(side="left", padx=(10, 0))

        for var in (self.v_cooldown, self.v_dmin, self.v_dmax, self.v_blacklist):
            var.trace_add("write", lambda *_: self._mark_settings_dirty())

    def _on_ctrl_s(self, _event=None) -> None:
        idx = self.notebook.index(self.notebook.select())
        if idx == 1:
            self.save_rule()
        elif idx == 2:
            self.ai_prompt_panel.save_prompt()
        elif idx == 3:
            self.save_settings()

    def _mark_settings_dirty(self) -> None:
        if self._loading_settings:
            return
        self.v_settings_dirty.set("● Belum disimpan")
        self.lbl_settings_dirty.configure(foreground="#9a6700")

    def _on_settings_change(self) -> None:
        self.update_mode_hint()
        self._mark_settings_dirty()

    def _mark_rule_dirty(self) -> None:
        if self._loading_rule:
            return
        self.v_rule_dirty.set("● Belum disimpan")
        self.lbl_rule_dirty.configure(foreground="#9a6700")

    def _quick_save_mode(self) -> None:
        mode = flags_to_mode(bool(self.v_premade.get()), bool(self.v_ai.get()))
        if mode is None:
            messagebox.showwarning(
                "Pilih minimal satu mode",
                "Minimal satu mode (Premade atau AI) harus tetap aktif.",
            )
            # Revert based on current config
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

    def _quick_select_primary_ai(self, _event=None) -> None:
        chosen = self.v_primary_ai.get()
        if not chosen:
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
                self.lbl_mode_hint.configure(foreground="#1a7f37")
        elif use_premade:
            self.v_mode_hint.set("Aktif: Premade saja (aturan kata kunci)")
            if hasattr(self, "lbl_mode_hint"):
                self.lbl_mode_hint.configure(foreground="#0969da")
        elif use_ai:
            self.v_mode_hint.set("Aktif: AI (LLM) saja")
            if hasattr(self, "lbl_mode_hint"):
                self.lbl_mode_hint.configure(foreground="#8250df")
        else:
            self.v_mode_hint.set("Pilih minimal satu mode!")
            if hasattr(self, "lbl_mode_hint"):
                self.lbl_mode_hint.configure(foreground="#cf222e")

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
        labels = [item["label"] for item in engines]
        if hasattr(self, "cmb_primary_ai"):
            self.cmb_primary_ai.configure(values=labels)
        active = [item["label"] for item in engines if item.get("enabled", True)]

        mode = str(self.cfg.get("reply_mode") or "both").strip().lower()
        mode_lbl = {"premade": "Premade", "ai": "AI saja", "both": "Premade + AI"}.get(mode, mode)

        if not llm.get("enabled", False):
            self.v_llm_info.set("AI: nonaktif")
            self.v_primary_ai.set(active[0] if active else (labels[0] if labels else ""))
            self.v_hdr_summary.set(f"Mode: {mode_lbl}")
            return
        if active:
            self.v_primary_ai.set(active[0])
            extra = f" (+{len(active) - 1} cadangan)" if len(active) > 1 else ""
            self.v_llm_info.set(f"Sumber AI utama: {active[0]}{extra}")
            self.v_hdr_summary.set(f"Mode: {mode_lbl}  |  AI #1: {active[0]}{extra}")
            return
        self.v_primary_ai.set(labels[0] if labels else "")
        self.v_llm_info.set("AI aktif (belum ada sumber aktif)")
        self.v_hdr_summary.set(f"Mode: {mode_lbl}  |  AI: belum ada sumber aktif")

    def open_ai(self, tab: int = 0) -> None:
        self.notebook.select(2)

    def open_check(self) -> None:
        CheckDialog(self)

    def is_bot_running(self) -> bool:
        return alive(read_pid())

    def refresh_account(self) -> None:
        st = get_account_status(self.cfg)
        if st["logged_in"]:
            name = st["name"] or (f"@{st['username']}" if st["username"] else st["phone"]) or st["session_name"]
            if st["username"] and st["name"]:
                display = f"{st['name']} (@{st['username']})"
            else:
                display = name
            self.v_account.set(display)
            self.lbl_account.configure(foreground="#1a7f37")
            self.btn_account.configure(text="Kelola Akun...")
        else:
            self.v_account.set("Belum login")
            self.lbl_account.configure(foreground="#b3261e")
            self.btn_account.configure(text="Login Telegram...")

    def open_account(self) -> None:
        st = get_account_status(self.cfg)
        if st["logged_in"]:
            AccountDialog(self)
        else:
            self.open_login_window()

    def open_login_window(self) -> None:
        if self.login_proc is not None and self.login_proc.poll() is None:
            messagebox.showinfo("Login aktif", "Jendela login Telegram sudah terbuka.")
            return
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
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pythonw if pythonw.exists() else sys.executable)
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.login_proc = subprocess.Popen([exe, "login_gui.py"], cwd=str(BASE), creationflags=flags)
        self.root.after(500, self._poll_login)

    def _poll_login(self) -> None:
        if self.login_proc is None:
            return
        if self.login_proc.poll() is None:
            self.root.after(500, self._poll_login)
            return
        self.login_proc = None
        self.refresh_account()
        self.refresh_status()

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
        self.lbl_settings_dirty.configure(foreground="#1a7f37")
        self.flash("Pengaturan disimpan.")

    def flash(self, text: str) -> None:
        if not self._starting and not self._stopping:
            self.status.set(text)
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
        self.lbl_rule_dirty.configure(foreground="#1a7f37")
        self.flash("Aturan disimpan.")

    def run_rule_sim(self) -> None:
        text = self.v_sim_input.get()
        self.v_sim_result.set(simulate_rule(self.cfg, text, in_group=False))

    def refresh_status(self, reschedule: bool = True) -> None:
        if not self._starting and not self._stopping:
            running = alive(read_pid())
            self.status.set("Berjalan" if running else "Berhenti")
            self.status_label.configure(foreground="#1a7f37" if running else "#b3261e")
            self.btn_start.configure(state="disabled" if running else "normal")
            self.btn_stop.configure(state="normal" if running else "disabled")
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
        self.status.set("Menyalakan...")
        self.status_label.configure(foreground="#9a6700")
        self.bot_proc = subprocess.Popen(
            [sys.executable, "autoreply.py"],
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
        self.status.set("Menghentikan...")
        self.status_label.configure(foreground="#9a6700")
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
            y_first, _ = self.log.yview()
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
                self.log.yview_moveto(y_first)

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
        root = tk.Tk()
        App(root)
        root.mainloop()
    finally:
        try:
            if GUI_PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
                GUI_PID_PATH.unlink(missing_ok=True)
        except OSError:
            pass


if __name__ == "__main__":
    main()
