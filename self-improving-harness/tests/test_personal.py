"""The same local, reviewed Skill reaches either agent only on a matching task."""
import argparse
import json
import time
from unittest.mock import patch

from test_nondeveloper import Folder
from test_trials import app, runner, trials
import catalog
import skill_trials
import patterns
import personal


class Personal(Folder):
    def pilot(self, operation, consent=False, **kwargs):
        return app.execute(argparse.Namespace(action="improve", operation=operation, project=self.scope,
                                              consent=consent, **kwargs), self.db)

    def setUp(self):
        super().setUp()
        assignment = patch("skill_trials.secrets.randbelow", return_value=1)
        self.draw = assignment.start()
        self.addCleanup(assignment.stop)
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

    def test_offer_uses_corrections_and_review_flags_later_overlap_and_conflict(self):
        for i in range(patterns.MIN_SESSIONS):
            self.prompt("견적서 작성", str(i))
            self.event("Stop", str(i))
            self.prompt("아니, 부가세 포함으로 해줘", str(i))
        item, = self.pilot("preview")
        self.assertEqual(item["plan"], {"vat": "포함", "correction": ""})
        self.pilot("activate", True, candidate=item["id"])
        self.enable("restate-goal")
        self.prompt("견적서 부가세 별도", "different")
        row, = self.pilot("inspect")["skills"]
        self.assertEqual(row["review_conflicts"], ["vat"])
        self.assertEqual(row["review_overlap"], {"correction": "restate-goal"})
        self.assertEqual(row["state"], "active")

    def test_task_specific_feedback_generates_no_executable_commands(self):
        for i in range(patterns.MIN_SESSIONS):
            self.prompt("run tests", str(i))
            self.event("PostToolUseFailure", str(i), tool_name="Bash", tool_input={"command": "private-command"})
        item, = self.pilot("preview")
        self.assertIn("Check tool availability", item["skill"])
        self.assertNotIn("private-command", json.dumps(item))
        self.assertNotIn("private-command", "\n".join(self.db.iterdump()))

    def activate(self):
        self.train()
        item, = self.pilot("preview")
        return self.pilot("activate", True, candidate=item["id"])["activated"]

    def test_assign_once_ignore_unfinished_and_measure_only_first_answer(self):
        version = self.activate()
        self.draw.return_value = 0
        self.assertNotIn("personal-quote", self.context(self.prompt("견적서 써줘", "off")))
        self.event("Stop", "off")
        self.draw.return_value = 1
        self.assertNotIn("personal-quote", self.context(self.prompt("견적서 또 작성", "off")))
        self.assertIn("personal-quote", self.context(self.prompt("견적서 써줘", "on")))
        self.event("Stop", "on")
        self.prompt("아니, 부가세 포함해야지", "on")
        self.prompt("견적서", "pending")
        self.prompt("보고서", "pending")
        self.event("Stop", "pending")
        self.db.commit()
        now = time.time()
        self.assertEqual(skill_trials.arms(self.db, version, now), {})
        self.assertEqual(skill_trials.arms(self.db, version, now + runner.DAY), {0: (1, 0), 1: (1, 1)})

    def test_daily_retirement_notifies_once_without_touching_protection(self):
        self.enable("send-guard")
        version = self.activate()
        self.db.commit()
        trials.daily(self.db, time.time() + runner.DURATION)
        result, = self.pilot("inspect")["skills"]
        self.assertEqual((result["state"], result["verdict"]), ("retired", "no effect"))
        message = catalog.offer(self.db, self.scope, "verdict")["systemMessage"]
        self.assertIn("no clear difference", message)
        self.assertNotIn("no clear difference", str(catalog.offer(self.db, self.scope, "next")))
        self.assertTrue(self.denial(self.event("PreToolUse", tool_name="mcp__test__send_message")))
        replacement = self.pilot("rollback", True, revision=version)["activated"]
        self.pilot("keep", True, revision=replacement)
        self.db.commit()
        trials.daily(self.db, time.time() + runner.DURATION)
        self.assertEqual(self.pilot("inspect")["skills"][0]["verdict"], "keep")
        self.pilot("stop", True)
        for table in ("pilot_samples", "pilot_turns", "pilot_cases", "pilot_trials", "pilot_versions",
                      "pilot_proposals", "pilot_projects"):
            self.assertFalse(self.db.execute(f"SELECT 1 FROM {table}").fetchone())

    def test_daily_verdict_with_both_effect_directions(self):
        for worse in (False, True):
            version = self.activate()
            now = time.time()
            self.db.executemany("INSERT INTO pilot_samples VALUES(?,?,?,?,1,?)",
                                [(version, str(i), i % 2, now, int((i % 2) == worse)) for i in range(200)])
            self.db.execute("INSERT INTO pilot_samples VALUES(?,?,0,?,1,0)",
                            (version, "late", now + 1.8 * runner.DAY))
            self.db.commit()
            trials.daily(self.db, now + 2 * runner.DAY)
            row = self.pilot("inspect")["skills"][0]
            self.assertEqual(row["verdict"], "worse" if worse else "better")
            self.assertEqual(row["state"], "retired" if worse else "active")
            self.assertEqual(row["arms"]["off"]["sessions"], 100)
            with patch("time.time", return_value=now + 3 * runner.DAY):
                self.assertEqual(self.pilot("inspect")["skills"][0]["arms"], row["arms"])
            self.pilot("stop", True)
            self.pilot("start", True)

    def test_merge_into_one_revision_and_restore_earlier_content(self):
        first = self.activate()
        self.train("견적서 날짜 형식 YYYY-MM-DD")
        proposal, = self.pilot("preview")
        self.assertEqual(proposal["parent"], first)
        self.assertEqual(set(proposal["plan"]), {"date", "digits", "vat"})
        self.pilot("activate", True, candidate=proposal["id"])
        self.assertIn("YYYY-MM-DD", self.context(self.prompt("견적서 작성", "merged")))
        self.pilot("rollback", True, revision=first)
        current, previous, original = self.pilot("inspect")["skills"]
        self.assertEqual([v["state"] for v in (current, previous, original)], ["active", "superseded", "superseded"])
        self.assertEqual(current["skill"], original["skill"])
        self.assertNotEqual(current["id"], first)

    def offer(self, sid):
        with patch.object(catalog, "eligible", return_value=[]):
            return (catalog.offer(self.db, self.scope, sid) or {}).get("systemMessage", "")

    def test_automatic_offer_bound_to_first_reply_and_project(self):
        self.train()
        self.assertIn("including VAT", self.offer("s1"))
        self.assertNotIn("including VAT", self.offer("s2"))
        self.assertFalse(catalog.answer(self.db, self.scope, "s2", "yes"))
        result = catalog.answer(self.db, self.scope, "s1", "yes")
        self.assertIn("trial started", result["systemMessage"])
        self.assertFalse(catalog.answer(self.db, self.scope, "s1", "yes"))
        self.assertEqual(len(self.pilot("inspect")["skills"]), 1)

    def test_declined_expired_or_conflicting_offers_do_not_activate(self):
        self.train()
        self.offer("decline")
        catalog.answer(self.db, self.scope, "decline", "never")
        self.assertFalse(self.offer("later"))
        self.db.execute("DELETE FROM catalog_asks")
        self.offer("expired")
        self.db.execute("UPDATE catalog_offers SET offered=0")
        self.assertIn("expired", catalog.answer(self.db, self.scope, "expired", "yes")["systemMessage"])
        self.assertFalse(self.pilot("inspect")["skills"])
        self.db.execute("DELETE FROM catalog_offer_log")
        self.offer("changed")
        self.prompt("견적서는 부가세 별도", "new")
        self.assertIn("changed", catalog.answer(self.db, self.scope, "changed", "yes")["systemMessage"])
        self.assertFalse(self.pilot("inspect")["skills"])
