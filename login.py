import asyncio
import getpass
import json
import re
import sys
from pathlib import Path

from pyrogram import Client
from pyrogram.errors import (
    ApiIdInvalid,
    AuthKeyUnregistered,
    FloodWait,
    PasswordHashInvalid,
    PhoneCodeExpired,
    PhoneCodeInvalid,
    PhoneNumberInvalid,
)

import accounts
from envutil import as_int, env, load_env, set_env_values, setup_console

BASE = Path(__file__).resolve().parent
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


def write_env(api_id: int, api_hash: str, phone: str) -> None:
    set_env_values(
        {"API_ID": str(api_id), "API_HASH": api_hash, "PHONE": phone},
        ENV_PATH,
    )


def ask_credentials() -> tuple[int, str, str]:
    print("=== Pengaturan awal ===")
    print("Buka https://my.telegram.org, login, lalu buka 'API development tools'.")
    print("Salin App api_id dan App api_hash ke sini.")
    print()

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

    while True:
        phone = input("Nomor HP (contoh +6281234567890): ").strip().replace(" ", "")
        if re.fullmatch(r"\+?\d{8,15}", phone):
            break
        print("Nomor tidak valid. Gunakan format internasional diawali +.")

    write_env(api_id, api_hash, phone)
    print("\nTersimpan ke .env\n")
    return api_id, api_hash, phone


def load_credentials() -> tuple[int, str, str]:
    api_id = as_int("API_ID")
    api_hash = env("API_HASH")
    phone = env("PHONE")
    if not api_id or not api_hash:
        api_id, api_hash, phone = ask_credentials()
    elif not phone:
        while True:
            phone = input("Nomor HP (contoh +6281234567890): ").strip().replace(" ", "")
            if re.fullmatch(r"\+?\d{8,15}", phone):
                break
            print("Nomor tidak valid. Gunakan format internasional diawali +.")
        set_env_values({"PHONE": phone}, ENV_PATH)
    return api_id, api_hash, phone


async def main() -> None:
    api_id, api_hash, phone = load_credentials()
    session_name = get_session_name()
    workdir = accounts.session_workdir(session_name, BASE)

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
            "enabled": True,
        }
        accounts.upsert_account(entry, base_dir=BASE)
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
