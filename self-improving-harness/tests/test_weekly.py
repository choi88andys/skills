import json
import os
import subprocess
import sys
import time
from unittest.mock import patch

from test_learning import Lab
from test_trials import ROOT
import adoption
import weekly


class Weekly(Lab):
    def setUp(self):
        super().setUp()
        self.learn("start", capture=False)
        self.now = time.time()
        self.db.execute("UPDATE learning_projects SET started=?", (self.now - weekly.WEEK * 2,))
        self.db.commit()

    def version(self, name):
        spec = dict(name="learned-" + name, skill="private", terms=["data"], source="")
        return adoption.install(self.db, self.scope, spec, {})["activated"]

    def test_real_hook_once_across_clients_and_stop(self):
        env = dict(os.environ, HARNESS_TRIALS_LANGUAGE="en")

        def start(agent):
            cmd = [sys.executable, "-B", str(ROOT / "scripts/app.py"), "hook", "start", "--agent", agent]
            result = subprocess.check_output(cmd, env=env, cwd=self.folder, text=True,
                                             input=json.dumps(dict(cwd=self.scope, session_id=agent)))
            return json.loads(result or "{}").get("systemMessage", "")

        self.assertIsNone(self.learn("weekly")["last_shown"])
        self.assertIn("Last 7 days", start("claude"))
        self.assertNotIn("Last 7 days", start("codex"))
        self.assertTrue(self.learn("weekly")["last_shown"])
        self.db.execute("UPDATE weekly_reports SET shown=shown-?", (weekly.WEEK,))
        self.db.commit()
        self.assertIn("Last 7 days", start("codex"))
        self.assertNotIn("Last 7 days", start("claude"))
        self.learn("stop")
        self.assertEqual(self.learn("weekly"), {"current": {"enabled": False}, "last_shown": None})

    def test_costs_counts_outcomes_and_uncertainty(self):
        rev = self.version("invoice")
        when = self.now - 3 * weekly.DAY
        self.db.executemany("INSERT INTO pilot_samples VALUES(?,?,?,?,1,?)", [
            (rev, "on", 1, when, 0), (rev, "off", 0, when, 1), (rev, "off2", 0, when, 0),
            (rev, "early", 1, self.now, 1), (rev, "old", 0, self.now - 10 * weekly.DAY, 1)])
        for purpose, tokens in (("author", 30), ("repair", 10), ("judge", 8), ("task", None)):
            self.db.execute("INSERT INTO learning_usage VALUES(?,?,?,?,?)",
                            (self.scope, when, purpose, tokens, 11 if tokens else None))
        self.db.execute("INSERT INTO learning_usage VALUES('elsewhere',?,'task',999,11)", (when,))
        draft = json.dumps({"name": "private"})
        for key in ("one", "two"):
            self.db.execute("INSERT INTO learning_drafts VALUES(?,?,?,?,?)", (self.scope, key, when, "{}", draft))
        pair = dict(before=dict(passed=True, tokens=7, elapsed_ms=120), after=dict(passed=False, tokens=0, elapsed_ms=8))
        self.db.execute("INSERT INTO learning_progress VALUES(?,?,?,?,?)",
                        (self.scope, "dataset", "pair-2", json.dumps(pair), when))
        self.db.execute("INSERT INTO learning_runs VALUES(?,?,?,?,?,?)",
                        (self.scope, "token", "key", when, json.dumps(dict(eligible=False, rows=[pair])), draft))
        self.db.execute("""INSERT INTO advisory_changes(project,created,action,applied,payload)
                         VALUES(?,?,'merge',?,?)""", (self.scope, when, when, json.dumps(dict(eligible=True, rows=[]))))
        self.db.execute("INSERT INTO fixture_results VALUES(?,?,?,?,?,?,?,?)",
                        (self.scope, when, rev, 1, "api", "passed", 27, "private"))
        data = self.learn("weekly")["current"]
        self.assertNotIn("private", str(data))
        self.assertEqual((data["routines"], data["proposed"], data["accepted"], data["consolidations"]), (1, 1, 2, 1))
        self.assertEqual(data["outcomes"]["on"], weekly.arm(1, 0))
        self.assertEqual(data["outcomes"]["off"], weekly.arm(2, 1))
        self.assertEqual(data["outcomes"]["interpretation"], "descriptive-only")
        self.assertEqual(data["authoring_tokens"], 40)
        self.assertEqual((data["tokens"], data["model_ms"], data["unmeasured_calls"]), (48, 33, 1))
        self.assertEqual(data["replay_regressions"], 1)
        self.assertEqual(data["replay"]["after"]["elapsed_ms"], 8)
        self.assertEqual(data["fixtures"][0]["runs"], 1)
        self.assertIsNone(data["human_minutes_saved"])
        self.assertIn("1/2 (50%)", weekly.summary(data, "ko"))

    def test_bad_history_does_not_claim_notice_or_break_other_messages(self):
        self.db.execute("INSERT INTO learning_runs VALUES(?,?,?,?,?,?)",
                        (self.scope, "token", "key", self.now - 10, "{}", "{}"))
        self.assertIsNone(weekly.notice(self.db, self.scope, "en"))
        self.assertIsNone(self.db.execute("SELECT 1 FROM weekly_reports").fetchone())
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.learn("weekly")

    def test_no_cross_revision_evidence_or_early_notice(self):
        for group in (0, 1):
            rev = self.version(str(group))
            self.db.execute("INSERT INTO pilot_samples VALUES(?,?,?,?,1,0)",
                            (rev, "private", group, self.now - 2 * weekly.DAY))
        self.db.execute("UPDATE pilot_versions SET state='retired' WHERE id=?", (rev,))
        self.db.execute("UPDATE pilot_trials SET verdict='worse', judged_at=? WHERE revision=?", (self.now, rev))
        data = weekly.report(self.db, self.scope, self.now + 2)
        self.assertEqual(data["outcomes"]["interpretation"], "insufficient-evidence")
        self.assertEqual((data["retirements"], data["worse_trials"]), (1, 1))
        self.assertIn("부족", weekly.summary(data, "ko"))
        with patch.object(weekly.time, "time", return_value=self.now - weekly.WEEK - 1):
            self.assertIsNone(weekly.notice(self.db, self.scope, "ko"))
