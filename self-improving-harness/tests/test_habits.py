"""Habits for starting and carrying on a conversation (owner review, section B, 2026-12-14): where a
session starts, when to start a new conversation, a notification while Claude waits, a routine for
monthly work, and a standing instruction written down once."""
import argparse
import os
import time
from unittest.mock import patch

from test_nondeveloper import Folder
from test_trials import app
import catalog
import notify
import texts

CORRECTION = "아니 그게 아니라 3월 시트를 고쳐 줘"
MONTH_END = "11월 매출 정리하고 부가세 신고 양식에 맞춰 줘"


class Habits(Folder):
    def setUp(self):
        super().setUp()
        home = patch.dict(os.environ, HOME=str(self.root))
        home.start()
        self.addCleanup(home.stop)
        many = patch.object(catalog, "WEEKLY_OFFERS", 100)
        many.start()
        self.addCleanup(many.stop)
        self.sent = []
        sender = patch.object(notify, "send", side_effect=lambda *a, **k: self.sent.append((a, k)))
        sender.start()
        self.addCleanup(sender.stop)

    def only(self, *pieces, scope=None):
        """Answer never to every other piece here, so the offer under test is the one shown."""
        for entry in catalog.PIECES:
            if entry.id not in pieces:
                self.db.execute("INSERT OR REPLACE INTO catalog_asks(project,piece,declines,until,never) "
                                "VALUES(?,?,0,0,1)", (scope or self.scope, entry.id))
                self.db.execute("INSERT OR REPLACE INTO catalog_asks(project,piece,declines,until,never) "
                                "VALUES('',?,0,0,1)", (entry.id,))
        for piece in pieces:
            self.db.execute("DELETE FROM catalog_asks WHERE piece=?", (piece,))

    def started(self, scope, session="o1"):
        return (catalog.offer(self.db, scope, session) or {}).get("systemMessage", "")

    def test_work_folder_is_offered_at_a_start_in_the_home_folder_or_desktop(self):
        desktop = self.root / "Desktop"
        desktop.mkdir()
        scope = catalog.project(desktop)
        self.assertIn(catalog.LOOSE_FOLDER, catalog.signals(self.db, scope))
        self.assertIn(catalog.LOOSE_FOLDER, catalog.signals(self.db, catalog.project(self.root)))
        self.assertNotIn(catalog.LOOSE_FOLDER, catalog.signals(self.db, self.scope))
        self.only("work-folder", scope=scope)
        message = self.started(scope)
        self.assertIn("Turn on work-folder on this computer?", message)
        self.assertIn("This conversation started outside a work folder", message)
        self.assertIn("(Claude Code docs)", message)
        entry = catalog.ENTRIES["work-folder"]
        korean = texts.offer(entry, "ko", False, catalog.evidence(self.db, scope, entry, "ko"))
        self.assertIn("이 컴퓨터에서 '작업 폴더에서 시작하기' 기능을 켤까요?", korean)

    def test_work_folder_line_comes_once_a_day_and_never_in_a_work_folder(self):
        desktop = self.root / "Desktop"
        desktop.mkdir()
        scope = catalog.project(desktop)
        self.enable("work-folder")   # turned on in another folder: it holds for the computer
        self.assertIn("started outside a work folder", self.started(scope, "a"))
        self.assertNotIn("started outside a work folder", self.started(scope, "b"))
        with patch("time.time", return_value=time.time() + catalog.DAY):
            self.assertIn("started outside a work folder", self.started(scope, "c"))
        self.assertNotIn("started outside a work folder", self.started(self.scope, "d"))
        self.assertNotIn("work-folder", [e.id for e in catalog.eligible(self.db, scope, catalog.signals(self.db, scope),
                                                                         "claude")])

    def test_fresh_start_asks_for_an_example_then_suggests_a_new_conversation(self):
        self.prompt(CORRECTION)
        self.prompt(CORRECTION)
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.REPEAT_CORRECTIONS), 1)
        self.assertIn("Conversations here with two corrections in a row: 1.",
                      catalog.evidence(self.db, self.scope, catalog.ENTRIES["fresh-start"], "en"))
        self.enable("fresh-start")
        self.assertEqual(self.context(self.prompt(CORRECTION, "s2")), "")
        self.assertIn("ask for one concrete wrong item", self.context(self.prompt(CORRECTION, "s2")))
        third = self.context(self.prompt(CORRECTION, "s2"))
        self.assertIn("/clear followed by a short name", third)
        self.assertIn("/resume opens it again", third)
        self.assertEqual(self.context(self.prompt("좋아요, 이제 합계를 맞춰 줘", "s2")), "")

    def test_fresh_start_suggests_one_for_other_work_in_a_long_conversation(self):
        self.enable("fresh-start")
        for i in range(catalog.LONG_SESSION):
            self.assertEqual(self.context(self.prompt(f"{i}번 시트 정리해 줘", "s3")), "")
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.LONG_SESSIONS), 1)
        self.assertIn("This conversation is long (21 messages)", self.context(self.prompt("세금계산서 목록 만들어 줘", "s3")))
        self.assertEqual(self.context(self.prompt("고마워요", "s3")), "")   # not a request

    def test_fresh_start_stops_once_the_person_starts_new_conversations_themselves(self):
        self.enable("fresh-start")
        for _ in range(catalog.GRADUATED):
            catalog.session_started(self.db, {"source": "clear"})
        catalog.session_started(self.db, {"source": "startup"})
        self.prompt(CORRECTION, "s4")
        self.assertEqual(self.context(self.prompt(CORRECTION, "s4")), "")

    def test_wait_alerts_rest_on_slow_answers_and_come_when_the_owners_do(self):
        now = time.time()
        with patch("time.time", return_value=now):
            self.event("Stop", last_assistant_message="끝났어요.")
        with patch("time.time", return_value=now + catalog.SLOW_REPLY + 20):
            self.prompt("다음 파일도 해 줘")
        self.event("Stop", last_assistant_message="끝났어요.")
        self.prompt("고마워요")
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.SLOW_REPLIES), 1)
        self.assertEqual(self.sent, [])   # off until chosen
        self.enable("wait-alerts")
        self.event("Stop", last_assistant_message="끝났어요.")
        self.event("Stop", last_assistant_message="기다리는 중", background_tasks=[{"id": "b1"}])
        app.codex_catalog(self.db, {"session_id": "c1", "hook_event_name": "Stop", "cwd": self.scope,
                                    "last_assistant_message": "done"})
        with patch("sys.stdin") as stdin, patch.object(app.json, "load",
                                                      return_value={"session_id": "s1", "cwd": self.scope}):
            app.execute(argparse.Namespace(action="hook", event="permission", agent="claude"), self.db)
        self.assertEqual(self.sent, [
            (("Claude Code", "Claude finished and is waiting for you."), {"sound": True}),
            (("Claude Code", "Claude paused; it carries on when the background work is done."), {"sound": False}),
            (("Codex", "Claude finished and is waiting for you."), {"sound": True}),
            (("Claude Code", "Claude is waiting for your approval."), {"sound": True})])

    def test_codex_approval_notices_are_turned_on_once(self):
        codex = self.root / "codex-home"
        codex.mkdir()
        config = codex / "config.toml"
        with patch.dict(os.environ, CODEX_HOME=str(codex)):
            config.write_text('model = "gpt-5"\n', encoding="utf-8")
            self.assertEqual(notify.codex_approvals(), str(config))
            self.assertEqual(config.read_text(encoding="utf-8"),
                             'model = "gpt-5"\n\n[tui]\nnotifications = ["approval-requested"]\n')
            self.assertIsNone(notify.codex_approvals())
            config.write_text('[tui]\nalternate_screen = false\n[mcp]\nx = 1\n', encoding="utf-8")
            notify.codex_approvals()
            self.assertEqual(config.read_text(encoding="utf-8"),
                             '[tui]\nnotifications = ["approval-requested"]\nalternate_screen = false\n[mcp]\nx = 1\n')
            config.write_text('[tui]\nnotifications = true\n', encoding="utf-8")
            self.assertIsNone(notify.codex_approvals())
            kept = self.root / "dotfiles.toml"
            kept.write_text("", encoding="utf-8")
            config.unlink()
            config.symlink_to(kept)
            self.assertIsNone(notify.codex_approvals())
            self.assertEqual(kept.read_text(encoding="utf-8"), "")
            config.unlink()
            self.enable("wait-alerts")   # turning it on writes the notice
            self.assertIn("approval-requested", config.read_text(encoding="utf-8"))

    def test_routines_rest_on_month_end_work_in_three_conversations(self):
        for session in ("s1", "s2"):
            self.prompt(MONTH_END, session)
            self.prompt(MONTH_END, session)   # once a conversation
        self.assertNotIn(catalog.PERIOD_STEPS, catalog.signals(self.db, self.scope))
        self.prompt("12월 매출 정리하고 부가세 신고 양식에 맞춰 줘", "s3")
        self.assertIn(catalog.PERIOD_STEPS, catalog.signals(self.db, self.scope))
        entry = catalog.ENTRIES["routines"]
        self.assertIn("이 폴더에서 월이나 기간을 넣은 여러 단계 요청이 3개 대화에서 있었어요.",
                      catalog.evidence(self.db, self.scope, entry, "ko"))
        self.enable("routines")
        self.assertIn("write routines/NAME.md", self.context(self.prompt("이번 작업 루틴으로 저장해 줘", "s4")))
        (self.folder / "routines").mkdir()
        (self.folder / "routines" / "월말.md").write_text("1. 매출 정리\n", encoding="utf-8")
        hint = self.context(self.prompt("월말 루틴 해 줘", "s4"))
        self.assertIn("Routines in this folder: 월말.", hint)
        self.assertEqual(self.context(self.prompt("이 파일 열어 줘", "s4")), "")

    def test_conflicting_values_and_legacy_hashes_cannot_trigger_an_offer(self):
        for i in range(catalog.RULE_SESSIONS):
            self.db.execute("INSERT INTO catalog_rules VALUES(?,?,?,?,0)",
                            (self.scope, "old-vat", str(i), time.time()))
        for i, prompt in enumerate(("부가세 포함", "부가세 별도", "부가세 제외", "부가세 포함하지 마",
                                    "소수점 둘째 자리", "소수점 셋째 자리", "소수점 1자리",
                                    "YYYY-MM-DD", "YYYY/MM/DD", "YYYYMMDD")):
            self.prompt(prompt, f"session{i}")
        self.assertEqual(catalog.count_rules(self.db, self.scope), 0)
        self.prompt("소수점 두 자리로", "again")
        self.prompt("소수점 2자리로", "again2")
        self.assertEqual(catalog.count_rules(self.db, self.scope), 1)

    def test_standing_rules_count_one_rule_in_any_wording_and_keep_only_a_hash(self):
        for session, prompt in (("s1", "금액은 원 단위로 맞춰 줘"), ("s2", "원 단위로 해 줘"), ("s3", "앞으로는 원 단위로")):
            self.prompt(prompt, session)
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.REPEATED_RULES), 1)
        self.assertIn("The same standing instruction came up in 3 or more conversations here: 1.",
                      catalog.evidence(self.db, self.scope, catalog.ENTRIES["standing-rules"], "en"))
        self.assertNotIn("원 단위", "\n".join(self.db.iterdump()))
        self.enable("standing-rules")
        hint = self.context(self.prompt("원 단위로 맞춰 줘", "s4"))
        self.assertIn("given the instruction in this message in 4 conversations", hint)
        self.assertIn("CLAUDE.md in Claude Code, AGENTS.md in Codex", hint)
        self.assertEqual(self.context(self.prompt("원 단위로 맞춰 줘", "s4")), "")   # once a conversation

    def test_codex_gets_the_new_conversation_and_routine_hints(self):
        self.enable("fresh-start", "routines")

        def codex(prompt):
            event = {"session_id": "c2", "hook_event_name": "UserPromptSubmit", "cwd": self.scope, "prompt": prompt}
            return self.context(app.codex_catalog(self.db, event))

        codex(CORRECTION)
        self.assertIn("ask for one concrete wrong item", codex(CORRECTION))
        self.assertIn("write routines/NAME.md", codex("save this as a routine"))

    def test_every_new_piece_speaks_korean(self):
        for piece in ("work-folder", "fresh-start", "wait-alerts", "routines", "standing-rules"):
            self.assertIn(piece, texts.NAMES_KO)
            self.assertIn(piece, texts.PLAIN_KO)
            self.assertTrue(texts.reason(piece, "ko"))
            self.assertFalse(catalog.ENTRIES[piece].trial)
        self.assertEqual(texts.alert("finished", "ko"), "Claude가 답을 마쳤어요.")

    def test_a_codex_config_with_tui_written_another_way_is_never_broken(self):
        codex = self.root / "codex-home"
        codex.mkdir()
        config = codex / "config.toml"
        with patch.dict(os.environ, CODEX_HOME=str(codex)):
            config.write_text("tui = { alternate_screen = false }\n", encoding="utf-8")
            self.assertIsNone(notify.codex_approvals())
            self.assertEqual(config.read_text(encoding="utf-8"), "tui = { alternate_screen = false }\n")
            config.write_text("[ tui ]  # how the screen looks\nalternate_screen = false\n", encoding="utf-8")
            notify.codex_approvals()
            text = config.read_text(encoding="utf-8")
            self.assertEqual((text.count("tui"), text.count("notifications")), (1, 1))

    def test_a_piece_on_for_the_computer_answers_in_every_folder(self):
        other = self.root / "clients"
        other.mkdir()
        self.enable(catalog.ABOUT_ME)
        event = {"session_id": "s9", "hook_event_name": "UserPromptSubmit", "cwd": catalog.project(other),
                 "prompt": "내 역할 다시 적어 줘"}
        self.assertIn("Help the user tell you once", self.context(catalog.dispatch(self.db, event)))
