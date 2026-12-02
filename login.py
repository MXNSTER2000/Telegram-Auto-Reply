import asyncio
import getpass
import json
import re
import sys
from pathlib import Path

from pyrogram import Client
from pyrogram.errors import (
    AccessTokenExpired,
    AccessTokenInvalid,
    ApiIdInvalid,
    AuthKeyUnregistered,
    FloodWait,
    PasswordHashInvalid,
    PhoneCodeExpired,
    PhoneCodeInvalid,
    PhoneNumberInvalid,
)

import accounts
from envutil import app_base, as_int, env, load_env, set_env_values, setup_console

BASE = app_base(__file__)
ENV_PATH = BASE / ".env"
CONFIG_PATH = BASE / "config.json"
setup_console()
load_env(str(ENV_PATH))


def get_session_name() -> str:
    if "--session" in sys.argv:
        idx = sys.argv.index("--session")
        if idx + 1 < len(sys.argv) and sys.argv[idx + 1].strip():
            return accounts.slugify_session(sys.argv[idx + 1])
    return accounts.next_session_name(BASE)


def get_cli_bot_token() -> str | None:
    if "--bot-token" in sys.argv:
        idx = sys.argv.index("--bot-token")
        if idx + 1 < len(sys.argv) and sys.argv[idx + 1].strip():
            return sys.argv[idx + 1].strip()
    if "--bot" in sys.argv:
        return ""
    return None


def ask_api_creds() -> tuple[int, str]:
    print("=== Pengaturan API Telegram ===")
    print("Buka https://my.telegram.org, login, lalu buka 'API development tools'.")
    print("Salin App api_id dan App api_hash ke sini.\n")

    while True:
        raw_id = input("API_ID   : ").strip()
        if raw_id.isdigit():
            api_id = int(raw_id)
            break
        print("API_ID harus berupa angka. Coba lagi.")

    while True:
        api_hash = getpass.getpass("API_HASH : ").strip()
        if re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
            break
        print("API_HASH harus 32 karakter huruf/angka. Coba lagi.")

    set_env_values({"API_ID": str(api_id), "API_HASH": api_hash}, ENV_PATH)
    return api_id, api_hash


def load_api_creds() -> tuple[int, str]:
    api_id = as_int("API_ID")
    api_hash = env("API_HASH")
    if not api_id or not api_hash:
        return ask_api_creds()
    return api_id, api_hash


def ask_phone() -> str:
    phone = env("PHONE")
    if phone and re.fullmatch(r"\+?\d{8,15}", phone):
        use_existing = input(f"Pakai nomor {phone} dari .env? [Y/n]: ").strip().lower()
        if use_existing in ("", "y", "ya"):
            return phone
    while True:
        phone = input("Nomor HP (contoh +6281234567890): ").strip().replace(" ", "")
        if re.fullmatch(r"\+?\d{8,15}", phone):
            break
        print("Nomor tidak valid. Gunakan format internasional diawali +.")
    set_env_values({"PHONE": phone}, ENV_PATH)
    return phone


def ask_bot_token() -> str:
    while True:
        token = getpass.getpass("Bot Token (dari @BotFather): ").strip()
        if re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", token):
            return token
        print("Format Bot Token tidak valid. Contoh: 123456789:ABCdef...")


async def main() -> None:
    cli_token = get_cli_bot_token()
    if cli_token is not None:
        is_bot = True
    else:
        print("Pilih tipe akun yang ingin ditambahkan:")
        print("  1. Akun Personal (Nomor HP & OTP)")
        print("  2. Bot Telegram (Bot Token dari @BotFather)")
        choice = input("Pilihan [1/2, default 1]: ").strip()
        is_bot = choice == "2"

    api_id, api_hash = load_api_creds()
    session_name = get_session_name()
    if is_bot and "--session" not in sys.argv and session_name == "autoreply":
        session_name = "bot-1"
    workdir = accounts.session_workdir(session_name, BASE)

    if is_bot:
        bot_token = cli_token or ask_bot_token()
        app = Client(
            session_name,
            api_id=api_id,
            api_hash=api_hash,
            bot_token=bot_token,
            workdir=str(workdir),
        )
        phone = ""
    else:
        phone = ask_phone()
        app = Client(
            session_name,
            api_id=api_id,
            api_hash=api_hash,
            phone_number=phone,
            workdir=str(workdir),
        )
    try:
        await app.start()
    except ApiIdInvalid:
        print("\nAPI_ID atau API_HASH salah. Hapus isi .env lalu jalankan login.bat lagi.")
        return
    except (AccessTokenInvalid, AccessTokenExpired):
        print("\nBot Token tidak valid atau sudah dicabut. Periksa token dari @BotFather.")
        return
    except PhoneNumberInvalid:
        print("\nNomor telepon ditolak Telegram. Periksa format +62812... lalu coba lagi.")
        return
    except PhoneCodeInvalid:
        print("\nKode verifikasi salah. Jalankan login.bat lagi untuk mencoba ulang.")
        return
    except PhoneCodeExpired:
        print("\nKode verifikasi sudah kedaluwarsa. Jalankan login.bat lagi.")
        return
    except PasswordHashInvalid:
        print("\nPassword 2FA salah. Jalankan login.bat lagi untuk mencoba ulang.")
        return
    except FloodWait as exc:
        print(f"\nTerlalu banyak percobaan. Tunggu {exc.value} detik lalu coba lagi.")
        return

    try:
        me = await app.get_me()
        full_name = " ".join(filter(None, [me.first_name, me.last_name])).rstrip()
        entry = {
            "id": me.id,
            "name": full_name,
            "username": me.username or "",
            "phone": phone,
            "session_name": session_name,
            "account_type": "bot" if is_bot else "user",
            "enabled": True,
        }
        accounts.upsert_account(entry, base_dir=BASE)
        if not is_bot:
            (BASE / "account.json").write_text(
                json.dumps(entry, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        print()
        print("Login berhasil.")
        print(f"Akun    : {full_name}")
        if me.username:
            print(f"Username: @{me.username}")
        print(f"ID      : {me.id}")
        print()
        print(f"File sesi tersimpan ({session_name}.session).")
        print("Sekarang jalankan Auto Reply.bat atau start.bat untuk mengaktifkan auto-reply.")
    finally:
        await app.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nDibatalkan.")
    except AuthKeyUnregistered:
        print("\nSesi lama tidak valid. Hapus autoreply.session lalu jalankan login.bat lagi.")
