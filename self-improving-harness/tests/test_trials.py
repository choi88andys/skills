import argparse
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
# The words people read follow their language; the tests read English unless a test asks otherwise.
os.environ["HARNESS_TRIALS_LANGUAGE"] = "en"
# No test reads this computer's own agent folders. The tests run as a person whose about-me note is
# saved already, so it is not offered first; a test of about-me points these at fresh folders.
HOME = Path(tempfile.mkdtemp(prefix="harness-trials-tests-"))
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
(HOME / "claude").mkdir()
(HOME / "claude" / "CLAUDE.md").write_text(
    "<!-- harness-trials:about-me -->\n## About me\n- tests\n<!-- /harness-trials:about-me -->\n", encoding="utf-8")
os.environ["CLAUDE_CONFIG_DIR"] = str(HOME / "claude")
os.environ["CODEX_HOME"] = str(HOME / "codex")
import app
import metrics
import runner
import trials


class TrialTest(unittest.TestCase):
    def test_feedback_separates_consent_new_topics_and_reported_failures(self):
        from collections import Counter
        for previous in ("작성한 메일을 고객에게 보내도 될까요?", "배포할까요?", "May I send this?"):
            self.assertFalse(metrics.is_handback("네", previous))
        self.assertTrue(metrics.is_handback("네", "테스트를 실행할까요?"))
        self.assertFalse(metrics.is_reask("이해했어. 다음 주제인 캐시 무효화도 쉽게 설명해줘."))
        self.assertTrue(metrics.is_reask("무슨 말이야? 쉽게 설명해줘."))
        result = Counter()
        metrics.feedback(result, "아니, 그게 아니라 두 번째 파일", "Done")
        metrics.feedback(result, "여전히 안 돼", "Fixed")
        self.assertEqual((result["corrections"], result["recurrences"]), (1, 1))
        self.assertEqual(app.catalog.ENTRIES["commit-review"].effect, "corrections")
        self.assertEqual(app.catalog.ENTRIES["investigation"].effect, "recurrences")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.state = self.base / "state with spaces"
        env = patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.state))
        env.start()
        self.addCleanup(env.stop)
        self.command = "cat; printf '%s' 'ok' >&2; exit 7"
        self.settings = self.base / "settings.json"
        self.config = {"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": self.command}]}]}}
        self.settings.write_text(json.dumps(self.config))
        self.args = argparse.Namespace(piece="sample", command=self.command, settings=self.settings,
                                      event="UserPromptSubmit", metric="reasks", goal=0, consent_advisory=True)

    def enroll(self):
        with trials.database() as db:
            trials.enroll(db, self.args)
        return trials.inventory(json.loads(self.settings.read_text()))[0][1]["command"]

    def test_consent_guard_and_safety_registry(self):
        self.args.consent_advisory = False
        with trials.database() as db, self.assertRaises(ValueError):
            trials.enroll(db, self.args)
        self.args.consent_advisory = True
        with trials.database() as db:
            db.execute("INSERT INTO safety VALUES (?,?,?,?)", ("protection", self.command, "/absent", "rule"))
        with trials.database() as db:
            with self.assertRaises(ValueError):
                trials.enroll(db, self.args)
            self.assertIsNone(app.current(db)["safety"]["protection"]["blocks"])
        self.assertEqual(json.loads(self.settings.read_text()), self.config)

    def test_payload_exit_repeated_assignment_and_restore(self):
        wrapped = self.enroll()
        # Exercise the settings command, including its pipe input, exit status and stderr.
        for expected in (0, 1):
            sid = str(expected)
            data = json.dumps({"session_id": sid, "prompt": "sensitive\n' content"}).encode()
            with trials.database() as db, patch("runner.secrets.randbelow", return_value=expected):
                self.assertEqual(runner.held_out(db, "sample", sid, time.time(), self.command), not expected)
            proc = subprocess.run(["bash", "-c", wrapped], input=data, capture_output=True, check=False)
            self.assertEqual((proc.stdout, proc.stderr, proc.returncode),
                             (data, b"ok", 7) if expected else (b"", b"", 0))
        with trials.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM samples").fetchone()[0], 2)
            self.assertNotIn("sensitive", " ".join(db.iterdump()))
            config = json.loads(self.settings.read_text())
            config["unrelated"] = 42
            self.settings.write_text(json.dumps(config))
            trials.restore(db, "sample")
        self.assertEqual(json.loads(self.settings.read_text()), {**self.config, "unrelated": 42})

    def test_missing_runner_or_registry_runs_original(self):
        wrapped = self.enroll()
        for file in (runner.DATABASE, "runner-v1.py"):
            (self.state / file).rename(self.base / file)
            p = subprocess.run(["bash", "-c", wrapped], input=b"{}", capture_output=True, check=False)
            self.assertEqual((p.stdout, p.returncode), (b"{}", 7))

    def test_sequential_looks_deadline_style_choice_and_notice(self):
        self.enroll()
        with trials.database() as db:
            start, = db.execute("SELECT started FROM trials").fetchone()
            trials.daily(db, start + runner.DAY)
            db.commit()
            self.assertEqual(app.current(db)["trials"][0]["state"], "running")
            trials.daily(db, start + runner.DURATION)
            db.commit()
            announced = trials.notice(db)
            self.assertEqual(announced.keys(), {"systemMessage"})
            state, = db.execute("SELECT state FROM trials").fetchone()
            # The notice says what the trial found and what happened to the piece, in plain words.
            self.assertIn(trials.VERDICT_WORDS[state], announced["systemMessage"])
            db.commit()
            self.assertIsNone(trials.notice(db))
            db.commit()
            self.assertTrue(runner.held_out(db, "sample", "a", start + runner.DURATION, self.command))
            db.commit()
            app.execute(argparse.Namespace(action="choose", piece="sample", decision="keep"), db)
            db.commit()
            self.assertFalse(runner.held_out(db, "sample", "a", start + runner.DURATION, self.command))
        self.assertEqual(trials.verdict({1: (800, 40), 0: (200, 160)}, False), "better")
        self.assertEqual(trials.verdict({0: (800, 40), 1: (200, 160)}, False), "worse")

    def test_aggregate_and_closed_transcript(self):
        self.enroll()
        now = time.time()
        path = self.base / "projects" / "session.jsonl"
        path.parent.mkdir()
        stamp = datetime.fromtimestamp(now + 1, timezone.utc).isoformat()
        def event(role, content):
            return {"timestamp": stamp, "type": role, "message": {"content": content}, "origin": {"kind": "human"}}
        rows = [event("user", "question"), event("assistant", "answer"), event("user", "explain again"),
                event("assistant", [{"type": "tool_use", "name": "Bash", "input": {"command": "date +%H"}}]),
                event("user", "go ahead")]
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n{")
        ledger = self.base / "ledger"
        ledger.write_text(json.dumps({"ts": stamp}) + "\n" + json.dumps({"ts": stamp, "raw_message": "Session paused"}))
        data = metrics.diagnose(path.parent, ledger, now, now + 4)
        self.assertEqual((data["reasks"], data["handbacks"], data["clock_reads"], data["permission_prompts"]),
                         (1, 1, 1, 1))
        with trials.database() as db:
            runner.held_out(db, "sample", "s", now, self.command)
            trials.record_end(db, {"session_id": "s", "transcript_path": str(path)})
            db.commit()
            trials.collect_outcomes(db)
            self.assertEqual(db.execute("SELECT outcome FROM samples").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM ended").fetchone()[0], 0)

    def test_prompt_proposal_reply_is_scoped_and_single_use(self):
        self.settings.write_text(json.dumps({"hooks": {"UserPromptSubmit": [
            {"hooks": [{"type": "command", "command": "bash /fixtures/clarity-hint.sh"}]}]}}))
        with patch.object(app, "CLAUDE", self.base), trials.database() as db:
            self.assertIn("systemMessage", app.proposal(db, "proposed"))
            db.commit()
            self.assertIsNone(app.proposal_reply(db, {"session_id": "other", "prompt": "yes"}))
            db.commit()
            self.assertIn("hookSpecificOutput", app.proposal_reply(db, {"session_id": "proposed", "prompt": "yes"}))
            db.commit()
            self.assertIsNone(app.proposal_reply(db, {"session_id": "proposed", "prompt": "yes"}))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM trials").fetchone()[0], 0)

    def test_a_proposal_put_off_comes_back_and_never_drops_it(self):
        self.settings.write_text(json.dumps({"hooks": {"UserPromptSubmit": [
            {"hooks": [{"type": "command", "command": "bash /fixtures/clarity-hint.sh"}]}]}}))
        with patch.object(app, "CLAUDE", self.base), trials.database() as db:
            message = app.proposal(db, "first")["systemMessage"]
            self.assertIn("Why: your settings run clarity-hint", message)
            self.assertIn("later to be asked again in 2 hours", message)
            db.commit()
            self.assertIn("in 2 hours", app.proposal_reply(db, {"session_id": "first", "prompt": "나중에"})["systemMessage"])
            db.commit()
            self.assertIsNone(app.due_proposal(db, "soon"))
            until = db.execute("SELECT until FROM catalog_asks WHERE project='' AND piece='clarity-hint'").fetchone()[0]
            with patch("time.time", return_value=until + 1):
                again = app.due_proposal(db, "later")["systemMessage"]
            self.assertIn("in a day", again)
            db.commit()   # each hook runs in its own process and commits at its end
            self.assertIn("not be proposed again",
                          app.proposal_reply(db, {"session_id": "later", "prompt": "never"})["systemMessage"])
            db.commit()
            with patch("time.time", return_value=until + 400 * 86400):
                self.assertIsNone(app.due_proposal(db, "year"))

    def test_first_prompt_can_precede_clock_hook(self):
        path = self.base / "trace.jsonl"
        def row(role, at, content):
            return {"timestamp": "2026-01-01T10:00:" + at + "Z", "type": role,
                    "message": {"content": content}}
        path.write_text("\n".join(json.dumps(x) for x in [
            row("user", "00", "time?"), row("assistant", "02", [
                {"type": "tool_use", "name": "Bash", "input": {"command": "date"}}])]))
        result = metrics.counts(path, metrics.instant("2026-01-01T10:00:01Z"),
                                metrics.instant("2026-01-01T10:00:04Z"), trial=True)
        self.assertEqual(result["clock_reads"], 1)
        self.assertEqual(result["assistant_turns"], 1)
        self.assertEqual(result["reasks"], 0)

    def test_repeat_enrollment_and_independent_settings_edit(self):
        wrapped = self.enroll()
        self.assertEqual(self.enroll(), wrapped)
        config = json.loads(self.settings.read_text())
        config["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"] = "echo updated"
        self.settings.write_text(json.dumps(config))
        with trials.database() as db, self.assertRaises(ValueError):
            trials.restore(db, "sample")
        self.assertEqual(json.loads(self.settings.read_text()), config)

    def test_wrapper_names_no_machine_path(self):
        wrapped = self.enroll()
        self.assertNotIn(str(self.state), wrapped)
        self.assertIn("$HOME", wrapped)
        self.assertEqual(trials.parse_wrapper(wrapped), ("sample", "reasks", self.command))

    def git_tracked_settings(self):
        repo = self.base / "dotfiles"
        repo.mkdir()
        settings = repo / "settings.json"
        settings.write_text(json.dumps(self.config, indent=2) + "\n")
        git = ["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", "-c", "user.name=t", "-c", "user.email=t@t"]
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        for step in (["init", "-q"], ["add", "settings.json"], ["commit", "-q", "-m", "base"]):
            subprocess.run(git + step, check=True, env=env, capture_output=True)
        return settings

    def test_managed_settings_get_a_change_not_an_edit(self):
        settings = self.git_tracked_settings()
        link = self.base / "link.json"
        link.symlink_to(settings)
        for path in (link, settings):
            before = settings.read_bytes()
            self.args.settings = path
            with trials.database() as db:
                result = trials.enroll(db, self.args)
                state, = db.execute("SELECT state FROM trials WHERE piece='sample'").fetchone()
                # Pending: the runner leaves every session alone until the change is live.
                self.assertFalse(runner.held_out(db, "sample", "s", time.time(), self.command))
            self.assertEqual(settings.read_bytes(), before)
            self.assertTrue(result["managed"])
            self.assertEqual(result["settings"], str(settings.resolve()))
            self.assertEqual(state, "pending")
            self.assertIn("+", result["patch"])
            self.assertEqual(trials.parse_wrapper(result["command"]), ("sample", "reasks", self.command))
        # The patch swaps one literal and leaves the rest of the file as it was.
        changed = [line for line in result["patch"].splitlines() if line.startswith(("+ ", "- "))]
        self.assertEqual(len(changed), 2)

    def test_adopt_starts_pending_and_committed_wrappers(self):
        settings = self.git_tracked_settings()
        self.args.settings = settings
        with trials.database() as db:
            result = trials.enroll(db, self.args)
        settings.write_text(settings.read_text().replace(json.dumps(self.command), json.dumps(result["command"])))
        with trials.database() as db:
            self.assertEqual(trials.adopt(db, settings), ["sample"])
            self.assertEqual(db.execute("SELECT state FROM trials").fetchone()[0], "running")
            self.assertEqual(trials.adopt(db, settings), [])
        # Another machine: same committed settings, its own empty state, no enrollment there.
        other = self.base / "other machine"
        with patch.dict(os.environ, HARNESS_TRIALS_HOME=str(other)):
            with trials.database() as db:
                self.assertEqual(trials.adopt(db, settings), ["sample"])
                row = db.execute("SELECT state, metric, command FROM trials").fetchone()
                self.assertEqual(tuple(row), ("running", "reasks", self.command))
            self.assertTrue((other / trials.RUNNER).is_file())
            data = json.dumps({"session_id": "x"}).encode()
            # Assign the session in-process first: the runner keeps the first assignment, and a
            # patch here would not reach the subprocess the hook command starts.
            with trials.database() as db, patch("runner.secrets.randbelow", return_value=1):
                self.assertFalse(runner.held_out(db, "sample", "x", time.time(), self.command))
            proc = subprocess.run(["bash", "-c", result["command"]], input=data, capture_output=True, check=False)
            self.assertEqual((proc.stdout, proc.returncode), (data, 7))
        # A safety command is never held out, even when a wrapper around it is committed.
        guarded = trials.wrapped_command("guard", "bash guard-check.sh", "reasks")
        settings.write_text(json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [
            {"type": "command", "command": guarded}]}]}}))
        with patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.base / "third")):
            with trials.database() as db:
                self.assertEqual(trials.adopt(db, settings), [])

    def test_pooled_arms_across_one_users_machines(self):
        self.enroll()
        shared = self.base / "shared"
        shared.mkdir()
        with trials.database() as db:
            db.executemany("INSERT INTO samples VALUES('sample',?,?,0,?)",
                           [("a", 1, 0), ("b", 1, 1), ("c", 0, 1)])
            key = trials.command_key(self.command)
            other = {"trials": {"sample": {"command": key, "metric": "reasks", "arms": {"0": [4, 3], "1": [6, 1]}}}}
            (shared / "other-mac.json").write_text(json.dumps(other))
            stale = {"trials": {"sample": {"command": "different", "arms": {"0": [99, 99]}}}}
            (shared / "old-command.json").write_text(json.dumps(stale))
            (shared / "broken.json").write_text("{")
            self.assertEqual(trials.pooled_arms(db, "sample", self.command), {1: (2, 1), 0: (1, 1)})
            with patch.dict(os.environ, HARNESS_TRIALS_SHARED=str(shared)):
                self.assertEqual(trials.pooled_arms(db, "sample", self.command), {1: (8, 2), 0: (5, 4)})
                trials.export_shared(db)
                own = shared / (trials.host_name() + ".json")
                exported = json.loads(own.read_text())
                self.assertEqual(exported["trials"]["sample"]["arms"], {"0": [1, 1], "1": [2, 1]})
                self.assertNotIn(self.command, own.read_text())
                # The own export is never added to itself.
                self.assertEqual(trials.pooled_arms(db, "sample", self.command), {1: (8, 2), 0: (5, 4)})

    def test_pending_is_quiet_and_project_files_start_and_restores_spread(self):
        settings = self.git_tracked_settings()
        self.args.settings = settings
        with trials.database() as db:
            result = trials.enroll(db, self.args)
            self.assertIsNone(trials.notice(db))
        # The enrolled file is not the user settings file: adopt still watches it.
        settings.write_text(settings.read_text().replace(json.dumps(self.command), json.dumps(result["command"])))
        with trials.database() as db:
            self.assertEqual(trials.adopt(db, self.base / "absent-user-settings.json"), ["sample"])
        other = self.base / "other machine"
        with patch.dict(os.environ, HARNESS_TRIALS_HOME=str(other)):
            with trials.database() as db:
                self.assertEqual(trials.adopt(db, settings), ["sample"])
            # The restore lands through the repository: the original command is back.
            settings.write_text(settings.read_text().replace(json.dumps(result["command"]), json.dumps(self.command)))
            with trials.database() as db:
                trials.adopt(db, settings)
                self.assertEqual(db.execute("SELECT state FROM trials").fetchone()[0], "restored")
                self.assertIsNone(trials.notice(db))

    def test_more_machines_share_one_error_budget(self):
        # A 0.15 difference over 400 sessions per arm clears the bound for one machine's 28
        # looks (radius about 0.13) but not when 50 machines share the error budget (about 0.17).
        sample = {1: (400, 100), 0: (400, 160)}
        self.assertEqual(trials.verdict(sample, False, 1), "better")
        self.assertEqual(trials.verdict(sample, False, 50), "running")

    def test_restore_reads_the_unreleased_absolute_wrapper(self):
        legacy = trials.legacy_wrapped_command(trials.data_dir() / trials.RUNNER, "sample", self.command)
        config = json.loads(json.dumps(self.config))
        config["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"] = legacy
        self.settings.write_text(json.dumps(config))
        with trials.database() as db:
            db.execute("""INSERT INTO trials(piece,command,settings,event,metric,started,state)
                          VALUES('sample',?,?,'UserPromptSubmit','reasks',0,'running')""",
                       (self.command, str(self.settings)))
            db.commit()
            trials.restore(db, "sample")
        self.assertEqual(json.loads(self.settings.read_text()), self.config)

    def test_safety_observer_distinguishes_unreviewed_blocks(self):
        ledger = self.base / "safety"
        rows = [{"verdict": "block"}, {"verdict": "block", "wrong_block": True},
                {"verdict": "block", "wrong_block": False}, {"verdict": "ask"}]
        ledger.write_text("\n".join(json.dumps({**r, "rule": "sample"}) for r in rows))
        result = trials.safety_counts({"rule": "sample", "ledger": str(ledger)})
        self.assertEqual(result, {"blocks": 3, "reviewed_blocks": 2, "wrong_blocks": 1})

    def test_manifest_parity_and_capture_boundary(self):
        manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        codex = json.loads((ROOT / ".codex-plugin/plugin.json").read_text())
        catalog = json.loads((ROOT.parent / ".claude-plugin/marketplace.json").read_text())
        entry, = (p for p in catalog["plugins"] if p["name"] == ROOT.name)
        for key in ("name", "description", "keywords"):
            self.assertEqual(manifest[key], entry[key])
            self.assertEqual(manifest[key], codex[key])
        self.assertEqual(manifest["version"], codex["version"])
        # Claude finds skills under the default skills/<name>/ folder. An explicit path breaks a
        # plugin loaded through a symlinked local marketplace ("Path escapes plugin directory").
        self.assertNotIn("skills", manifest)
        self.assertNotIn("skills", entry)
        for skill in codex["skills"]:
            self.assertTrue((ROOT / skill / "SKILL.md").is_file())
            self.assertTrue(skill.startswith("./skills/"))
        # Codex runs the same handlers in their Codex mode (tests/test_codex.py, CodexManifestTest).
        self.assertTrue(all("--agent codex" in h["command"] for groups in codex["hooks"]["hooks"].values()
                            for g in groups for h in g["hooks"]))
        groups = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]["PreToolUse"]
        self.assertTrue(all(h["command"].endswith("hook catalog") for g in groups for h in g["hooks"]))


if __name__ == "__main__":
    unittest.main()
