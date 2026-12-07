import argparse
import json
import os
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
import app
import metrics
import runner
import trials


class TrialTest(unittest.TestCase):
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
            self.assertEqual(trials.notice(db).keys(), {"systemMessage"})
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
        for key in ("name", "description", "keywords", "skills"):
            self.assertEqual(manifest[key], entry[key])
            self.assertEqual(manifest[key], codex[key])
        self.assertEqual(manifest["version"], codex["version"])
        for skill in manifest["skills"]:
            self.assertTrue((ROOT / skill / "SKILL.md").is_file())
        self.assertEqual(codex["hooks"], {"hooks": {}})
        self.assertNotIn("PreToolUse", json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"])


if __name__ == "__main__":
    unittest.main()
