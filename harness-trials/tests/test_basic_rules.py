import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_trials import trials
import basic_rules
import catalog


class BasicRulesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.instructions = self.root / "AGENTS.md"
        env = patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.root / "state"))
        env.start()
        self.addCleanup(env.stop)

    def test_each_detector_and_consent_baseline(self):
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        text = "- Keep the implementation rules and their source references together."
        self.instructions.write_text("\n".join([text, text, "See src/example.py and \x60src/missing.py\x60.",
             "See example/project #22.", "\u2460 Verify", "\u251c\u2500 layout",
             "def sample(value):", "اكتب التعليمات باللغة الإنجليزية"]))
        source = self.root / "a.py"
        source.write_text("# TODO: fix later\n# return value\n")
        subprocess.run(["git", "-C", str(self.root), "add", "a.py"], check=True)
        with trials.database() as db:
            result = catalog.checks(db, str(self.root))
            self.assertEqual(set(result), set(basic_rules.RULES))
            self.assertTrue(all(r["matches"] for r in result.values()), result)
            self.assertEqual(db.execute("SELECT count(*) FROM catalog_choices").fetchone()[0], 0)
            catalog.configure(db, str(self.root), "single-instruction-source", True)
            self.instructions.write_text(text)
            self.assertEqual(catalog.checks(db, str(self.root), ["single-instruction-source"])
                             ["single-instruction-source"]["change_since_enable"], -1)

    def test_language_signals_include_ascii_only_prose(self):
        for line in ("Veuillez suivre ces consignes pendant chaque modification.",
                     "Tolong simpan semua perubahan sebelum melanjutkan pekerjaan.",
                     "最終回答の前に確認してください。"):
            self.assertNotIn(basic_rules.language(line), ("en", None))
        self.assertEqual(basic_rules.language("Check the results before you write the answer."), "en")

    def test_machine_scope_and_local_compare(self):
        self.instructions.write_text("Verify changes.")
        (self.root / "README.md").write_text("التعليمات")
        self.assertEqual(basic_rules.inspect(str(self.root))["machine-english"]["matches"], 0)
        try:
            import tiktoken
        except ImportError:
            with self.assertRaisesRegex(ValueError, "tiktoken"):
                basic_rules.compare(self.instructions, self.instructions, "any")
        else:
            original = self.root / "original"
            original.write_text("変更内容を確認してください。")
            result = basic_rules.compare(original, self.instructions, "ja")
            self.assertEqual(result["encoding"], "cl100k_base")
            self.assertEqual(result["tokens_saved"], result["before_tokens"] - result["after_tokens"])
            self.assertGreater(result["before_tokens"], 0)

    def test_nested_tracked_instructions_and_empty_scope(self):
        command = ["git", "-C", str(self.root)]
        subprocess.run(command + ["init", "-q"], check=True)
        detail = basic_rules.inspect(str(self.root), ["ascii-list-markers"])["ascii-list-markers"]
        self.assertEqual(detail["files_checked"], 0)
        nested = self.root / "client" / "AGENTS.md"
        nested.parent.mkdir()
        nested.write_text("\u2460 Check the result.")
        subprocess.run(command + ["add", "client"], check=True)
        detail = basic_rules.inspect(str(self.root), ["ascii-list-markers"])["ascii-list-markers"]
        self.assertEqual((detail["files_checked"], detail["matches"]), (1, 1))
