import asyncio
import json
import logging
import os
import random
import re
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path

from pyrogram import Client, filters
from pyrogram.handlers import MessageHandler
from pyrogram.errors import FloodWait

import accounts
import engine
import memory
import skills
from envutil import APP_VERSION, app_base, as_int, env, load_env, setup_console

BASE = app_base(__file__)
CONFIG_PATH = BASE / "config.json"
CONFIG_EXAMPLE_PATH = BASE / "config.example.json"
ACCOUNT_PATH = BASE / "account.json"
PID_PATH = BASE / "bot.pid"
STOP_PATH = BASE / "bot.stop"

logger = logging.getLogger("autoreply")

_config_cache = {"mtime": 0.0, "data": None}


def ensure_config() -> None:
    if not CONFIG_PATH.exists() and CONFIG_EXAMPLE_PATH.exists():
        CONFIG_PATH.write_text(CONFIG_EXAMPLE_PATH.read_text(encoding="utf-8"), encoding="utf-8")


def load_config() -> dict:
    ensure_config()
    mtime = CONFIG_PATH.stat().st_mtime if CONFIG_PATH.exists() else 0.0
    if _config_cache["data"] is None or mtime != _config_cache["mtime"]:
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                _config_cache["data"] = json.load(f)
            _config_cache["mtime"] = mtime
            logger.info("Konfigurasi dimuat ulang.")
        except (OSError, json.JSONDecodeError) as exc:
            if _config_cache["data"] is not None:
                logger.warning("Gagal memuat config.json (%s); memakai cache terakhir.", exc)
                return _config_cache["data"]
            raise
    return _config_cache["data"]


def setup_logging() -> None:
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    fmt = logging.Formatter("%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    if sys.stdout is not None:
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        logger.addHandler(console)
    file_handler = logging.FileHandler(BASE / "autoreply.log", encoding="utf-8")
    file_handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)s  %(message)s"))
    logger.addHandler(file_handler)


def normalize_pattern(pattern) -> list[str]:
    if isinstance(pattern, str):
        return [pattern]
    if isinstance(pattern, list):
        return [str(p) for p in pattern]
    return []


def matches(rule: dict, text: str) -> bool:
    kind = rule.get("type", "keyword")
    patterns = normalize_pattern(rule.get("pattern", []))
    lowered = text.lower().strip()

    if kind in ("any", "ai"):
        return True
    if not lowered:
        return False
    if kind == "exact":
        return any(lowered == p.lower().strip() for p in patterns)
    if kind == "contains":
        return any(p.lower() in lowered for p in patterns)
    if kind == "startswith":
        return any(lowered.startswith(p.lower()) for p in patterns)
    if kind == "regex":
        for p in patterns:
            try:
                if re.search(p, text, re.IGNORECASE):
                    return True
            except re.error as exc:
                logger.warning("Regex tidak valid di aturan '%s': %s", rule.get("name"), exc)
        return False
    for p in patterns:
        p = p.strip()
        if not p:
            continue
        if re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text, re.IGNORECASE):
            return True
    return False


def pick_rule(config: dict, text: str, in_group: bool, mode: str = "both") -> dict | None:
    rules = [r for r in config.get("rules", []) if r.get("enabled", True)]
    if mode == "ai":
        rules = [r for r in rules if r.get("type") == "ai"]
    elif mode == "premade":
        rules = [r for r in rules if r.get("type") != "ai"]
    else:
        rules = [r for r in rules if r.get("type") != "ai"] + [
            r for r in rules if r.get("type") == "ai"]
    for rule in rules:
        if in_group and rule.get("type", "keyword") in ("any", "ai"):
            continue
        if matches(rule, text):
            return rule
    return None


DEFAULT_SYSTEM_PROMPT = (
    "Kamu membalas pesan Telegram atas nama pemilik akun ini. "
    "Jawab singkat, ramah, dan sopan dalam Bahasa Indonesia (kecuali pesan masuk "
    "memakai bahasa lain). Jangan mengarang informasi yang tidak kamu ketahui; "
    "jika perlu, katakan akan dibalas manual nanti. Jangan sebut bahwa kamu AI "
    "kecuali ditanya langsung. Maksimal 3 kalimat."
)


def build_system_prompt(
    llm: dict,
    rule: dict,
    contact_notes: str = "",
    active_skills: list[dict] | None = None,
) -> str:
    parts = [str(llm.get("system_prompt") or DEFAULT_SYSTEM_PROMPT).strip()]
    knowledge = str(llm.get("knowledge") or "").strip()
    if knowledge:
        parts.append("Informasi yang boleh kamu pakai:\n" + knowledge)
    if contact_notes.strip():
        parts.append("Catatan memori untuk kontak ini:\n" + contact_notes.strip())
    for sk in active_skills or []:
        body = str(sk.get("body") or "").strip()
        if body:
            parts.append(f"Panduan topik [{sk.get('name', 'skill')}]:\n{body}")
    hint = str(rule.get("prompt") or "").strip()
    if hint:
        parts.append("Instruksi khusus untuk pesan ini: " + hint)
    return "\n\n".join(parts)


def chat_label(message) -> str:
    chat = message.chat
    if chat.username:
        return f"@{chat.username}"
    name = " ".join(filter(None, [chat.first_name, chat.last_name])) or chat.title or "?"
    return f"{name} ({chat.id})"


def excerpt(text, limit: int = 160) -> str:
    flat = " ".join(str(text or "").split())
    if len(flat) > limit:
        flat = flat[: limit - 3] + "..."
    return f'"{flat}"'


async def reply_later(message, text: str, delay_range) -> float:
    low, high = (list(delay_range or [0, 0]) + [0, 0])[:2]
    low = max(0.0, float(low))
    high = max(low, float(high))
    delay = random.uniform(low, high) if high > 0 else 0.0
    if delay > 0:
        await asyncio.sleep(delay)
    for attempt in (1, 2):
        try:
            await message.reply_text(text)
            return delay
        except FloodWait as exc:
            if attempt == 2:
                raise
            logger.warning("Kena batas Telegram, menunggu %s detik.", exc.value)
            await asyncio.sleep(exc.value + 1)
    return delay


def build_app(
    config: dict,
    account: dict | None = None,
    multi: bool = False,
) -> Client:
    api_id = as_int("API_ID")
    api_hash = env("API_HASH")
    if not api_id or not api_hash:
        logger.error("API_ID / API_HASH kosong. Isi file .env lalu jalankan login.bat sekali.")
        sys.exit(1)

    acc_info = dict(account or {})
    session_name = str(acc_info.get("session_name") or config.get("session_name") or "autoreply")
    session_path = accounts.session_file(session_name, BASE)
    if not session_path.exists():
        logger.error("Belum ada sesi login (%s.session). Jalankan login.bat dulu.", session_name)
        sys.exit(1)

    workdir = session_path.parent
    app = Client(session_name, api_id=api_id, api_hash=api_hash, workdir=str(workdir))
    last_reply: dict[int, float] = {}
    seen: dict[int, set[int]] = {}
    in_flight: set[int] = set()
    tag = f"[{session_name}] " if multi else ""

    def current_account_override() -> dict:
        for item in accounts.load_accounts(base_dir=BASE):
            if item["session_name"] == session_name:
                return item
        return acc_info

    async def handle(client: Client, message) -> None:
        config = load_config()
        acc_cfg = current_account_override()
        in_group = message.chat.type.name != "PRIVATE"

        if in_group and not config.get("reply_in_groups", False):
            return
        if config.get("ignore_bots", True) and message.from_user and message.from_user.is_bot:
            return
        if config.get("ignore_service_messages", True) and message.service is not None:
            return
        if client.me and message.chat.id == client.me.id:
            return

        user_id = message.from_user.id if message.from_user else message.chat.id
        if user_id in set(config.get("blacklist_user_ids", [])):
            return

        chat_seen = seen.setdefault(message.chat.id, set())
        if message.id in chat_seen:
            return
        chat_seen.add(message.id)
        if len(chat_seen) > 500:
            seen[message.chat.id] = set(sorted(chat_seen)[-200:])

        label = chat_label(message)
        scope = "Grup" if in_group else "Privat"
        text = message.text or message.caption or ""
        mode = str(acc_cfg.get("reply_mode") or config.get("reply_mode") or "both").strip().lower()
        if mode not in ("premade", "ai", "both"):
            mode = "both"
        rule = pick_rule(config, text, in_group, mode)
        if not rule:
            if text.strip():
                logger.info("[LEWATI] %s%s (%s) | tidak ada aturan cocok (mode=%s) | input=%s",
                            tag, label, scope, mode, excerpt(text, 120))
                if not in_group:
                    memory.record_interaction(
                        message.chat.id, label, in_group, text,
                        reply_kind="LEWATI", tg_message_id=message.id,
                        account_session=session_name,
                    )
            return

        use_ai = rule.get("type") == "ai" or bool(rule.get("ai"))
        if use_ai and not text.strip():
            logger.info("[LEWATI] %s%s (%s) | pesan kosong/media untuk aturan AI '%s'.",
                        tag, label, scope, rule.get("name", "?"))
            return

        if message.chat.id in in_flight:
            return

        cooldown = float(config.get("cooldown_seconds", 0))
        now = time.monotonic()
        if cooldown > 0 and message.chat.id in last_reply:
            elapsed = now - last_reply[message.chat.id]
            if elapsed < cooldown:
                logger.info("[LEWATI] %s%s | masih jeda cooldown (%.0f/%.0f dtk).",
                            tag, label, cooldown - elapsed, cooldown)
                return

        in_flight.add(message.chat.id)
        try:
            logger.info("[MASUK]  %s%s (%s) <- %s", tag, label, scope, excerpt(text, 240))
            logger.info("[ATURAN] %s'%s' (tipe=%s, mode=%s)",
                        tag, rule.get("name", "?"), rule.get("type", "keyword"), mode)

            reply_text = str(rule.get("reply") or "").strip()
            reply_kind = "PREMADE"
            source_label = ""
            user_prompt = text[:2000]

            if use_ai:
                llm = dict(config.get("llm") or {})
                if str(acc_cfg.get("system_prompt") or "").strip():
                    llm["system_prompt"] = acc_cfg["system_prompt"]
                if str(acc_cfg.get("knowledge") or "").strip():
                    llm["knowledge"] = acc_cfg["knowledge"]

                if not llm.get("enabled", False):
                    logger.info("[AI FALLBACK] %sLLM nonaktif di pengaturan; pakai balasan cadangan.", tag)
                    reply_text = reply_text or str(llm.get("fallback") or "").strip()
                    reply_kind = "CADANGAN"
                else:
                    history = memory.get_ai_history(
                        message.chat.id,
                        limit_pairs=int(llm.get("history_messages", 6)),
                        account_session=session_name,
                    )
                    contact_notes = memory.get_contact_notes(
                        message.chat.id, account_session=session_name
                    )
                    matched_skills = skills.pick_skills(text, account_session=session_name)
                    sys_prompt = build_system_prompt(llm, rule, contact_notes, matched_skills)
                    messages = [{"role": "system", "content": sys_prompt}]
                    messages.extend(history)
                    messages.append({"role": "user", "content": user_prompt})
                    active_engines = sum(
                        1 for e in llm.get("engines") or []
                        if engine.normalize(e).get("enabled", True)
                    )
                    skill_info = (
                        f", skill=[{', '.join(s['name'] for s in matched_skills)}]"
                        if matched_skills else ""
                    )
                    logger.info("[AI]     %sMeminta balasan (riwayat=%d pesan, sumber aktif=%d%s)",
                                tag, len(history), active_engines, skill_info)
                    started = time.monotonic()
                    try:
                        generated, source = await asyncio.to_thread(
                            engine.generate, llm, messages,
                            float(llm.get("temperature", 0.7)),
                            int(llm.get("max_tokens", 300)),
                            logger,
                        )
                        if generated:
                            reply_text = generated
                            reply_kind = "AI"
                            source_label = source
                            logger.info("[AI OK]  %sSumber: %s | %.1f dtk | %d karakter",
                                        tag, source, time.monotonic() - started, len(reply_text))
                        else:
                            logger.warning("[AI FALLBACK] %sJawaban AI kosong; pakai balasan cadangan.", tag)
                            reply_text = reply_text or str(llm.get("fallback") or "").strip()
                            reply_kind = "CADANGAN"
                    except Exception as exc:
                        logger.error("[AI FALLBACK] %sGagal (%.1f dtk): %s",
                                     tag, time.monotonic() - started, exc)
                        reply_text = reply_text or str(llm.get("fallback") or "").strip()
                        reply_kind = "CADANGAN"

            if not reply_text:
                logger.info("[LEWATI] %s%s | balasan kosong.", tag, label)
                return

            logger.info("[KELUAR] %s%s [%s] -> %s", tag, label, reply_kind, excerpt(reply_text, 240))
            try:
                delay = await reply_later(message, reply_text, config.get("delay_seconds"))
                last_reply[message.chat.id] = time.monotonic()
                memory.record_interaction(
                    message.chat.id, label, in_group, text,
                    reply_text=reply_text,
                    reply_kind=reply_kind,
                    rule_name=rule.get("name", ""),
                    source=source_label,
                    tg_message_id=message.id,
                    account_session=session_name,
                )
                logger.info("[TERKIRIM] %s%s (delay=%.1f dtk)", tag, label, delay)
            except Exception as exc:
                memory.record_interaction(
                    message.chat.id, label, in_group, text,
                    reply_text=f"[GAGAL KIRIM] {exc}",
                    reply_kind="GAGAL",
                    rule_name=rule.get("name", ""),
                    source=source_label,
                    tg_message_id=message.id,
                    account_session=session_name,
                )
                logger.error("[GAGAL]  %s%s -> %s", tag, label, exc)
        finally:
            in_flight.discard(message.chat.id)

    async def private_handler(client: Client, message) -> None:
        await handle(client, message)

    async def group_handler(client: Client, message) -> None:
        await handle(client, message)

    app.add_handler(MessageHandler(private_handler, filters.private & ~filters.me & ~filters.service))
    app.add_handler(MessageHandler(group_handler, filters.group & ~filters.me & ~filters.service))
    return app


async def run_bot() -> None:
    setup_console()
    setup_logging()
    STOP_PATH.unlink(missing_ok=True)
    PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
    try:
        load_env(str(BASE / ".env"))
        memory.init_db()

        config = load_config()
        active_accs = accounts.active_accounts(base_dir=BASE)
        if not active_accs:
            fallback_sess = str(config.get("session_name") or "autoreply")
            active_accs = [{"session_name": fallback_sess, "enabled": True}]
        multi = len(active_accs) > 1
        apps = [build_app(config, acc, multi=multi) for acc in active_accs]

        enabled = [r.get("name") for r in config.get("rules", []) if r.get("enabled", True)]
        labels = {"premade": "Premade saja", "ai": "AI saja", "both": "Premade + AI"}
        mode = str(config.get("reply_mode") or "both").strip().lower()
        logger.info("Telegram Auto Reply v%s dimulai.", APP_VERSION)
        logger.info("Mode balasan global: %s. Akun aktif: %d (%s).",
                    labels.get(mode, mode), len(active_accs),
                    ", ".join(a["session_name"] for a in active_accs))
        logger.info("Auto-reply aktif. Aturan: %s", ", ".join(enabled) or "(tidak ada)")
        logger.info("Jeda per chat: %s detik. Grup: %s.", config.get("cooldown_seconds", 0),
                    "ya" if config.get("reply_in_groups") else "tidak")
        llm = config.get("llm") or {}
        if llm.get("enabled"):
            active = []
            for raw_eng in llm.get("engines") or []:
                eng = engine.normalize(raw_eng)
                if eng.get("enabled", True):
                    detail = eng["model"] or eng["command"] or eng["type"]
                    active.append(f"{eng['label']} [{detail}]")
            logger.info("AI aktif (%d sumber): %s", len(active), ", ".join(active) or "(legacy/kosong)")
        else:
            logger.info("AI nonaktif; hanya balasan premade/cadangan.")

        async with AsyncExitStack() as stack:
            for acc, app in zip(active_accs, apps):
                await stack.enter_async_context(app)
                me = await app.get_me()
                full_name = " ".join(filter(None, [me.first_name, me.last_name])).strip()
                acc_type = "bot" if getattr(me, "is_bot", False) else str(acc.get("account_type") or "user")
                accounts.upsert_account(
                    {
                        "session_name": acc["session_name"],
                        "account_type": acc_type,
                        "id": me.id,
                        "name": full_name,
                        "username": me.username or "",
                        "phone": "" if acc_type == "bot" else (acc.get("phone") or env("PHONE")),
                        "enabled": True,
                    },
                    base_dir=BASE,
                )
                kind_lbl = "Bot" if acc_type == "bot" else "Personal"
                logger.info("Masuk [%s] (%s) sebagai %s (@%s).",
                            acc["session_name"], kind_lbl, full_name, me.username or "-")
            logger.info("Semua akun siap. Tekan Ctrl+C untuk berhenti.")
            while not STOP_PATH.exists():
                await asyncio.sleep(1)
            STOP_PATH.unlink(missing_ok=True)
            logger.info("Auto-reply dihentikan.")
    except SystemExit:
        raise
    except Exception:
        logger.exception("Bot berhenti karena error tak terduga:")
        raise
    finally:
        try:
            if PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
                PID_PATH.unlink(missing_ok=True)
        except OSError:
            pass


def main() -> None:
    asyncio.run(run_bot())


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nAuto-reply dihentikan.")
