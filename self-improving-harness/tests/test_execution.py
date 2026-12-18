import json
from unittest.mock import patch

from test_learning import Lab
import adoption
import execution
import learning


class Policy(Lab):
    def setUp(self):
        super().setUp()
        self.learn("start")
        spec = dict(name="learned-demo", terms=["clean"], source="", skill="advice")
        self.rev = adoption.install(self.db, self.scope, spec, {})["activated"]

    def mode(self, mode=None, revision=None, **options):
        return self.learn("policy", mode=mode, revision=revision, **options)

    def test_migration_override_revoke_and_stop(self):
        self.assertEqual(self.mode(revision=self.rev)["mode"], "sandbox")
        self.mode("manual")
        before = self.mode(revision=self.rev)
        self.assertEqual(before["mode"], "manual")
        self.assertEqual(self.mode("automatic", self.rev)["mode"], "automatic")
        again = self.mode("inherit", self.rev)
        self.assertEqual(again["mode"], "manual")
        self.assertNotEqual(before["generation"], again["generation"])
        self.assertEqual(self.learn("revoke", revision=self.rev, mode=None)["mode"], "sandbox")
        self.assertEqual(self.mode()["mode"], "manual")
        self.mode("automatic", self.rev)
        self.learn("revoke", revision=None, mode=None)
        self.assertEqual(self.mode(revision=self.rev)["mode"], "sandbox")
        self.mode("automatic")
        self.learn("stop")
        self.assertEqual(self.mode()["mode"], "sandbox")
        with self.assertRaises(ValueError):
            self.mode("automatic")

    def test_invalid_policy_and_no_inherited_override(self):
        with self.assertRaises(ValueError):
            self.mode("manual", consent=False)
        with self.assertRaises(ValueError):
            self.mode("inherit")
        with self.assertRaises(ValueError):
            self.mode("manual", 0)
        self.mode("automatic", self.rev)
        self.learn("remove", revision=self.rev)
        with self.assertRaises(ValueError):
            self.mode(revision=self.rev)
        new = self.learn("rollback", revision=self.rev)["activated"]
        self.assertEqual(self.mode(revision=new)["mode"], "sandbox")

    def test_probe_evidence_is_private_and_does_not_change_policy(self):
        learning.add(self.db, self.scope, "session", "private request", {}, "ok")
        self.db.execute("UPDATE learning_cases SET tools=?", (json.dumps([["mcp__private", False]]),))
        folder = self.folder / ".agents/skills/example"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("private description for an example skill")
        with patch.object(execution.shutil, "which", side_effect=lambda name: name if name == "git" else None):
            result = self.learn("capabilities", include_user=False, exposed=["agent_edit"])
        facts = result["capabilities"]
        self.assertEqual(facts["agent_edit"]["state"], "available")
        self.assertEqual(facts["git"]["state"], "available")
        self.assertEqual(facts["skill"]["state"], "available")
        self.assertEqual(facts["docker"]["state"], "unavailable")
        self.assertEqual(facts["connector"]["state"], "unknown")
        self.assertIn("success in past day", facts["connector"]["evidence"])
        self.assertNotIn("private", str(result))
        self.assertEqual(result["policy"]["mode"], "sandbox")
