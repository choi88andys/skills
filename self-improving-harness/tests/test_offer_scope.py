"""Use disposable Git projects and real registry state for both clients."""
import subprocess
import sys
import time
from unittest.mock import patch

from test_nondeveloper import Folder
import app
import catalog
import offer_scope


class Decisions(Folder):
    piece = "commit-review"

    def setUp(self):
        super().setUp()
        (self.folder / ".git").mkdir()
        self.other = self.repo("other")
        self.match(self.scope)
        self.match(self.other)

    def repo(self, name):
        root = self.root / name
        (root / ".git").mkdir(parents=True)
        return str(root)

    def match(self, project, count=3):
        catalog.bump(self.db, project, "commit", count)

    def candidates(self, folder):
        return [e.id for e in catalog.eligible(self.db, folder, catalog.signals(self.db, folder), "codex")]

    def show(self, sid="first"):
        return catalog._make_offer(self.db, self.scope, sid, "en", catalog.ENTRIES[self.piece],
                                   catalog.signals(self.db, self.scope), "codex")

    def answer(self, prompt, sid="first"):
        return catalog.answer(self.db, self.scope, sid, prompt)

    def enabled(self, piece=None):
        return {r[0] for r in self.db.execute("SELECT project FROM catalog_choices WHERE piece=? AND enabled",
                                              (piece or self.piece,))}

    def test_current_only_and_existing_choices_suppress_offers_on_this_computer(self):
        self.assertIn("other", self.show())
        self.assertNotIn(self.piece, self.candidates(self.other))
        self.answer("yes")
        self.assertEqual(self.enabled(), {self.scope})
        self.assertNotIn(self.piece, self.candidates(self.other))
        self.db.execute("DELETE FROM catalog_offers")
        self.assertNotIn(self.piece, self.candidates(self.other))

    def test_selection_uses_original_numbers_and_separate_trials(self):
        third = self.repo("third")
        self.match(third)
        message = self.show()
        self.assertIn("2. third", message)
        self.assertIn("3. other", message)
        self.match(self.other)
        self.answer("선택 1,2")
        self.assertEqual(self.enabled(), {self.scope, third})
        self.assertEqual(self.db.execute("SELECT COUNT(DISTINCT trial) FROM catalog_choices").fetchone()[0], 2)
        self.assertIsNone(self.answer("auto apply"))

    def test_recommended_is_a_snapshot_not_a_future_default(self):
        self.show()
        late = self.repo("late")
        self.match(late)
        self.answer("추천 전체")
        catalog.offer(self.db, late, "new")
        self.assertEqual(self.enabled(), {self.scope, self.other})
        self.assertNotIn(self.piece, self.candidates(late))

    def test_auto_only_after_evidence_and_explicit_exceptions_win(self):
        self.show()
        self.answer("자동 적용")
        late = self.repo("late")
        self.match(late, 1)
        catalog.offer(self.db, late, "two")
        self.assertNotIn(late, self.enabled())
        self.match(late)
        catalog.offer(self.db, late, "three")
        self.assertIn(late, self.enabled())
        catalog.configure(self.db, late, self.piece, False)
        catalog.offer(self.db, late, "four")
        self.assertNotIn(late, self.enabled())
        self.assertEqual(self.enabled(), {self.scope, self.other})

    def test_changed_target_cannot_silently_authorize_a_different_directory(self):
        self.show()
        (self.root / "other").rename(self.root / "gone")
        self.repo("other")
        self.answer("recommended")
        self.assertFalse(self.enabled())

    def test_temporary_and_permanent_answers_span_projects(self):
        self.show()
        self.answer("later")
        self.assertNotIn(self.piece, self.candidates(self.other))
        self.db.execute("UPDATE catalog_asks SET until=0")
        self.assertIn(self.piece, self.candidates(self.other))
        catalog.never_offer(self.db, self.scope, self.piece)
        self.assertNotIn(self.piece, self.candidates(self.other))

    def test_legacy_refusal_and_existing_trials_exclude_recommendations(self):
        self.db.execute("INSERT INTO catalog_asks(project,piece,never) VALUES(?,?,1)", (self.other, self.piece))
        self.assertNotIn(self.piece, self.candidates(self.scope))
        self.db.execute("DELETE FROM catalog_asks")
        catalog.configure(self.db, self.other, "investigation", True)
        self.assertNotIn("2. other", self.show())

    def test_global_off_stops_future_assignment_and_pending_answers(self):
        self.show()
        self.answer("auto apply")
        with patch.object(sys, "argv", ["app.py", "catalog", "disable", self.piece, "--everywhere", "--project", self.scope]):
            args = app.cli()
        catalog.execute(self.db, args)
        self.assertFalse(self.enabled())
        self.assertFalse(self.db.execute("SELECT * FROM catalog_future").fetchall())
        self.assertNotIn(self.piece, self.candidates(self.repo("new")))
        self.assertTrue(next(x for x in catalog.describe(self.db, self.other) if x["id"] == self.piece)["offer"]["never"])

    def test_no_interrupted_or_expired_group_consent(self):
        self.show()
        self.assertIsNone(self.answer("select 8"))
        self.assertIsNone(self.answer("recommended"))
        self.assertIsNone(self.answer("auto apply"))
        self.assertFalse(self.enabled())
        with patch("time.time", return_value=time.time()+catalog.LATER[0]+1):
            self.answer("auto apply")
        self.assertFalse(self.enabled())
        self.assertFalse(self.db.execute("SELECT * FROM catalog_future").fetchall())

    def test_recommendations_exclude_stale_and_quiet_folders(self):
        self.match(self.repo("quiet"), 1)
        self.db.execute("UPDATE catalog_evidence SET last=0 WHERE project=?", (self.other,))
        message = self.show()
        self.assertNotIn("2. other", message)
        self.assertNotIn("quiet", message)
        self.assertIn("auto apply", message)

    def test_copy_and_computer_settings_never_have_a_group_reply(self):
        for piece in ("file-history", "test-outcomes", catalog.AUTONOMY, "about-me"):
            self.assertFalse(offer_scope.shareable(catalog.ENTRIES[piece]))
        self.assertIsNone(offer_scope.selection("auto?", 2))
        self.assertIsNone(offer_scope.selection("recommended and send it", 2))

    def test_unknown_or_interrupted_scope_is_never_a_yes(self):
        self.show()
        self.assertIsNone(self.answer("추천 전체로 할까요?"))
        self.assertIsNone(self.answer("선택 1,2"))
        self.assertIsNone(self.answer("auto apply"))
        self.assertFalse(self.enabled())

    def test_acknowledged_in_codex_with_a_single_choice_from_the_list(self):
        self.show()
        reply = app.codex_catalog(self.db, {"session_id": "first", "cwd": self.scope,
            "hook_event_name": "UserPromptSubmit", "prompt": "select 2"})
        self.assertIn("other", reply["systemMessage"])
        self.assertEqual(self.enabled(), {self.other})
        self.assertNotIn(self.piece, self.candidates(self.scope))
        self.assertFalse(self.db.execute("SELECT * FROM catalog_menu").fetchall())

    def test_other_checkout_is_not_allowed_to_answer(self):
        self.show()
        self.assertIsNone(catalog.answer(self.db, self.other, "first", "auto apply"))
        self.assertFalse(self.enabled())
        self.answer("여기만")
        self.assertEqual(self.enabled(), {self.scope})

    def test_legacy_answers_and_global_off_keep_the_local_harness_in_charge(self):
        self.show()
        catalog.never_offer(self.db, self.other, self.piece)
        self.assertIsNone(self.answer("recommended"))
        self.assertFalse(self.enabled())
        self.assertNotIn(self.piece, self.candidates(self.scope))
        catalog.configure(self.db, self.scope, self.piece, True)
        self.assertEqual(self.enabled(), {self.scope})

    def test_project_changed_qualification_after_display(self):
        self.show()
        catalog.configure(self.db, self.other, "investigation", True)
        self.assertIn("changed", self.answer("recommended")["systemMessage"])
        self.assertFalse(self.enabled())

    def test_agent_specific_scope_and_decline_survive_update(self):
        self.db.execute("INSERT INTO catalog_asks(project,piece,declines,until,never) VALUES(?,?,1,?,0)",
                        (self.other, self.piece, time.time() + 500))
        self.assertNotIn(self.piece, self.candidates(self.scope))
        self.assertFalse(offer_scope.shareable(catalog.ENTRIES["file-history"]))

    def test_auto_never_provisions_file_history_or_permission_changes(self):
        for piece in ("file-history", catalog.AUTONOMY, "test-outcomes"):
            self.db.execute("INSERT INTO catalog_future VALUES(?,0)", (piece,))
        catalog.offer(self.db, self.scope, "safe")
        self.assertFalse(self.enabled("file-history"))
        self.assertFalse(self.enabled(catalog.AUTONOMY))
        self.assertFalse(self.enabled("test-outcomes"))

    def test_linked_worktree_shares_one_activation_and_explicit_disable_wins(self):
        (self.folder / ".git").rmdir()
        subprocess.run(["git", "init", "-q", self.scope], check=True)
        branch = self.root / "linked"
        subprocess.run(["git", "-C", self.scope, "-c", "user.name=Tests", "-c", "user.email=tests@example.test",
                        "-c", "core.hooksPath=/dev/null", "commit", "--allow-empty", "-qm", "fixture"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", self.scope, "-c", "core.hooksPath=/dev/null", "worktree", "add",
                        "-b", "test/linked", str(branch)], check=True, capture_output=True)
        self.match(str(branch))
        self.assertNotIn("linked", self.show())
        self.answer("yes")
        self.assertEqual(offer_scope.inherited(self.db, str(branch)), {self.piece: self.scope})
        with patch("catalog.held_out", return_value=False):
            self.assertTrue(catalog.assigned(self.db, str(branch), catalog.ENTRIES[self.piece], "child"))
        catalog.configure(self.db, str(branch), self.piece, False)
        self.assertFalse(offer_scope.inherited(self.db, str(branch)))
        self.assertEqual(self.enabled(), {self.scope})

    def test_mixed_auto_settings_never_enable_retired_trials_or_disabled_projects(self):
        self.show()
        self.answer("auto apply")
        self.db.execute("UPDATE trials SET state='restored', choice='remove'")
        catalog.offer(self.db, self.scope, "next")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM trials").fetchone()[0], 2)
        self.assertFalse(catalog.assigned(self.db, self.scope, catalog.ENTRIES[self.piece], "next"))

    def test_group_reply_in_korean_excludes_current_when_only_two_is_selected(self):
        with patch.dict("os.environ", HARNESS_TRIALS_LANGUAGE="ko"):
            offer = catalog._make_offer(self.db, self.scope, "one", "ko", catalog.ENTRIES[self.piece],
                                       catalog.signals(self.db, self.scope), "codex")
            self.assertIn("자동 적용", offer)
            self.assertIn("2. other", offer)
            self.assertIn("other", self.answer("선택 2", "one")["systemMessage"])
            self.assertEqual(self.enabled(), {self.other})

    def test_automatic_choice_clearly_shows_activation_on_next_visit(self):
        self.show()
        self.answer("auto apply")
        new = self.repo("future")
        self.match(new)
        self.assertIn("commit-review", catalog.offer(self.db, new, "new", "codex")["systemMessage"])
        self.assertEqual(self.enabled(), {self.scope, self.other, new})
        entry = next(row for row in catalog.describe(self.db, new) if row["id"] == self.piece)
        self.assertTrue(entry["auto"])

    def test_same_name_is_never_a_second_numeric_target(self):
        self.match(self.repo("unrelated/other"))
        self.assertEqual(self.show().count(". other ("), 1)
