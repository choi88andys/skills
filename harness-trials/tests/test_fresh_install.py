"""The first start after an install, as a new user meets it: found on 2026-12-15 by installing 0.11.0
into an empty home the way GUIDE.ko.md says. The SessionStart hooks open a registry that does not
exist yet all at once, and a yes is confirmed by the name the offer used."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from test_nondeveloper import Folder
import catalog

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
# Each process waits for one shared start time, so the opens race the way the hooks of one event do.
OPEN = """import sys, time
sys.path.insert(0, sys.argv[1])
import trials
time.sleep(max(0.0, float(sys.argv[2]) - time.time()))
with trials.database() as db:
    db.execute("SELECT count(*) FROM metadata").fetchone()
"""
ROUNDS = 5
HOOKS = 4


class FreshRegistry(unittest.TestCase):
    def test_hooks_that_start_together_all_open_a_registry_that_does_not_exist_yet(self):
        # On 0.11.0 a hook that lost the race to switch the new file to WAL ended in "database is
        # locked" and did nothing: the welcome, an offer or a measurement of the first start.
        failed = []
        for _ in range(ROUNDS):
            with tempfile.TemporaryDirectory() as home:
                env = dict(os.environ, HARNESS_TRIALS_HOME=home)
                start = str(time.time() + 1.0)
                runs = [subprocess.Popen([sys.executable, "-c", OPEN, str(SCRIPTS), start], env=env,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                        for _ in range(HOOKS)]
                for run in runs:
                    _, err = run.communicate(timeout=60)
                    if run.returncode:
                        failed.append(err.strip().splitlines()[-1:])
        self.assertEqual(failed, [])


class Confirmation(Folder):
    def test_a_yes_is_confirmed_by_the_name_the_offer_used(self):
        self.db.execute("INSERT INTO catalog_offers VALUES(?, 'dangerous-command', ?, 's1')", (self.scope, time.time()))
        with patch.dict(os.environ, HARNESS_TRIALS_LANGUAGE="ko"):
            note = self.context(catalog.answer(self.db, self.scope, "s1", "네"))
        self.assertIn("위험한 명령 막기", note)
        self.assertNotIn("dangerous-command", note)


if __name__ == "__main__":
    unittest.main()
