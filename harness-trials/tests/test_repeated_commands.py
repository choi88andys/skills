"""repeated-commands: a long command typed out in three sessions of one project brings an offer with
that count; once on, each session that types it out again is told to keep it as a script."""
import time
from unittest.mock import patch

from test_nondeveloper import Folder
from test_trials import app, trials
import catalog
import texts

LONG = ("gh api graphql -f query='query { repository(owner: \"example\", name: \"tracker\") { issue(number: 4120) "
        "{ title state projectItems(first: 5) { nodes { fieldValueByName(name: \"Status\") { ... on "
        "ProjectV2ItemFieldSingleSelectValue { name } } } } } } }' --jq '.data.repository.issue' | head -20")


def typed(session):
    """The same work in another session: another folder and another issue number."""
    return f"cd /tmp/{session} && " + LONG.replace("4120", str(len(session) * 1000))


class RepeatedCommands(Folder):
    def setUp(self):
        super().setUp()
        many = patch.object(catalog, "WEEKLY_OFFERS", 100)
        many.start()
        self.addCleanup(many.stop)

    def ran(self, session, command=None):
        return self.event("PostToolUse", session, tool_name="Bash",
                          tool_input={"command": command or typed(session)})

    def test_runs_that_differ_in_paths_and_numbers_share_a_shape(self):
        self.assertGreaterEqual(len(LONG), catalog.LONG_COMMAND)
        first = catalog.command_shape("cd /tmp/a1 && grep -c 'total 2025' /var/log/z.log | head -20")
        again = catalog.command_shape("cd ~/b2 && grep -c 'total 2026' /srv/q.log | head -3")
        self.assertEqual(first, again)
        self.assertNotEqual(first, catalog.command_shape("cd /tmp/a1 && grep -c 'other' /var/log/z.log | head -20"))
        self.assertNotEqual(first, catalog.command_shape("ls /tmp | wc -l"))

    def test_different_commit_messages_are_different_work(self):
        for session, words in (("s1", "keep the totals for every client"), ("s2", "explain the | in the report"),
                               ("s3", "fix the upload for each month")):
            self.ran(session, f'git commit -m "{words} ' + "x" * 200 + '"')
        self.assertEqual(catalog.count_repeats(self.db, self.scope), 0)

    def test_a_busy_registry_costs_the_count_not_a_wait(self):
        self.db.commit()
        holder = __import__("sqlite3").connect(trials.data_dir() / "trials.sqlite3", timeout=1)
        holder.execute("BEGIN IMMEDIATE")   # file-history copying a large folder in another process
        try:
            started = time.monotonic()
            self.assertIsNone(self.ran("s1"))
            self.assertLess(time.monotonic() - started, 2)
        finally:
            holder.rollback()
            holder.close()
        self.assertEqual(self.db.execute("SELECT count(*) FROM catalog_commands").fetchone()[0], 0)

    def test_short_plain_or_script_commands_are_not_kept(self):
        self.assertIsNone(catalog.remember_command(self.db, self.scope, "s1", "ls | head"))
        self.assertIsNone(catalog.remember_command(self.db, self.scope, "s1", "echo " + "x" * 300))
        script = "python3 tools/report.py --for-month 11 " + "--client acme " * 20
        self.assertGreaterEqual(len(script), catalog.LONG_COMMAND)
        self.assertIsNone(catalog.remember_command(self.db, self.scope, "s1", script))
        self.assertEqual(catalog.remember_command(self.db, self.scope, "s1", LONG)[1], 1)

    def test_three_sessions_bring_the_offer_with_the_count(self):
        entry = catalog.ENTRIES[catalog.REPEATED]
        for session in ("s1", "s2"):
            self.ran(session)
        self.assertNotIn(entry, catalog.eligible(self.db, self.scope, catalog.signals(self.db, self.scope), "claude"))
        self.ran("s3")
        message = catalog.offer(self.db, self.scope, "o1")["systemMessage"]
        self.assertIn("Turn on repeated-commands", message)
        self.assertIn("Long commands Claude typed out again in 3 or more conversations here: 1.", message)
        self.assertIn("(Claude Code docs)", message)
        korean = texts.offer(entry, "ko", False, catalog.evidence(self.db, self.scope, entry, "ko"))
        self.assertIn("'되풀이되는 명령을 스크립트로' 기능을 켤까요?", korean)
        self.assertIn("근거: Claude가 이 폴더의 대화 3개 이상에서 같은 긴 명령을 다시 쓴 것이 1가지 있어요.", korean)

    def test_once_on_it_hints_once_a_session_and_records_a_return(self):
        self.enable(catalog.REPEATED)
        for session in ("s1", "s2"):
            self.assertIsNone(self.ran(session))
        hint = self.ran("s3")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("typed out in 3 sessions in this project", hint)
        self.assertIn("save it as a script file in the project", hint)
        self.assertIsNone(self.ran("s3", typed("s3") + " "))   # once a session
        self.assertIn("typed out in 4 sessions", self.ran("s4")["hookSpecificOutput"]["additionalContext"])
        events = dict(self.db.execute("""SELECT event, count(*) FROM catalog_events WHERE piece=?
                                         AND event IN ('shown', 'returned') GROUP BY event""", (catalog.REPEATED,)))
        self.assertEqual(events, {"shown": 1, "returned": 1})
        row = next(r for r in catalog.describe(self.db, self.scope) if r["id"] == catalog.REPEATED)
        self.assertEqual((row["recorded"]["returned"], row["repeated_now"]), (1, 1))

    def test_only_a_hash_of_the_shape_is_kept(self):
        self.ran("s1")
        self.assertNotIn("graphql", "\n".join(self.db.iterdump()))
        shape, = self.db.execute("SELECT shape FROM catalog_commands").fetchone()
        self.assertRegex(shape, r"^[0-9a-f]{16}$")

    def test_commands_older_than_30_days_no_longer_count(self):
        with patch("time.time", return_value=time.time() - 31 * 86400):
            for session in ("s1", "s2", "s3"):
                self.ran(session)
            self.assertEqual(catalog.count_repeats(self.db, self.scope), 1)
        self.assertEqual(catalog.count_repeats(self.db, self.scope), 0)
        self.assertNotIn(catalog.REPEATED, catalog.signals(self.db, self.scope))

    def test_codex_gets_the_hint_through_its_tool_hook(self):
        self.enable(catalog.REPEATED)
        events = [{"session_id": s, "hook_event_name": "PostToolUse", "cwd": self.scope, "tool_name": "Bash",
                   "tool_input": {"command": typed(s)}} for s in ("s1", "s2", "s3")]
        replies = [app.codex_catalog(self.db, event) for event in events]
        self.assertEqual(replies[:2], [None, None])
        self.assertIn("typed out in 3 sessions", replies[2]["hookSpecificOutput"]["additionalContext"])
