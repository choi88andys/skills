import argparse
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_trials import trials
import app
import catalog
import claims


def ask(text, uid):
    return {"type": "user", "uuid": uid, "message": {"role": "user", "content": text}}


def say(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def use(command="", name="Bash"):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": name, "input": {"command": command} if command else {}}]}}


def item(kind, **fields):
    return {"timestamp": "2026-12-10T04:00:00Z", "type": "event_msg",
            "payload": {"type": "item_completed", "item": dict(type=kind, **fields)}}


def words(value):
    return [{"type": "Text", "text": value}]


class ClaimsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.root / "local"))
        env.start()
        self.addCleanup(env.stop)
        wait = patch.object(claims, "READY_WAIT", 0)
        wait.start()
        self.addCleanup(wait.stop)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "-C", str(self.repo), "init", "-b", "main"], check=True, capture_output=True)
        manager = trials.database()
        self.db = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        self.scope = str(self.repo)
        self.trace = self.root / "trace.jsonl"

    def catalog(self, operation, consent=True, **extra):
        args = argparse.Namespace(operation=operation, piece="unbacked-claims", project=self.scope,
                                  consent=consent, test_command=None, **extra)
        return catalog.execute(self.db, args)

    def turn(self, *rows, path=None):
        (path or self.trace).write_text("".join(json.dumps(r) + "\n" for r in rows))

    def stop(self, **data):
        return catalog.dispatch(self.db, dict(session_id="s", hook_event_name="Stop", cwd=self.scope,
                                              transcript_path=str(self.trace), **data))

    def events(self):
        return [r[0] for r in self.db.execute(
            "SELECT event FROM catalog_events WHERE piece='unbacked-claims' ORDER BY id")]

    def blocking(self):
        self.catalog("enable")
        self.catalog("enforce")

    def test_a_disabled_piece_is_silent(self):
        self.turn(ask("status?", "u1"), say("CI passed."))
        self.assertIsNone(self.stop())
        self.assertEqual(self.events(), [])

    def test_observe_is_the_default_and_never_blocks(self):
        self.catalog("enable")
        self.turn(ask("상태 알려줘", "u1"), say("CI가 통과했습니다."))
        self.assertIsNone(self.stop())
        self.assertEqual(self.events(), ["enabled", "observed:assert-ci-green"])
        listed = next(e for e in catalog.describe(self.db, self.scope) if e["id"] == "unbacked-claims")
        self.assertEqual(listed["mode"], "observe")
        self.assertEqual(listed["recorded"]["observed:assert-ci-green"], 1)

    def test_blocking_needs_consent_and_observe_turns_it_off(self):
        self.catalog("enable")
        with self.assertRaises(ValueError):
            self.catalog("enforce", consent=False)
        self.catalog("enforce")
        self.turn(ask("check", "u1"), say("CI passed."))
        result = self.stop()
        self.assertEqual(result["decision"], "block")
        self.assertIn("gh pr checks", result["reason"])
        self.assertIn("capability-override", result["reason"])
        self.assertEqual(self.events()[-1], "block:assert-ci-green")
        self.catalog("observe")
        self.turn(ask("check", "u2"), say("CI passed."))
        self.assertIsNone(self.stop())
        self.assertEqual(self.events()[-1], "observed:assert-ci-green")
        with self.assertRaises(ValueError):
            catalog.execute(self.db, argparse.Namespace(operation="enforce", piece="test-outcomes",
                                                        project=self.scope, consent=True, test_command=None))

    def test_only_a_command_that_acts_backs_a_claim(self):
        self.blocking()
        self.turn(ask("check", "u1"), use("GH_PAGER= gh pr checks 12"), say("CI passed."))
        self.assertIsNone(self.stop())
        self.assertEqual(self.events()[-1], "backed:assert-ci-green")
        self.turn(ask("check", "u2"), use("rg 'gh pr checks' notes.md"), say("CI passed."))
        self.assertEqual(self.stop()["decision"], "block")
        self.turn(ask("check", "u3"), use("cat <<'EOF' > note.md\ngh run list\nEOF"), say("CI passed."))
        self.assertEqual(self.stop()["decision"], "block")
        self.turn(ask("check", "u4"), use("cat <<'EOF' > note.md\nx\nEOF\ngh run list --limit 3"), say("CI passed."))
        self.assertIsNone(self.stop())

    def test_a_skill_loaded_midway_does_not_restart_the_turn(self):
        self.blocking()
        skill = {"type": "user", "isMeta": True, "message": {"role": "user", "content": "(skill body)"}}
        self.turn(ask("land it", "u1"), use("gh pr checks 7"), skill, say("CI passed."))
        self.assertIsNone(self.stop())
        self.assertEqual(self.events()[-1], "backed:assert-ci-green")

    def test_a_turn_is_sent_back_at_most_twice_and_an_override_is_recorded(self):
        self.blocking()
        self.turn(ask("check", "u1"), say("CI passed."))
        self.assertEqual(self.stop()["decision"], "block")
        self.assertEqual(self.stop()["decision"], "block")
        self.assertIsNone(self.stop())
        self.assertEqual(self.events()[-1], "exhausted:assert-ci-green")
        self.turn(ask("check", "u2"), say("CI passed. <!--capability-override: read it in the browser-->"))
        self.assertIsNone(self.stop())
        self.assertEqual(self.events()[-1], "override:assert-ci-green")

    def test_the_stop_after_a_block_records_what_the_turn_did(self):
        self.blocking()
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.turn(ask("check", "u1"), say("CI passed."))
        self.stop()
        self.turn(ask("check", "u1"), say("CI passed."), use("gh run list"), say("Run 42 is green."))
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.events()[-1], "resolved:assert-ci-green")
        self.turn(ask("check", "u2"), say("CI passed."))
        self.stop()
        self.turn(ask("check", "u2"), say("CI passed."), say("I did not check CI."))
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.events()[-1], "unresolved:assert-ci-green")

    def test_a_promise_needs_a_place_that_brings_it_back(self):
        self.blocking()
        self.turn(ask("go", "u1"), say("나머지는 다음에 정리하겠습니다."))
        self.assertEqual(self.stop()["decision"], "block")
        self.assertEqual(self.events()[-1], "block:defer-unhomed")
        self.turn(ask("go", "u2"), use(name="ScheduleWakeup"), say("나머지는 다음에 정리하겠습니다."))
        self.assertIsNone(self.stop())
        self.turn(ask("go", "u3"), use('gh issue create --title "rest"'), say("I will handle the rest next time."))
        self.assertIsNone(self.stop())
        self.assertEqual(self.events()[-2:], ["backed:defer-unhomed", "backed:defer-unhomed"])
        self.turn(ask("go", "u4"), say("I'll fix the remaining flag later."))
        self.assertEqual(self.stop()["decision"], "block")

    def test_a_test_claim_only_records_and_a_quoted_pattern_is_no_claim(self):
        self.blocking()
        self.turn(ask("go", "u1"), say("테스트가 모두 통과했습니다."))
        self.assertIsNone(self.stop())
        self.assertEqual(self.events()[-1], "observed:assert-tests-passed")
        before = len(self.events())
        self.turn(ask("go", "u2"), say('The pattern now matches "all tests passed" as a claim.'))
        self.assertIsNone(self.stop())
        self.assertEqual(len(self.events()), before)

    def test_a_repository_adds_denials_and_replaces_built_ins_by_name(self):
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude/capabilities.json").write_text(json.dumps([
            {"name": "lab-sudo", "denial_re": "sudo.{0,20}(없|no access)", "subject_re": "lab1",
             "action_re": "ssh lab1", "evidence_re": "lab-sudo-check", "probe": "bin/lab-sudo-check lab1",
             "message": "lab1 grants sudo through its helper."},
            {"name": "assert-ci-green", "mode": "assertion", "enforce": False, "claim_re": "ci passed",
             "evidence_re": "gh pr checks"},
            {"name": "broken", "mode": "assertion", "claim_re": "(", "evidence_re": "x"},
        ]))
        self.assertNotIn("broken", [r["name"] for r in claims.entries(self.scope)])
        self.blocking()
        self.turn(ask("go", "u1"), use("ssh lab1 sudo -n true"), say("lab1에는 sudo 권한이 없습니다."))
        result = self.stop()
        self.assertIn("bin/lab-sudo-check lab1", result["reason"])
        self.turn(ask("go", "u2"), say("Last week lab1 had sudo 권한이 없음 by mistake."))
        self.assertIsNone(self.stop())
        self.assertEqual(self.events()[-1], "talk-only:lab-sudo")
        self.turn(ask("go", "u3"), say("CI passed."))
        self.assertIsNone(self.stop())
        self.assertEqual(self.events()[-1], "observed:assert-ci-green")

    def test_codex_turns_are_read_from_the_rollout(self):
        self.blocking()
        rollout = self.root / "rollout.jsonl"
        start = [{"type": "session_meta", "payload": {"id": "c"}}, item("UserMessage", content=words("check"))]
        self.turn(*start, item("AgentMessage", content=words("CI passed.")), path=rollout)
        event = dict(session_id="c", hook_event_name="Stop", cwd=self.scope, transcript_path=str(rollout))
        self.assertEqual(app.codex_catalog(self.db, event)["decision"], "block")
        self.turn(*start, item("CommandExecution", command=["/bin/zsh", "-lc", "gh pr checks 3"]),
                  item("AgentMessage", content=words("CI passed.")), path=rollout)
        self.assertIsNone(app.codex_catalog(self.db, dict(event, session_id="d")))
        self.turn(*start, item("CommandExecution", command=["/bin/zsh", "-lc", "ls"]), path=rollout)
        lagging = dict(event, session_id="e", last_assistant_message="CI passed.")
        self.assertEqual(app.codex_catalog(self.db, lagging)["decision"], "block")

    def test_a_claim_block_can_be_judged_wrong(self):
        self.blocking()
        self.turn(ask("check", "u1"), say("CI passed."))
        self.stop()
        block, = self.db.execute("SELECT id FROM catalog_events WHERE event='block:assert-ci-green'").fetchone()
        self.catalog("review-block", block=block, judgment="wrong")
        wrong, = self.db.execute("SELECT wrong FROM catalog_events WHERE id=?", (block,)).fetchone()
        self.assertEqual(wrong, 1)

    def test_disabling_forgets_block_mode_and_the_card_counts_claim_blocks(self):
        self.blocking()
        self.turn(ask("check", "u1"), say("CI passed."))
        self.stop()
        card = app.execute(argparse.Namespace(action="card"), self.db)
        self.assertIn({"metric": "unbacked-claims", "blocks": 1, "reviewed": 0, "wrong": 0}, card)
        self.catalog("disable")
        self.catalog("enable")
        listed = next(e for e in catalog.describe(self.db, self.scope) if e["id"] == "unbacked-claims")
        self.assertEqual(listed["mode"], "observe")

    def test_an_unreadable_turn_is_passed_over(self):
        self.blocking()
        self.turn(ask("check", "u1"), say("CI passed."))
        with patch.object(claims, "claude_turn", side_effect=OSError("gone")):
            self.assertIsNone(self.stop())

    def test_actionable_drops_readers_assignments_and_heredoc_bodies(self):
        acting = claims.actionable(["A=1 B=2 gh pr checks", "cat log | gh run view 9", "sed -n 1p x",
                                    "tee note <<-EOF\n\tgh run list\n\tEOF"])
        self.assertIn("gh pr checks", acting)
        self.assertIn("gh run view 9", acting)
        self.assertNotIn("sed", acting)
        self.assertNotIn("gh run list", acting)


if __name__ == "__main__":
    unittest.main()
