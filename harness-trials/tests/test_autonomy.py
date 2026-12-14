"""Working without permission prompts, drafts from given files, and tips (the owner's "진행해",
2026-12-14 16:29): autonomy writes both agents' settings and puts them back, its protections work in
every folder, fill-gaps keeps a draft to its files, and a tip comes once at the moment it helps."""
import json
import os
import subprocess
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_nondeveloper import Folder
import autonomy
import catalog
import tips

try:
    import tomllib
except ImportError:   # Python before 3.11
    tomllib = None

CODEX = """model = "gpt-6"
approval_policy = "on-request"

[tui]
notifications = ["approval-requested"]
"""


class Agents(Folder):
    def setUp(self):
        super().setUp()
        self.claude_home = self.root / "claude-home"
        self.codex_home = self.root / "codex-home"
        self.claude_home.mkdir()
        self.codex_home.mkdir()
        env = patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.claude_home), CODEX_HOME=str(self.codex_home))
        env.start()
        self.addCleanup(env.stop)
        self.settings = self.claude_home / "settings.json"
        self.config = self.codex_home / "config.toml"

    def claude(self):
        return json.loads(self.settings.read_text(encoding="utf-8"))


class Settings(Agents):
    def test_turn_on_writes_both_agents_and_turn_off_puts_back_what_it_replaced(self):
        self.settings.write_text(json.dumps({"model": "opus", "permissions": {"allow": ["Read"]}}), encoding="utf-8")
        self.config.write_text(CODEX, encoding="utf-8")
        done, previous = autonomy.turn_on()
        self.assertEqual(done, {"claude": "set", "codex": "set"})
        data = self.claude()
        self.assertEqual(data["permissions"], {"allow": ["Read"], "defaultMode": "bypassPermissions"})
        self.assertIs(data["skipDangerousModePermissionPrompt"], True)
        self.assertEqual(data["model"], "opus")
        text = self.config.read_text(encoding="utf-8")
        self.assertLess(text.index('sandbox_mode = "danger-full-access"'), text.index("[tui]"))   # top level
        if tomllib:
            codex = tomllib.loads(text)
            self.assertEqual((codex["approval_policy"], codex["sandbox_mode"]), ("never", "danger-full-access"))
            self.assertEqual(codex["tui"], {"notifications": ["approval-requested"]})
        autonomy.turn_off(json.loads(json.dumps(previous)))   # kept as JSON in between
        self.assertEqual(self.claude(), {"model": "opus", "permissions": {"allow": ["Read"]}})
        self.assertEqual(self.config.read_text(encoding="utf-8"), CODEX)

    def test_a_value_the_person_changed_since_is_kept(self):
        done, previous = autonomy.turn_on()   # no files yet: both are created
        self.assertEqual(done, {"claude": "set", "codex": "set"})
        data = self.claude()
        data["permissions"]["defaultMode"] = "acceptEdits"
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        autonomy.turn_off(previous)
        self.assertEqual(self.claude()["permissions"]["defaultMode"], "acceptEdits")
        self.assertEqual(self.config.read_text(encoding="utf-8"), "")

    def test_files_it_must_not_or_cannot_change(self):
        real = self.root / "dotfiles-settings.json"
        real.write_text("{}", encoding="utf-8")
        self.settings.symlink_to(real)
        self.config.write_text('default_permissions = ":workspace"\n', encoding="utf-8")
        done, _ = autonomy.turn_on()
        self.assertEqual(done, {"claude": "managed", "codex": "profile"})
        self.assertEqual(real.read_text(encoding="utf-8"), "{}")
        self.assertEqual(self.config.read_text(encoding="utf-8"), 'default_permissions = ":workspace"\n')
        self.settings.unlink()
        self.settings.write_text("{not json", encoding="utf-8")
        self.assertEqual(autonomy.turn_on()[0]["claude"], "unreadable")

    def test_one_file_failing_keeps_the_other_files_values(self):
        self.settings.write_text("", encoding="utf-8")   # empty: no settings yet
        with patch.object(autonomy, "_codex_on", side_effect=PermissionError("config.toml")):
            done, previous = autonomy.turn_on()
        self.assertEqual(done, {"claude": "set", "codex": "unwritable"})
        autonomy.turn_off(previous)
        self.assertEqual(self.claude(), {})

    def test_codex_keeps_its_sandbox_where_the_plugin_does_not_run_in_it(self):
        self.config.write_text(CODEX, encoding="utf-8")
        with patch.object(autonomy, "codex_runs_plugin", return_value=False):
            self.assertEqual(autonomy.turn_on()[0]["codex"], "windows")
        self.assertEqual(self.config.read_text(encoding="utf-8"), CODEX)
        self.config.unlink()
        self.codex_home.rmdir()
        self.assertEqual(autonomy.turn_on()[0]["codex"], "absent")


class Offer(Agents):
    def waits(self, count):
        now = time.time()
        for i in range(count):
            self.db.execute("INSERT INTO prompts(instant) VALUES(?)", (now - i,))

    def test_offered_on_permission_waits_and_a_yes_writes_the_settings(self):
        entry = catalog.ENTRIES[catalog.AUTONOMY]
        self.waits(catalog.AUTONOMY_WAITS - 1)
        self.assertNotIn(entry, catalog.eligible(self.db, self.scope, catalog.signals(self.db, self.scope), "claude"))
        self.waits(1)
        matches = catalog.signals(self.db, self.scope)
        self.assertIn(entry, catalog.eligible(self.db, self.scope, matches, "claude"))
        offer = catalog._make_offer(self.db, self.scope, "s1", "en", entry, matches)
        self.assertIn("Claude stopped 5 times to wait for your permission", offer)
        result = catalog.answer(self.db, self.scope, "s1", "yes")
        self.assertIn("from the next time they open Claude Code and Codex", self.context(result))
        self.assertEqual(self.claude()["permissions"]["defaultMode"], "bypassPermissions")
        catalog.configure(self.db, self.scope, catalog.AUTONOMY, False)
        self.assertNotIn("permissions", self.claude())

    def test_a_file_left_alone_is_named_with_why(self):
        real = self.root / "dotfiles-settings.json"
        real.write_text("{}", encoding="utf-8")
        self.settings.symlink_to(real)
        catalog.configure(self.db, self.scope, catalog.AUTONOMY, True)
        note = catalog.autonomy_note(self.db)
        self.assertIn(str(self.settings), note)
        self.assertIn("another tool keeps it", note)
        self.assertIn("next time they open Codex,", note)   # only the file it changed is promised
        self.assertNotIn("Claude Code", note)


class Guards(Agents):
    def test_protections_work_in_every_folder_while_it_is_on(self):
        other = self.root / "other"
        other.mkdir()
        rm = {"session_id": "s2", "hook_event_name": "PreToolUse", "cwd": str(other), "tool_name": "Bash",
              "tool_input": {"command": "rm -rf drafts"}}
        self.assertIsNone(self.denial(catalog.dispatch(self.db, rm)))
        catalog.configure(self.db, self.scope, catalog.AUTONOMY, True)
        self.assertIsNotNone(self.denial(catalog.dispatch(self.db, rm)))
        self.assertEqual(catalog.guards(str(other)), {"dangerous-command", "send-guard", "file-history"})
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        self.assertEqual(catalog.guards(str(repo)), {"dangerous-command", "send-guard"})   # Git keeps its history
        home = str(Path.home().resolve())
        self.assertIn("file-history", catalog.guards(home))   # edit by edit there
        self.assertFalse(catalog.first_copy_due(self.db, home))   # no whole copy of the home folder
        self.assertTrue(catalog.first_copy_due(self.db, str(other)))
        self.db.execute("INSERT INTO history_seen VALUES(?,?,?,?,?)", (str(other), "a.csv", 1, 1, "x"))
        self.assertFalse(catalog.first_copy_due(self.db, str(other)))
        large = self.root / "large"
        large.mkdir()
        self.db.execute("INSERT INTO history_targets VALUES(?,?)", (str(large), time.time() + 3600))
        self.assertFalse(catalog.first_copy_due(self.db, str(large)))   # copied edit by edit: no scan
        catalog.configure(self.db, self.scope, catalog.AUTONOMY, False)
        self.assertIsNone(self.denial(catalog.dispatch(self.db, rm)))


class FillGaps(Folder):
    def test_a_draft_from_named_files_gets_the_instruction(self):
        self.assertTrue(catalog.source_draft("회의메모.docx 보고 회의록 정리해 줘"))
        self.assertFalse(catalog.source_draft("회의록 정리해 줘"))   # no file: brief-first's moment
        self.prompt("회의메모.docx 보고 회의록 정리해 줘")
        self.assertEqual(catalog.observed(self.db, self.scope, catalog.SOURCE_DRAFTS), 1)
        self.enable("fill-gaps")
        context = self.context(self.prompt("@견적.xlsx 로 제안서 초안 써 줘"))
        self.assertIn("[확인 필요]", context)
        self.assertIn("take every fact from them", context)
        self.assertNotIn("take every fact from them", self.context(self.prompt("오늘 일정 알려 줘")))


class Tips(Folder):
    def test_a_tip_comes_once_a_conversation_and_goes_with_plain_words(self):
        # plain-words is a trial that leaves some conversations out at random; tips go with it there too.
        every = patch.object(catalog, "held_out", return_value=False)
        every.start()
        self.addCleanup(every.stop)
        self.enable("plain-words")
        self.assertIn("claude --continue", self.context(self.prompt("아까 하던 거 이어서 해 줘")))
        self.assertNotIn("claude --continue", self.context(self.prompt("어제 하던 거 이어서 하자")))
        self.assertIn("claude --continue", self.context(self.prompt("아까 하던 거 이어서 해 줘", sid="s2")))
        catalog.configure(self.db, self.scope, "plain-words", False)
        self.assertNotIn("claude --continue", self.context(self.prompt("아까 하던 거 이어서 해 줘", sid="s3")))

    def test_each_agent_and_mode_gets_its_own_line(self):
        plan = "바꾸기 전에 계획부터 보여 줘"
        self.assertIn("Shift+Tab", dict(tips.matching(plan, "claude"))["plan"])
        self.assertIn("plan mode alone does not hold a change back", dict(tips.matching(plan, "claude", True))["plan"])
        self.assertIn("/plan", dict(tips.matching(plan, "codex"))["plan"])
        self.assertIn("/resume reopens", dict(tips.matching("아까 하던 거 이어서 해 줘", "codex"))["resume"])
        self.assertIn("memories", dict(tips.matching("이거 기억해 둬", "codex")))
        self.assertNotIn("memories", dict(tips.matching("이거 기억해 둬", "claude")))
        self.assertIn("attach", dict(tips.matching("매출.xlsx 합계 봐 줘", "claude")))
        self.assertNotIn("attach", dict(tips.matching("@매출.xlsx 합계 봐 줘", "claude")))
        with patch.object(tips, "sys", SimpleNamespace(platform="win32")):
            self.assertIn("Alt+V", dict(tips.matching("화면에 오류 창이 떠요", "claude"))["paste"])
            self.assertNotIn("windows", dict(tips.matching("창 여러 개 띄워서 해", "claude")))
        with patch.object(tips, "sys", SimpleNamespace(platform="darwin")):
            self.assertIn(tips.TERMINAL, dict(tips.matching("창 여러 개 띄워서 해", "claude"))["windows"])


if __name__ == "__main__":
    unittest.main()
