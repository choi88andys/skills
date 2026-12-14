import argparse
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_trials import trials
import app
import catalog
import subagents


def agent(prompt, **extra):
    return dict(tool_name="Agent", tool_input=dict(prompt=prompt, description="d", **extra))


def bash(command, agent_id="a1"):
    event = dict(tool_name="Bash", tool_input={"command": command})
    if agent_id:
        event.update(agent_id=agent_id, agent_type="general-purpose")
    return event


class EscapeSentenceTest(unittest.TestCase):
    def test_appends_to_a_task_without_it_and_keeps_every_field(self):
        out = subagents.escape_sentence(agent("Read the logs.\nReport counts.", subagent_type="Explore",
                                              model="sonnet", run_in_background=True))["hookSpecificOutput"]
        self.assertNotIn("permissionDecision", out)
        self.assertEqual(out["updatedInput"]["prompt"], "Read the logs.\nReport counts.\n\n" + subagents.SENTENCE)
        self.assertEqual({k: v for k, v in out["updatedInput"].items() if k != "prompt"},
                         dict(description="d", subagent_type="Explore", model="sonnet", run_in_background=True))
        self.assertIn("BLOCKED-NEEDS-HUMAN", out["additionalContext"])

    def test_leaves_a_task_that_has_it_other_tools_and_empty_input(self):
        self.assertIsNone(subagents.escape_sentence(agent("Audit it. If stuck, return BLOCKED-NEEDS-HUMAN.")))
        self.assertIsNone(subagents.escape_sentence(dict(tool_name="Bash", tool_input={"command": "ls"})))
        self.assertIsNone(subagents.escape_sentence(dict(tool_name="Agent", tool_input={"description": "x"})))


class PersistCheckTest(unittest.TestCase):
    WRITES = [
        'git commit -m "fix"', "git -C /r/repo commit -qm wip", 'git -C "/r/my repo" commit -m x',
        "cd /x && git add -A && git push -u origin feat", "git merge --no-ff develop", "git tag v1.2.3",
        "git tag -a v2 -m release", "env GIT_AUTHOR_NAME=x git commit --amend --no-edit", "git merge",
        "timeout 60 git push origin feat", "echo feat | xargs -I{} git push origin {}", "/usr/bin/git commit -m x",
        "/opt/homebrew/bin/gh pr create --title t --body b", "env -i PATH=/usr/bin git push",
        "gh pr create --title t --body b", "gh pr merge 12 --squash", "gh issue comment 5 --body-file /tmp/b.md",
        "gh issue close 5 --comment done", "gh release create v1 --notes x",
        "gh api repos/o/r/issues/1/comments -f body=hello", "gh api -X PATCH repos/o/r/issues/1 -F state=closed",
        "bash -c 'git push origin main'", "out=$(git commit -m x 2>&1)",
        "gh api graphql -f query='mutation { addComment(input:{subjectId:\"x\",body:\"y\"}) { clientMutationId } }'",
        "\n".join(["echo step %d" % i for i in range(300)] + ["git push origin HEAD"]),
    ]
    READS = [
        "git status --short && git log --oneline -5 && git diff HEAD~1", "gh pr view 12 --json state && gh pr checks 12",
        "gh api repos/o/r/pulls/12 --jq .state", 'echo "git commit and gh pr create are main-session work"',
        "rg -n 'git (commit|push)|gh pr create' bin/", "cat > /tmp/n.md <<EOF\ngit push origin main\nEOF",
        "git log --grep=commit --oneline", "git show HEAD:x.sh | head -20",
        "B=$(git merge-base HEAD origin/main); git -C /r merge-base --is-ancestor abc origin/develop",
        "gh api -X GET search/issues -f q='org:o is:pr' --jq .total_count",
        "gh api graphql -f query='query { viewer { login } }'", "git tag -l 'v*' && git tag --contains HEAD && git tag",
        "timeout 30 git status && /usr/bin/git log -3", "cat docs/git-notes.md bin/gh-pr-create.md",
    ]

    def test_a_subagent_write_is_denied(self):
        for command in self.WRITES:
            with self.subTest(command=command[:60]):
                self.assertIn("A subagent ran", subagents.persist_check(bash(command)) or "")

    def test_reads_and_text_that_names_writes_pass(self):
        for command in self.READS:
            with self.subTest(command=command[:60]):
                self.assertIsNone(subagents.persist_check(bash(command)))

    def test_the_main_session_is_untouched(self):
        self.assertIsNone(subagents.persist_check(bash("git commit -m x", agent_id=None)))
        self.assertIsNone(subagents.persist_check(bash("gh pr create -t t -b b", agent_id=None)))


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.root / "local"))
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        manager = trials.database()
        self.db = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)

    def event(self, **data):
        return catalog.dispatch(self.db, dict(session_id="s", hook_event_name="PreToolUse", cwd=str(self.repo), **data))

    def enable(self, piece):
        catalog.execute(self.db, argparse.Namespace(operation="enable", piece=piece, project=str(self.repo),
                                                    consent=True, test_command=None))

    def test_off_until_enabled_and_a_subagent_call_is_a_signal_to_offer(self):
        self.assertIsNone(self.event(**agent("Look around.")))
        self.assertIsNone(self.event(**bash("git commit -m x")))
        signals = {r[0] for r in self.db.execute("SELECT signal FROM catalog_signals WHERE project=?", (str(self.repo),))}
        self.assertIn("subagents", signals)

    def test_enabled_pieces_append_and_deny_and_record(self):
        self.enable("subagent-questions")
        self.enable("subagent-readonly")
        out = self.event(**agent("Look around."))["hookSpecificOutput"]
        self.assertTrue(out["updatedInput"]["prompt"].endswith(subagents.SENTENCE))
        denied = self.event(**bash("git push origin main"))["hookSpecificOutput"]
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertIsNone(self.event(**bash("git push origin main", agent_id=None)))
        kinds = {r[0] for r in self.db.execute("SELECT event FROM catalog_events WHERE project=?", (str(self.repo),))}
        self.assertTrue({"appended", "block"} <= kinds, kinds)

    def test_codex_never_runs_them(self):
        seen = []
        with patch.object(catalog, "dispatch", side_effect=lambda db, e, skip=(), agent="claude": seen.append(skip)):
            app.codex_catalog(self.db, dict(session_id="s", hook_event_name="PreToolUse", cwd=str(self.repo),
                                            **bash("git push")))
        self.assertTrue(set(catalog.CLAUDE_ONLY) <= set(seen[0]))


if __name__ == "__main__":
    unittest.main()
