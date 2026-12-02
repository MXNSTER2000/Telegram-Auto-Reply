import asyncio
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path

import customtkinter as ctk
from pyrogram import Client
from pyrogram.errors import (
    AccessTokenExpired,
    AccessTokenInvalid,
    ApiIdInvalid,
    FloodWait,
    PasswordHashInvalid,
    PhoneCodeExpired,
    PhoneCodeInvalid,
    PhoneNumberInvalid,
    SessionPasswordNeeded,
)

import accounts
from envutil import APP_VERSION, app_base, env, is_frozen, load_env, set_env_values

BASE = app_base(__file__)
CONFIG_PATH = BASE / "config.json"
ENV_PATH = BASE / ".env"
ACCOUNT_PATH = BASE / "account.json"
GUI_PID_PATH = BASE / "gui.pid"


def get_initial_session() -> str:
    if "--session" in sys.argv:
        idx = sys.argv.index("--session")
        if idx + 1 < len(sys.argv) and sys.argv[idx + 1].strip():
            return accounts.slugify_session(sys.argv[idx + 1])
    return accounts.next_session_name(BASE)


def get_theme() -> str:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        t = str(data.get("ui_theme") or "System")
        return t if t in ("System", "Dark", "Light") else "System"
    except (OSError, ValueError):
        return "System"


def describe_error(exc: Exception) -> str:
    if isinstance(exc, ApiIdInvalid):
        return "API ID / API hash salah. Periksa lagi di my.telegram.org."
    if isinstance(exc, (AccessTokenInvalid, AccessTokenExpired)):
        return "Bot Token tidak valid atau sudah dicabut. Periksa token dari @BotFather."
    if isinstance(exc, PhoneNumberInvalid):
        return "Nomor HP ditolak Telegram. Pakai format +62812...."
    if isinstance(exc, PhoneCodeInvalid):
        return "Kode verifikasi salah terlalu banyak. Klik Kirim kode lagi."
    if isinstance(exc, PhoneCodeExpired):
        return "Kode verifikasi sudah kedaluwarsa. Klik Kirim kode lagi."
    if isinstance(exc, FloodWait):
        return f"Terlalu banyak percobaan. Tunggu {exc.value} detik lalu coba lagi."
    if isinstance(exc, PasswordHashInvalid):
        return "Password 2FA salah. Coba lagi."
    return f"Gagal: {exc}"


class LoginApp:
    def __init__(self, root: ctk.CTk) -> None:
        self.root = root
        self.events: queue.Queue = queue.Queue()
        self.aq: asyncio.Queue | None = None
        self.loop = asyncio.new_event_loop()
        self.worker: threading.Thread | None = None
        self.client: Client | None = None
        self.stage = "creds"

        ctk.set_appearance_mode(get_theme())
        ctk.set_default_color_theme("blue")

        root.title(f"Login Telegram - Auto Reply v{APP_VERSION}")
        root.geometry("500x475")
        root.resizable(False, False)

        outer = ctk.CTkFrame(root, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=20, pady=18)

        ctk.CTkLabel(
            outer, text="Login Akun / Bot Telegram", font=("Segoe UI", 17, "bold"), anchor="w"
        ).pack(anchor="w")

        self.mode_var = tk.StringVar(value="Akun Personal (OTP)")
        self.mode_switch = ctk.CTkSegmentedButton(
            outer,
            values=["Akun Personal (OTP)", "Bot Telegram (Token)"],
            variable=self.mode_var,
            command=self._on_mode_change,
        )
        self.mode_switch.pack(fill="x", pady=(8, 6))

        self.status = tk.StringVar(value="Isi data dari my.telegram.org > API development tools.")
        self.status_label = ctk.CTkLabel(
            outer,
            textvariable=self.status,
            text_color=("gray35", "gray70"),
            justify="left",
            wraplength=450,
            anchor="w",
        )
        self.status_label.pack(anchor="w", pady=(2, 10))

        self.creds = ctk.CTkFrame(outer, corner_radius=10)
        self.creds.pack(fill="x")

        load_env(str(ENV_PATH))
        initial_session = get_initial_session()
        existing_accounts = accounts.load_accounts(base_dir=BASE)
        default_phone = "" if existing_accounts else env("PHONE")

        self.session_var = tk.StringVar(value=initial_session)
        self.api_id_var = tk.StringVar(value=env("API_ID"))
        self.api_hash_var = tk.StringVar(value=env("API_HASH"))
        self.phone_var = tk.StringVar(value=default_phone)
        self.bot_token_var = tk.StringVar()

        self._field(self.creds, "Nama Sesi", self.session_var, hint="contoh: autoreply, bot-cs, akun-2", top_pad=12)
        self._field(self.creds, "API ID", self.api_id_var)
        self._field(self.creds, "API hash", self.api_hash_var)

        self.phone_box = ctk.CTkFrame(self.creds, fg_color="transparent")
        self.phone_box.pack(fill="x")
        self._field(self.phone_box, "Nomor HP", self.phone_var, hint="contoh +6281234567890")

        self.token_box = ctk.CTkFrame(self.creds, fg_color="transparent")
        self._field(
            self.token_box,
            "Bot Token",
            self.bot_token_var,
            show="*",
            hint="dari @BotFather, contoh 123456789:ABCdef...",
        )

        self.login_btn = ctk.CTkButton(self.creds, text="Kirim kode", command=self.start_login)
        self.login_btn.pack(anchor="w", padx=14, pady=(10, 14))
        root.bind("<Return>", self._on_enter)

        self.code_frame = ctk.CTkFrame(outer, corner_radius=10)
        self.code_var = tk.StringVar()
        self._field(self.code_frame, "Kode Telegram", self.code_var, top_pad=12)
        self.code_btn = ctk.CTkButton(self.code_frame, text="Verifikasi", command=self.submit_code)
        self.code_btn.pack(anchor="w", padx=14, pady=(10, 14))

        self.pass_frame = ctk.CTkFrame(outer, corner_radius=10)
        self.pass_var = tk.StringVar()
        self._field(self.pass_frame, "Password 2FA", self.pass_var, show="*", top_pad=12)
        self.pass_btn = ctk.CTkButton(self.pass_frame, text="Masuk", command=self.submit_password)
        self.pass_btn.pack(anchor="w", padx=14, pady=(10, 14))

        self.done_frame = ctk.CTkFrame(outer, corner_radius=10)
        self.done_label = ctk.CTkLabel(
            self.done_frame, justify="left", wraplength=430, text_color="#3fb950", font=("Segoe UI", 13)
        )
        self.done_label.pack(anchor="w", padx=14, pady=(14, 8))
        ctk.CTkButton(
            self.done_frame, text="Buka Auto Reply", fg_color="#1a7f37", hover_color="#136129",
            command=self.start_bot,
        ).pack(anchor="w", padx=14, pady=(4, 14))

        self.root.after(200, self.pump_events)

    def _field(self, parent, label: str, var: tk.StringVar, show: str = "", hint: str = "", top_pad: int = 4) -> None:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(top_pad, 4))
        ctk.CTkLabel(row, text=label, width=105, anchor="w").pack(side="left")
        entry = ctk.CTkEntry(row, textvariable=var, show=show)
        entry.pack(side="left", fill="x", expand=True)
        if hint:
            ctk.CTkLabel(
                parent, text=hint, text_color=("gray40", "gray65"), font=("Segoe UI", 11)
            ).pack(anchor="w", padx=(119, 14))

    def _is_bot_mode(self) -> bool:
        return "bot" in self.mode_var.get().lower()

    def _on_mode_change(self, _value: str = "") -> None:
        if self.stage != "creds":
            return
        if self._is_bot_mode():
            self.phone_box.pack_forget()
            self.token_box.pack(fill="x", before=self.login_btn)
            self.login_btn.configure(text="Verifikasi & Simpan Bot")
            if self.session_var.get().strip() == "autoreply":
                self.session_var.set("bot-1")
            self.status.set("Isi API ID/Hash dari my.telegram.org dan Bot Token dari @BotFather.")
        else:
            self.token_box.pack_forget()
            self.phone_box.pack(fill="x", before=self.login_btn)
            self.login_btn.configure(text="Kirim kode")
            self.status.set("Isi data dari my.telegram.org > API development tools.")

    def _busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self.login_btn.configure(state=state)
        self.mode_switch.configure(state=state)

    def _on_enter(self, _event=None) -> None:
        if self.stage == "creds" and str(self.login_btn.cget("state")) != "disabled":
            self.start_login()
        elif self.stage == "code" and str(self.code_btn.cget("state")) != "disabled":
            self.submit_code()
        elif self.stage == "pass" and str(self.pass_btn.cget("state")) != "disabled":
            self.submit_password()
        elif self.stage == "done":
            self.start_bot()

    def start_login(self) -> None:
        session_name = accounts.slugify_session(self.session_var.get())
        api_id = self.api_id_var.get().strip()
        api_hash = self.api_hash_var.get().strip()
        is_bot = self._is_bot_mode()
        phone = self.phone_var.get().strip().replace(" ", "")
        bot_token = self.bot_token_var.get().strip()

        if not session_name:
            self.status.set("Nama sesi tidak boleh kosong.")
            return
        if not api_id.isdigit() or not (5 <= len(api_id) <= 10):
            self.status.set("API ID harus angka (5-10 digit).")
            return
        if not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
            self.status.set(
                f"API hash harus 32 karakter (sekarang {len(api_hash)}). Salin ulang dari my.telegram.org."
            )
            return
        if is_bot:
            if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", bot_token):
                self.status.set("Bot Token tidak valid. Salin token lengkap dari @BotFather.")
                return
        elif not re.fullmatch(r"\+?\d{8,15}", phone):
            self.status.set("Nomor HP tidak valid. Contoh: +6281234567890")
            return

        self._busy(True)
        self.status.set("Memverifikasi bot ke Telegram..." if is_bot else "Menghubungi Telegram...")
        self.worker = threading.Thread(
            target=self._run_flow,
            args=(session_name, int(api_id), api_hash, phone, bot_token if is_bot else ""),
            daemon=True,
        )
        self.worker.start()

    def _run_flow(
        self, session_name: str, api_id: int, api_hash: str, phone: str, bot_token: str = ""
    ) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            if bot_token:
                self.loop.run_until_complete(self._flow_bot(session_name, api_id, api_hash, bot_token))
            else:
                self.loop.run_until_complete(self._flow(session_name, api_id, api_hash, phone))
        except Exception as exc:
            self.events.put(("error", describe_error(exc)))

    async def _flow_bot(self, session_name: str, api_id: int, api_hash: str, bot_token: str) -> None:
        workdir = accounts.session_workdir(session_name, BASE)
        app = Client(
            session_name,
            api_id=api_id,
            api_hash=api_hash,
            bot_token=bot_token,
            workdir=str(workdir),
        )
        self.client = app
        await app.start()
        try:
            me = await app.get_me()
            set_env_values({"API_ID": str(api_id), "API_HASH": api_hash}, ENV_PATH)
            full_name = " ".join(filter(None, [me.first_name, me.last_name])).strip()
            entry = {
                "id": me.id,
                "name": full_name,
                "username": me.username or "",
                "phone": "",
                "session_name": session_name,
                "account_type": "bot",
                "enabled": True,
            }
            accounts.upsert_account(entry, base_dir=BASE)
            self.events.put(
                ("done", f"Sesi: {session_name} (Bot)\nBot: {full_name}\n@{me.username or '-'}  (ID {me.id})")
            )
        finally:
            try:
                await app.stop()
            except Exception:
                pass

    async def _flow(self, session_name: str, api_id: int, api_hash: str, phone: str) -> None:
        self.aq = asyncio.Queue()
        workdir = accounts.session_workdir(session_name, BASE)
        app = Client(session_name, api_id=api_id, api_hash=api_hash, workdir=str(workdir))
        self.client = app
        await app.connect()
        try:
            me = None
            try:
                me = await app.get_me()
            except Exception:
                me = None

            if me is None:
                sent = await app.send_code(phone)
                kind = getattr(getattr(sent, "type", None), "value", "telegram") or "telegram"
                label = "aplikasi Telegram" if "app" in str(kind).lower() else f"Telegram ({kind})"
                self.events.put(("need_code", label))

                for attempt in range(3):
                    code = await self.aq.get()
                    try:
                        await app.sign_in(phone, sent.phone_code_hash, code)
                        break
                    except SessionPasswordNeeded:
                        self.events.put(("need_password", None))
                        for pw_attempt in range(3):
                            password = await self.aq.get()
                            try:
                                await app.check_password(password)
                                break
                            except PasswordHashInvalid:
                                if pw_attempt == 2:
                                    raise
                                self.events.put(("retry_password", "Password 2FA salah, coba lagi."))
                        break
                    except PhoneCodeInvalid:
                        if attempt == 2:
                            raise
                        self.events.put(("retry_code", "Kode salah, coba lagi."))
                    except PhoneCodeExpired:
                        raise

                me = await app.get_me()

            set_env_values(
                {"API_ID": str(api_id), "API_HASH": api_hash, "PHONE": phone},
                ENV_PATH,
            )
            full_name = " ".join(filter(None, [me.first_name, me.last_name])).strip()
            entry = {
                "id": me.id,
                "name": full_name,
                "username": me.username or "",
                "phone": phone,
                "session_name": session_name,
                "enabled": True,
            }
            accounts.upsert_account(entry, base_dir=BASE)
            try:
                ACCOUNT_PATH.write_text(
                    json.dumps(entry, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError:
                pass
            self.events.put(("done", f"Sesi: {session_name}\nAkun: {full_name}\n@{me.username or '-'}  (ID {me.id})"))
        finally:
            try:
                await app.disconnect()
            except Exception:
                pass

    def _answer(self, value: str) -> None:
        if self.aq is None:
            return
        self.loop.call_soon_threadsafe(self.aq.put_nowait, value)

    def submit_code(self) -> None:
        code = self.code_var.get().strip().replace(" ", "")
        if not code:
            return
        self.code_btn.configure(state="disabled")
        self.status.set("Memeriksa kode...")
        self._answer(code)

    def submit_password(self) -> None:
        password = self.pass_var.get()
        if not password:
            return
        self.pass_btn.configure(state="disabled")
        self.status.set("Memeriksa password...")
        self._answer(password)

    def pump_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "need_code":
                    self.stage = "code"
                    self.creds.pack_forget()
                    self.pass_frame.pack_forget()
                    self.done_frame.pack_forget()
                    self.code_var.set("")
                    self.code_btn.configure(state="normal")
                    self.code_frame.pack(fill="x")
                    self.status.set(f"Kode dikirim ke {payload}. Masukkan kode di sini.")
                    self._focus_entry(self.code_frame)
                elif kind == "retry_code":
                    self.stage = "code"
                    self.code_var.set("")
                    self.code_btn.configure(state="normal")
                    self.status.set(payload)
                    self._focus_entry(self.code_frame)
                elif kind == "need_password":
                    self.stage = "pass"
                    self.code_frame.pack_forget()
                    self.pass_var.set("")
                    self.pass_btn.configure(state="normal")
                    self.pass_frame.pack(fill="x")
                    self.status.set("Akun memakai verifikasi 2 langkah. Masukkan password Telegram Anda.")
                    self._focus_entry(self.pass_frame)
                elif kind == "retry_password":
                    self.stage = "pass"
                    self.pass_var.set("")
                    self.pass_btn.configure(state="normal")
                    self.status.set(payload)
                    self._focus_entry(self.pass_frame)
                elif kind == "done":
                    self.stage = "done"
                    self.code_frame.pack_forget()
                    self.pass_frame.pack_forget()
                    self.creds.pack_forget()
                    self.done_label.configure(
                        text=f"Login berhasil.\n{payload}\n\nSesi tersimpan, tidak perlu login lagi."
                    )
                    self.done_frame.pack(fill="x")
                    self.status.set("Selesai.")
                elif kind == "error":
                    self.stage = "creds"
                    self.code_frame.pack_forget()
                    self.pass_frame.pack_forget()
                    self.done_frame.pack_forget()
                    self.creds.pack(fill="x")
                    self.status.set(payload)
                    self._busy(False)
                    self.code_btn.configure(state="normal")
                    self.pass_btn.configure(state="normal")
        except queue.Empty:
            pass
        self.root.after(200, self.pump_events)

    def _focus_entry(self, container) -> None:
        for child in container.winfo_children():
            if isinstance(child, ctk.CTkFrame):
                for sub in child.winfo_children():
                    if isinstance(sub, ctk.CTkEntry):
                        sub.focus_set()
                        return

    def start_bot(self) -> None:
        if not GUI_PID_PATH.exists():
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            if is_frozen():
                cmd = [sys.executable]
            else:
                pythonw = Path(sys.executable).with_name("pythonw.exe")
                exe = str(pythonw if pythonw.exists() else sys.executable)
                cmd = [exe, "gui.py"]
            subprocess.Popen(cmd, cwd=str(BASE), creationflags=flags)
        self.root.destroy()


def main() -> None:
    root = ctk.CTk()
    try:
        root.attributes("-topmost", True)
        root.after(1500, lambda: root.attributes("-topmost", False))
    except Exception:
        pass
    LoginApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
