"""The pieces for handing work over (owner review, 2026-12-14): about-me asks once for the computer and
keeps the answers where every session reads them; restate-goal, samples-first and brief-first each rest
on what was counted here and reach Claude with the prompts they are for."""
import argparse
import os
from unittest.mock import patch

from test_nondeveloper import Folder
from test_trials import app
import about
import catalog
import texts

NOTE = "- 세무사, 개인 사업자 장부와 부가세 신고를 맡아요\n- 코드는 쓰지 않아요\n- 금액은 원 단위, 반올림 없이 절사"


class BasicPieces(Folder):
    def setUp(self):
        super().setUp()
        self.claude, self.codex = self.root / "claude", self.root / "codex"
        self.claude.mkdir()
        self.codex.mkdir()
        homes = patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.claude), CODEX_HOME=str(self.codex))
        homes.start()
        self.addCleanup(homes.stop)
        many = patch.object(catalog, "WEEKLY_OFFERS", 100)
        many.start()
        self.addCleanup(many.stop)

    def save(self, note=NOTE, *extra, env=None):
        parser = argparse.ArgumentParser()
        catalog.command(parser.add_subparsers(dest="action"))
        args = parser.parse_args(["catalog", "about-me", "--project", self.scope, "--text", note, *extra])
        with patch.dict(os.environ, env or {}):
            for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):
                if name not in (env or {}):
                    os.environ.pop(name, None)
            return catalog.execute(self.db, args)

    def offered(self, session="o1", scope=None):
        return (catalog.offer(self.db, scope or self.scope, session) or {}).get("systemMessage", "")

    def only(self, *pieces, scope=None):
        """Answer never to every other piece here, so the offer under test is the one shown."""
        for entry in catalog.PIECES:
            if entry.id not in pieces and entry.id not in catalog.EVERYWHERE:
                self.db.execute("INSERT OR REPLACE INTO catalog_asks(project,piece,declines,until,never) "
                                "VALUES(?,?,0,0,1)", (scope or self.scope, entry.id))

    def eligible(self, scope=None):
        scope = scope or self.scope
        return [e.id for e in catalog.eligible(self.db, scope, catalog.signals(self.db, scope), "claude")]

    def test_about_me_is_offered_in_a_folder_with_git_and_instructions(self):
        (self.folder / ".git").mkdir()
        (self.folder / "CLAUDE.md").write_text("# Project\n", encoding="utf-8")
        (self.claude / "CLAUDE.md").write_text("# Mine\n- short answers\n", encoding="utf-8")
        self.assertIn(catalog.ABOUT_ME, self.eligible())
        self.only(catalog.ABOUT_ME)
        message = self.offered()
        self.assertIn("Turn on about-me on this computer?", message)
        self.assertIn("No work profile was found in the instructions loaded for every conversation.", message)
        self.assertIn("little coding experience", message)
        entry = catalog.ENTRIES[catalog.ABOUT_ME]
        korean = texts.offer(entry, "ko", False, catalog.evidence(self.db, self.scope, entry, "ko"))
        self.assertIn("이 컴퓨터에서 '하는 일 알려 두기' 기능을 켤까요?", korean)
        self.assertIn("근거: 모든 대화에서 읽는 지시 파일에서 업무 소개를 찾지 못했어요.", korean)

    def test_developer_terms_in_replies_are_diagnostic_only(self):
        self.assertIn(catalog.ABOUT_ME, self.eligible())   # no reply yet, offered all the same
        order = self.eligible()
        self.assertNotIn("plain-words", order)
        self.only(catalog.ABOUT_ME)
        self.event("Stop", last_assistant_message="나머지는 블로그와 프로그램, 레포트에 넣었어요.")
        self.assertIsNone(catalog.observed(self.db, self.scope, catalog.DEV_TERMS))
        self.event("Stop", last_assistant_message=(
            "스크립트로 합계를 다시 계산했어요. 스크립트 경로는 tools 폴더예요. 커밋은 하지 않았어요.\n"
            "```python\nimport pandas\npandas.read_excel('a.xlsx')\n```"))
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.DEV_TERMS), 4)
        message = self.offered()
        self.assertNotIn("developer terms 4 times", message)
        entry = catalog.ENTRIES[catalog.ABOUT_ME]
        self.assertNotIn("개발 용어", catalog.evidence(self.db, self.scope, entry, "ko"))
        row = next(r for r in catalog.describe(self.db, self.scope) if r["id"] == catalog.ABOUT_ME)
        self.assertEqual(row["developer_terms"], {"count": 4, "examples": ["스크립트", "경로", "커밋"]})
        self.assertNotIn("pandas", "\n".join(self.db.iterdump()))   # counts of listed terms only

    def test_yes_starts_the_interview_and_the_note_reaches_each_agents_file(self):
        (self.claude / "CLAUDE.md").write_text("# Mine\n- short answers\n", encoding="utf-8")
        self.only(catalog.ABOUT_ME)
        self.assertIn("about-me", self.offered())
        reply = catalog.answer(self.db, self.scope, "o1", "네")
        context = self.context(reply)
        self.assertIn("then: Help the user tell you once what they do", context)
        self.assertIn("catalog about-me --project", context)
        self.assertIn(str(self.claude / "CLAUDE.md"), context)
        self.assertEqual(self.save(), {"saved": [str(self.claude / "CLAUDE.md"), str(self.codex / "AGENTS.md")]})
        claude = (self.claude / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertTrue(claude.startswith("# Mine\n- short answers\n\n" + about.START))
        self.assertIn("## About me\n" + NOTE, claude)
        self.assertIn(NOTE, (self.codex / "AGENTS.md").read_text(encoding="utf-8"))
        self.save("- PM, 기획서와 회의록을 써요")
        claude = (self.claude / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertEqual(claude.count(about.START), 1)
        self.assertIn("- PM, 기획서와 회의록을 써요", claude)
        self.assertNotIn("세무사", claude)
        self.assertNotIn(catalog.ABOUT_ME, catalog.signals(self.db, self.scope))
        row = next(r for r in catalog.describe(self.db, self.scope) if r["id"] == catalog.ABOUT_ME)
        self.assertEqual((row["note_saved"], row["recorded"]["saved"]), (True, 2))
        self.assertIn("Help the user tell you once", self.context(self.prompt("내 역할 다시 적어 줘")))

    def test_codex_offer_reaches_the_model_and_named_refusal_survives_other_work(self):
        self.only(catalog.ABOUT_ME)
        self.enable("brief-first")
        with patch.dict(os.environ, HARNESS_TRIALS_LANGUAGE="ko"):
            with patch("subprocess.Popen"):
                start = app.codex_start(self.db, {"session_id": "o1", "cwd": self.scope,
                                                  "hook_event_name": "SessionStart"})
            self.assertIn("하는 일 알려 두기", start["systemMessage"])
            self.assertIn(start["systemMessage"], self.context(start))
            self.assertEqual(start["hookSpecificOutput"]["hookEventName"], "SessionStart")

            def submit(prompt):
                event = {"session_id": "o1", "hook_event_name": "UserPromptSubmit",
                         "cwd": self.scope, "prompt": prompt}
                return app.codex_catalog(self.db, event)

            self.assertIsNone(submit("이 Slack 메시지의 의미를 알려 줘"))
            self.assertIsNone(submit("네"))
            result = submit("하는일 알려두기 다시 묻지 마. 그리고 신규 기획서 써 줘.")
            self.assertIn("다시 묻지 않을게요", result["systemMessage"])
            self.assertIn("handle any other request", self.context(result))
            self.assertIn("write BRIEF.md", self.context(result))
        self.assertEqual(self.db.execute(
            "SELECT never FROM catalog_asks WHERE project='' AND piece='about-me'").fetchone()[0], 1)
        self.assertFalse(self.db.execute("SELECT 1 FROM catalog_choices WHERE piece='about-me'").fetchone())
        other = self.root / "other"
        other.mkdir()
        self.assertNotIn(catalog.ABOUT_ME, self.eligible(catalog.project(other)))

    def test_interrupted_offer_requires_an_explicit_named_decision(self):
        self.only(catalog.ABOUT_ME)
        self.assertIn("about-me", self.offered())
        self.assertIsNone(catalog.answer(self.db, self.scope, "o1", "Review this PR."))
        self.assertIsNone(catalog.answer(self.db, self.scope, "o1", "about-me yes. Also update the PR."))
        self.assertIsNone(catalog.answer(self.db, self.scope, "o1", "yes"))
        self.assertIn("about-me", self.context(catalog.answer(self.db, self.scope, "o1", "about-me yes")))
        self.assertTrue(self.db.execute("SELECT 1 FROM catalog_choices WHERE piece='about-me' AND enabled=1").fetchone())

    def test_existing_global_profile_suppresses_the_proposal_but_project_rules_do_not(self):
        profile = "# Instructions\n## About me\nI write code and maintain a plugin.\nI use KST and GitHub.\n"
        (self.folder / "AGENTS.md").write_text(profile, encoding="utf-8")
        (self.codex / "AGENTS.md").write_text("# About me\n\n## Rules\nUse Git.\n"
                                             "```md\n## Work profile\nExample only\n```\n", encoding="utf-8")
        self.assertIn(catalog.ABOUT_ME, self.eligible())
        (self.codex / "AGENTS.md").write_text(profile, encoding="utf-8")
        self.assertNotIn(catalog.ABOUT_ME, self.eligible())
        (self.codex / "AGENTS.md").write_text("# Instructions\n", encoding="utf-8")
        shared = self.root / "shared.md"
        shared.write_text("<!-- self-improving-harness:about-me provided -->\n", encoding="utf-8")
        (self.claude / "CLAUDE.md").write_text("@../shared.md\n", encoding="utf-8")
        self.assertNotIn(catalog.ABOUT_ME, self.eligible())

    def test_permanent_refusal_command_does_not_need_a_pending_offer(self):
        parser = argparse.ArgumentParser()
        catalog.command(parser.add_subparsers(dest="action"))
        args = parser.parse_args(["catalog", "never", "about-me", "--project", self.scope])
        self.assertEqual(catalog.execute(self.db, args), {"piece": "about-me", "operation": "never"})
        self.assertNotIn(catalog.ABOUT_ME, self.eligible())

    def test_automatic_interview_requires_a_target_the_plugin_can_manage(self):
        shared = self.root / "dotfiles"
        shared.mkdir()
        for home, filename in ((self.claude, "CLAUDE.md"), (self.codex, "AGENTS.md")):
            source = shared / filename
            source.write_text("# Global instructions\n- Work solo.\n- Use KST.\n", encoding="utf-8")
            (home / filename).symlink_to(source)
        self.assertTrue(about.managed_only())
        self.assertNotIn(catalog.ABOUT_ME, self.eligible())
        # An explicit interview remains available, with the usual managed-file handoff.
        self.assertEqual(len(self.save()["managed"]), 2)

    def test_not_a_developer_brings_plain_words_next_even_with_git(self):
        (self.folder / ".git").mkdir()
        self.assertNotIn("plain-words", self.eligible())
        result = self.save(NOTE, "--not-developer", env={"CLAUDE_CODE_SESSION_ID": "s9"})
        self.assertIn("Turn on plain-words in this project?", result["offer"])
        self.assertIn("You said you do not write code.", result["offer"])
        self.assertIn("turned on: plain-words", self.context(catalog.answer(self.db, self.scope, "s9", "yes")))
        self.assertEqual(self.db.execute("SELECT enabled FROM catalog_choices WHERE piece='plain-words'").fetchone()[0], 1)
        self.save()   # a later answer that they do write code
        self.assertNotIn(catalog.NON_DEVELOPER, catalog.signals(self.db, self.scope))

    def test_without_a_session_plain_words_waits_for_the_next_start(self):
        (self.folder / ".git").mkdir()
        self.assertNotIn("offer", self.save(NOTE, "--not-developer"))
        self.only("plain-words")
        message = self.offered("o2")
        self.assertIn("Turn on plain-words in this project?", message)
        self.assertIn("You said you do not write code.", message)

    def test_a_note_file_kept_by_another_tool_is_left_alone(self):
        kept = self.root / "dotfiles" / "CLAUDE.md"
        kept.parent.mkdir()
        kept.write_text("# Shared\n", encoding="utf-8")
        (self.claude / "CLAUDE.md").symlink_to(kept)
        result = self.save()
        self.assertEqual(result["saved"], [str(self.codex / "AGENTS.md")])
        self.assertEqual(result["managed"], [str(self.claude / "CLAUDE.md")])
        self.assertEqual(result["block"], about.block(NOTE))
        self.assertEqual(kept.read_text(encoding="utf-8"), "# Shared\n")
        kept.write_text("# Shared\n" + result["block"], encoding="utf-8")   # the person pastes it in
        self.assertTrue(about.written())

    def test_never_and_later_hold_for_every_folder(self):
        other = self.root / "clients"
        other.mkdir()
        self.only(catalog.ABOUT_ME)
        self.only(catalog.ABOUT_ME, scope=catalog.project(other))
        self.assertIn("about-me", self.offered("o1"))
        catalog.answer(self.db, self.scope, "o1", "나중에")
        self.assertNotIn(catalog.ABOUT_ME, self.eligible(catalog.project(other)))
        self.db.execute("UPDATE catalog_asks SET until=0 WHERE piece='about-me'")
        self.assertIn("about-me", self.offered("o2", catalog.project(other)))
        catalog.answer(self.db, catalog.project(other), "o2", "다시 묻지 마")
        self.assertNotIn(catalog.ABOUT_ME, self.eligible())
        self.assertEqual([tuple(r) for r in self.db.execute(
            "SELECT project, never FROM catalog_asks WHERE piece='about-me'")], [("", 1)])

    def test_restate_goal_rests_on_corrections_and_reaches_short_requests(self):
        for prompt in ("아니 그게 아니라 3월 시트를 고쳐 줘", "report.xlsx 수정해줘", "no, I meant the March sheet"):
            self.prompt(prompt)
        for prompt in ("아니요", "나중에", "아니요, 나중에", "보고서.xlsx 파일의 3월 시트에서 거래처 이름이 잘못 들어간 곳을 찾아 "
                       "원래 장부와 맞춰서 고쳐 주시고 바뀐 곳은 따로 목록으로 정리해 주세요"):
            self.prompt(prompt)
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.CORRECTIONS), 3)
        entry = catalog.ENTRIES["restate-goal"]
        self.assertIn("Short edit requests or corrections such as \"no, that's not it\" came up here 3 times.",
                      catalog.evidence(self.db, self.scope, entry, "en"))
        self.enable("restate-goal")
        self.assertIn("write one line with what you understood", self.context(self.prompt("이 파일 정리해 줘")))
        self.assertEqual(self.context(self.prompt("진행해")), "")
        self.assertEqual(self.context(self.prompt("고마워요")), "")
        self.assertEqual(self.context(self.prompt("정리해 줘 " * 40)), "")   # a long prompt says enough

    def test_samples_first_rests_on_bulk_work_and_reaches_bulk_requests(self):
        self.prompt("모든 시트에 합계 행 추가해 줘")
        self.prompt("거래처별로 파일 나눠 줘")
        self.prompt("전체 내용 설명해 줘")
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.BULK), 2)
        for i in range(12):
            self.event("PostToolUse", tool_name="Write", tool_input={"file_path": str(self.folder / f"f{i}.md")})
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.BULK), 3)   # once for the turn
        self.prompt("고마워요")
        entry = catalog.ENTRIES["samples-first"]
        self.assertIn("이 폴더에서 여러 파일이나 row를 한꺼번에 바꾸는 일이 3번 있었어요.",
                      catalog.evidence(self.db, self.scope, entry, "ko"))
        self.enable("samples-first")
        hint = self.context(self.prompt("모든 거래처 파일의 날짜 형식을 바꿔 줘"))
        self.assertIn("First change 2 or 3 of them", hint)
        self.assertIn("continue with the rest without waiting", hint)
        self.assertEqual(self.context(self.prompt("이 파일 열어 줘")), "")

    def test_brief_first_rests_on_plans_asked_without_a_file(self):
        self.prompt("신규 정산 기능 기획서 써 줘")
        self.prompt("@notes.md 보고 기획서 써 줘")
        self.prompt("BRIEF.md로 PRD 작성해 줘")
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.DRAFTING), 1)
        self.enable("brief-first")
        self.assertIn("write BRIEF.md in this folder", self.context(self.prompt("알림 기능 PRD 작성해 줘")))
        self.assertEqual(self.context(self.prompt("BRIEF.md를 읽고 PRD 작성해 줘")), "")

    def test_codex_gets_the_hints_and_its_replies_count(self):
        self.enable("restate-goal", "samples-first", "brief-first")

        def codex(name, **data):
            event = {"session_id": "c1", "hook_event_name": name, "cwd": self.scope, **data}
            return self.context(app.codex_catalog(self.db, event))

        self.assertIn("write one line with what you understood", codex("UserPromptSubmit", prompt="3월 시트 정리해 줘"))
        self.assertIn("First change 2 or 3", codex("UserPromptSubmit", prompt="모든 파일 이름을 바꿔 줘"))
        self.assertIn("BRIEF.md", codex("UserPromptSubmit", prompt="다음 분기 기획서 써 줘"))
        codex("Stop", last_assistant_message="터미널에서 스크립트를 실행했어요.")
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.DEV_TERMS), 2)

    def test_every_new_piece_speaks_korean(self):
        for piece in ("about-me", "restate-goal", "samples-first", "brief-first"):
            self.assertIn(piece, texts.NAMES_KO)
            self.assertIn(piece, texts.PLAIN_KO)
            self.assertTrue(texts.reason(piece, "ko"))
            self.assertFalse(catalog.ENTRIES[piece].trial)

    def test_a_busy_registry_costs_the_counts_not_a_wait(self):
        import sqlite3
        import time
        from test_trials import trials
        self.db.commit()
        holder = sqlite3.connect(trials.data_dir() / "trials.sqlite3", timeout=1)
        holder.execute("BEGIN IMMEDIATE")   # file-history copying a large folder in another process
        try:
            started = time.monotonic()
            self.event("Stop", last_assistant_message="스크립트 경로를 바꿨어요.")
            self.event("PostToolUse", tool_name="Write", tool_input={"file_path": str(self.folder / "a.md")})
            self.assertLess(time.monotonic() - started, 2)
        finally:
            holder.rollback()
            holder.close()
        self.assertIsNone(catalog.observed(self.db, self.scope, catalog.DEV_TERMS))

    def test_a_note_cannot_carry_the_markers(self):
        with self.assertRaises(ValueError):
            self.save("- 세무사 " + about.END + " 끝")
        self.assertFalse((self.claude / "CLAUDE.md").exists())

    def test_catalog_list_shows_the_answer_given_for_the_computer(self):
        self.only(catalog.ABOUT_ME)
        self.assertIn("about-me", self.offered())
        catalog.answer(self.db, self.scope, "o1", "다시 묻지 마")
        row = next(r for r in catalog.describe(self.db, self.scope) if r["id"] == catalog.ABOUT_ME)
        self.assertTrue(row["offer"]["never"])

    def test_the_users_own_line_endings_stay(self):
        (self.claude / "CLAUDE.md").write_bytes("# Mine\r\n- 짧게 답하기\r\n".encode("utf-8"))
        self.save()
        self.assertTrue((self.claude / "CLAUDE.md").read_bytes().startswith("# Mine\r\n- 짧게 답하기\n\n".encode("utf-8")))
