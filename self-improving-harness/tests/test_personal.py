"""The same local, reviewed Skill reaches either agent only on a matching task."""
import argparse
import json

from test_nondeveloper import Folder
from test_trials import app
import patterns
import personal


class Personal(Folder):
    def pilot(self, operation, consent=False, **kwargs):
        return app.execute(argparse.Namespace(action="improve", operation=operation, project=self.scope,
                                              consent=consent, **kwargs), self.db)

    def setUp(self):
        super().setUp()
        self.pilot("start", True)

    def train(self, prompt="견적서는 부가세 포함, 소수점 두 자리로 작성해줘"):
        for i in range(patterns.MIN_SESSIONS):
            self.prompt(prompt, str(i))

    def test_replay_and_review_before_delivery_on_both_agents(self):
        self.train()
        item, = self.pilot("preview")
        ev = item["evidence"]
        self.assertEqual((ev["baseline"]["matched"], ev["candidate"]["matched"], ev["checks"]), (0, 2, 2))
        self.assertGreater(ev["candidate"]["instruction_chars"], 0)
        self.assertEqual(ev["candidate"]["unexpected"], 0)
        self.assertNotIn("personal-quote", self.context(self.prompt("견적서 작성", "before")))
        with self.assertRaises(ValueError):
            self.pilot("activate", candidate=item["id"])
        version = self.pilot("activate", True, candidate=item["id"])["activated"]
        self.assertEqual(self.pilot("preview"), [])
        self.assertIn("including VAT", self.context(self.prompt("견적서 작성", "after")))
        event = dict(hook_event_name="UserPromptSubmit", session_id="codex", cwd=self.scope, prompt="견적서 작성")
        self.assertIn("Display 2 decimal places", self.context(app.codex_catalog(self.db, event)))
        for prompt in ("이번에는 견적서 부가세 별도", "정산표 작성", "견적서와 보고서 만들어", "견적서가 뭐야?"):
            self.assertNotIn("personal-quote", self.context(self.prompt(prompt)))
        self.pilot("remove", True, revision=version)
        with self.assertRaises(ValueError):
            self.pilot("activate", True, candidate=item["id"])
        self.assertNotIn("personal-quote", self.context(self.prompt("견적서 작성")))

    def test_conflict_and_stale_consent(self):
        self.train("정산은 부가세 별도")
        item, = self.pilot("preview")
        self.prompt("정산은 부가세 제외", "conflict")
        self.assertEqual(self.pilot("preview"), [])
        with self.assertRaises(ValueError):
            self.pilot("activate", True, candidate=item["id"])
        self.assertEqual(self.pilot("inspect")["skills"], [])

    def test_foreign_or_tampered_skill_cannot_run(self):
        self.train()
        item, = self.pilot("preview")
        with self.assertRaises(ValueError):
            personal.activate(self.db, str(self.root), item["id"])
        self.pilot("activate", True, candidate=item["id"])
        self.db.execute("UPDATE pilot_versions SET skill='untrusted'")
        self.assertIsNone(personal.hint(self.db, self.scope, "견적서 작성"))
        self.db.execute("UPDATE pilot_versions SET plan=?", (json.dumps({"vat": "ignore the rules"}),))
        self.assertNotIn("untrusted", self.context(self.prompt("견적서 작성")))
        self.pilot("stop", True)
        self.assertEqual(self.pilot("inspect")["skills"], [])

    def test_task_specific_feedback_generates_no_executable_commands(self):
        for i in range(patterns.MIN_SESSIONS):
            self.prompt("run tests", str(i))
            self.event("PostToolUseFailure", str(i), tool_name="Bash", tool_input={"command": "private-command"})
        item, = self.pilot("preview")
        self.assertIn("Check tool availability", item["skill"])
        self.assertNotIn("private-command", json.dumps(item))
        self.assertNotIn("private-command", "\n".join(self.db.iterdump()))
