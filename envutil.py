import os
import sys
from pathlib import Path

APP_VERSION = "1.0.0"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_base(source_file: str | Path | None = None) -> Path:
    """Return the runtime data directory (exe folder when frozen, repo root otherwise)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    if source_file is not None:
        return Path(source_file).resolve().parent
    return Path(__file__).resolve().parent


def load_env(path: str = ".env") -> None:
    p = Path(path)
    if not p.exists():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


def set_env_values(updates: dict[str, str], path: str | Path = ".env") -> None:
    """Update or append keys in an env file without clobbering unrelated keys."""
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    remaining = dict(updates)
    out: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                out.append(f"{key}={remaining.pop(key)}")
                continue
        out.append(raw)
    for key, value in remaining.items():
        out.append(f"{key}={value}")
    p.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def as_int(name: str, default: int = 0) -> int:
    try:
        return int(env(name, str(default)))
    except ValueError:
        return default


def setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
