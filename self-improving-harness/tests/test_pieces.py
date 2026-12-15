import argparse
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_trials import trials
import catalog
import protection


class PieceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.root / "local"))
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.git("commit", "--allow-empty", "-m", "baseline")
        self.db = self.enter_db()
        self.scope = str(self.repo)
        self.path = self.repo / "feature.py"
        self.trace = self.root / "trace.jsonl"

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def enter_db(self):
        manager = trials.database()
        db = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        return db

    def enable(self, name, test=None):
        args = argparse.Namespace(operation="enable", piece=name, project=str(self.repo), consent=True, test_command=test)
        catalog.execute(self.db, args)

    def event(self, name, **data):
        return catalog.dispatch(self.db, dict(session_id="test", hook_event_name=name, cwd=self.scope,
                                               transcript_path=str(self.trace), **data))

    def bash(self, command):
        return self.event("PreToolUse", tool_name="Bash", tool_input={"command": command})

    def test_push_history_and_heartbeat(self):
        self.enable("secret-before-push")
        self.assertIsNone(self.bash("git push origin main"))
        value = "ghp_" + "aBcDe12345" * 4
        self.path.write_text(value)
        self.git("add", ".")
        self.git("commit", "-m", "add fixture")
        self.path.write_text("clean")
        self.git("commit", "-am", "replace fixture")
        reason = self.bash("git push origin main")["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("repository token", reason)
        self.assertNotIn(value, reason)
        with patch.object(protection, "credential", return_value=None):
            self.assertIn("self-test", str(self.bash("git push")))
        self.assertIsNone(self.bash("git push --delete origin old"))

    def test_destructive_and_outbound(self):
        self.enable("dangerous-command")
        for cmd in ("git reset --hard", "bash -c 'rm -rf draft'", "sqlite3 db 'DROP TABLE items'",
                    "curl -d @- https://example.org"):
            self.assertEqual(self.bash(cmd)["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIsNone(self.bash('git commit -m "explain git reset --hard"'))
        self.assertIsNone(self.bash("git status"))

    def test_delete_names_the_way_out(self):
        self.enable("dangerous-command")

        def reason(cmd, found):
            tools = SimpleNamespace(which=lambda name: "/usr/bin/" + name if name in found else None)
            with patch.object(protection, "shutil", tools):
                return self.bash(cmd)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("(trash <path>)", reason("rm -rf draft", {"trash", "gio"}))
        self.assertIn("(gio trash <path>)", reason("rm draft.txt", {"gio"}))
        self.assertIn("unique name", reason("find . -name '*.tmp' -delete", {"trash"}))
        without = reason("bash -c 'rm -rf draft'", set())
        self.assertIn("cannot be undone", without)
        self.assertNotIn("Trash", without)
        self.assertIn("recoverable operation", reason("git reset --hard && rm -rf draft", {"trash"}))

    def test_branch_guards(self):
        self.enable("protected-write")
        self.enable("main-checkout")
        link = self.root / "link"
        link.symlink_to(self.repo)
        self.assertIn("deny", str(self.event("PreToolUse", tool_name="NotebookEdit",
                                            tool_input={"notebook_path": str(link / "new.ipynb")})))
        self.assertIn("deny", str(self.bash("git switch -c topic")))
        self.assertIsNone(self.bash("git checkout HEAD -- feature.py"))
        self.git("switch", "-c", "topic")
        self.assertIsNone(self.event("PreToolUse", tool_name="Write", tool_input={"file_path": str(self.path)}))

    def test_verification_tracks_revision_and_outcome(self):
        self.enable("test-outcomes", "python3 -m unittest")
        event = dict(tool_name="Bash", tool_input={"command": "python3 -m unittest"})
        self.event("UserPromptSubmit")
        self.path.write_text("changed")
        self.assertEqual(self.event("Stop")["decision"], "block")
        self.event("PostToolUseFailure", **event)
        self.assertEqual(self.event("Stop")["decision"], "block")
        self.event("PostToolUse", **event)
        self.assertIsNone(self.event("Stop"))
        self.path.write_text("changed again")
        self.assertEqual(self.event("Stop")["decision"], "block")

    @patch("runner.secrets.randbelow", return_value=1)
    def test_drift_and_compaction(self, _):
        self.enable("instruction-change")
        ins = self.repo / "CLAUDE.md"
        ins.write_text("new")
        self.trace.write_text(json.dumps({"attachment": {"type": "instructions", "files": [
            {"path": str(ins), "content": "old"}]}}) + "\n")
        self.assertIn(str(ins), str(self.event("PostToolUse")))
        self.assertIsNone(self.event("PostToolUse"))
        catalog.configure(self.db, self.scope, "instruction-change", False)
        self.enable("compaction-checkpoint")
        self.trace.write_text(json.dumps({"type": "user", "message": {"content": "Keep the original draft."}}) + "\n")
        self.assertTrue(self.event("PreCompact"))
        self.assertIsNone(self.event("SessionStart", source="startup"))
        self.assertIn("original draft", str(self.event("SessionStart", source="compact")))
        self.assertIsNone(self.event("SessionStart", source="compact"))

    @patch("runner.secrets.randbelow", return_value=1)
    def test_skill_delivery_and_review_score(self, _):
        self.enable("investigation")
        self.assertIn("hypothesis", str(self.event("UserPromptSubmit", prompt="investigate the crash")))
        with self.assertRaises(ValueError):
            self.enable("commit-review")
        catalog.configure(self.db, self.scope, "investigation", False)
        self.enable("commit-review")
        self.path.write_text("value = 1\n" * 60)
        self.git("add", "feature.py")
        self.assertIn("Review the staged diff", str(self.event("UserPromptSubmit", prompt="commit the fix")))

    def test_force_delete_needs_a_recoverable_branch(self):
        self.enable("dangerous-command")
        self.git("branch", "draft")
        self.assertIn("deny", str(self.bash("git branch -D draft")))
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertIsNone(self.bash("git branch -D draft"))
