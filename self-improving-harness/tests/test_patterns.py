"""Exercise the real project dispatcher without touching the user's registry."""
import argparse
import time

from test_nondeveloper import Folder
from test_trials import app
import patterns


class Evidence(Folder):
    def pilot(self, operation="inspect", consent=False, **kwargs):
        return app.execute(argparse.Namespace(action="improve", operation=operation, project=self.scope,
                                              consent=consent, **kwargs), self.db)

    def test_explicit_project_consent_deduplication_conflicts_and_opt_out(self):
        with self.assertRaises(ValueError):
            self.pilot("start")
        self.prompt("견적서는 부가세 포함")
        self.assertEqual(self.db.execute("SELECT count(*) FROM pilot_cases").fetchone()[0], 0)
        self.pilot("start", True)
        for i in range(patterns.MIN_SESSIONS):
            self.prompt("ACME_PRIVATE 견적서는 부가세 포함", str(i))
            self.prompt("견적서는 부가세 포함", str(i))
        row, = self.pilot()["patterns"]
        self.assertEqual(row["sessions"], patterns.MIN_SESSIONS)
        self.assertFalse(row["conflict"])
        self.assertNotIn("ACME_PRIVATE", "\n".join(self.db.iterdump()))
        self.prompt("견적서는 부가세 별도", "other")
        self.assertTrue(self.pilot()["patterns"][0]["conflict"])
        self.assertEqual(patterns.findings(self.db, str(self.root)), [])
        self.pilot("stop", True)
        self.assertEqual(self.pilot("start", True)["patterns"], [])
        self.assertIsNone(patterns.current_task(self.db, self.scope, "other"))

    def test_failure_evidence_needs_an_actual_failure_or_a_reply(self):
        self.pilot("start", True)
        for i in range(patterns.MIN_SESSIONS):
            sid = str(i)
            self.prompt("debug the crash", sid)
            self.event("PostToolUseFailure", sid, tool_name="Bash")
            self.event("Stop", sid, last_assistant_message="Fixed.")
            self.prompt("still broken", sid)
            self.prompt("견적서 작성해줘", sid)
            self.prompt("아니, 그게 아니야", sid)
        self.assertEqual({(p["signal"], p["catalog"]) for p in self.pilot()["patterns"]},
                         {("tool-failure", "investigation"), ("recurrence", "investigation")})
        self.db.execute("UPDATE pilot_cases SET instant=?", (time.time() - patterns.WINDOW - 1,))
        self.assertEqual(self.pilot()["patterns"], [])

    def test_codex_feedback_distinguishes_tasks(self):
        self.pilot("start", True)
        for i in range(patterns.MIN_SESSIONS):
            for name, prompt in (("UserPromptSubmit", "초안 부탁해"), ("Stop", ""),
                                 ("UserPromptSubmit", "다시 설명해줘")):
                app.codex_catalog(self.db, dict(cwd=self.scope, session_id=str(i), hook_event_name=name,
                                                prompt=prompt))
        row, = self.pilot()["patterns"]
        self.assertEqual((row["task"], row["signal"], row["catalog"]), ("draft", "clarity", "plain-words"))
