import json
import os
import unittest
from unittest.mock import patch

from test_author import Tasks
import isolated
import local_model
import replay


def response(text, tokens=10):
    return dict(text=text, tokens=tokens, elapsed_ms=12, api_cost_usd=0)


class Replay(Tasks):
    def setUp(self):
        super().setUp()
        engine = patch.object(local_model, "engine", return_value=["offline"])
        engine.start()
        self.addCleanup(engine.stop)

    def test_whole_task_arms_never_see_reference_and_restart_uses_frozen_pairs(self):
        outputs = [response(json.dumps(self.analysis)), response("ADVICE")]
        for i in (0, 1, 3):
            outputs.extend([response("bad"), response(f"{i}ba")])
        with patch.object(local_model.Session, "ask", side_effect=outputs) as call:
            result = self.learn("replay")
            self.assertTrue(result["report"]["eligible"])
            self.assertEqual(result["report"]["after"]["passed"], 3)
            self.assertTrue(result["report"]["rows"][-1]["held_out"])
            self.assertEqual(result, self.learn("replay"))
            self.assertEqual(call.call_count, 8)
            for pair in call.call_args_list[2:]:
                self.assertEqual(set(pair.args[2]), {"request", "inputs"})
                self.assertNotIn("3ba", str(pair.args))
        self.learn("stop")
        self.assertFalse(self.db.execute("SELECT 1 FROM learning_runs").fetchone())

    def test_a_single_regression_or_no_holdout_disqualifies_a_candidate(self):
        good = response("a")
        good["passed"] = True
        bad = dict(good, passed=False)
        rows = [dict(held_out=False, before=bad, after=good)]
        self.assertFalse(replay.verdict(rows)["eligible"])
        rows.append(dict(held_out=True, before=good, after=bad))
        self.assertFalse(replay.verdict(rows)["eligible"])

    def test_duplicated_task_does_not_count_as_unseen_input(self):
        self.db.execute("UPDATE learning_cases SET inputs='{}'")
        self.db.commit()
        with patch.object(local_model.Session, "ask", side_effect=[
                response(json.dumps(self.analysis)), response("ADVICE")]):
            with self.assertRaisesRegex(ValueError, "independent matching"):
                self.learn("replay")

    def test_blind_judge_requires_agreement_under_reversal(self):
        session = local_model.Session(self.db, self.scope)
        case = dict(request="trim", inputs={}, expected=None, feedback="keep newlines")
        with patch.object(session, "ask", side_effect=[response("FIRST"), response("FIRST")]):
            with self.assertRaisesRegex(ValueError, "Order-dependent"):
                replay.judge(session, case, "a", "b")
        with patch.object(session, "ask", side_effect=[response("SECOND"), response("FIRST")]):
            self.assertEqual(replay.judge(session, case, "a", "b"), (False, True, "blind-pair"))

    def test_no_runtime_fallback_to_host_execution(self):
        with patch.object(isolated, "endpoint", side_effect=ValueError("offline")), patch.object(
                isolated.shutil, "which", return_value="/docker"), patch.object(isolated.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "offline"):
                isolated.transform("sha256:" + "a" * 64, self.source, "reverse", {"in.txt": "ab1"})
            run.assert_not_called()

    @unittest.skipUnless(os.environ.get("HARNESS_DOCKER_TEST"), "explicit isolated Docker integration")
    def test_repair_with_real_worker_and_no_held_out_leak(self):
        replacement = "def transform(text):\n    return text[::-1]"
        with patch.object(local_model.Session, "ask", side_effect=[
                response(json.dumps(self.analysis)), response("def solve(request, inputs): return 'bad'"),
                response(replacement), response("bad"), response("bad"), response("bad")]) as call:
            result = self.learn("replay")
            self.assertTrue(result["report"]["eligible"])
            self.assertEqual(result["report"]["after"]["tokens"], 0)
            self.assertNotIn("3ba", str(call.call_args_list[2]))
            self.assertNotIn(self.analysis["procedure"], result["skill"])
            self.assertIn("transform", result["source"])
