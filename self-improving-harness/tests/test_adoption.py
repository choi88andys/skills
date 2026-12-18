import json
import time
from unittest.mock import patch

from test_author import Tasks
from test_replay import response
from test_trials import app, runner, trials
import adoption
import learning
import local_model


class Adoption(Tasks):
    def setUp(self):
        super().setUp()
        engine = patch.object(local_model, "engine", return_value=["offline"])
        engine.start()
        self.addCleanup(engine.stop)
        self.learn("start", capture=False, auto=True)
        self.db.commit()

    def generate(self):
        outputs = [response(json.dumps(self.analysis)), response("ADVICE")]
        for i in (0, 1, 3):
            outputs.extend([response("bad"), response(f"{i}ba")])
        with patch.object(local_model.Session, "ask", side_effect=outputs):
            adoption.automatic(self.db, self.scope)
        return self.learn("preview")["candidate"]

    def test_notice_consent_holdout_keep_and_version_rollback(self):
        token = self.generate()
        self.assertIn("Skill", adoption.notice(self.db, self.scope, "ko"))
        self.assertIsNone(adoption.notice(self.db, self.scope, "ko"))
        self.assertFalse(adoption.active(self.db, self.scope))
        with self.assertRaises(ValueError):
            self.learn("approve", candidate=token, consent=False)
        self.db.rollback()
        revision = self.learn("approve", candidate=token)["activated"]
        with self.assertRaises(ValueError):
            self.learn("approve", candidate=token)
        self.assertEqual(self.learn("inspect")["skills"][0]["state"], "active")
        prompt = "warehouse catalog codes"
        with patch("skill_trials.secrets.randbelow", return_value=0), patch.object(local_model.Session, "ask") as ask:
            self.assertIsNone(adoption.apply(self.db, self.scope, prompt, {}, "off"))
            ask.assert_not_called()
        self.learn("keep", revision=revision)
        with patch.object(local_model.Session, "ask", return_value=response("12")):
            self.assertEqual(adoption.apply(self.db, self.scope, prompt, {}, "live")["text"], "12")
            self.assertIsNone(adoption.apply(self.db, self.scope, "unrelated", {}))
        self.learn("remove", revision=revision)
        self.assertIsNone(adoption.apply(self.db, self.scope, prompt, {}))
        self.assertNotEqual(self.learn("rollback", revision=revision)["activated"], revision)
        self.assertEqual(len(self.learn("inspect")["skills"]), 2)
        self.learn("stop")
        self.assertEqual(self.learn("inspect")["skills"], [])

    def test_stale_or_tampered_proposal_cannot_be_approved(self):
        token = self.generate()
        learning.add(self.db, self.scope, "outside", "New unrelated task", {}, "ok")
        self.assertEqual(self.learn("preview")["candidate"], token)
        learning.add(self.db, self.scope, "later", "Reverse warehouse catalog codes", {}, "bad")
        with self.assertRaises(ValueError):
            self.learn("approve", candidate=token)
        self.db.rollback()
        self.db.execute("UPDATE learning_runs SET report='{}'")
        with self.assertRaises(ValueError):
            self.learn("approve", candidate=token)
        self.assertFalse(adoption.active(self.db, self.scope))

    def test_daily_expiry_and_label_pilot_isolation(self):
        token = self.generate()
        revision = self.learn("approve", candidate=token)["activated"]
        import personal
        from argparse import Namespace
        personal.execute(self.db, self.scope, Namespace(operation="stop", consent=True))
        self.assertTrue(adoption.active(self.db, self.scope))
        self.db.commit()
        trials.daily(self.db, time.time() + runner.DURATION)
        report = self.learn("inspect")["skills"][0]
        self.assertEqual((report["id"], report["state"]), (revision, "retired"))
        self.assertTrue(app.catalog.offer(self.db, self.scope, "new")["systemMessage"])

    def test_approved_hook_works_in_both_adapters_and_keeps_source_private(self):
        self.db.execute("UPDATE learning_projects SET capture=1")
        self.db.commit()
        token = self.generate()
        revision = self.learn("approve", candidate=token)["activated"]
        with patch("skill_trials.secrets.randbelow", return_value=1), patch.object(
                local_model.Session, "ask", side_effect=ValueError("unavailable")):
            self.prompt("Reverse warehouse catalog codes", "failed")
            self.event("Stop", "failed")
        self.assertEqual(self.db.execute("SELECT failed FROM pilot_samples WHERE session='failed'").fetchone()[0], 1)
        self.learn("keep", revision=revision)
        with patch.object(local_model.Session, "ask", return_value=response("654321")):
            for agent in ("codex", "claude"):
                event = dict(cwd=self.scope, session_id=agent, hook_event_name="UserPromptSubmit",
                             prompt="Reverse warehouse catalog codes")
                result = app.codex_catalog(self.db, event) if agent == "codex" else app.catalog.dispatch(self.db, event)
                self.assertIn("654321", self.context(result))
                self.assertNotIn("solve(request", self.context(result))
