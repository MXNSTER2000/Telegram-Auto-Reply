import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from envutil import app_base

BASE = app_base(__file__)
ENV_PATH = BASE / ".env"

log = logging.getLogger("autoreply")

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

PRESETS = {
    "groq": {
        "label": "Groq (gratis)",
        "type": "api",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "key_env": "GROQ_API_KEY",
        "min_interval": 2,
    },
    "gemini": {
        "label": "Gemini API (gratis)",
        "type": "api",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.0-flash",
        "key_env": "GEMINI_API_KEY",
        "min_interval": 1,
    },
    "openrouter": {
        "label": "OpenRouter",
        "type": "api",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "nvidia/nemotron-3.5-super-vl:free",
        "key_env": "OPENROUTER_API_KEY",
        "min_interval": 3,
    },
    "openrouter-ernie": {
        "label": "OpenRouter - Ernie Flash (gratis)",
        "type": "api",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "baidu/ernie-5.5-flash-preview:free",
        "key_env": "OPENROUTER_API_KEY",
        "min_interval": 2,
    },
    "openrouter-liquid": {
        "label": "OpenRouter - LFM (gratis)",
        "type": "api",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "liquid/lfm-3-1.7b:free",
        "key_env": "OPENROUTER_API_KEY",
        "min_interval": 2,
    },
    "openrouter-gemma": {
        "label": "OpenRouter - Gemma (gratis)",
        "type": "api",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemma-4-31b-it:free",
        "key_env": "OPENROUTER_API_KEY",
        "min_interval": 2,
    },
    "openrouter-nemotron": {
        "label": "OpenRouter - Nemotron Super (gratis)",
        "type": "api",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "nvidia/nemotron-3.5-super-vl:free",
        "key_env": "OPENROUTER_API_KEY",
        "min_interval": 2,
    },
    "cerebras": {
        "label": "Cerebras (gratis)",
        "type": "api",
        "base_url": "https://api.cerebras.ai/v1",
        "model": "llama-3.3-70b",
        "key_env": "CEREBRAS_API_KEY",
        "min_interval": 1,
    },
    "mistral": {
        "label": "Mistral",
        "type": "api",
        "base_url": "https://api.mistral.ai/v1",
        "model": "mistral-small-latest",
        "key_env": "MISTRAL_API_KEY",
        "min_interval": 1,
    },
    "deepseek": {
        "label": "DeepSeek",
        "type": "api",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "key_env": "LLM_API_KEY",
        "min_interval": 0,
    },
    "openai": {
        "label": "OpenAI",
        "type": "api",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "key_env": "OPENAI_API_KEY",
        "min_interval": 0,
    },
    "ollama": {
        "label": "Ollama lokal",
        "type": "local",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "hermes3",
        "key_env": "",
        "timeout": 60,
        "min_interval": 0,
    },
    "lmstudio": {
        "label": "LM Studio lokal",
        "type": "local",
        "base_url": "http://127.0.0.1:1234/v1",
        "model": "local-model",
        "key_env": "",
        "timeout": 60,
        "min_interval": 0,
    },
    "claude-cli": {
        "label": "Claude Code (langganan)",
        "type": "cli",
        "command": "claude",
        "args": ["-p", "{prompt}", "--output-format", "text"],
        "timeout": 90,
        "min_interval": 5,
    },
    "codex-cli": {
        "label": "Codex CLI (langganan)",
        "type": "cli",
        "command": "codex",
        "args": ["exec", "{prompt}"],
        "timeout": 90,
        "min_interval": 5,
    },
    "gemini-cli": {
        "label": "Gemini CLI (akun Google)",
        "type": "cli",
        "command": "gemini",
        "args": ["-p", "{prompt}"],
        "timeout": 90,
        "min_interval": 3,
    },
    "copilot-cli": {
        "label": "Copilot CLI (langganan)",
        "type": "cli",
        "command": "copilot",
        "args": ["-p", "{prompt}"],
        "timeout": 90,
        "min_interval": 5,
    },
    "opencode-cli": {
        "label": "opencode (langganan/API)",
        "type": "cli",
        "command": "opencode",
        "args": ["run", "{prompt}"],
        "timeout": 120,
        "min_interval": 5,
    },
    "opencode-openrouter": {
        "label": "OpenRouter via opencode (gratis)",
        "type": "cli",
        "command": "opencode",
        "model": "nvidia/nemotron-3.5-lightning:free",
        "args": ["run", "-m", "openrouter/{model}", "{prompt}"],
        "timeout": 150,
        "min_interval": 5,
    },
    "kustom": {
        "label": "Kustom (OpenAI-compatible)",
        "type": "api",
        "base_url": "",
        "model": "",
        "key_env": "LLM_API_KEY",
        "min_interval": 0,
    },
}

_env_cache = {"mtime": 0.0, "data": {}}
_last_used: dict[str, float] = {}
_lock = threading.Lock()


def read_env_file() -> dict:
    with _lock:
        mtime = ENV_PATH.stat().st_mtime if ENV_PATH.exists() else 0.0
        if mtime != _env_cache["mtime"]:
            data = {}
            try:
                for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
                    line = raw.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    data[key.strip()] = value.strip().strip('"').strip("'")
            except OSError:
                pass
            _env_cache.update(mtime=mtime, data=data)
        return dict(_env_cache["data"])


def env_get(name: str) -> str:
    if not name:
        return ""
    return read_env_file().get(name, "") or os.environ.get(name, "")


def preset_keys() -> list[str]:
    return list(PRESETS.keys())


def normalize(item: dict) -> dict:
    name = str(item.get("preset") or item.get("name") or "kustom").strip().lower()
    base = dict(PRESETS.get(name, {}))
    kind = str(item.get("type") or base.get("type") or "api").lower()
    if kind not in ("api", "local", "cli"):
        kind = "api"
    raw_timeout = item.get("timeout")
    timeout = raw_timeout if raw_timeout is not None else (base.get("timeout") or (90 if kind == "cli" else 40))
    raw_interval = item.get("min_interval")
    min_interval = raw_interval if raw_interval is not None else (base.get("min_interval") or 0)
    return {
        "preset": name,
        "label": str(item.get("label") or base.get("label") or name),
        "type": kind,
        "base_url": str(item.get("base_url") or base.get("base_url") or "").strip(),
        "model": str(item.get("model") or base.get("model") or "").strip(),
        "key_env": str(item.get("key_env") if "key_env" in item else base.get("key_env") or "").strip(),
        "api_key": str(item.get("api_key") or "").strip(),
        "command": str(item.get("command") or base.get("command") or "").strip(),
        "args": list(item.get("args") if item.get("args") is not None else (base.get("args") or [])),
        "enabled": bool(item.get("enabled", True)),
        "timeout": int(timeout),
        "min_interval": float(min_interval),
    }


def resolve_api_key(eng: dict) -> str:
    """Return direct api_key if set on engine, otherwise look up key_env."""
    direct = str(eng.get("api_key") or "").strip()
    if direct:
        return direct
    env_name = str(eng.get("key_env") or "LLM_API_KEY").strip()
    return env_get(env_name)


def find_command(eng: dict) -> str:
    command = eng.get("command") or ""
    if not command:
        return ""
    if Path(command).is_file():
        return command
    return shutil.which(command) or ""


def cli_login(eng: dict) -> tuple[bool, str]:
    preset = eng.get("preset", "")
    home = Path.home()
    if preset == "claude-cli":
        if env_get("ANTHROPIC_API_KEY"):
            return True, "API key ANTHROPIC_API_KEY"
        cred = home / ".claude" / ".credentials.json"
        if cred.exists():
            return True, "kredensial tersimpan"
        try:
            data = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
            account = data.get("oauthAccount") or {}
            if account:
                return True, account.get("emailAddress") or "akun tersambung"
        except (OSError, ValueError):
            pass
        return False, "belum login, jalankan `claude` sekali"
    if preset == "codex-cli":
        if (home / ".codex" / "auth.json").exists():
            return True, "auth tersimpan"
        return False, "belum login, jalankan `codex login`"
    if preset == "gemini-cli":
        if (home / ".gemini" / "oauth_creds.json").exists():
            return True, "akun Google tersambung"
        return False, "belum login, jalankan `gemini` sekali"
    if preset == "copilot-cli":
        local = Path(os.environ.get("LOCALAPPDATA", home))
        if (local / "github-copilot" / "hosts.json").exists():
            return True, "akun GitHub tersambung"
        return False, "belum login, jalankan `copilot` sekali"
    if preset.startswith("opencode"):
        if (home / ".local" / "share" / "opencode" / "auth.json").exists():
            return True, "penyedia tersimpan"
        return False, "belum ada penyedia tersimpan"
    return True, ""


def status(eng: dict) -> tuple[str, str]:
    if not eng.get("enabled", True):
        return "nonaktif", "dimatikan"
    kind = eng.get("type", "api")
    if kind == "cli":
        if not find_command(eng):
            return "belum dipasang", eng.get("command") or "?"
        ok, note = cli_login(eng)
        return ("siap" if ok else "belum login"), note
    if kind == "local":
        url = (eng.get("base_url") or "").rstrip("/") + "/models"
        if not eng.get("base_url"):
            return "belum diatur", "Base URL kosong"
        try:
            with urllib.request.urlopen(url, timeout=1.5):
                return "siap", "server lokal hidup"
        except urllib.error.HTTPError:
            return "siap", "server lokal menjawab"
        except Exception as exc:
            return "server mati", str(exc)[:80]
    if not eng.get("base_url") or not eng.get("model"):
        return "belum diatur", "Base URL / model kosong"
    if not resolve_api_key(eng):
        env_name = eng.get("key_env")
        return "key kosong", (env_name if env_name else "API key belum diisi")
    return "siap", eng.get("model", "")


def call_api(eng: dict, messages: list[dict], temperature: float = 0.7,
             max_tokens: int = 300, timeout: int = 40, api_key: str | None = None) -> str:
    base_url = eng.get("base_url") or ""
    model = eng.get("model") or ""
    if not base_url or not model:
        raise RuntimeError("Base URL / model belum diatur")
    key = api_key if api_key is not None else resolve_api_key(eng)
    if eng.get("type") != "local" and not key:
        env_name = eng.get("key_env")
        hint = f".env {env_name}" if env_name else "kolom API Key"
        raise RuntimeError(f"API key kosong (isi di {hint})")
    payload = {
        "model": model,
        "messages": messages,
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "openai-python/1.0.0",
    }
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"tidak bisa menghubungi {base_url}: {exc.reason}") from exc
    try:
        message = (data["choices"][0] or {}).get("message") or {}
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"jawaban tidak dikenali: {str(data)[:150]}") from exc
    content = message.get("content")
    if content is None:
        content = ""
    return str(content).strip()


def flatten(messages: list[dict]) -> str:
    parts = [
        "Kamu membalas pesan Telegram atas nama pemilik akun ini.",
        "Tulis HANYA teks balasan untuk pesan terakhir, tanpa penjelasan, tanpa tanda kutip.",
        "Gunakan Bahasa Indonesia yang singkat dan ramah, maksimal 3 kalimat.",
    ]
    for message in messages:
        role = message.get("role")
        content = str(message.get("content") or "").strip()
        if not content:
            continue
        if role == "system":
            parts.append("GAYA / INFORMASI YANG BOLEH DIPAKAI:\n" + content)
        elif role == "assistant":
            parts.append("BALASAN SEBELUMNYA:\n" + content)
        else:
            parts.append("PESAN MASUK:\n" + content)
    parts.append("Balasan:")
    return "\n\n".join(parts)


def call_cli(eng: dict, prompt: str, timeout: int | None = None) -> str:
    exe = find_command(eng)
    if not exe:
        raise RuntimeError(f"`{eng.get('command') or '?'}` tidak terpasang")
    template = eng.get("args") or ["{prompt}"]
    model = str(eng.get("model") or "")
    safe_prompt = prompt
    if os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        # Windows cmd.exe batch shims truncate/break arguments on newlines.
        safe_prompt = re.sub(r"[\r\n]+", "  ", prompt)
    args = [
        str(part).replace("{model}", model).replace("{prompt}", safe_prompt)
        for part in template
    ]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    env = os.environ.copy()
    env.setdefault("NO_COLOR", "1")
    try:
        proc = subprocess.run(
            [exe, *args],
            cwd=str(BASE),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout or eng.get("timeout") or 90,
            env=env,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"timeout {timeout or eng.get('timeout') or 90} detik") from exc
    out = ANSI_RE.sub("", proc.stdout or "").strip()
    err = ANSI_RE.sub("", proc.stderr or "").strip()
    if proc.returncode != 0 and not out:
        raise RuntimeError(f"keluar kode {proc.returncode}: {(err or 'tanpa pesan')[:180]}")
    if not out:
        raise RuntimeError("jawaban kosong")
    return out


def legacy_engine(llm: dict) -> dict:
    return normalize({
        "preset": "kustom",
        "label": str(llm.get("provider") or "kustom"),
        "type": "api",
        "base_url": llm.get("base_url") or "",
        "model": llm.get("model") or "",
        "key_env": llm.get("api_key_env") or "LLM_API_KEY",
        "enabled": True,
        "timeout": 40,
    })


def run_single(eng: dict, messages: list[dict], temperature: float = 0.7,
               max_tokens: int = 300) -> str:
    """Execute a single normalized AI engine (api, local, or cli)."""
    eng = normalize(eng)
    if eng["type"] == "cli":
        text = call_cli(eng, flatten(messages))
    else:
        text = call_api(eng, messages, temperature, max_tokens, eng["timeout"])
    text = (text or "").strip()
    if not text:
        raise RuntimeError("jawaban kosong")
    return text


def generate(llm: dict, messages: list[dict], temperature: float = 0.7,
             max_tokens: int = 300, logger=None) -> tuple[str, str]:
    logger = logger or log
    raw = list(llm.get("engines") or [])
    engines = [normalize(item) for item in raw] if raw else [legacy_engine(llm)]
    errors = []
    for eng in engines:
        if not eng.get("enabled", True):
            continue
        slot = f"{eng['preset']}:{eng['model']}:{eng['command']}"
        gap = float(eng.get("min_interval") or 0)
        with _lock:
            elapsed_gap = time.monotonic() - _last_used.get(slot, 0)
        if gap and elapsed_gap < gap:
            reason = f"jeda {gap:.0f} dtk belum lewat ({gap - elapsed_gap:.1f} dtk lagi)"
            errors.append(f"{eng['label']}: {reason}")
            logger.info("[AI SKIP] %s -> %s", eng["label"], reason)
            continue
        target = eng["model"] or eng["command"] or eng["base_url"] or eng["preset"]
        logger.info("[AI TRY]  %s (%s: %s)", eng["label"], eng["type"], target)
        try:
            text = run_single(eng, messages, temperature, max_tokens)
            with _lock:
                _last_used[slot] = time.monotonic()
            return text, eng["label"]
        except Exception as exc:
            errors.append(f"{eng['label']}: {exc}")
            logger.warning("[AI FAIL] %s -> %s", eng["label"], exc)
    raise RuntimeError("; ".join(errors) or "tidak ada sumber AI aktif")


def inventory(engines: list[dict] | None = None) -> list[dict]:
    rows = []
    for eng in engines if engines is not None else [normalize({"preset": k, "enabled": True}) for k in PRESETS]:
        eng = normalize(eng)
        state, note = status(eng)
        rows.append({"label": eng["label"], "type": eng["type"], "state": state, "note": note})
    return rows
