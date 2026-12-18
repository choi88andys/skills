"""Local trace capture and independent references across both hook adapters."""
import argparse
import json
import time

from test_nondeveloper import Folder
from test_trials import app
import learning


class Lab(Folder):
    def learn(self, operation, **kwargs):
        defaults = dict(action="learn", operation=operation, project=self.scope, consent=True, capture=True,
                        input=[], output=None, file=None, case=None)
        return app.execute(argparse.Namespace(**{**defaults, **kwargs}), self.db)


class Capture(Lab):
    def test_feature_measurement_keeps_missing_evidence_distinct_from_success(self):
        self.learn("start")
        self.enable("restate-goal")
        self.prompt("고쳐줘")
        self.event("Stop", last_assistant_message="bad")
        self.prompt("정답: good")
        scores = self.learn("scores")
        self.assertEqual(scores["restate-goal"]["failed"], 1)
        self.assertIsNone(scores["answer-first"]["failed"])
        self.assertIsNone(scores["send-guard"]["wrong"])
        self.assertEqual(set(scores), set(app.catalog.ENTRIES))

    def test_separate_consent_and_pre_task_snapshots(self):
        self.prompt("no capture")
        with self.assertRaises(ValueError):
            self.learn("start", consent=False)
        self.learn("start", input=["data.tsv"], output="answer.json")
        (self.folder / "data.tsv").write_text("0021")
        self.prompt("Preserve SKU")
        (self.folder / "data.tsv").write_text("changed")
        self.event("PostToolUseFailure", tool_name="Read")
        (self.folder / "answer.json").write_text("21")
        self.event("Stop")
        self.prompt("정답: 0021")
        case, = learning.cases(self.db, self.scope)
        self.assertEqual(case["inputs"], {"data.tsv": "0021"})
        self.assertEqual((case["request"], case["result"], case["expected"]), ("Preserve SKU", "21", "0021"))
        self.assertEqual(case["tools"], [["Read", True]])
        self.assertNotIn("Preserve SKU", str(self.learn("inspect")))
        self.learn("stop")
        self.assertEqual(learning.cases(self.db, self.scope), [])

    def test_codex_unknown_task_and_no_cross_session_feedback(self):
        self.learn("start")
        for event, content in (("UserPromptSubmit", "merge intersecting ranges"), ("Stop", "wrong")):
            app.codex_catalog(self.db, dict(cwd=self.scope, session_id="c", hook_event_name=event,
                                            prompt=content, last_assistant_message=content))
        self.prompt("정답: other", "other")
        self.prompt("아니, 마지막 구간이 빠졌어", "c")
        case, = learning.cases(self.db, self.scope)
        self.assertTrue(learning.failure(case))
        self.assertIsNone(case["expected"])
        self.assertFalse(learning.cases(self.db, str(self.root)))

    def test_skip_secret_symlink_and_interrupted_turn(self):
        with self.assertRaises(ValueError):
            self.learn("start", input=["../private.txt"])
        self.learn("start")
        self.prompt("unfinished")
        self.prompt("password=secret")
        self.event("Stop", last_assistant_message="private result")
        self.assertFalse(learning.cases(self.db, self.scope))
        self.learn("stop")
        (self.root / "private.txt").write_text("private")
        (self.folder / "input.txt").symlink_to(self.root / "private.txt")
        self.learn("start", input=["input.txt"])
        self.prompt("read")
        self.event("Stop", last_assistant_message="private")
        self.assertFalse(learning.cases(self.db, self.scope))

    def test_import_is_idempotent_and_references_are_frozen(self):
        self.learn("start", capture=False)
        self.prompt("ignored")
        self.event("Stop", last_assistant_message="ignored")
        dataset = self.root / "chosen.json"
        dataset.write_text(json.dumps([dict(session="a", request="count", result="4")]))
        self.learn("import", file=dataset)
        self.assertEqual(self.learn("import", file=dataset)["complete"], 1)
        case, = learning.cases(self.db, self.scope)
        answer = self.root / "correct"
        answer.write_text("5")
        self.learn("reference", case=case["id"], file=answer)
        with self.assertRaises(ValueError):
            self.learn("reference", case=case["id"], file=answer)
        self.assertTrue(self.learn("inspect")["cases"][0]["failed"])
        self.db.execute("UPDATE learning_cases SET created=?", (time.time() - learning.WINDOW - 1,))
        self.assertFalse(self.learn("inspect")["cases"])
