import json
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk

import accounts
import engine
import skills
from envutil import app_base, set_env_values

BASE = app_base(__file__)
CONFIG_PATH = BASE / "config.json"
ENV_PATH = BASE / ".env"
ACCOUNT_PATH = BASE / "account.json"

DEFAULT_PROMPT = (
    "Kamu membalas pesan Telegram atas nama pemilik akun ini. "
    "Jawab singkat, ramah, dan sopan dalam Bahasa Indonesia (kecuali pesan masuk "
    "memakai bahasa lain). Jangan mengarang informasi yang tidak kamu ketahui; "
    "jika perlu, katakan akan dibalas manual nanti. Jangan sebut bahwa kamu AI "
    "kecuali ditanya langsung. Maksimal 3 kalimat."
)

PROMPT_TEMPLATES = {
    "Default (Ramah & Singkat)": DEFAULT_PROMPT,
    "Customer Service Toko": (
        "Kamu adalah admin toko yang ramah, responsif, dan membantu. "
        "Jawab pertanyaan pelanggan berdasarkan info usaha yang tersedia dalam Bahasa Indonesia "
        "yang sopan dan ringkas (maksimal 3 kalimat). Jika tidak tahu detail stok atau harga pasti, "
        "sampaikan bahwa pemilik akan segera membalas secara manual."
    ),
    "Asisten Pribadi (Sedang Sibuk)": (
        "Kamu membalas pesan Telegram sementara karena pemilik akun sedang sibuk atau tidak memegang HP. "
        "Jawab singkat, sopan, dan beri tahu bahwa pesan sudah diterima serta akan dibalas langsung begitu sempat. "
        "Maksimal 2 kalimat."
    ),
    "Profesional & Formal": (
        "Anda membalas pesan atas nama pemilik akun dengan nada profesional, jelas, dan sopan. "
        "Gunakan Bahasa Indonesia baku yang singkat (maksimal 3 kalimat) dan jangan berspekulasi "
        "atas informasi yang tidak tercantum pada konteks."
    ),
}


def style_treeview(master=None) -> None:
    """Style ttk.Treeview to match CustomTkinter Light/Dark mode."""
    mode = ctk.get_appearance_mode()
    style = ttk.Style(master)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    if mode == "Dark":
        bg = "#2b2b2b"
        fg = "#e6edf3"
        head_bg = "#1f242b"
        head_fg = "#f0f6fc"
        sel_bg = "#1f6feb"
        border = "#30363d"
    else:
        bg = "#ffffff"
        fg = "#1f2328"
        head_bg = "#f0f3f6"
        head_fg = "#1f2328"
        sel_bg = "#0969da"
        border = "#d0d7de"

    style.configure(
        "Modern.Treeview",
        background=bg,
        foreground=fg,
        fieldbackground=bg,
        bordercolor=border,
        borderwidth=0,
        rowheight=28,
        font=("Segoe UI", 10),
    )
    style.map(
        "Modern.Treeview",
        background=[("selected", sel_bg)],
        foreground=[("selected", "#ffffff")],
    )
    style.configure(
        "Modern.Treeview.Heading",
        background=head_bg,
        foreground=head_fg,
        bordercolor=border,
        relief="flat",
        font=("Segoe UI", 10, "bold"),
        padding=(6, 5),
    )
    style.map("Modern.Treeview.Heading", background=[("active", head_bg)])


def read_env() -> dict:
    data = {}
    if not ENV_PATH.exists():
        return data
    for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def write_env_value(key: str, value: str) -> None:
    set_env_values({key: value}, ENV_PATH)


def read_config() -> dict:
    example = BASE / "config.example.json"
    if not CONFIG_PATH.exists() and example.exists():
        CONFIG_PATH.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def write_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")


def save_fields(cfg: dict, *keys: str) -> None:
    disk = read_config()
    for key in keys:
        if key in cfg:
            disk[key] = cfg[key]
    write_config(disk)
    cfg.clear()
    cfg.update(disk)


def save_account_info(info: dict) -> None:
    try:
        ACCOUNT_PATH.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def clear_account_info() -> None:
    try:
        ACCOUNT_PATH.unlink(missing_ok=True)
    except OSError:
        pass


def get_account_status(cfg: dict | None = None) -> dict:
    """Inspect .env and accounts.json to describe current Telegram login state."""
    cfg = cfg or {}
    env_data = read_env()
    has_creds = bool(env_data.get("API_ID") and env_data.get("API_HASH"))
    all_accounts = accounts.load_accounts(base_dir=BASE)
    active_list = [a for a in all_accounts if a.get("enabled", True)]
    primary = active_list[0] if active_list else (all_accounts[0] if all_accounts else None)

    if primary:
        session_name = primary["session_name"]
        session_path = accounts.session_file(session_name, BASE)
        has_session = session_path.exists()
        logged_in = has_creds and has_session
        return {
            "logged_in": logged_in,
            "has_creds": has_creds,
            "has_session": has_session,
            "session_name": session_name,
            "session_path": session_path,
            "account_type": primary.get("account_type", "user"),
            "id": primary.get("id", ""),
            "name": primary.get("name", ""),
            "username": primary.get("username", ""),
            "phone": primary.get("phone") or env_data.get("PHONE", ""),
            "active_count": len(active_list),
            "total_count": len(all_accounts),
            "accounts": all_accounts,
        }

    session_name = str(cfg.get("session_name") or "autoreply").strip() or "autoreply"
    session_path = accounts.session_file(session_name, BASE)
    return {
        "logged_in": False,
        "has_creds": has_creds,
        "has_session": session_path.exists(),
        "session_name": session_name,
        "session_path": session_path,
        "id": "",
        "name": "",
        "username": "",
        "phone": env_data.get("PHONE", ""),
        "active_count": 0,
        "total_count": 0,
        "accounts": [],
    }


class AISourcesPanel(ctk.CTkFrame):
    """Embeddable AI source selector and fallback-chain manager."""

    def __init__(self, parent, app, prompt_panel_getter=None) -> None:
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self.prompt_panel_getter = prompt_panel_getter
        self.engines: list[dict] = []
        self._build()
        self.reload_from_cfg()

    def _build(self) -> None:
        ctk.CTkLabel(
            self,
            text="Urutan AI (#1 dicoba lebih dulu). Sumber yang nonaktif otomatis dilewati.",
            text_color=("gray35", "gray70"),
            wraplength=480,
            justify="left",
        ).pack(anchor="w", pady=(0, 6))

        tree_wrap = ctk.CTkFrame(self, corner_radius=8)
        tree_wrap.pack(fill="both", expand=True)
        style_treeview(tree_wrap)
        cols = ("order", "name", "type", "model", "status")
        self.tree = ttk.Treeview(
            tree_wrap, columns=cols, show="headings", height=10, style="Modern.Treeview"
        )
        self.tree.heading("order", text="#")
        self.tree.heading("name", text="Sumber AI")
        self.tree.heading("type", text="Tipe")
        self.tree.heading("model", text="Model / Perintah")
        self.tree.heading("status", text="Status")
        self.tree.column("order", width=36, minwidth=32, anchor="center", stretch=False)
        self.tree.column("name", width=210, minwidth=140, anchor="w")
        self.tree.column("type", width=55, minwidth=45, anchor="center", stretch=False)
        self.tree.column("model", width=200, minwidth=130, anchor="w")
        self.tree.column("status", width=200, minwidth=130, anchor="w")
        sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        sbx = ttk.Scrollbar(tree_wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=sb.set, xscrollcommand=sbx.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(4, 0), pady=(4, 0))
        sb.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=(4, 0))
        sbx.grid(row=1, column=0, sticky="ew", padx=(4, 0), pady=(0, 4))
        tree_wrap.grid_rowconfigure(0, weight=1)
        tree_wrap.grid_columnconfigure(0, weight=1)
        self.tree.bind("<Double-1>", lambda _e: self.edit_engine())

        row1 = ctk.CTkFrame(self, fg_color="transparent")
        row1.pack(fill="x", pady=(8, 0))
        ctk.CTkButton(row1, text="Jadikan Utama (#1)", width=130, command=self.promote_selected).pack(
            side="left"
        )
        ctk.CTkButton(
            row1, text="Pakai Ini Saja", width=105, fg_color="#3b5998", command=self.use_only_selected
        ).pack(side="left", padx=5)
        ctk.CTkButton(
            row1, text="Aktif / Nonaktif", width=110, fg_color="gray40", command=self.toggle_engine
        ).pack(side="left")
        ctk.CTkButton(row1, text="▼", width=32, fg_color="gray40", command=lambda: self.move_engine(1)).pack(
            side="right"
        )
        ctk.CTkButton(row1, text="▲", width=32, fg_color="gray40", command=lambda: self.move_engine(-1)).pack(
            side="right", padx=(0, 4)
        )

        row2 = ctk.CTkFrame(self, fg_color="transparent")
        row2.pack(fill="x", pady=(6, 0))
        ctk.CTkButton(row2, text="+ Tambah", width=88, command=self.add_engine).pack(side="left")
        ctk.CTkButton(row2, text="Ubah...", width=76, fg_color="gray40", command=self.edit_engine).pack(
            side="left", padx=5
        )
        ctk.CTkButton(
            row2, text="Hapus", width=70, fg_color="#a12622", hover_color="#7d1c19", command=self.remove_engine
        ).pack(side="left")
        ctk.CTkButton(
            row2, text="Tes Sumber Ini", width=110, fg_color="#1a7f37", hover_color="#136129",
            command=self.test_selected_engine,
        ).pack(side="right")
        ctk.CTkButton(row2, text="Segarkan", width=80, fg_color="gray40", command=self.refresh_engines).pack(
            side="right", padx=5
        )

        self.v_source_status = tk.StringVar(value="")
        ctk.CTkLabel(
            self,
            textvariable=self.v_source_status,
            text_color=("gray30", "gray75"),
            wraplength=490,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

    def reload_from_cfg(self) -> None:
        llm = self.app.cfg.get("llm") or {}
        self.engines = [engine.normalize(item) for item in llm.get("engines") or []]
        self.refresh_engines()

    def selected_index(self) -> int | None:
        selection = self.tree.selection()
        if not selection:
            return None
        try:
            return int(selection[0])
        except ValueError:
            return None

    def refresh_engines(self) -> None:
        sel = self.selected_index()
        self.tree.delete(*self.tree.get_children())
        for i, item in enumerate(self.engines):
            model_or_cmd = item.get("model") or item.get("command") or "-"
            prefix = "✓ " if item.get("enabled", True) else "○ "
            self.tree.insert(
                "",
                "end",
                iid=str(i),
                values=(i + 1, prefix + item["label"], item["type"], model_or_cmd, "memeriksa..."),
            )
        if sel is not None and self.tree.exists(str(sel)):
            self.tree.selection_set(str(sel))
        elif self.engines and self.tree.exists("0"):
            self.tree.selection_set("0")
        threading.Thread(target=self._probe_engines, daemon=True).start()

    def _probe_engines(self) -> None:
        rows = []
        for item in list(self.engines):
            state, note = engine.status(item)
            rows.append(state + (f" — {note}" if note else ""))
        try:
            self.after(0, lambda: self._apply_probe(rows))
        except (tk.TclError, RuntimeError):
            pass

    def _apply_probe(self, rows: list[str]) -> None:
        if not self.winfo_exists():
            return
        for i, text in enumerate(rows):
            if self.tree.exists(str(i)):
                self.tree.set(str(i), "status", text)

    def persist_engines(self) -> None:
        llm = self.app.cfg.setdefault("llm", {})
        llm["engines"] = [engine.normalize(item) for item in self.engines]
        save_fields(self.app.cfg, "llm")
        self.app.load_settings()

    def add_engine(self) -> None:
        EngineEditDialog(self)

    def edit_engine(self) -> None:
        index = self.selected_index()
        if index is not None:
            EngineEditDialog(self, index)

    def remove_engine(self) -> None:
        index = self.selected_index()
        if index is None:
            return
        name = self.engines[index]["label"]
        if not messagebox.askyesno("Hapus sumber", f"Hapus '{name}' dari daftar?", parent=self.winfo_toplevel()):
            return
        del self.engines[index]
        self.persist_engines()
        self.refresh_engines()

    def move_engine(self, delta: int) -> None:
        index = self.selected_index()
        if index is None:
            return
        target = index + delta
        if not (0 <= target < len(self.engines)):
            return
        self.engines[index], self.engines[target] = self.engines[target], self.engines[index]
        self.persist_engines()
        self.refresh_engines()
        self.tree.selection_set(str(target))

    def promote_selected(self) -> None:
        index = self.selected_index()
        if index is None:
            messagebox.showinfo(
                "Pilih sumber", "Pilih salah satu sumber AI di tabel dulu.", parent=self.winfo_toplevel()
            )
            return
        item = self.engines.pop(index)
        item["enabled"] = True
        self.engines.insert(0, item)
        self.persist_engines()
        self.refresh_engines()
        self.tree.selection_set("0")
        self.v_source_status.set(f"'{item['label']}' dijadikan sumber utama (#1) dan diaktifkan.")

    def toggle_engine(self) -> None:
        index = self.selected_index()
        if index is None:
            return
        self.engines[index]["enabled"] = not self.engines[index].get("enabled", True)
        self.persist_engines()
        self.refresh_engines()

    def use_only_selected(self) -> None:
        index = self.selected_index()
        if index is None:
            messagebox.showinfo(
                "Pilih sumber", "Pilih salah satu sumber AI di tabel dulu.", parent=self.winfo_toplevel()
            )
            return
        for i, item in enumerate(self.engines):
            item["enabled"] = i == index
        self.persist_engines()
        self.refresh_engines()
        self.v_source_status.set(f"Hanya '{self.engines[index]['label']}' yang diaktifkan.")

    def test_selected_engine(self) -> None:
        index = self.selected_index()
        if index is None:
            messagebox.showinfo(
                "Pilih sumber", "Pilih salah satu sumber AI di tabel dulu.", parent=self.winfo_toplevel()
            )
            return
        eng = engine.normalize(self.engines[index])
        prompt_panel = self.prompt_panel_getter() if self.prompt_panel_getter else None
        if prompt_panel is not None:
            messages = prompt_panel.build_test_messages()
        else:
            llm = self.app.cfg.get("llm") or {}
            prompt = str(llm.get("system_prompt") or DEFAULT_PROMPT).strip()
            knowledge = str(llm.get("knowledge") or "").strip()
            system = prompt + (("\n\nInformasi yang boleh kamu pakai:\n" + knowledge) if knowledge else "")
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": "Halo kak, masih buka? Bisa tanya harga?"},
            ]
        self.v_source_status.set(f"Menguji '{eng['label']}'...")

        def work() -> None:
            started = time.monotonic()
            try:
                answer = engine.run_single(eng, messages, temperature=0.7, max_tokens=300)
                elapsed = time.monotonic() - started
                self.after(0, lambda: self._done_source_test(eng["label"], answer, elapsed, None))
            except Exception as exc:
                elapsed = time.monotonic() - started
                self.after(0, lambda e=exc: self._done_source_test(eng["label"], None, elapsed, str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _done_source_test(self, label: str, answer: str | None, elapsed: float, error: str | None) -> None:
        if not self.winfo_exists():
            return
        prompt_panel = self.prompt_panel_getter() if self.prompt_panel_getter else None
        if error:
            self.v_source_status.set(f"Gagal ({elapsed:.1f} dtk): {error[:160]}")
            if prompt_panel is not None:
                prompt_panel.show_test_result(f"[GAGAL - {label} ({elapsed:.1f} dtk)]\n{error}")
            else:
                messagebox.showerror(
                    "Tes sumber gagal", f"{label}:\n\n{error[:1500]}", parent=self.winfo_toplevel()
                )
        else:
            self.v_source_status.set(f"Berhasil dari {label} ({elapsed:.1f} dtk).")
            if prompt_panel is not None:
                prompt_panel.show_test_result(f"[OK - {label} ({elapsed:.1f} dtk)]\n{answer}")
            else:
                messagebox.showinfo(
                    "Tes berhasil",
                    f"Sumber: {label} ({elapsed:.1f} dtk)\n\n{answer[:1500]}",
                    parent=self.winfo_toplevel(),
                )


class AIPromptPanel(ctk.CTkFrame):
    """Embeddable pre-prompt, knowledge, parameters, and inline live AI test panel."""

    def __init__(self, parent, app, sources_panel_getter=None) -> None:
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self.sources_panel_getter = sources_panel_getter
        self._dirty = False
        self._loading = False
        self._build()
        self.reload_from_cfg()

    def _build(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)
        self.rowconfigure(2, weight=1)

        tpl_row = ctk.CTkFrame(self, fg_color="transparent")
        tpl_row.grid(row=0, column=0, columnspan=2, sticky="ew")
        ctk.CTkLabel(tpl_row, text="Template:").pack(side="left")
        self.v_template = tk.StringVar(value=list(PROMPT_TEMPLATES)[0])
        ctk.CTkOptionMenu(
            tpl_row, variable=self.v_template, values=list(PROMPT_TEMPLATES), width=230
        ).pack(side="left", padx=8)
        ctk.CTkButton(tpl_row, text="Terapkan", width=85, command=self.apply_template).pack(side="left")
        ctk.CTkButton(
            tpl_row, text="Reset Default", width=105, fg_color="gray40", command=self.reset_prompt
        ).pack(side="right")

        ctk.CTkLabel(self, text="Pre-Prompt\n(Instruksi Sistem):", justify="left").grid(
            row=1, column=0, sticky="nw", pady=(8, 0)
        )
        self.txt_prompt = ctk.CTkTextbox(self, height=110, wrap="word", font=("Segoe UI", 12))
        self.txt_prompt.grid(row=1, column=1, sticky="nsew", padx=(8, 0), pady=(8, 0))

        ctk.CTkLabel(self, text="Info Usaha / FAQ\n(Konteks AI):", justify="left").grid(
            row=2, column=0, sticky="nw", pady=(8, 0)
        )
        self.txt_knowledge = ctk.CTkTextbox(self, height=85, wrap="word", font=("Segoe UI", 12))
        self.txt_knowledge.grid(row=2, column=1, sticky="nsew", padx=(8, 0), pady=(8, 0))

        ctk.CTkLabel(self, text="Balasan Cadangan:").grid(row=3, column=0, sticky="w", pady=(8, 0))
        self.v_fallback = tk.StringVar()
        ctk.CTkEntry(self, textvariable=self.v_fallback).grid(
            row=3, column=1, sticky="ew", padx=(8, 0), pady=(8, 0)
        )

        params = ctk.CTkFrame(self, fg_color="transparent")
        params.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.v_temp = tk.StringVar()
        self.v_tokens = tk.StringVar()
        self.v_history = tk.StringVar()
        ctk.CTkLabel(params, text="Temperature:").pack(side="left")
        ctk.CTkEntry(params, textvariable=self.v_temp, width=60).pack(side="left", padx=(6, 16))
        ctk.CTkLabel(params, text="Max Tokens:").pack(side="left")
        ctk.CTkEntry(params, textvariable=self.v_tokens, width=70).pack(side="left", padx=(6, 16))
        ctk.CTkLabel(params, text="Riwayat (pasang):").pack(side="left")
        ctk.CTkEntry(params, textvariable=self.v_history, width=55).pack(side="left", padx=(6, 0))

        save_row = ctk.CTkFrame(self, fg_color="transparent")
        save_row.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ctk.CTkButton(
            save_row, text="Simpan Pre-Prompt (Ctrl+S)", width=190, command=self.save_prompt
        ).pack(side="left")
        self.v_dirty = tk.StringVar(value="")
        self.lbl_dirty = ctk.CTkLabel(save_row, textvariable=self.v_dirty, text_color="#d29922")
        self.lbl_dirty.pack(side="left", padx=(10, 0))

        test_box = ctk.CTkFrame(self, corner_radius=8)
        test_box.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        test_box.columnconfigure(1, weight=1)
        ctk.CTkLabel(test_box, text="Uji Live:", font=("Segoe UI", 12, "bold")).grid(
            row=0, column=0, sticky="w", padx=(10, 0), pady=(8, 0)
        )
        self.v_test_input = tk.StringVar(value="Halo kak, masih buka? Bisa tanya harga?")
        ctk.CTkEntry(test_box, textvariable=self.v_test_input).grid(
            row=0, column=1, sticky="ew", padx=8, pady=(8, 0)
        )
        ctk.CTkButton(
            test_box, text="Tes AI Sekarang", width=120, fg_color="#1a7f37", hover_color="#136129",
            command=self.test_chain,
        ).grid(row=0, column=2, padx=(0, 10), pady=(8, 0))

        self.txt_test_output = ctk.CTkTextbox(
            test_box, height=80, wrap="word", font=("Segoe UI", 12), state="disabled"
        )
        self.txt_test_output.grid(row=1, column=0, columnspan=3, sticky="ew", padx=10, pady=8)

        self.txt_prompt.bind("<KeyRelease>", lambda _e: self._mark_dirty())
        self.txt_knowledge.bind("<KeyRelease>", lambda _e: self._mark_dirty())
        for var in (self.v_fallback, self.v_temp, self.v_tokens, self.v_history):
            var.trace_add("write", lambda *_: self._mark_dirty())

    def _mark_dirty(self) -> None:
        if self._loading:
            return
        self._dirty = True
        self.v_dirty.set("● Belum disimpan")
        self.lbl_dirty.configure(text_color="#d29922")

    def reload_from_cfg(self) -> None:
        self._loading = True
        try:
            llm = self.app.cfg.get("llm") or {}
            self.txt_prompt.delete("1.0", "end")
            self.txt_prompt.insert("1.0", str(llm.get("system_prompt") or DEFAULT_PROMPT))
            self.txt_knowledge.delete("1.0", "end")
            self.txt_knowledge.insert("1.0", str(llm.get("knowledge") or ""))
            self.v_fallback.set(
                str(llm.get("fallback") or "Terima kasih sudah menghubungi. Pesan Anda akan saya balas manual secepatnya.")
            )
            self.v_temp.set(str(llm.get("temperature", 0.7)))
            self.v_tokens.set(str(llm.get("max_tokens", 700)))
            self.v_history.set(str(llm.get("history_messages", 6)))
            self._dirty = False
            self.v_dirty.set("")
        finally:
            self._loading = False

    def build_test_messages(self) -> list[dict]:
        prompt = self.txt_prompt.get("1.0", "end").strip() or DEFAULT_PROMPT
        knowledge = self.txt_knowledge.get("1.0", "end").strip()
        system = prompt + (("\n\nInformasi yang boleh kamu pakai:\n" + knowledge) if knowledge else "")
        sample = self.v_test_input.get().strip() or "Halo kak, masih buka?"
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": sample},
        ]

    def show_test_result(self, text: str) -> None:
        if not self.winfo_exists():
            return
        self.txt_test_output.configure(state="normal")
        self.txt_test_output.delete("1.0", "end")
        self.txt_test_output.insert("1.0", text)
        self.txt_test_output.configure(state="disabled")

    def apply_template(self) -> None:
        tpl = PROMPT_TEMPLATES.get(self.v_template.get())
        if not tpl:
            return
        self.txt_prompt.delete("1.0", "end")
        self.txt_prompt.insert("1.0", tpl)
        self._mark_dirty()

    def reset_prompt(self) -> None:
        self.txt_prompt.delete("1.0", "end")
        self.txt_prompt.insert("1.0", DEFAULT_PROMPT)
        self._mark_dirty()

    def _read_prompt_fields(self) -> dict | None:
        try:
            temp = float(self.v_temp.get())
            tokens = int(float(self.v_tokens.get()))
            hist = int(float(self.v_history.get()))
            if not (0.0 <= temp <= 2.0) or tokens < 20 or hist < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Parameter tidak valid",
                "Pastikan Temperature (0 - 2), Max Tokens (>= 20), dan Riwayat (>= 0) berupa angka valid.",
                parent=self.winfo_toplevel(),
            )
            return None
        return {
            "system_prompt": self.txt_prompt.get("1.0", "end").strip() or DEFAULT_PROMPT,
            "knowledge": self.txt_knowledge.get("1.0", "end").strip(),
            "fallback": self.v_fallback.get().strip()
            or "Terima kasih sudah menghubungi. Pesan Anda akan saya balas manual secepatnya.",
            "temperature": temp,
            "max_tokens": tokens,
            "history_messages": hist,
        }

    def save_prompt(self) -> bool:
        fields = self._read_prompt_fields()
        if fields is None:
            return False
        llm = self.app.cfg.setdefault("llm", {})
        llm.update(fields)
        save_fields(self.app.cfg, "llm")
        self._dirty = False
        self.v_dirty.set("✓ Tersimpan")
        self.lbl_dirty.configure(text_color="#3fb950")
        self.app.load_settings()
        self.app.flash("Pre-prompt & parameter AI disimpan.")
        return True

    def test_chain(self) -> None:
        if not self.save_prompt():
            return
        messages = self.build_test_messages()
        llm_copy = dict(self.app.cfg.get("llm") or {})
        sources_panel = self.sources_panel_getter() if self.sources_panel_getter else None
        if sources_panel is not None:
            llm_copy["engines"] = [engine.normalize(item) for item in sources_panel.engines]
        self.show_test_result("Menguji rantai sumber AI aktif...")

        def work() -> None:
            started = time.monotonic()
            try:
                answer, source = engine.generate(
                    llm_copy,
                    messages,
                    float(llm_copy.get("temperature", 0.7)),
                    int(llm_copy.get("max_tokens", 300)),
                )
                elapsed = time.monotonic() - started
                self.after(0, lambda: self._done_chain_test(source, answer, elapsed, None))
            except Exception as exc:
                elapsed = time.monotonic() - started
                self.after(0, lambda e=exc: self._done_chain_test("", None, elapsed, str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _done_chain_test(self, source: str, answer: str | None, elapsed: float, error: str | None) -> None:
        if not self.winfo_exists():
            return
        if error:
            self.show_test_result(f"[GAGAL ({elapsed:.1f} dtk)]\n{error}")
        else:
            self.show_test_result(f"[Dijawab oleh {source} ({elapsed:.1f} dtk)]\n{answer}")


class AIDialog(ctk.CTkToplevel):
    """Standalone modal wrapper around AISourcesPanel and AIPromptPanel."""

    def __init__(self, app, initial_tab: int = 0) -> None:
        super().__init__(app.root)
        self.app = app
        self.title("Pengaturan AI & Pre-Prompt")
        self.geometry("860x660")
        self.minsize(740, 560)
        self.transient(app.root)
        self.grab_set()

        self.tabview = ctk.CTkTabview(self)
        self.tabview.pack(fill="both", expand=True, padx=12, pady=12)
        t1 = self.tabview.add("1. Sumber AI (Selector & Prioritas)")
        t2 = self.tabview.add("2. Pre-Prompt, Konteks & Parameter")

        self.sources_panel = AISourcesPanel(
            t1, app, prompt_panel_getter=lambda: self.prompt_panel
        )
        self.sources_panel.pack(fill="both", expand=True, padx=4, pady=4)
        self.prompt_panel = AIPromptPanel(
            t2, app, sources_panel_getter=lambda: self.sources_panel
        )
        self.prompt_panel.pack(fill="both", expand=True, padx=4, pady=4)

        if initial_tab == 1:
            self.tabview.set("2. Pre-Prompt, Konteks & Parameter")

    @property
    def engines(self) -> list[dict]:
        return self.sources_panel.engines

    def persist_engines(self) -> None:
        self.sources_panel.persist_engines()

    def refresh_engines(self) -> None:
        self.sources_panel.refresh_engines()


class EngineEditDialog(ctk.CTkToplevel):
    """Dialog to add or edit a single AI engine entry."""

    def __init__(self, parent, index: int | None = None) -> None:
        super().__init__(parent.winfo_toplevel())
        self.parent = parent
        self.index = index
        data = (
            engine.normalize(dict(parent.engines[index]))
            if index is not None
            else engine.normalize({"preset": "groq", "enabled": True})
        )
        self._args = list(data.get("args") or [])
        self.title("Ubah sumber AI" if index is not None else "Tambah sumber AI")
        self.geometry("600x540")
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        self.labels = {engine.PRESETS[key]["label"]: key for key in engine.PRESETS}
        preset_label = engine.PRESETS.get(data["preset"], {}).get(
            "label", engine.PRESETS["kustom"]["label"]
        )
        self.v_preset_label = tk.StringVar(value=preset_label)
        self.v_custom_label = tk.StringVar(value=data["label"])
        self.v_type = tk.StringVar(value=data["type"])
        self.v_base = tk.StringVar(value=data["base_url"])
        self.v_model = tk.StringVar(value=data["model"])
        self.v_command = tk.StringVar(value=data["command"])
        self.v_key_env = tk.StringVar(value=data.get("key_env") or "")
        self.v_key = tk.StringVar(value=data.get("api_key") or "")
        self.v_show_key = tk.BooleanVar(value=False)
        self.v_enabled = tk.BooleanVar(value=bool(data.get("enabled", True)))
        self.v_interval = tk.StringVar(value=f"{float(data.get('min_interval') or 0):g}")
        self.v_timeout = tk.StringVar(value=str(int(data.get("timeout") or 40)))
        self.v_key_hint = tk.StringVar(value="")

        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=16, pady=14)
        outer.columnconfigure(1, weight=1)

        ctk.CTkLabel(outer, text="Preset sumber:").grid(row=0, column=0, sticky="w", pady=4)
        ctk.CTkOptionMenu(
            outer, variable=self.v_preset_label, values=list(self.labels), command=self.on_preset, width=300
        ).grid(row=0, column=1, sticky="w", padx=(10, 0), pady=4)

        ctk.CTkLabel(outer, text="Label tampilan:").grid(row=1, column=0, sticky="w", pady=4)
        ctk.CTkEntry(outer, textvariable=self.v_custom_label).grid(
            row=1, column=1, sticky="ew", padx=(10, 0), pady=4
        )

        ctk.CTkLabel(outer, text="Tipe:").grid(row=2, column=0, sticky="w", pady=4)
        ctk.CTkOptionMenu(
            outer, variable=self.v_type, values=["api", "local", "cli"], width=120
        ).grid(row=2, column=1, sticky="w", padx=(10, 0), pady=4)

        ctk.CTkLabel(outer, text="Model:").grid(row=3, column=0, sticky="w", pady=4)
        ctk.CTkEntry(outer, textvariable=self.v_model).grid(row=3, column=1, sticky="ew", padx=(10, 0), pady=4)

        ctk.CTkLabel(outer, text="Base URL:").grid(row=4, column=0, sticky="w", pady=4)
        ctk.CTkEntry(outer, textvariable=self.v_base).grid(row=4, column=1, sticky="ew", padx=(10, 0), pady=4)

        ctk.CTkLabel(outer, text="Perintah CLI:").grid(row=5, column=0, sticky="w", pady=4)
        ctk.CTkEntry(outer, textvariable=self.v_command).grid(row=5, column=1, sticky="ew", padx=(10, 0), pady=4)

        ctk.CTkLabel(outer, text="Nama Env (.env, opsional):").grid(row=6, column=0, sticky="w", pady=4)
        ctk.CTkEntry(outer, textvariable=self.v_key_env).grid(row=6, column=1, sticky="ew", padx=(10, 0), pady=4)

        ctk.CTkLabel(outer, text="API Key:").grid(row=7, column=0, sticky="w", pady=4)
        key_row = ctk.CTkFrame(outer, fg_color="transparent")
        key_row.grid(row=7, column=1, sticky="ew", padx=(10, 0), pady=4)
        self.entry_key = ctk.CTkEntry(key_row, textvariable=self.v_key, show="*")
        self.entry_key.pack(side="left", fill="x", expand=True)
        ctk.CTkCheckBox(
            key_row, text="Tampilkan", variable=self.v_show_key, command=self._toggle_key, width=85
        ).pack(side="left", padx=(8, 0))

        ctk.CTkLabel(outer, text="Jeda min antar pesan (dtk):").grid(row=8, column=0, sticky="w", pady=4)
        ctk.CTkEntry(outer, textvariable=self.v_interval, width=90).grid(
            row=8, column=1, sticky="w", padx=(10, 0), pady=4
        )

        ctk.CTkLabel(outer, text="Timeout (detik):").grid(row=9, column=0, sticky="w", pady=4)
        ctk.CTkEntry(outer, textvariable=self.v_timeout, width=90).grid(
            row=9, column=1, sticky="w", padx=(10, 0), pady=4
        )

        ctk.CTkSwitch(outer, text="Aktif", variable=self.v_enabled).grid(
            row=10, column=0, columnspan=2, sticky="w", pady=(8, 4)
        )

        buttons = ctk.CTkFrame(outer, fg_color="transparent")
        buttons.grid(row=11, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ctk.CTkButton(buttons, text="Simpan", width=110, command=self.save).pack(side="left")
        ctk.CTkButton(buttons, text="Batal", width=90, fg_color="gray40", command=self.destroy).pack(
            side="left", padx=8
        )

        ctk.CTkLabel(
            outer,
            textvariable=self.v_key_hint,
            text_color=("gray35", "gray70"),
            wraplength=560,
            justify="left",
        ).grid(row=12, column=0, columnspan=2, sticky="w", pady=(10, 0))

        self.v_key_env.trace_add("write", lambda *_: self._refresh_key_hint())
        self.v_type.trace_add("write", lambda *_: self._refresh_key_hint())
        self._refresh_key_hint()

    def _toggle_key(self) -> None:
        self.entry_key.configure(show="" if self.v_show_key.get() else "*")

    def _refresh_key_hint(self) -> None:
        kind = self.v_type.get()
        env_name = self.v_key_env.get().strip()
        if kind in ("cli", "local"):
            self.v_key_hint.set("Tipe cli/local tidak memerlukan API key (kecuali jika butuh manual).")
            return
        if not env_name:
            self.v_key_hint.set(
                "Nama Env kosong: API Key di atas akan disimpan & dipakai langsung (tanpa .env)."
            )
            return
        if read_env().get(env_name):
            self.v_key_hint.set(
                f"{env_name} sudah tersimpan di .env. Kosongkan API Key jika tidak ingin mengubah, "
                "atau kosongkan Nama Env untuk menyimpan API Key langsung."
            )
        else:
            self.v_key_hint.set(
                f"{env_name} belum terisi di .env. Masukkan API Key di atas (atau kosongkan Nama Env untuk simpan langsung)."
            )

    def on_preset(self, _choice=None) -> None:
        key = self.labels.get(self.v_preset_label.get(), "kustom")
        preset = engine.PRESETS.get(key, {})
        if not preset:
            return
        self.v_custom_label.set(preset.get("label") or key)
        self.v_type.set(preset.get("type", "api"))
        self.v_base.set(preset.get("base_url", ""))
        self.v_model.set(preset.get("model", ""))
        self.v_command.set(preset.get("command", ""))
        self.v_key_env.set(preset.get("key_env", "") or "")
        self._args = list(preset.get("args") or [])
        self.v_interval.set(f"{float(preset.get('min_interval') or 0):g}")
        self.v_timeout.set(str(int(preset.get("timeout") or (90 if preset.get("type") == "cli" else 40))))
        self._refresh_key_hint()

    def save(self) -> None:
        key_name = self.labels.get(self.v_preset_label.get(), "kustom")
        try:
            interval = float(self.v_interval.get() or 0)
            timeout = int(float(self.v_timeout.get() or 40))
            if interval < 0 or timeout < 5:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Nilai tidak valid",
                "Interval minimal 0 dan timeout minimal 5 detik.",
                parent=self,
            )
            return
        env_name = self.v_key_env.get().strip()
        key_value = self.v_key.get().strip()
        direct_key = ""
        if env_name:
            if key_value:
                write_env_value(env_name, key_value)
        else:
            direct_key = key_value

        item = engine.normalize(
            {
                "preset": key_name,
                "label": self.v_custom_label.get().strip() or key_name,
                "type": self.v_type.get(),
                "base_url": self.v_base.get().strip(),
                "model": self.v_model.get().strip(),
                "command": self.v_command.get().strip(),
                "key_env": env_name,
                "api_key": direct_key,
                "args": self._args,
                "enabled": bool(self.v_enabled.get()),
                "timeout": timeout,
                "min_interval": interval,
            }
        )
        if item["type"] == "api" and (not item["base_url"] or not item["model"]):
            messagebox.showerror("Belum lengkap", "Base URL dan model wajib untuk tipe api.", parent=self)
            return
        if item["type"] == "cli" and not item["command"]:
            messagebox.showerror("Belum lengkap", "Perintah CLI wajib diisi.", parent=self)
            return
        if self.index is None:
            self.parent.engines.append(item)
        else:
            self.parent.engines[self.index] = item
        self.parent.persist_engines()
        self.parent.refresh_engines()
        self.destroy()


class CheckDialog(ctk.CTkToplevel):
    """System readiness inventory dialog."""

    def __init__(self, app) -> None:
        super().__init__(app.root)
        self.title("Cek sistem")
        self.geometry("740x440")
        self.transient(app.root)
        self.text = ctk.CTkTextbox(self, wrap="word", font=("Consolas", 12), state="disabled")
        self.text.pack(fill="both", expand=True, padx=14, pady=14)
        self.show("Memeriksa...")
        threading.Thread(target=self.work, daemon=True).start()

    def show(self, body: str) -> None:
        if not self.winfo_exists():
            return
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", body)
        self.text.configure(state="disabled")

    def work(self) -> None:
        lines = ["Sumber AI (urutan diatur di tab 'Kelola AI & Pre-Prompt'):", "=" * 56]
        for row in engine.inventory():
            lines.append(f"{row['state']:<14} {row['label']}  [{row['type']}]")
            if row["note"]:
                lines.append(f"{'':<14} {row['note']}")
        lines.append("")
        lines.append("Catatan: ini hanya membaca pemasangan, login, dan server lokal.")
        lines.append("Tidak ada pesan berbayar yang dikirim saat pengecekan.")
        try:
            self.after(0, lambda: self.show("\n".join(lines)))
        except (tk.TclError, RuntimeError):
            pass


class AccountRoleDialog(ctk.CTkToplevel):
    """Edit per-account reply mode, pre-prompt, and business knowledge overrides."""

    MODE_LABELS = [
        ("Ikut Pengaturan Global", ""),
        ("Premade Saja (premade)", "premade"),
        ("AI Saja (ai)", "ai"),
        ("Premade + AI (both)", "both"),
    ]

    def __init__(self, parent, account: dict, on_saved=None) -> None:
        super().__init__(parent)
        self.account = dict(account)
        self.on_saved = on_saved
        label = f"@{account['username']}" if account.get("username") else (account.get("name") or account["session_name"])
        self.title(f"Role & Prompt Akun — {label}")
        self.geometry("560x590")
        self.minsize(480, 480)
        self.transient(parent)
        self.grab_set()

        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            outer,
            text=f"Pengaturan khusus untuk {label} (sesi: {account['session_name']}). "
                 "Kosongkan jika ingin mengikuti pengaturan global, namun tetap memakai 1 AI pool yang sama.",
            text_color=("gray35", "gray70"),
            wraplength=510,
            justify="left",
        ).pack(anchor="w", pady=(0, 10))

        mode_row = ctk.CTkFrame(outer, fg_color="transparent")
        mode_row.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(mode_row, text="Mode Balasan:", width=120, anchor="w").pack(side="left")
        current_mode = str(account.get("reply_mode") or "").strip().lower()
        initial_label = next((lbl for lbl, val in self.MODE_LABELS if val == current_mode), self.MODE_LABELS[0][0])
        self.mode_var = tk.StringVar(value=initial_label)
        ctk.CTkOptionMenu(
            mode_row,
            variable=self.mode_var,
            values=[lbl for lbl, _ in self.MODE_LABELS],
            width=260,
        ).pack(side="left", fill="x", expand=True)

        ctk.CTkLabel(outer, text="Pre-Prompt / Role Khusus (kosong = ikut global):", anchor="w").pack(
            fill="x", pady=(0, 4)
        )
        self.prompt_box = ctk.CTkTextbox(outer, height=130)
        self.prompt_box.pack(fill="both", expand=True, pady=(0, 10))
        self.prompt_box.insert("1.0", account.get("system_prompt") or "")

        ctk.CTkLabel(outer, text="Info Usaha / Konteks Khusus (kosong = ikut global):", anchor="w").pack(
            fill="x", pady=(0, 4)
        )
        self.knowledge_box = ctk.CTkTextbox(outer, height=110)
        self.knowledge_box.pack(fill="both", expand=True, pady=(0, 10))
        self.knowledge_box.insert("1.0", account.get("knowledge") or "")

        active_sk = [
            sk["name"]
            for sk in skills.load_skills()
            if sk.get("enabled", True) and skills.skill_applies_to(sk, account["session_name"])
        ]
        sk_summary = ", ".join(active_sk) if active_sk else "(Belum ada skill aktif)"
        ctk.CTkLabel(
            outer,
            text=(
                f"Skills aktif untuk akun ini: {sk_summary}\n"
                "Info: Untuk mengatur skill spesifik per akun, buka Kelola AI & Pre-Prompt → tab Skills (.md)."
            ),
            text_color=("gray35", "gray70"),
            wraplength=510,
            justify="left",
        ).pack(anchor="w", pady=(0, 10))

        btns = ctk.CTkFrame(outer, fg_color="transparent")
        btns.pack(fill="x")
        ctk.CTkButton(btns, text="Reset ke Global", width=130, fg_color="gray40", command=self._reset).pack(
            side="left"
        )
        ctk.CTkButton(btns, text="Batal", width=80, fg_color="gray40", command=self.destroy).pack(
            side="right", padx=(6, 0)
        )
        ctk.CTkButton(btns, text="Simpan", width=100, command=self._save).pack(side="right")

    def _reset(self) -> None:
        self.mode_var.set(self.MODE_LABELS[0][0])
        self.prompt_box.delete("1.0", "end")
        self.knowledge_box.delete("1.0", "end")

    def _save(self) -> None:
        mode_map = dict(self.MODE_LABELS)
        self.account["reply_mode"] = mode_map.get(self.mode_var.get(), "")
        self.account["system_prompt"] = self.prompt_box.get("1.0", "end").strip()
        self.account["knowledge"] = self.knowledge_box.get("1.0", "end").strip()
        accounts.upsert_account(self.account, base_dir=BASE)
        if callable(self.on_saved):
            self.on_saved()
        self.destroy()


class AccountDialog(ctk.CTkToplevel):
    """Manage multiple Telegram accounts: add, enable/disable, per-account role, check, logout."""

    def __init__(self, app) -> None:
        super().__init__(app.root)
        self.app = app
        self.title("Kelola Akun Telegram (Multi-Akun)")
        self.geometry("760x470")
        self.minsize(640, 400)
        self.transient(app.root)
        self.grab_set()
        self._accounts_by_session: dict[str, dict] = {}

        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            outer,
            text="Daftar Akun Telegram (semua akun Aktif berjalan bersamaan memakai 1 AI pool)",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(anchor="w", pady=(0, 8))

        tree_wrap = ctk.CTkFrame(outer, corner_radius=8)
        tree_wrap.pack(fill="both", expand=True)
        style_treeview(tree_wrap)

        cols = ("account", "session", "role", "status")
        self.tree = ttk.Treeview(
            tree_wrap, columns=cols, show="headings", selectmode="browse", style="Modern.Treeview"
        )
        self.tree.heading("account", text="Akun")
        self.tree.heading("session", text="Nama Sesi")
        self.tree.heading("role", text="Role / Mode")
        self.tree.heading("status", text="Status")
        self.tree.column("account", width=230, anchor="w")
        self.tree.column("session", width=130, anchor="w")
        self.tree.column("role", width=210, anchor="w")
        self.tree.column("status", width=110, anchor="center")

        scroll = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        scroll.pack(side="right", fill="y", pady=4, padx=(0, 4))
        self.tree.bind("<Double-1>", lambda _e: self.do_edit_role())

        btns = ctk.CTkFrame(outer, fg_color="transparent")
        btns.pack(fill="x", pady=(12, 0))
        self.btn_login = ctk.CTkButton(btns, text="+ Tambah Akun...", width=130, command=self.do_login)
        self.btn_login.pack(side="left")
        self.btn_toggle = ctk.CTkButton(
            btns, text="Aktif / Nonaktif", width=120, fg_color="gray40", command=self.do_toggle
        )
        self.btn_toggle.pack(side="left", padx=(6, 0))
        self.btn_role = ctk.CTkButton(
            btns, text="Atur Role / Prompt...", width=150, command=self.do_edit_role
        )
        self.btn_role.pack(side="left", padx=(6, 0))
        self.btn_check = ctk.CTkButton(
            btns, text="Cek Sesi", width=85, fg_color="gray40", command=self.do_check
        )
        self.btn_check.pack(side="left", padx=(6, 0))
        self.btn_logout = ctk.CTkButton(
            btns,
            text="Logout / Hapus",
            width=125,
            fg_color="#a12622",
            hover_color="#7d1c19",
            command=self.do_logout,
        )
        self.btn_logout.pack(side="left", padx=(6, 0))
        ctk.CTkButton(btns, text="Tutup", width=75, fg_color="gray40", command=self.destroy).pack(side="right")

        self.v_note = tk.StringVar(value="")
        ctk.CTkLabel(
            outer, textvariable=self.v_note, text_color=("gray35", "gray70"), wraplength=710, justify="left"
        ).pack(anchor="w", pady=(10, 0))
        self.refresh()

    def _selected_account(self) -> dict | None:
        sel = self.tree.selection()
        if not sel:
            return None
        return self._accounts_by_session.get(sel[0])

    @staticmethod
    def _role_summary(acc: dict) -> str:
        parts = []
        if acc.get("reply_mode"):
            parts.append(f"mode:{acc['reply_mode']}")
        if acc.get("system_prompt") or acc.get("knowledge"):
            parts.append("prompt kustom")
        return ", ".join(parts) if parts else "Ikut Global"

    def refresh(self) -> None:
        selected = self.tree.selection()
        prev_iid = selected[0] if selected else None
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._accounts_by_session.clear()

        all_accs = accounts.load_accounts(base_dir=BASE)
        for acc in all_accs:
            sess = acc["session_name"]
            self._accounts_by_session[sess] = acc
            display = f"@{acc['username']}" if acc.get("username") else (acc.get("name") or sess)
            if acc.get("username") and acc.get("name"):
                display = f"{acc['name']} (@{acc['username']})"
            badge = "[Bot] " if acc.get("account_type") == "bot" else "[Personal] "
            display = badge + display
            has_sess = accounts.session_file(sess, BASE).exists()
            status = "✓ Aktif" if acc.get("enabled", True) else "○ Nonaktif"
            if not has_sess:
                status += " (no session)"
            self.tree.insert(
                "",
                "end",
                iid=sess,
                values=(display, sess, self._role_summary(acc), status),
            )

        children = self.tree.get_children()
        if prev_iid and prev_iid in children:
            self.tree.selection_set(prev_iid)
        elif children:
            self.tree.selection_set(children[0])

        has_any = bool(all_accs)
        bot_running = self.app.is_bot_running()
        self.btn_toggle.configure(state="normal" if has_any else "disabled")
        self.btn_role.configure(state="normal" if has_any else "disabled")
        self.btn_check.configure(state="normal" if (has_any and not bot_running) else "disabled")
        self.btn_logout.configure(state="normal" if has_any else "disabled")

        active_n = sum(1 for a in all_accs if a.get("enabled", True))
        if not has_any:
            self.v_note.set(
                "Belum ada akun Telegram. Klik '+ Tambah Akun...' untuk login akun personal atau Bot Token (@BotFather)."
            )
        elif bot_running:
            self.v_note.set(
                f"{active_n} dari {len(all_accs)} akun aktif. Bot sedang berjalan — perubahan Aktif/Nonaktif "
                "berlaku setelah bot dimulai ulang, sedangkan perubahan Role/Prompt berlaku langsung."
            )
        else:
            self.v_note.set(
                f"{active_n} dari {len(all_accs)} akun aktif. Klik dua kali atau 'Atur Role / Prompt...' "
                "untuk membedakan role tiap akun."
            )

    def do_login(self) -> None:
        next_sess = accounts.next_session_name(BASE)
        self.destroy()
        self.app.open_login_window(session_name=next_sess)

    def do_toggle(self) -> None:
        acc = self._selected_account()
        if not acc:
            return
        acc["enabled"] = not bool(acc.get("enabled", True))
        accounts.upsert_account(acc, base_dir=BASE)
        self.refresh()
        self.app.refresh_account()

    def do_edit_role(self) -> None:
        acc = self._selected_account()
        if not acc:
            return
        AccountRoleDialog(
            self,
            acc,
            on_saved=lambda: (self.refresh(), self.app.refresh_account()),
        )

    def do_check(self) -> None:
        acc = self._selected_account()
        if not acc:
            return
        if self.app.is_bot_running():
            messagebox.showinfo("Bot sedang berjalan", "Hentikan bot dulu sebelum cek sesi.", parent=self)
            return
        env_data = read_env()
        if not (env_data.get("API_ID") and env_data.get("API_HASH")):
            messagebox.showerror("API_ID/HASH kosong", "Isi API_ID dan API_HASH di Pengaturan Bot dulu.", parent=self)
            return
        self.btn_check.configure(state="disabled")
        self.v_note.set(f"Memeriksa sesi '{acc['session_name']}' ke Telegram...")

        def work() -> None:
            import asyncio
            from pyrogram import Client

            async def probe():
                workdir = accounts.session_workdir(acc["session_name"], BASE)
                client = Client(
                    acc["session_name"],
                    api_id=int(env_data["API_ID"]),
                    api_hash=env_data["API_HASH"],
                    workdir=str(workdir),
                    no_updates=True,
                )
                await client.connect()
                try:
                    me = await client.get_me()
                    updated = dict(acc)
                    updated.update(
                        {
                            "id": me.id,
                            "name": " ".join(filter(None, [me.first_name, me.last_name])).strip(),
                            "username": me.username or "",
                            "phone": getattr(me, "phone_number", "") or acc.get("phone") or env_data.get("PHONE", ""),
                        }
                    )
                    return updated
                finally:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass

            loop = asyncio.new_event_loop()
            try:
                info = loop.run_until_complete(probe())
                accounts.upsert_account(info, base_dir=BASE)
                self.after(0, lambda: self._done_check(info, None))
            except Exception as exc:
                self.after(0, lambda e=exc: self._done_check(None, str(e)))
            finally:
                loop.close()

        threading.Thread(target=work, daemon=True).start()

    def _done_check(self, info: dict | None, error: str | None) -> None:
        if not self.winfo_exists():
            return
        self.refresh()
        self.app.refresh_account()
        if error:
            self.v_note.set(f"Sesi gagal dicek: {error[:140]}")
            messagebox.showerror("Sesi bermasalah", f"Gagal memeriksa sesi:\n\n{error}", parent=self)
        else:
            self.v_note.set(f"Sesi '{info['session_name']}' valid dan terhubung ke Telegram.")

    def do_logout(self) -> None:
        acc = self._selected_account()
        if not acc:
            return
        sess = acc["session_name"]
        if self.app.is_bot_running():
            if not messagebox.askyesno(
                "Hentikan bot?",
                f"Bot masih berjalan. Hentikan bot lalu logout akun '{sess}'?",
                parent=self,
            ):
                return
            self.v_note.set("Menghentikan bot sebelum logout...")
            self.btn_logout.configure(state="disabled")
            self.app.stop_bot(on_done=lambda a=acc: self._perform_logout(a))
            return
        if not messagebox.askyesno(
            "Logout / Hapus Akun",
            f"Hapus sesi Telegram '{sess}' dari daftar akun?",
            parent=self,
        ):
            return
        self._perform_logout(acc)

    def _perform_logout(self, acc: dict) -> None:
        if not self.winfo_exists():
            return
        sess = acc["session_name"]
        env_data = read_env()
        self.btn_logout.configure(state="disabled")
        self.v_note.set(f"Melakukan logout sesi '{sess}'...")

        def work() -> None:
            has_creds = bool(env_data.get("API_ID") and env_data.get("API_HASH"))
            sess_path = accounts.session_file(sess, BASE)
            if has_creds and sess_path.exists():
                import asyncio
                from pyrogram import Client

                async def revoke():
                    client = Client(
                        sess,
                        api_id=int(env_data["API_ID"]),
                        api_hash=env_data["API_HASH"],
                        workdir=str(accounts.session_workdir(sess, BASE)),
                        no_updates=True,
                    )
                    await client.connect()
                    try:
                        await client.log_out()
                    finally:
                        try:
                            await client.disconnect()
                        except Exception:
                            pass

                loop = asyncio.new_event_loop()
                try:
                    loop.run_until_complete(revoke())
                except Exception:
                    pass
                finally:
                    loop.close()

            accounts.delete_account(sess, delete_session_files=True, base_dir=BASE)
            self.after(0, self._done_logout)

        threading.Thread(target=work, daemon=True).start()

    def _done_logout(self) -> None:
        if not self.winfo_exists():
            return
        self.refresh()
        self.app.refresh_account()


class SkillsPanel(ctk.CTkFrame):
    """Embeddable editor and .md importer for Prompt Skills (skills/*.md)."""

    def __init__(self, parent, app) -> None:
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self.items: list[dict] = []
        self.index: int | None = None
        self._loading = False
        self._build()
        self.refresh_skills()

    def _build(self) -> None:
        self.grid_columnconfigure(0, weight=2)
        self.grid_columnconfigure(1, weight=3)
        self.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(self, corner_radius=8)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        right = ctk.CTkFrame(self, corner_radius=8)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        ctk.CTkLabel(
            left, text="Daftar Skills (skills/*.md)", font=("Segoe UI", 12, "bold")
        ).pack(anchor="w", padx=10, pady=(10, 6))

        tree_wrap = ctk.CTkFrame(left, fg_color="transparent")
        tree_wrap.pack(fill="both", expand=True, padx=10)
        style_treeview(tree_wrap)
        self.tree = ttk.Treeview(
            tree_wrap,
            columns=("name", "accounts", "status"),
            show="headings",
            height=10,
            style="Modern.Treeview",
        )
        self.tree.heading("name", text="Skill")
        self.tree.heading("accounts", text="Akun")
        self.tree.heading("status", text="Status")
        self.tree.column("name", width=130, anchor="w")
        self.tree.column("accounts", width=95, anchor="w")
        self.tree.column("status", width=80, anchor="center")
        sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        lbar = ctk.CTkFrame(left, fg_color="transparent")
        lbar.pack(fill="x", padx=10, pady=10)
        ctk.CTkButton(lbar, text="+ Tambah", width=75, command=self.add_skill).pack(side="left")
        ctk.CTkButton(lbar, text="Impor .md...", width=92, fg_color="gray40", command=self.import_md).pack(
            side="left", padx=4
        )
        ctk.CTkButton(
            lbar, text="Hapus", width=62, fg_color="#a12622", hover_color="#7d1c19", command=self.delete_current
        ).pack(side="left")
        ctk.CTkButton(lbar, text="↻", width=32, fg_color="gray40", command=self.refresh_skills).pack(
            side="right"
        )

        # Right: Skill editor
        right.grid_columnconfigure(1, weight=1)
        right.grid_rowconfigure(4, weight=1)

        top_r = ctk.CTkFrame(right, fg_color="transparent")
        top_r.grid(row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=(10, 4))
        self.v_enabled = tk.BooleanVar(value=True)
        self.v_always = tk.BooleanVar(value=False)
        ctk.CTkSwitch(
            top_r, text="Aktif", variable=self.v_enabled, width=70, command=self._mark_dirty
        ).pack(side="left")
        ctk.CTkSwitch(
            top_r, text="Selalu aktif (tanpa pemicu)", variable=self.v_always, command=self._on_always_toggle
        ).pack(side="left", padx=(14, 0))

        ctk.CTkLabel(right, text="Nama skill:").grid(row=1, column=0, sticky="w", padx=(10, 0), pady=4)
        self.v_name = tk.StringVar()
        ctk.CTkEntry(right, textvariable=self.v_name).grid(row=1, column=1, sticky="ew", padx=10, pady=4)

        ctk.CTkLabel(right, text="Kata kunci pemicu:").grid(row=2, column=0, sticky="w", padx=(10, 0), pady=4)
        self.v_triggers = tk.StringVar()
        self.ent_triggers = ctk.CTkEntry(
            right, textvariable=self.v_triggers, placeholder_text="harga, katalog, ongkir"
        )
        self.ent_triggers.grid(row=2, column=1, sticky="ew", padx=10, pady=4)

        ctk.CTkLabel(right, text="Akun (kosong = semua):").grid(row=3, column=0, sticky="w", padx=(10, 0), pady=4)
        acc_row = ctk.CTkFrame(right, fg_color="transparent")
        acc_row.grid(row=3, column=1, sticky="ew", padx=10, pady=4)
        acc_row.grid_columnconfigure(0, weight=1)
        self.v_accounts = tk.StringVar()
        ctk.CTkEntry(
            acc_row,
            textvariable=self.v_accounts,
            placeholder_text="Kosong = semua akun (atau: autoreply, akun-2)",
        ).grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(acc_row, text="Pilih...", width=68, fg_color="gray40", command=self._pick_accounts).grid(
            row=0, column=1, padx=(6, 0)
        )

        ctk.CTkLabel(right, text="Isi Panduan\n(Markdown):", justify="left").grid(
            row=4, column=0, sticky="nw", padx=(10, 0), pady=4
        )
        self.txt_body = ctk.CTkTextbox(right, wrap="word", font=("Segoe UI", 12))
        self.txt_body.grid(row=4, column=1, sticky="nsew", padx=10, pady=4)

        sbar = ctk.CTkFrame(right, fg_color="transparent")
        sbar.grid(row=5, column=0, columnspan=2, sticky="ew", padx=10, pady=(4, 10))
        ctk.CTkButton(sbar, text="Simpan Skill (Ctrl+S)", width=155, command=self.save_current).pack(side="left")
        self.v_dirty = tk.StringVar(value="")
        self.lbl_dirty = ctk.CTkLabel(sbar, textvariable=self.v_dirty, text_color="#d29922")
        self.lbl_dirty.pack(side="left", padx=(10, 0))

        self.txt_body.bind("<KeyRelease>", lambda _e: self._mark_dirty())
        self.v_name.trace_add("write", lambda *_: self._mark_dirty())
        self.v_triggers.trace_add("write", lambda *_: self._mark_dirty())
        self.v_accounts.trace_add("write", lambda *_: self._mark_dirty())

    def _mark_dirty(self) -> None:
        if self._loading:
            return
        self.v_dirty.set("● Belum disimpan")
        self.lbl_dirty.configure(text_color="#d29922")

    def _on_always_toggle(self) -> None:
        self.ent_triggers.configure(state="disabled" if self.v_always.get() else "normal")
        self._mark_dirty()

    def _pick_accounts(self) -> None:
        all_accs = accounts.load_accounts(base_dir=BASE)
        if not all_accs:
            messagebox.showinfo(
                "Belum ada akun",
                "Belum ada akun Telegram terdaftar. Kosongkan kolom ini agar skill berlaku untuk semua akun.",
                parent=self.winfo_toplevel(),
            )
            return

        dlg = ctk.CTkToplevel(self.winfo_toplevel())
        dlg.title("Pilih Akun untuk Skill")
        dlg.geometry("360x320")
        dlg.transient(self.winfo_toplevel())
        dlg.grab_set()

        outer = ctk.CTkFrame(dlg, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=14, pady=14)
        ctk.CTkLabel(
            outer,
            text="Centang akun yang memakai skill ini.\n(Jika tidak ada yang dicentang = Semua Akun)",
            text_color=("gray35", "gray70"),
            justify="left",
        ).pack(anchor="w", pady=(0, 8))

        current = {a.strip() for a in self.v_accounts.get().split(",") if a.strip()}
        box = ctk.CTkScrollableFrame(outer, height=170)
        box.pack(fill="both", expand=True, pady=(0, 10))
        checks: list[tuple[str, tk.BooleanVar]] = []
        for acc in all_accs:
            sess = acc["session_name"]
            lbl = f"@{acc['username']} ({sess})" if acc.get("username") else (f"{acc['name']} ({sess})" if acc.get("name") else sess)
            var = tk.BooleanVar(value=sess in current)
            ctk.CTkCheckBox(box, text=lbl, variable=var).pack(anchor="w", pady=3, padx=4)
            checks.append((sess, var))

        def apply_pick() -> None:
            chosen = [sess for sess, var in checks if var.get()]
            self.v_accounts.set(", ".join(chosen))
            dlg.destroy()

        btns = ctk.CTkFrame(outer, fg_color="transparent")
        btns.pack(fill="x")
        ctk.CTkButton(btns, text="Semua Akun", width=105, fg_color="gray40", command=lambda: (self.v_accounts.set(""), dlg.destroy())).pack(side="left")
        ctk.CTkButton(btns, text="Terapkan", width=95, command=apply_pick).pack(side="right")

    def refresh_skills(self, select_slug: str | None = None) -> None:
        self.items = skills.load_skills()
        self.tree.delete(*self.tree.get_children())
        for i, sk in enumerate(self.items):
            if not sk.get("enabled", True):
                st = "Nonaktif"
            elif sk.get("always_on"):
                st = "Selalu Aktif"
            else:
                st = "Aktif"
            acc_lbl = ", ".join(sk.get("accounts") or []) or "Semua"
            self.tree.insert("", "end", iid=str(i), values=(sk["name"], acc_lbl, st))

        rows = self.tree.get_children()
        if rows:
            target_idx = 0
            if select_slug:
                for idx, sk in enumerate(self.items):
                    if sk.get("slug") == select_slug:
                        target_idx = idx
                        break
            elif self.index is not None and 0 <= self.index < len(self.items):
                target_idx = self.index
            iid = str(target_idx)
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self._load_skill(target_idx)
        else:
            self._loading = True
            self.index = None
            self.v_name.set("")
            self.v_triggers.set("")
            self.v_accounts.set("")
            self.txt_body.delete("1.0", "end")
            self.v_dirty.set("")
            self._loading = False

    def _on_select(self, _event=None) -> None:
        sel = self.tree.selection()
        if sel:
            self._load_skill(int(sel[0]))

    def _load_skill(self, idx: int) -> None:
        if not (0 <= idx < len(self.items)):
            return
        self._loading = True
        try:
            sk = self.items[idx]
            self.index = idx
            self.v_enabled.set(bool(sk.get("enabled", True)))
            self.v_always.set(bool(sk.get("always_on", False)))
            self.v_name.set(str(sk.get("name", "")))
            self.v_triggers.set(", ".join(sk.get("triggers") or []))
            self.v_accounts.set(", ".join(sk.get("accounts") or []))
            self.txt_body.delete("1.0", "end")
            self.txt_body.insert("1.0", sk.get("body", ""))
            self.ent_triggers.configure(state="disabled" if self.v_always.get() else "normal")
            self.v_dirty.set("")
        finally:
            self._loading = False

    def add_skill(self) -> None:
        slug = f"skill-{len(self.items) + 1}"
        skills.save_skill(
            slug=slug,
            name=slug,
            enabled=True,
            triggers=["kata1", "kata2"],
            always_on=False,
            body="Tulis panduan atau informasi produk di sini.",
        )
        self.refresh_skills(select_slug=slug)
        self.app.flash(f"Skill '{slug}' ditambahkan.")

    def import_md(self) -> None:
        path_str = filedialog.askopenfilename(
            title="Pilih file Markdown (.md)",
            filetypes=[("Markdown files", "*.md"), ("All files", "*.*")],
            parent=self.winfo_toplevel(),
        )
        if not path_str:
            return
        src = Path(path_str)
        try:
            raw = src.read_text(encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("Gagal membaca", f"Tidak bisa membaca file: {exc}", parent=self.winfo_toplevel())
            return
        parsed = skills.parse_skill_markdown(raw, src.stem)
        saved = skills.save_skill(
            slug=src.stem,
            name=parsed["name"],
            enabled=parsed["enabled"],
            triggers=parsed["triggers"],
            always_on=parsed["always_on"],
            body=parsed["body"] or raw,
            accounts=parsed.get("accounts") or [],
        )
        self.refresh_skills(select_slug=saved.stem)
        self.app.flash(f"Skill '{saved.stem}.md' diimpor.")

    def delete_current(self) -> None:
        if self.index is None or not (0 <= self.index < len(self.items)):
            return
        sk = self.items[self.index]
        if not messagebox.askyesno(
            "Hapus Skill",
            f"Hapus file skill '{sk['name']}' ({Path(sk['path']).name})?",
            parent=self.winfo_toplevel(),
        ):
            return
        skills.delete_skill(sk["path"])
        self.index = None
        self.refresh_skills()
        self.app.flash("Skill dihapus.")

    def save_current(self) -> None:
        name = self.v_name.get().strip()
        if not name:
            messagebox.showerror("Nama kosong", "Nama skill tidak boleh kosong.", parent=self.winfo_toplevel())
            return
        body = self.txt_body.get("1.0", "end").strip()
        if not body:
            messagebox.showerror("Isi kosong", "Isi panduan skill tidak boleh kosong.", parent=self.winfo_toplevel())
            return
        triggers = [t.strip() for t in self.v_triggers.get().split(",") if t.strip()]
        target_accounts = [a.strip() for a in self.v_accounts.get().split(",") if a.strip()]
        old_path = None
        slug = skills.slugify_name(name)
        if self.index is not None and 0 <= self.index < len(self.items):
            old_path = self.items[self.index].get("path")
            slug = self.items[self.index].get("slug") or slug
        skills.save_skill(
            slug=slug,
            name=name,
            enabled=bool(self.v_enabled.get()),
            triggers=triggers,
            always_on=bool(self.v_always.get()),
            body=body,
            accounts=target_accounts,
        )
        self.v_dirty.set("✓ Tersimpan")
        self.lbl_dirty.configure(text_color="#3fb950")
        self.refresh_skills(select_slug=slug)
        self.app.flash("Skill disimpan.")
