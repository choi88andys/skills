import json
import os
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from test_trials import app, metrics, trials
import basic_rules
import catalog
import environment


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def item(kind, ts, **fields):
    return {"timestamp": stamp(ts), "type": "event_msg",
            "payload": {"type": "item_completed", "item": dict(type=kind, **fields)}}


def text(value):
    return [{"type": "Text", "text": value}]


class EnvironmentTest(unittest.TestCase):
    def test_agents_follow_local_session_folders_and_locale(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "claude/projects").mkdir(parents=True)
            with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(root / "claude"), CODEX_HOME=str(root / "codex")):
                self.assertEqual(sorted(environment.agents()), ["claude"])
                (root / "codex/sessions").mkdir(parents=True)
                (root / "codex/AGENTS.md").write_text("x")
                profile = environment.profile(root)
                self.assertEqual(profile["agents"], ["claude", "codex"])
                self.assertIn(str(root / "codex/AGENTS.md"), profile["instructions"])
        for value, cjk in (("ko_KR.UTF-8", True), ("ja_JP.UTF-8", True), ("zh_CN", True), ("en_US.UTF-8", False)):
            with patch.dict(os.environ, {"LC_ALL": "", "LC_CTYPE": "", "LANG": value}):
                self.assertEqual(environment.cjk_locale(), cjk, value)


class CodexMetricsTest(unittest.TestCase):
    def write(self, path, rows):
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def test_codex_rollouts_count_like_claude_and_children_are_skipped(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            sessions = Path(tmp) / "sessions" / "2026" / "12" / "09"
            sessions.mkdir(parents=True)
            self.write(sessions / "rollout-main.jsonl", [
                {"timestamp": stamp(now), "type": "session_meta", "payload": {"id": "m", "source": "cli"}},
                item("UserMessage", now + 1, content=text("add the parser")),
                item("CommandExecution", now + 2, command=["/bin/zsh", "-lc", "date '+%F %T'"]),
                item("AgentMessage", now + 3, content=text("Added it. 실행해 (승인 0123abcd): rm x")),
                item("UserMessage", now + 4, content=text("다시 설명해줘")),
                item("AgentMessage", now + 5, content=text("It parses the file.")),
                item("UserMessage", now + 6, content=text("진행해")),
            ])
            self.write(sessions / "rollout-child.jsonl", [
                {"timestamp": stamp(now), "type": "session_meta", "payload": {"source": {"subagent": {}}}},
                item("UserMessage", now + 1, content=text("다시 설명해줘")),
                item("AgentMessage", now + 2, content=text("x")),
                item("UserMessage", now + 3, content=text("진행해")),
            ])
            counts = metrics.codex_counts(sessions / "rollout-main.jsonl", now - 1, now + 60)
            self.assertEqual((counts["readable_replies"], counts["reasks"]), (2, 1))
            self.assertEqual((counts["answered_turns"], counts["handbacks"]), (2, 1))
            self.assertEqual((counts["assistant_turns"], counts["clock_reads"]), (2, 1))  # the last turn has no answer yet
            self.assertFalse(metrics.codex_counts(sessions / "rollout-child.jsonl", now - 1, now + 60))
            report = metrics.diagnose(Path(tmp) / "no-claude", None, now - 1, now + 60,
                                      codex_sessions=Path(tmp) / "sessions")
            self.assertEqual(list(report["by_agent"]), ["codex"])
            self.assertEqual(report["reasks"], 1)
            with self.assertRaises(ValueError):
                metrics.diagnose(Path(tmp) / "no-claude", None, now, now + 1)


class CodexOnlyMachineTest(unittest.TestCase):
    def test_a_codex_only_machine_gets_its_daily_snapshot(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            day = root / "codex/sessions/2026/12/08"
            day.mkdir(parents=True)
            rows = [{"timestamp": stamp(now - 86400), "type": "session_meta", "payload": {"source": "cli"}},
                    item("UserMessage", now - 86400 + 1, content=text("start")),
                    item("AgentMessage", now - 86400 + 2, content=text("done")),
                    item("UserMessage", now - 86400 + 3, content=text("다시 설명해줘"))]
            (day / "rollout-a.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            env = {"HARNESS_TRIALS_HOME": str(root / "state"), "CLAUDE_CONFIG_DIR": str(root / "claude"),
                   "CODEX_HOME": str(root / "codex")}
            with patch.dict(os.environ, env), patch.object(app, "CLAUDE", root / "claude"):
                with trials.database() as db:
                    app.background(db)
                    report = json.loads(db.execute("SELECT report FROM snapshots").fetchone()[0])
            self.assertEqual(list(report["by_agent"]), ["codex"])
            self.assertEqual(report["reasks"], 1)


class CodexHookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.root / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "-C", str(self.repo), "init", "-q", "-b", "main"], check=True)
        self.scope = catalog.project(self.repo)

    def event(self, **fields):
        return dict({"session_id": "s", "cwd": str(self.repo), "hook_event_name": "PreToolUse"}, **fields)

    def test_apply_patch_is_judged_per_file_and_ask_becomes_deny(self):
        with trials.database() as db:
            catalog.configure(db, self.scope, "protected-write", True)
            patch_text = "*** Begin Patch\n*** Add File: notes.txt\n+x\n*** End Patch"
            out = app.codex_catalog(db, self.event(tool_name="apply_patch", tool_input={"command": patch_text}))
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
            out = app.codex_catalog(db, self.event(tool_name="apply_patch", tool_input={"command": "garbled"}))
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
            ask = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                          "permissionDecisionReason": "[x] check"}}
            with patch.object(catalog, "dispatch", return_value=ask):
                out = app.codex_catalog(db, self.event(tool_name="Bash", tool_input={"command": "ls"}))
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertTrue(out["hookSpecificOutput"]["permissionDecisionReason"].startswith(app.CODEX_ASK))
            with patch.object(catalog, "dispatch", return_value={"systemMessage": "for a human"}):
                self.assertIsNone(app.codex_catalog(db, self.event(hook_event_name="Stop")))

    def test_test_outcomes_never_runs_for_codex(self):
        with trials.database() as db:
            seen = []
            with patch.object(catalog, "dispatch", side_effect=lambda db, e, skip=(), agent="claude": seen.append(skip)):
                app.codex_catalog(db, self.event(hook_event_name="Stop"))
            self.assertIn("test-outcomes", seen[0])


class CodexManifestTest(unittest.TestCase):
    def test_codex_hooks_run_the_codex_mode_on_events_codex_fires(self):
        root = Path(__file__).resolve().parents[1]
        hooks = json.loads((root / ".codex-plugin/plugin.json").read_text())["hooks"]["hooks"]
        self.assertTrue(set(hooks) <= {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"})
        for event, groups in hooks.items():
            for group in groups:
                for hook in group["hooks"]:
                    self.assertIn("--agent codex", hook["command"], event)
                    self.assertIn("${PLUGIN_ROOT}/scripts/app.py", hook["command"], event)
        self.assertEqual(hooks["PreToolUse"][0]["matcher"], "^(Bash|apply_patch|mcp__.*)$")
        claude = json.loads((root / ".claude-plugin/plugin.json").read_text())
        codex = json.loads((root / ".codex-plugin/plugin.json").read_text())
        self.assertEqual(claude["version"], codex["version"])

    def test_codex_session_start_detaches_the_daily_work(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HARNESS_TRIALS_HOME=str(Path(tmp) / "state")):
            with trials.database() as db, patch("subprocess.Popen") as popen:
                args = app.argparse.Namespace(action="hook", event="background", agent="codex")
                with patch("sys.stdin") as stdin:
                    stdin.read.return_value = "{}"
                    with patch.object(app.json, "load", return_value={"session_id": "s"}):
                        result = app.execute(args, db)
            self.assertTrue(popen.call_args.kwargs["start_new_session"])
            # Codex shows a systemMessage as a warning line, so the welcome and offers reach Codex users too.
            self.assertIn("self-improving-harness is ready", result["systemMessage"])


class ReferencesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.root / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.root / "repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "src/a.py").write_text("x")
        (self.repo / "src/b.py").write_text("y")
        (self.repo / "AGENTS.md").write_text("Run \x60src/a.py\x60, old \x60src/gone.py\x60, see [b](src/b.py) and [web](https://x.y/z).\n")
        git = ["git", "-C", str(self.repo), "-c", "user.email=t@t.t", "-c", "user.name=t"]
        subprocess.run(git[:3] + ["init", "-q", "-b", "main"], check=True)
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-qm", "base"], check=True)
        self.base = subprocess.run(git[:3] + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.git = git
        self.scope = catalog.project(self.repo)

    def test_only_references_the_change_broke(self):
        self.assertEqual(basic_rules.broken_references(self.repo, self.base), [])
        self.assertEqual(basic_rules.broken_references(self.repo), [("AGENTS.md", "src/gone.py")])
        subprocess.run(self.git + ["mv", "src/b.py", "src/c.py"], check=True)
        self.assertEqual(basic_rules.broken_references(self.repo, self.base), [("AGENTS.md", "src/b.py")])
        self.assertEqual(basic_rules.inspect(str(self.repo), ["rule-references"])["rule-references"]["matches"], 2)

    def test_turn_end_blocks_a_broken_reference_three_times_at_most(self):
        with trials.database() as db, patch.object(catalog, "merge_base", return_value=self.base):
            catalog.configure(db, self.scope, "rule-references", True)
            prompt = {"session_id": "s", "cwd": str(self.repo), "hook_event_name": "UserPromptSubmit", "prompt": "go"}
            stop = dict(prompt, hook_event_name="Stop")
            catalog.dispatch(db, prompt)
            self.assertIsNone(catalog.dispatch(db, stop))
            subprocess.run(self.git + ["mv", "src/a.py", "src/d.py"], check=True)
            for _ in range(3):
                out = catalog.dispatch(db, stop)
                self.assertEqual(out["decision"], "block")
                self.assertIn("src/a.py", out["reason"])
            self.assertIsNone(catalog.dispatch(db, stop))

    def test_saved_choices_of_the_replaced_entries_move_to_the_check(self):
        with trials.database() as db:
            db.execute("INSERT INTO catalog_choices VALUES(?,?,1,NULL)", (self.scope, "live-rule-paths"))
            db.execute("INSERT INTO catalog_offers VALUES(?,?,?,NULL)", (self.scope, "quoted-rule-paths", 1.0))
            db.commit()
        with trials.database() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT piece FROM catalog_choices")], ["rule-references"])
            self.assertEqual([r[0] for r in db.execute("SELECT piece FROM catalog_offers")], ["rule-references"])


class TerminalRulesTest(unittest.TestCase):
    def test_terminal_rules_are_offered_on_cjk_locales_or_after_a_complaint(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HARNESS_TRIALS_HOME=str(Path(tmp) / "state")):
            scope = catalog.project(tmp)
            only = {k: catalog.ENTRIES[k] for k in basic_rules.TERMINAL}
            with trials.database() as db, patch.dict(catalog.ENTRIES, only, clear=True):
                db.execute("INSERT INTO metadata VALUES('welcomed', 1)")
                for key in basic_rules.TERMINAL:
                    db.execute("INSERT INTO catalog_signals VALUES(?,?)", (scope, key))
                with patch.object(environment, "cjk_locale", return_value=False):
                    self.assertIsNone(catalog.offer(db, scope, "a"))
                    db.execute("INSERT INTO catalog_signals VALUES(?,?)", (scope, "broken-glyphs"))
                    self.assertIn("ascii-list-markers", catalog.offer(db, scope, "b")["systemMessage"])
                db.execute("DELETE FROM catalog_signals WHERE signal='broken-glyphs'")
                with patch.object(environment, "cjk_locale", return_value=True):
                    self.assertIn("plain-terminal-diagrams", catalog.offer(db, scope, "c")["systemMessage"])

    def test_a_complaint_about_broken_characters_is_a_signal(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HARNESS_TRIALS_HOME=str(Path(tmp) / "state")):
            scope = catalog.project(tmp)
            with trials.database() as db:
                catalog.operational_signals(db, scope, {"hook_event_name": "UserPromptSubmit", "prompt": "목록 번호 글자가 깨져 보여"})
                self.assertTrue(db.execute("SELECT 1 FROM catalog_signals WHERE signal='broken-glyphs'").fetchone())


class HeadlessTest(unittest.TestCase):
    """A headless run (claude -p, the SDK, codex exec) joins no trial group and is not measured."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.root / "state"))
        env.start()
        self.addCleanup(env.stop)

    def transcript(self, name, entry, now):
        path = self.root / "projects" / "p" / (name + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"type": "user", "timestamp": stamp(now), "entrypoint": entry, "origin": {"kind": "human"},
                 "message": {"content": "hello"}},
                {"type": "assistant", "timestamp": stamp(now + 1), "message": {"content": [{"type": "text", "text": "hi"}]}},
                {"type": "user", "timestamp": stamp(now + 2), "entrypoint": entry, "origin": {"kind": "human"},
                 "message": {"content": "다시 설명해줘"}}]
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return path

    def test_runner_does_not_enroll_a_headless_run(self):
        import runner
        with trials.database() as db:
            db.execute("INSERT INTO trials(piece,command,settings,event,metric,started,state) VALUES('p','c','s','UserPromptSubmit','reasks',?, 'running')", (time.time(),))
            db.commit()
            with patch.dict(os.environ, CLAUDE_CODE_ENTRYPOINT="sdk-cli"):
                self.assertFalse(runner.held_out(db, "p", "headless", time.time(), "c"))
            with patch.dict(os.environ, CLAUDE_CODE_ENTRYPOINT="cli"):
                runner.held_out(db, "p", "person", time.time(), "c")
            self.assertEqual([r[0] for r in db.execute("SELECT session FROM samples")], ["person"])

    def test_headless_samples_are_dropped_and_not_counted(self):
        now = time.time()
        self.transcript("person", "cli", now)
        self.transcript("probe", "sdk-cli", now)
        with trials.database() as db:
            for session in ("person", "probe"):
                db.execute("INSERT INTO samples(piece,session,arm,first_seen) VALUES('p',?,1,?)", (session, now))
            db.commit()
            trials.drop_headless(db, self.root / "projects")
            self.assertEqual([r[0] for r in db.execute("SELECT session FROM samples")], ["person"])
            self.assertEqual(db.execute("SELECT count(*) FROM checked_samples").fetchone()[0], 2)
        report = metrics.diagnose(self.root / "projects", None, now - 1, now + 60)
        self.assertEqual(report["by_agent"]["claude"]["readable_replies"], 1)

    def test_a_codex_exec_run_is_not_counted(self):
        now = time.time()
        path = self.root / "rollout-exec.jsonl"
        rows = [{"timestamp": stamp(now), "type": "session_meta", "payload": {"source": "exec", "originator": "codex_exec"}},
                item("UserMessage", now + 1, content=text("go")), item("AgentMessage", now + 2, content=text("ok")),
                item("UserMessage", now + 3, content=text("다시 설명해줘"))]
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertFalse(metrics.codex_counts(path, now - 1, now + 60))
        self.assertTrue(metrics.headless(path))


class LanguageTest(unittest.TestCase):
    def test_any_non_latin_script_is_a_candidate(self):
        for line in ("Проверьте результат перед ответом.", "Ελέγξτε το αποτέλεσμα πριν απαντήσετε.",
                     "تحقق من النتيجة قبل الإجابة", "답하기 전에 결과를 확인하세요.", "בדוק את התוצאה לפני התשובה",
                     "ตรวจสอบผลลัพธ์ก่อนตอบ", "回答前请检查结果。"):
            self.assertEqual(basic_rules.language(line), "non-English candidate", line)


if __name__ == "__main__":
    unittest.main()
