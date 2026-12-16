import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_trials import app, trials
import catalog


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.root / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.scope = catalog.project(self.root)
        self.event = {"session_id": "one", "hook_event_name": "UserPromptSubmit", "cwd": self.scope}

    def test_project_consent_single_use_and_assignment(self):
        with trials.database() as db:
            self.assertIsNone(catalog.dispatch(db, self.event))
            db.execute("INSERT INTO snapshots VALUES('2026-01-01',?)", (json.dumps({"reasks": 3}),))
            self.assertNotIn("reasks", catalog.signals(db, self.scope))
            for _ in range(2):
                catalog.dispatch(db, dict(self.event, prompt="explain again"))
            db.execute("INSERT INTO metadata VALUES('welcomed', 1)")
            with patch.dict(catalog.ENTRIES, {catalog.ANSWER.id: catalog.ANSWER}, clear=True):
                offered = catalog.offer(db, self.scope, "one")["systemMessage"]
            # The offer says what changes for the person, not how the piece works.
            self.assertIn("answer-first", offered)
            self.assertIn(catalog.ANSWER.plain, offered)
            self.assertNotIn(catalog.ANSWER.check, offered)
            self.assertIsNone(catalog.answer(db, self.scope, "other", "yes"))
            self.assertIn("Enabled", catalog.answer(db, self.scope, "one", "yes")["systemMessage"])
            self.assertIsNone(catalog.answer(db, self.scope, "one", "yes"))
            with patch("runner.secrets.randbelow", return_value=1):
                self.assertIn("additionalContext", catalog.dispatch(db, self.event)["hookSpecificOutput"])
            self.assertIsNone(catalog.dispatch(db, dict(self.event, cwd="/")))
            with patch("runner.secrets.randbelow", return_value=0):
                self.assertTrue(catalog.dispatch(db, self.event))
                self.assertIsNone(catalog.dispatch(db, dict(self.event, session_id="two")))
            catalog.configure(db, self.scope, "answer-first", False)
            self.assertIsNone(catalog.dispatch(db, self.event))
            self.assertEqual(db.execute("SELECT count(*) FROM samples").fetchone()[0], 2)

    def test_new_start_expires_old_consent_even_at_weekly_limit(self):
        import argparse
        import io
        import time
        with trials.database() as db, patch.object(app, "CLAUDE", self.root):
            db.execute("INSERT INTO metadata VALUES('welcomed', 1)")
            for piece in ("answer-first", "investigation"):
                db.execute("INSERT INTO catalog_offers VALUES(?,?,?,?)", (self.scope, piece, time.time(), "one"))
                db.execute("INSERT INTO catalog_offer_log VALUES(?)", (time.time(),))
            db.commit()
            with patch("sys.stdin", io.StringIO(json.dumps(self.event))):
                self.assertIsNone(app.execute(argparse.Namespace(action="hook", event="start"), db))
            db.commit()
            self.assertIsNone(catalog.answer(db, self.scope, "one", "yes"))


class PlainWords(unittest.TestCase):
    def test_every_piece_says_what_changes_for_the_person(self):
        for entry in catalog.PIECES:
            self.assertTrue(entry.plain, entry.id)
            self.assertNotIn("diff", entry.plain, entry.id)
            self.assertNotIn("checkout", entry.plain, entry.id)

    def test_catalog_list_carries_the_plain_line(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(os.environ, HARNESS_TRIALS_HOME=str(Path(tmp) / "state")):
            with trials.database() as db:
                listed = {item["id"]: item for item in catalog.describe(db, catalog.project(tmp))}
        self.assertEqual(listed["compaction-checkpoint"]["plain"], catalog.ENTRIES["compaction-checkpoint"].plain)

