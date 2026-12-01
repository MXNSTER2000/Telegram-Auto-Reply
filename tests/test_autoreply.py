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
            if st["logged_in"]:
                self.assertEqual(str(acc_dlg.btn_login.cget("state")), "disabled")
                self.assertEqual(str(acc_dlg.btn_logout.cget("state")), "normal")
            else:
                self.assertEqual(str(acc_dlg.btn_login.cget("state")), "normal")
                self.assertEqual(str(acc_dlg.btn_logout.cget("state")), "disabled")
            acc_dlg.destroy()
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


if __name__ == "__main__":
    unittest.main()
