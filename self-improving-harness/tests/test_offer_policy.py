"""Exercise automatic offers separately from manual enrollment and enforcement."""
import json
import os
from unittest.mock import patch

from test_nondeveloper import Folder
import catalog
import provided


class OfferPolicy(Folder):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, CODEX_HOME=str(self.root / "codex"), CLAUDE_CONFIG_DIR=str(self.root / "claude"))
        env.start()
        self.addCleanup(env.stop)
        self.settings = self.root / "codex" / "hooks.json"
        self.settings.parent.mkdir()
        self.script = self.root / "with spaces" / "run.sh"
        self.script.parent.mkdir()
        self.script.write_text("exit 1")
        self.manifest = self.script.with_name(provided.MANIFEST)
        self.hook = {"type": "command", "command": f'bash "{self.script}" bash check.sh'}
        self.rule = {"args": ["bash", "check.sh"], "target": "check.sh", "pieces": ["dangerous-command"]}
        self.script.with_name("check.sh").touch()
        (self.folder / ".git").mkdir()

    def install(self, matcher=None):
        self.settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": matcher, "hooks": [self.hook]}]}}))
        self.manifest.write_text(json.dumps({self.script.name: [self.rule]}))

    def candidates(self, agent="codex"):
        return {e.id for e in catalog.eligible(self.db, self.scope, catalog.signals(self.db, self.scope), agent)}

    def test_registered_adapter_hides_only_its_declared_offer(self):
        before = self.candidates()
        self.install()
        self.assertEqual(before - self.candidates(), {"dangerous-command"})
        self.assertIn("dangerous-command", self.candidates("claude"))
        self.assertFalse(self.db.execute("SELECT * FROM catalog_choices").fetchall())
        self.enable("dangerous-command")
        event = self.event("PreToolUse", tool_name="Bash", tool_input={"command": "git reset --hard"})
        self.assertEqual(event["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_unrecognized_disabled_and_missing_hooks_do_not_hide_offers(self):
        self.install("Read")
        self.assertIn("dangerous-command", self.candidates())
        self.install()
        self.manifest.write_text("{")
        self.assertIn("dangerous-command", self.candidates())
        self.hook["async"] = True
        self.install()
        self.assertIn("dangerous-command", self.candidates())
        self.hook.pop("async")
        self.rule["args"][0] = "edit"
        self.install()
        self.assertIn("dangerous-command", self.candidates())
        self.rule["args"][0] = "bash"
        self.install()
        self.script.with_name("check.sh").unlink()
        self.assertIn("dangerous-command", self.candidates())

    def test_direct_hook_requires_matching_policy(self):
        self.settings = self.root / "claude" / "settings.json"
        self.settings.parent.mkdir()
        self.hook["command"] = f'bash "{self.script}"'
        self.rule = {"matcher": "Bash", "pieces": ["main-checkout"], "requires": "primary-worktree"}
        self.install("Bash")
        self.assertIn("main-checkout", self.candidates("claude"))
        policy = self.folder / ".claude" / "policy.json"
        policy.parent.mkdir()
        strategy = {"type": "trunk", "defaultBranch": "main", "protectedBranches": ["main"]}
        for required in (False, True):
            strategy["requireWorktree"] = required
            policy.write_text(json.dumps({"branchStrategy": strategy}))
            self.assertEqual("main-checkout" in self.candidates("claude"), not required)
        self.assertIn("main-checkout", self.candidates("codex"))

    def test_autonomy_coverage_follows_its_actual_scope(self):
        self.db.execute("INSERT INTO catalog_choices VALUES('other','autonomy',1,NULL)")
        self.assertNotIn("dangerous-command", self.candidates())
        self.assertIn("secret-before-push", self.candidates())
        (self.folder / ".git").rmdir()
        self.assertFalse(catalog.guards(self.scope) & self.candidates())

    def test_git_alone_and_one_request_cannot_trigger_verification_advice(self):
        for _ in range(catalog.REPEATED_NEED):
            self.assertFalse({"test-outcomes", "unbacked-claims"} & self.candidates("claude"))
            self.prompt("Run the tests and show proof")
        self.assertIn("unbacked-claims", self.candidates())
        self.assertNotIn("test-outcomes", self.candidates())
        self.assertIn("test-outcomes", self.candidates("claude"))

    def test_git_workflows_also_require_a_repository(self):
        (self.folder / ".git").rmdir()
        for key in catalog.NEEDS_GIT:
            catalog.bump(self.db, self.scope, catalog.ENTRIES[key].detector, 4)
        self.assertFalse(catalog.NEEDS_GIT & self.candidates("claude"))

    def test_no_codex_offer_for_claude_events_even_with_shared_evidence(self):
        for key in catalog.CLAUDE_ONLY:
            catalog.bump(self.db, self.scope, catalog.ENTRIES[key].detector, 4)
        self.assertFalse(set(catalog.CLAUDE_ONLY) & self.candidates())
        self.assertTrue(set(catalog.CLAUDE_ONLY) <= self.candidates("claude"))

    def test_existing_agent_settings_filter_only_the_matching_agent(self):
        catalog.bump(self.db, self.scope, "reasks", 2)
        self.db.execute("INSERT INTO metadata VALUES('typed_language', 'ko')")
        self.settings.with_name("AGENTS.md").write_text("Lead with the answer. Replies are Korean.")
        self.settings.with_name("config.toml").write_text(
            'approval_policy = "never"\nsandbox_mode = "danger-full-access"\n')
        self.assertFalse({"reply-language", "answer-first"} & self.candidates())
        self.assertTrue({"reply-language", "answer-first"} <= self.candidates("claude"))
        self.assertTrue(provided.already_autonomous("codex"))
        self.assertFalse(provided.already_autonomous("claude"))

    def test_codex_copy_and_old_counts(self):
        self.install()
        catalog.bump(self.db, self.scope, "commands", 776)
        catalog.bump(self.db, self.scope, "reasks", 2)
        with patch.dict(os.environ, HARNESS_TRIALS_LANGUAGE="ko"):
            message = catalog.offer(self.db, self.scope, "next", "codex")["systemMessage"]
        self.assertIn("Codex", message)
        self.assertNotIn("776", message)
        self.assertNotIn("Claude가 답부터", message)
