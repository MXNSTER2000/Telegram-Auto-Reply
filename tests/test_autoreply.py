import asyncio
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import customtkinter as ctk

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import accounts
import autoreply
import dialogs
import engine
import envutil
import gui
import login_gui
import memory
import skills


class ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(self.format(record))


class EnvUtilTests(unittest.TestCase):
    def test_set_env_values_preserves_other_keys_and_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ".env"
            p.write_text("# header\nOPENROUTER_API_KEY=sk-test\nAPI_ID=111\n", encoding="utf-8")
            envutil.set_env_values({"API_ID": "222", "API_HASH": "abc", "PHONE": "+6281"}, p)
            text = p.read_text(encoding="utf-8")
            self.assertIn("# header", text)
            self.assertIn("OPENROUTER_API_KEY=sk-test", text)
            self.assertIn("API_ID=222", text)
            self.assertIn("API_HASH=abc", text)
            self.assertIn("PHONE=+6281", text)


class EngineTests(unittest.TestCase):
    def test_normalize_preserves_zero_interval_and_direct_key(self) -> None:
        eng = engine.normalize({
            "preset": "groq",
            "min_interval": 0,
            "timeout": 15,
            "key_env": "",
            "api_key": "gsk_direct123",
        })
        self.assertEqual(eng["min_interval"], 0.0)
        self.assertEqual(eng["timeout"], 15)
        self.assertEqual(eng["key_env"], "")
        self.assertEqual(engine.resolve_api_key(eng), "gsk_direct123")
        self.assertEqual(engine.status(eng)[0], "siap")

    def test_status_reports_missing_direct_key(self) -> None:
        eng = engine.normalize({"preset": "groq", "key_env": "", "api_key": ""})
        self.assertEqual(engine.status(eng), ("key kosong", "API key belum diisi"))

    def test_legacy_preset_aliases_normalize_cleanly(self) -> None:
        eng = engine.normalize({"preset": "openrouter-nemotron", "model": "nvidia/nemotron-3.5-super-vl:free"})
        self.assertEqual(eng["preset"], "openrouter")
        self.assertEqual(eng["base_url"], "https://openrouter.ai/api/v1")
        self.assertEqual(eng["key_env"], "OPENROUTER_API_KEY")
        self.assertEqual(eng["model"], "nvidia/nemotron-3.5-super-vl:free")
        self.assertNotIn("openrouter-nemotron", engine.PRESETS)


class AutoReplyLogicTests(unittest.TestCase):
    def test_matches_and_pick_rule_modes(self) -> None:
        rule_rx = {"name": "rx", "enabled": True, "type": "regex", "pattern": [r"\d{2,5}"]}
        self.assertTrue(autoreply.matches(rule_rx, "kode 123"))
        self.assertFalse(autoreply.matches(rule_rx, "kode 1"))

        cfg = {
            "rules": [
                {"name": "kw", "enabled": True, "type": "keyword", "pattern": ["halo"], "reply": "hi"},
                {"name": "ai", "enabled": True, "type": "ai", "pattern": [], "reply": "fb"},
            ]
        }
        self.assertEqual(autoreply.pick_rule(cfg, "halo", False, "premade")["name"], "kw")
        self.assertIsNone(autoreply.pick_rule(cfg, "apa kabar", False, "premade"))
        self.assertEqual(autoreply.pick_rule(cfg, "halo", False, "ai")["name"], "ai")
        self.assertEqual(autoreply.pick_rule(cfg, "halo", False, "both")["name"], "kw")
        self.assertEqual(autoreply.pick_rule(cfg, "apa kabar", False, "both")["name"], "ai")

    def test_handle_cooldown_only_after_successful_send(self) -> None:
        async def scenario() -> None:
            os.environ["API_ID"] = "12345"
            os.environ["API_HASH"] = "0123456789abcdef0123456789abcdef"

            cfg = {
                "session_name": "autoreply",
                "reply_in_groups": False,
                "ignore_bots": True,
                "ignore_service_messages": True,
                "cooldown_seconds": 60,
                "delay_seconds": [0, 0],
                "blacklist_user_ids": [999],
                "reply_mode": "both",
                "rules": [
                    {"name": "sapaan", "enabled": True, "type": "keyword", "pattern": ["halo"], "reply": "Halo juga!"},
                    {"name": "ai-chat", "enabled": True, "type": "ai", "pattern": [], "reply": "Cadangan"},
                ],
                "llm": {"enabled": True, "history_messages": 4, "temperature": 0.7, "max_tokens": 200, "engines": []},
            }

            orig_load = autoreply.load_config
            orig_reply_later = autoreply.reply_later
            orig_generate = engine.generate
            orig_db_path = memory.DB_PATH
            log_handler = ListHandler()
            autoreply.logger.handlers.clear()
            autoreply.logger.setLevel(logging.INFO)
            autoreply.logger.addHandler(log_handler)

            with tempfile.TemporaryDirectory() as tmp:
                memory.DB_PATH = Path(tmp) / "test_chats.db"
                memory.init_db(memory.DB_PATH)
                try:
                    autoreply.load_config = lambda: cfg
                    app = autoreply.build_app(cfg)
                    handler_fn = app.dispatcher.groups[0][0].callback

                    sent: list[tuple[int, str]] = []
                    fail_next = {"flag": False}

                    async def fake_reply_later(msg, text, _delay_range):
                        if fail_next["flag"]:
                            raise RuntimeError("simulasi gagal kirim")
                        sent.append((msg.chat.id, text))
                        return 0.0

                    autoreply.reply_later = fake_reply_later
                    engine.generate = lambda *a, **kw: ("Jawaban AI mock", "MockAI")

                    def make_msg(chat_id: int, msg_id: int, text: str):
                        return SimpleNamespace(
                            id=msg_id,
                            text=text,
                            caption=None,
                            service=None,
                            from_user=SimpleNamespace(id=chat_id, is_bot=False),
                            chat=SimpleNamespace(
                                id=chat_id,
                                type=SimpleNamespace(name="PRIVATE"),
                                username=f"user{chat_id}",
                                first_name="Tes",
                                last_name=None,
                                title=None,
                            ),
                        )

                    # Blacklisted user ignored
                    await handler_fn(app, make_msg(999, 1, "halo"))
                    self.assertEqual(len(sent), 0)

                    # Empty text on AI rule must not lock cooldown
                    await handler_fn(app, make_msg(100, 1, ""))
                    self.assertEqual(len(sent), 0)

                    # Failed send must not lock cooldown
                    fail_next["flag"] = True
                    await handler_fn(app, make_msg(100, 2, "halo kak"))
                    self.assertEqual(len(sent), 0)

                    # Subsequent message succeeds
                    fail_next["flag"] = False
                    await handler_fn(app, make_msg(100, 3, "halo kak lagi"))
                    self.assertEqual(sent[-1], (100, "Halo juga!"))

                    # Cooldown now active
                    await handler_fn(app, make_msg(100, 4, "halo lagi"))
                    self.assertEqual(len(sent), 1)

                    # AI flow
                    await handler_fn(app, make_msg(200, 1, "bisa bantu jelaskan?"))
                    self.assertEqual(sent[-1], (200, "Jawaban AI mock"))

                    # Persistent memory & history assertions
                    self.assertEqual(len(memory.get_ai_history(200, 6, memory.DB_PATH)), 2)
                    self.assertEqual(len(memory.list_contacts("Perlu Dicek", "", memory.DB_PATH)), 0)

                    joined = "\n".join(log_handler.records)
                    for tag in ("[MASUK]", "[ATURAN]", "[AI]", "[AI OK]", "[KELUAR]", "[TERKIRIM]", "[LEWATI]", "[GAGAL]"):
                        self.assertIn(tag, joined)
                finally:
                    autoreply.load_config = orig_load
                    autoreply.reply_later = orig_reply_later
                    engine.generate = orig_generate
                    memory.DB_PATH = orig_db_path

        asyncio.run(scenario())


class GuiHelpersAndSmokeTests(unittest.TestCase):
    def test_mode_and_blacklist_helpers(self) -> None:
        self.assertEqual(gui.flags_to_mode(True, True), "both")
        self.assertEqual(gui.flags_to_mode(True, False), "premade")
        self.assertEqual(gui.flags_to_mode(False, True), "ai")
        self.assertIsNone(gui.flags_to_mode(False, False))
        self.assertEqual(gui.mode_to_flags("premade", True), (True, False))
        self.assertEqual(gui.mode_to_flags("ai", False), (False, True))
        self.assertEqual(gui.mode_to_flags("both", True), (True, True))
        self.assertEqual(gui.parse_blacklist("123, 456  -789"), [123, 456, -789])
        self.assertEqual(gui.parse_blacklist(""), [])
        with self.assertRaises(ValueError):
            gui.parse_blacklist("123, bukan_angka")

    def test_log_classification_and_filter(self) -> None:
        self.assertEqual(gui.classify_log_line("[MASUK] halo"), "log_in")
        self.assertEqual(gui.classify_log_line("[ATURAN] kw"), "log_rule")
        self.assertEqual(gui.classify_log_line("[AI OK] ok"), "log_ai")
        self.assertEqual(gui.classify_log_line("[KELUAR] hi"), "log_out")
        self.assertEqual(gui.classify_log_line("[AI FALLBACK] warn"), "log_warn")
        self.assertEqual(gui.classify_log_line("[GAGAL] err"), "log_err")

        sample = [
            "10:00:00  INFO  [MASUK] Tes (1) <- halo",
            "10:00:01  INFO  [AI TRY] Groq",
            "10:00:02  INFO  [KELUAR] Tes (1) [AI] -> hai",
            "10:00:03  ERROR [GAGAL] Tes (1) -> timeout",
        ]
        self.assertEqual(len(gui.filter_log_lines(sample, "Semua")), 4)
        self.assertEqual(len(gui.filter_log_lines(sample, "Chat (Masuk/Keluar)")), 2)
        self.assertEqual(len(gui.filter_log_lines(sample, "AI")), 2)
        self.assertEqual(len(gui.filter_log_lines(sample, "Error/Peringatan")), 1)

    def test_simulate_rule(self) -> None:
        cfg = {
            "reply_mode": "both",
            "rules": [
                {"name": "sapaan", "enabled": True, "type": "keyword", "pattern": ["halo"], "reply": "Hai!"},
                {"name": "ai-chat", "enabled": True, "type": "ai", "pattern": [], "reply": "Cadangan"},
            ],
            "llm": {"enabled": True},
        }
        self.assertIn("Cocok 'sapaan'", gui.simulate_rule(cfg, "halo kak"))
        self.assertIn("akan dijawab AI", gui.simulate_rule(cfg, "tanya produk"))

    def test_tkinter_dialogs_construct_cleanly(self) -> None:
        root = ctk.CTk()
        root.withdraw()
        try:
            app = gui.App(root)
            self.assertEqual(len(app.pages), 5)
            for page_key in ("dash", "history", "rules", "ai", "settings"):
                app.select_page(page_key)
                self.assertEqual(app.active_page, page_key)

            mode = app.cfg.get("reply_mode", "both")
            self.assertEqual(app.v_premade.get(), mode in ("premade", "both"))
            self.assertEqual(app.v_ai.get(), mode in ("ai", "both"))

            app.v_sim_input.set("halo")
            app.run_rule_sim()
            self.assertTrue(app.v_sim_result.get())

            ai_dlg = dialogs.AIDialog(app, initial_tab=0)
            edit_dlg = dialogs.EngineEditDialog(ai_dlg.sources_panel, 0)
            edit_dlg.destroy()
            ai_dlg.destroy()

            chk_dlg = dialogs.CheckDialog(app)
            chk_dlg.destroy()

            acc_dlg = dialogs.AccountDialog(app)
            st = dialogs.get_account_status(app.cfg)
            self.assertEqual(str(acc_dlg.btn_login.cget("state")), "normal")
            expected_logout = "normal" if st.get("total_count", 0) > 0 else "disabled"
            self.assertEqual(str(acc_dlg.btn_logout.cget("state")), expected_logout)
            acc_dlg.destroy()

            role_dlg = dialogs.AccountRoleDialog(
                app.root,
                {"session_name": "test_acc", "username": "tester", "reply_mode": "ai"},
            )
            role_dlg.destroy()
        finally:
            try:
                root.update()
            except Exception:
                pass
            root.destroy()

        root2 = ctk.CTk()
        root2.withdraw()
        try:
            login_gui.LoginApp(root2)
        finally:
            try:
                root2.update()
            except Exception:
                pass
            root2.destroy()


class MemoryAndSkillsTests(unittest.TestCase):
    def test_memory_crud_notes_and_attention(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chats.db"
            memory.init_db(db)
            memory.record_interaction(111, "@budi", False, "halo", "hai!", "AI", "ai-chat", "Groq", 1, db)
            memory.record_interaction(222, "@sari", False, "stok?", "cadangan", "CADANGAN", "ai-chat", "", 2, db)

            self.assertEqual(len(memory.list_contacts("Semua", "", db)), 2)
            attn = memory.list_contacts("Perlu Dicek", "", db)
            self.assertEqual([c["chat_id"] for c in attn], [222])

            memory.set_contact_notes(111, "Pelanggan tetap Bandung", db)
            self.assertEqual(memory.get_contact_notes(111, db), "Pelanggan tetap Bandung")
            self.assertEqual(len(memory.get_ai_history(111, 4, db)), 2)

            memory.set_needs_attention(222, False, db)
            self.assertEqual(memory.list_contacts("Perlu Dicek", "", db), [])

            memory.clear_chat_history(111, keep_notes=True, db_path=db)
            self.assertEqual(memory.get_ai_history(111, 4, db), [])
            self.assertEqual(memory.get_contact_notes(111, db), "Pelanggan tetap Bandung")

    def test_skills_parsing_and_trigger_matching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / "harga.md").write_text(
                "---\nname: katalog\nenabled: true\ntriggers: harga, ongkir\n---\nHarga mulai 50rb.",
                encoding="utf-8",
            )
            (sdir / "off.md").write_text(
                "---\nname: off\nenabled: false\nalways_on: true\n---\nNonaktif.",
                encoding="utf-8",
            )
            (sdir / "always.md").write_text(
                "---\nname: gaya\nenabled: true\nalways_on: true\n---\nSelalu ramah.",
                encoding="utf-8",
            )
            matched = skills.pick_skills("kak ongkir ke bandung berapa?", sdir)
            names = [s["name"] for s in matched]
            self.assertIn("katalog", names)
            self.assertIn("gaya", names)
            self.assertNotIn("off", names)

            prompt = autoreply.build_system_prompt(
                {"system_prompt": "Sys"}, {"prompt": ""}, contact_notes="VIP", active_skills=matched
            )
            self.assertIn("Catatan memori untuk kontak ini:\nVIP", prompt)
            self.assertIn("Panduan topik [katalog]:\nHarga mulai 50rb.", prompt)

            saved = skills.save_skill(
                "baru", "Skill Baru", True, ["tes"], False, "Isi skill baru", skills_dir=sdir
            )
            self.assertTrue(saved.exists())
            skills.delete_skill(saved)
            self.assertFalse(saved.exists())


class MultiAccountTests(unittest.TestCase):
    def test_accounts_store_migration_and_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            acc_json = base / "accounts.json"
            (base / "autoreply.session").write_bytes(b"sess")
            (base / "account.json").write_text(
                '{"id": 10, "name": "Utama", "username": "utama", "session_name": "autoreply"}',
                encoding="utf-8",
            )

            loaded = accounts.load_accounts(acc_json, base)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["session_name"], "autoreply")
            self.assertTrue(acc_json.exists())

            (base / "sessions").mkdir(exist_ok=True)
            (base / "sessions" / "jualan.session").write_bytes(b"sess")
            accounts.upsert_account(
                {"session_name": "jualan", "name": "Toko B", "enabled": True, "reply_mode": "ai"},
                acc_json,
                base,
            )
            self.assertEqual(len(accounts.active_accounts(acc_json, base)), 2)

            accounts.upsert_account({"session_name": "jualan", "enabled": False}, acc_json, base)
            self.assertEqual([a["session_name"] for a in accounts.active_accounts(acc_json, base)], ["autoreply"])
            self.assertEqual(accounts.next_session_name(base), "akun-2")

            accounts.delete_account("jualan", delete_session_files=True, accounts_path=acc_json, base_dir=base)
            self.assertEqual([a["session_name"] for a in accounts.load_accounts(acc_json, base)], ["autoreply"])

    def test_memory_isolates_accounts_and_migrates_old_db(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chats.db"
            # Create legacy DB without account_session
            conn = sqlite3.connect(db)
            conn.executescript(
                """
                CREATE TABLE contacts (
                    chat_id INTEGER PRIMARY KEY, label TEXT, is_group INTEGER DEFAULT 0,
                    notes TEXT DEFAULT '', needs_attention INTEGER DEFAULT 0,
                    last_status TEXT DEFAULT '', last_message_at TEXT DEFAULT '',
                    message_count INTEGER DEFAULT 0
                );
                CREATE TABLE messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL,
                    tg_message_id INTEGER,
                    role TEXT NOT NULL, content TEXT NOT NULL, reply_kind TEXT DEFAULT '',
                    rule_name TEXT DEFAULT '', source TEXT DEFAULT '',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                INSERT INTO contacts (chat_id, label, message_count) VALUES (111, '@lama', 1);
                INSERT INTO messages (chat_id, role, content) VALUES (111, 'user', 'pesan lama');
                """
            )
            conn.commit()
            conn.close()

            memory.init_db(db)
            memory.record_interaction(
                111, "@budi_b", False, "halo B", "hai dari B", "AI", "ai", "Groq", 1, db, account_session="akun_b"
            )
            self.assertEqual(len(memory.get_chat_messages(111, db_path=db, account_session="autoreply")), 1)
            self.assertEqual(len(memory.get_chat_messages(111, db_path=db, account_session="akun_b")), 2)

            memory.set_contact_notes(111, "Catatan B", db_path=db, account_session="akun_b")
            self.assertEqual(memory.get_contact_notes(111, db_path=db, account_session="autoreply"), "")
            self.assertEqual(memory.get_contact_notes(111, db_path=db, account_session="akun_b"), "Catatan B")

    def test_autoreply_build_app_applies_per_account_overrides(self) -> None:
        async def run_check() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                db = base / "chats.db"
                (base / "sessions").mkdir(exist_ok=True)
                (base / "sessions" / "toko2.session").write_bytes(b"sess")
                acc = {
                    "session_name": "toko2",
                    "username": "toko2",
                    "enabled": True,
                    "reply_mode": "ai",
                    "system_prompt": "Role Toko 2",
                    "knowledge": "Info Toko 2",
                }
                accounts.upsert_account(acc, base / "accounts.json", base)

                cfg = {
                    "reply_mode": "premade",
                    "cooldown_seconds": 0,
                    "delay_seconds": [0, 0],
                    "reply_in_groups": False,
                    "ignore_bots": True,
                    "ignore_service_messages": True,
                    "rules": [
                        {"name": "ai-chat", "enabled": True, "type": "ai", "pattern": [], "reply": "Cadangan"}
                    ],
                    "llm": {
                        "enabled": True,
                        "system_prompt": "Global",
                        "knowledge": "GlobalInfo",
                        "engines": [{"id": "groq", "label": "Groq", "type": "api", "enabled": True}],
                    },
                }
                captured: dict = {}

                class FakeClient:
                    def __init__(self, *args, **kwargs):
                        self.handlers = []
                        self.me = None

                    def add_handler(self, handler, group=0):
                        self.handlers.append(handler.callback)

                class FakeEngine:
                    @staticmethod
                    def normalize(e):
                        return dict(e)

                    @staticmethod
                    def generate(llm_cfg, messages, temp, max_tokens, logger):
                        captured["system_prompt"] = messages[0]["content"]
                        captured["engines"] = llm_cfg.get("engines")
                        return ("Halo dari Toko 2!", "Groq")

                orig_db = memory.DB_PATH
                orig_base = autoreply.BASE
                orig_client = autoreply.Client
                orig_eng = autoreply.engine
                orig_as_int = autoreply.as_int
                orig_env = autoreply.env
                orig_load = autoreply.load_config
                memory.DB_PATH = db
                autoreply.BASE = base
                autoreply.Client = FakeClient
                autoreply.engine = FakeEngine
                autoreply.as_int = lambda k: 12345 if k == "API_ID" else 0
                autoreply.env = lambda k: "hash" if k == "API_HASH" else ""
                autoreply.load_config = lambda: cfg
                try:
                    memory.init_db(db)
                    app = autoreply.build_app(cfg, account=acc, multi=True)
                    replies: list[str] = []

                    class FakeMsg:
                        id = 55
                        text = "halo"
                        caption = None
                        service = None
                        outgoing = False
                        date = None
                        from_user = SimpleNamespace(id=999, is_bot=False, username="pembeli", first_name="Adi", last_name="")
                        chat = SimpleNamespace(id=999, type=SimpleNamespace(name="PRIVATE"), title=None, username="pembeli")

                        async def reply_text(self, text, quote=True):
                            replies.append(text)

                    await app.handlers[0](app, FakeMsg())
                    self.assertEqual(replies, ["Halo dari Toko 2!"])
                    self.assertIn("Role Toko 2", captured["system_prompt"])
                    self.assertIn("Info Toko 2", captured["system_prompt"])
                    self.assertEqual(captured["engines"], cfg["llm"]["engines"])
                    self.assertEqual(len(memory.get_chat_messages(999, db_path=db, account_session="toko2")), 2)
                    self.assertEqual(memory.get_chat_messages(999, db_path=db, account_session="autoreply"), [])
                finally:
                    memory.DB_PATH = orig_db
                    autoreply.BASE = orig_base
                    autoreply.Client = orig_client
                    autoreply.engine = orig_eng
                    autoreply.as_int = orig_as_int
                    autoreply.env = orig_env
                    autoreply.load_config = orig_load

        asyncio.run(run_check())

    def test_skills_per_account_filtering_and_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            skills.save_skill(
                "global-skill",
                "Global Skill",
                True,
                ["halo"],
                False,
                "Panduan semua akun.",
                skills_dir=sdir,
            )
            skills.save_skill(
                "toko-a",
                "Skill Toko A",
                True,
                ["halo"],
                False,
                "Khusus Toko A.",
                skills_dir=sdir,
                accounts=["akun-a", "akun-c"],
            )
            skills.save_skill(
                "toko-b",
                "Skill Toko B",
                True,
                [],
                True,
                "Selalu aktif Toko B.",
                skills_dir=sdir,
                accounts=["akun-b"],
            )

            names_a = [s["name"] for s in skills.pick_skills("halo kak", sdir, account_session="akun-a")]
            names_b = [s["name"] for s in skills.pick_skills("halo kak", sdir, account_session="akun-b")]
            self.assertEqual(names_a, ["Global Skill", "Skill Toko A"])
            self.assertEqual(names_b, ["Global Skill", "Skill Toko B"])

            loaded = {s["slug"]: s for s in skills.load_skills(sdir)}
            self.assertEqual(loaded["global-skill"]["accounts"], [])
            self.assertEqual(loaded["toko-a"]["accounts"], ["akun-a", "akun-c"])

    def test_bot_account_type_preserved_and_start_command_handled(self) -> None:
        async def run_check() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                acc_path = base / "accounts.json"
                db = base / "chats.db"
                sdir = base / "sessions"
                sdir.mkdir()
                (sdir / "bot-cs.session").write_text("x", encoding="utf-8")

                accounts.upsert_account(
                    {
                        "session_name": "bot-cs",
                        "account_type": "bot",
                        "id": 777001,
                        "name": "Toko CS Bot",
                        "username": "toko_cs_bot",
                        "enabled": True,
                    },
                    accounts_path=acc_path,
                    base_dir=base,
                )
                # Updating without account_type preserves "bot"
                accounts.upsert_account(
                    {
                        "session_name": "bot-cs",
                        "id": 777001,
                        "name": "Toko CS Bot",
                        "username": "toko_cs_bot",
                        "reply_mode": "ai",
                        "enabled": True,
                    },
                    accounts_path=acc_path,
                    base_dir=base,
                )
                loaded = accounts.load_accounts(accounts_path=acc_path, base_dir=base)
                self.assertEqual(len(loaded), 1)
                self.assertEqual(loaded[0]["account_type"], "bot")
                acc = loaded[0]

                cfg = {
                    "reply_mode": "both",
                    "reply_in_groups": False,
                    "ignore_bots": True,
                    "ignore_service_messages": True,
                    "cooldown_seconds": 0,
                    "delay_seconds": [0, 0],
                    "rules": [
                        {"name": "ai-chat", "enabled": True, "type": "ai", "pattern": [], "prompt": "", "reply": "fallback"},
                    ],
                    "llm": {
                        "enabled": True,
                        "system_prompt": "Bot CS ramah",
                        "knowledge": "",
                        "temperature": 0.7,
                        "max_tokens": 200,
                        "history_messages": 4,
                        "fallback": "fallback",
                        "engines": [{"preset": "groq", "label": "Groq", "type": "api", "enabled": True}],
                    },
                }

                class FakeClient:
                    me = SimpleNamespace(id=777001, is_bot=True)

                    def __init__(self, name, api_id=None, api_hash=None, workdir=None):
                        self.handlers = []

                    def add_handler(self, handler, group=0):
                        self.handlers.append(handler.callback)

                class FakeEngine:
                    @staticmethod
                    def normalize(e):
                        return dict(e)

                    @staticmethod
                    def generate(llm_cfg, messages, temp, max_tokens, logger):
                        return ("Halo! Ada yang bisa dibantu?", "Groq")

                orig_db = memory.DB_PATH
                orig_base = autoreply.BASE
                orig_client = autoreply.Client
                orig_eng = autoreply.engine
                orig_as_int = autoreply.as_int
                orig_env = autoreply.env
                orig_load = autoreply.load_config
                memory.DB_PATH = db
                autoreply.BASE = base
                autoreply.Client = FakeClient
                autoreply.engine = FakeEngine
                autoreply.as_int = lambda k: 12345 if k == "API_ID" else 0
                autoreply.env = lambda k: "hash" if k == "API_HASH" else ""
                autoreply.load_config = lambda: cfg
                try:
                    memory.init_db(db)
                    app = autoreply.build_app(cfg, account=acc, multi=True)
                    replies: list[str] = []

                    class FakeStartMsg:
                        id = 1
                        text = "/start"
                        caption = None
                        service = None
                        outgoing = False
                        date = None
                        from_user = SimpleNamespace(id=444, is_bot=False, username="user444", first_name="Budi", last_name="")
                        chat = SimpleNamespace(id=444, type=SimpleNamespace(name="PRIVATE"), title=None, username="user444")

                        async def reply_text(self, text, quote=True):
                            replies.append(text)

                    await app.handlers[0](app, FakeStartMsg())
                    self.assertEqual(replies, ["Halo! Ada yang bisa dibantu?"])
                    self.assertEqual(len(memory.get_chat_messages(444, db_path=db, account_session="bot-cs")), 2)
                finally:
                    memory.DB_PATH = orig_db
                    autoreply.BASE = orig_base
                    autoreply.Client = orig_client
                    autoreply.engine = orig_eng
                    autoreply.as_int = orig_as_int
                    autoreply.env = orig_env
                    autoreply.load_config = orig_load

        asyncio.run(run_check())


if __name__ == "__main__":
    unittest.main()
