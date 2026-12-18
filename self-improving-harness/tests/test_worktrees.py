"""Use real Git metadata and both plugin entry points with a disposable registry."""
import argparse
import json
import subprocess
import sys
from unittest.mock import patch

from test_learning import Lab
from test_trials import ROOT, app
import catalog
import learning


class Worktrees(Lab):
    def setUp(self):
        super().setUp()
        self.db.commit()
        self.git("init", "-q")
        self.branch = self.link("one")
        self.other = self.root / "clone"
        self.git("clone", "-q", self.scope, self.other)

    def git(self, *args):
        subprocess.run(["git", "-C", self.scope, *args], check=True, capture_output=True)

    def link(self, name):
        branch = self.root / ("work " + name)
        self.git("worktree", "add", "--orphan", "-b", "test/" + name, branch)
        return branch

    def pilot(self, folder, operation, **options):
        args = dict(action="improve", project=str(folder), operation=operation, consent=True)
        return app.execute(argparse.Namespace(**{**args, **options}), self.db)

    def event_at(self, folder, name="UserPromptSubmit", sid="one", agent="claude", **options):
        event = dict(cwd=str(folder), hook_event_name=name, session_id=sid, **options)
        if agent == "codex":
            return app.codex_catalog(self.db, event)
        return catalog.dispatch(self.db, event)

    def test_explicit_separate_scope_and_local_override(self):
        self.learn("start")
        self.pilot(self.folder, "start", worktrees=True)
        self.assertTrue(self.pilot(self.branch, "inspect")["observing"])
        self.assertFalse(self.learn("inspect", project=str(self.branch))["enabled"])
        self.learn("start", project=str(self.branch), capture=False)
        self.learn("start", worktrees=True)
        self.assertFalse(self.learn("inspect", project=str(self.branch))["capture"])
        self.assertTrue(self.learn("inspect", project=str(self.link("two")))["capture"])
        self.pilot(self.folder, "stop")
        self.assertFalse(self.pilot(self.branch, "inspect")["observing"])
        self.assertTrue(self.learn("inspect", project=str(self.branch))["enabled"])
        self.learn("stop", project=str(self.branch))
        self.assertFalse(self.learn("inspect", project=str(self.branch))["enabled"])
        self.assertTrue(self.learn("inspect")["capture"])
        self.learn("start", worktrees=True)
        self.assertFalse(self.learn("inspect", project=str(self.branch))["enabled"])
        self.learn("stop")
        self.assertIsNone(self.db.execute("SELECT 1 FROM learning_exclusions").fetchone())

    def test_shared_capture_reads_only_the_current_checkout(self):
        self.learn("start", worktrees=True, auto=True, input=["in.txt"], output="out.txt")
        self.db.commit()
        for i, path in enumerate((self.folder, self.branch, self.link("two"), self.other)):
            (path / "in.txt").write_text("input" + str(i))
            (path / "out.txt").write_text("output" + str(i))
            nested = path / "sub"
            nested.mkdir()
            for event in ("UserPromptSubmit", "Stop"):
                self.event_at(nested, event, str(i), "codex" if i == 1 else "claude", prompt="work")
        cases = learning.cases(self.db, self.scope)
        self.assertEqual([(c["inputs"]["in.txt"], c["result"]) for c in cases],
                         [(f"input{i}", f"output{i}") for i in range(3)])
        self.assertEqual(learning.cases(self.db, str(self.branch)), [])
        self.assertFalse(self.learn("inspect", project=str(self.other))["enabled"])
        info = self.learn("inspect", project=str(self.branch))
        self.assertEqual(info["worktrees"]["primary"], self.scope)
        self.assertIsNotNone(info["automatic"])
        self.assertEqual(len(info["cases"]), 3)
        self.assertFalse(self.pilot(self.branch, "inspect")["observing"])
        with self.assertRaises(ValueError):
            self.learn("stop", project=str(self.branch))
        self.learn("stop")
        self.learn("start")
        self.assertFalse(self.learn("inspect", project=str(self.branch))["enabled"])

    def test_a_moved_session_cannot_mix_files_or_references_between_worktrees(self):
        self.learn("start", worktrees=True, output="result.txt")
        (self.folder / "result.txt").write_text("main")
        (self.branch / "result.txt").write_text("branch")
        self.event_at(self.branch, prompt="first input")
        self.event_at(self.folder, "Stop")
        self.assertEqual(learning.cases(self.db, self.scope), [])
        self.event_at(self.branch, "Stop")
        self.event_at(self.folder, prompt="Expected output: main")
        case, = learning.cases(self.db, self.scope)
        self.assertEqual(case["result"], "branch")
        self.assertIsNone(case["expected"])

    def test_shared_advice_does_not_transfer_catalog_choices_or_file_grants(self):
        self.pilot(self.folder, "start", worktrees=True)
        self.learn("start", worktrees=True)
        self.learn("policy", mode="automatic", revision=None)
        self.assertEqual(self.learn("policy", project=str(self.branch), mode=None, revision=None)["mode"], "sandbox")
        for i, path in enumerate((self.folder, self.branch, self.link("two"))):
            self.event_at(path, sid=str(i), prompt="견적서는 부가세 포함")
        self.assertEqual(self.pilot(self.branch, "inspect")["patterns"][0]["sessions"], 3)
        with patch.object(catalog, "eligible", return_value=[]):
            self.assertIn("including VAT", catalog.offer(self.db, str(self.branch), "choice")["systemMessage"])
        self.assertIsNone(catalog.answer(self.db, str(self.other), "choice", "yes"))
        self.assertIn("started", catalog.answer(self.db, str(self.branch), "choice", "yes")["systemMessage"])
        with patch("skill_trials.secrets.randbelow", return_value=1):
            result = self.event_at(self.branch, sid="use", agent="codex", prompt="견적서 작성")
            self.assertIn("including VAT", self.context(result))
            self.event_at(self.branch, "Stop", "use", "codex")
            self.assertIsNotNone(self.db.execute("SELECT completed FROM pilot_samples").fetchone()[0])
        self.db.execute("INSERT OR REPLACE INTO catalog_offers VALUES(?,?,?,?)",
                        (self.scope, "answer-first", 1, "catalog"))
        self.assertIsNone(catalog.answer(self.db, str(self.branch), "catalog", "yes"))

    def test_reject_invalid_pointer_submodule_and_unapproved_enrollment(self):
        with self.assertRaises(ValueError):
            self.learn("start", worktrees=True, consent=False)
        with self.assertRaises(ValueError):
            self.learn("start", worktrees=True, project=str(self.branch))
        self.learn("start", worktrees=True)
        fake = self.root / "fake"
        fake.mkdir()
        (fake / ".git").write_bytes((self.branch / ".git").read_bytes())
        self.assertFalse(self.learn("inspect", project=str(fake))["enabled"])
        nested = self.branch / "nested"
        nested.mkdir()
        (nested / ".git").write_text("gitdir: ../.git/modules/nested")
        self.assertFalse(self.learn("inspect", project=str(nested))["enabled"])
        self.db.execute("UPDATE learning_shares SET inode=-1")
        self.assertFalse(self.learn("inspect", project=str(self.branch))["enabled"])

    def test_cli_background_and_weekly_share_one_enrollment(self):
        def cli(*args):
            return json.loads(subprocess.check_output([sys.executable, "-B", str(ROOT / "scripts/app.py"), *args],
                                                      cwd=self.folder))
        cli("learn", "start", "--project", ".", "--capture", "--auto", "--worktrees", "--consent")
        self.assertTrue(cli("learn", "inspect", "--project", str(self.branch))["capture"])
        event = dict(cwd=str(self.branch), session_id="session")
        args = argparse.Namespace(action="hook", event="background")
        with patch("app.json.load", return_value=event), patch("app.background"), patch("app.folder_day"), patch(
                "app.adoption.automatic") as run:
            app.execute(args, self.db)
            run.assert_called_once_with(self.db, self.scope)
        self.db.execute("UPDATE learning_projects SET started=0")
        self.assertIn("Last 7 days", catalog.offer(self.db, str(self.branch), "a")["systemMessage"])
        self.assertNotIn("Last 7 days", str(catalog.offer(self.db, self.scope, "b")))
