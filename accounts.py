import json
import re
from pathlib import Path

from envutil import app_base

BASE = app_base(__file__)
ACCOUNTS_PATH = BASE / "accounts.json"
LEGACY_ACCOUNT_PATH = BASE / "account.json"
CONFIG_PATH = BASE / "config.json"
SESSIONS_DIR = BASE / "sessions"


def slugify_session(name: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip()).strip("-_")
    return clean or "akun"


def session_workdir(session_name: str, base_dir: Path = BASE) -> Path:
    """Return BASE if legacy root session exists, otherwise sessions/ directory."""
    if (base_dir / f"{session_name}.session").exists():
        return base_dir
    sdir = base_dir / "sessions"
    sdir.mkdir(parents=True, exist_ok=True)
    return sdir


def session_file(session_name: str, base_dir: Path = BASE) -> Path:
    root_file = base_dir / f"{session_name}.session"
    if root_file.exists():
        return root_file
    return base_dir / "sessions" / f"{session_name}.session"


def _normalize_account(raw: dict) -> dict:
    acc_type = str(raw.get("account_type") or "user").strip().lower()
    if acc_type not in ("user", "bot"):
        acc_type = "user"
    return {
        "session_name": slugify_session(str(raw.get("session_name") or "autoreply")),
        "account_type": acc_type,
        "id": raw.get("id") or "",
        "name": str(raw.get("name") or "").strip(),
        "username": str(raw.get("username") or "").strip(),
        "phone": str(raw.get("phone") or "").strip(),
        "enabled": bool(raw.get("enabled", True)),
        "reply_mode": str(raw.get("reply_mode") or "").strip().lower(),
        "system_prompt": str(raw.get("system_prompt") or ""),
        "knowledge": str(raw.get("knowledge") or ""),
    }


def _migrate_legacy(base_dir: Path = BASE) -> list[dict]:
    """Migrate existing single-account setup into accounts.json without re-login."""
    session_name = "autoreply"
    cfg_path = base_dir / "config.json"
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            session_name = str(cfg.get("session_name") or "autoreply").strip() or "autoreply"
        except (OSError, ValueError):
            pass

    legacy_file = base_dir / "account.json"
    legacy_session = session_file(session_name, base_dir)
    if not legacy_session.exists() and not legacy_file.exists():
        return []

    info: dict = {}
    if legacy_file.exists():
        try:
            info = json.loads(legacy_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}

    entry = _normalize_account(
        {
            "session_name": info.get("session_name") or session_name,
            "id": info.get("id", ""),
            "name": info.get("name", ""),
            "username": info.get("username", ""),
            "phone": info.get("phone", ""),
            "enabled": True,
        }
    )
    save_accounts([entry], base_dir / "accounts.json")
    return [entry]


def load_accounts(accounts_path: Path | None = None, base_dir: Path = BASE) -> list[dict]:
    target = accounts_path or (base_dir / "accounts.json")
    if not target.exists():
        return _migrate_legacy(base_dir)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [_normalize_account(item) for item in raw if isinstance(item, dict)]
    except (OSError, ValueError):
        pass
    return []


def save_accounts(accounts: list[dict], accounts_path: Path | None = None) -> None:
    target = accounts_path or ACCOUNTS_PATH
    cleaned = [_normalize_account(item) for item in accounts]
    target.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def upsert_account(entry: dict, accounts_path: Path | None = None, base_dir: Path = BASE) -> dict:
    norm = _normalize_account(entry)
    items = load_accounts(accounts_path, base_dir)
    for idx, existing in enumerate(items):
        if existing["session_name"] == norm["session_name"]:
            # Preserve per-account metadata/overrides if not explicitly provided
            for key in ("account_type", "reply_mode", "system_prompt", "knowledge"):
                if key not in entry and existing.get(key):
                    norm[key] = existing[key]
            items[idx] = norm
            break
    else:
        items.append(norm)
    save_accounts(items, accounts_path or (base_dir / "accounts.json"))
    return norm


def delete_account(
    session_name: str,
    delete_session_files: bool = True,
    accounts_path: Path | None = None,
    base_dir: Path = BASE,
) -> None:
    items = [
        item for item in load_accounts(accounts_path, base_dir)
        if item["session_name"] != session_name
    ]
    save_accounts(items, accounts_path or (base_dir / "accounts.json"))
    if delete_session_files:
        for folder in (base_dir, base_dir / "sessions"):
            for suffix in (".session", ".session-journal", ".session-wal", ".session-shm"):
                try:
                    (folder / f"{session_name}{suffix}").unlink(missing_ok=True)
                except OSError:
                    pass


def active_accounts(accounts_path: Path | None = None, base_dir: Path = BASE) -> list[dict]:
    return [
        item for item in load_accounts(accounts_path, base_dir)
        if item.get("enabled", True) and session_file(item["session_name"], base_dir).exists()
    ]


def next_session_name(base_dir: Path = BASE) -> str:
    existing = {item["session_name"] for item in load_accounts(base_dir=base_dir)}
    if "autoreply" not in existing and not session_file("autoreply", base_dir).exists():
        return "autoreply"
    idx = 2
    while f"akun-{idx}" in existing or session_file(f"akun-{idx}", base_dir).exists():
        idx += 1
    return f"akun-{idx}"
