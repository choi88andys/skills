"""Pieces for people who do not write code: file-history, send-guard, personal-id,
spreadsheet-check, reply-language and plain-words, the first-run welcome, Korean offers and the
Windows launcher."""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from test_trials import ROOT, app, trials
import catalog
import history
import locks
import outbound
import privacy
import sheets
import texts

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def xlsx(path, rows, formula_rows=()):
    """A minimal workbook: strings shared, numbers inline, an optional formula in column A."""
    shared, xml_rows = [], []
    for r, row in enumerate(rows, 1):
        cells = []
        for c, value in enumerate(row):
            ref = chr(65 + c) + str(r)
            if isinstance(value, (int, float)):
                formula = "<f>1+1</f>" if r in formula_rows and c == 1 else ""
                cells.append(f'<c r="{ref}">{formula}<v>{value}</v></c>')
            else:
                if value not in shared:
                    shared.append(value)
                cells.append(f'<c r="{ref}" t="s"><v>{shared.index(value)}</v></c>')
        xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml", f'<workbook {NS} {REL}><sheets><sheet name="매입" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        archive.writestr("xl/sharedStrings.xml", f"<sst {NS}>" + "".join(f"<si><t>{t}</t></si>" for t in shared) + "</sst>")
        archive.writestr("xl/worksheets/sheet1.xml", f"<worksheet {NS}><sheetData>{''.join(xml_rows)}</sheetData></worksheet>")


def resident(prefix="800101", sex="1"):
    """A resident registration number with a valid check digit, so the bare form counts too."""
    digits = prefix + sex + "23456"
    weights = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)
    check = (11 - sum(int(d) * w for d, w in zip(digits, weights)) % 11) % 10
    return digits[:6] + "-" + digits[6:] + str(check)


class Folder(unittest.TestCase):
    """A folder without Git, the plugin's private folder, and its database."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HARNESS_TRIALS_HOME=str(self.root / "state"), HARNESS_TRIALS_LANGUAGE="en")
        env.start()
        self.addCleanup(env.stop)
        self.folder = self.root / "office"
        self.folder.mkdir()
        self.scope = catalog.project(self.folder)
        manager = trials.database()
        self.db = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        self.db.execute("INSERT INTO metadata VALUES('welcomed', 1)")

    def enable(self, *pieces):
        for piece in pieces:
            catalog.configure(self.db, self.scope, piece, True)

    def event(self, name, sid="s1", **data):
        return catalog.dispatch(self.db, dict(session_id=sid, hook_event_name=name, cwd=self.scope, **data))

    def prompt(self, text, sid="s1", **data):
        return self.event("UserPromptSubmit", sid, prompt=text, **data)

    def context(self, result):
        return ((result or {}).get("hookSpecificOutput") or {}).get("additionalContext", "")

    def denial(self, result):
        return ((result or {}).get("hookSpecificOutput") or {}).get("permissionDecisionReason")


class SpreadsheetFacts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_rows_zeros_ids_formulas_and_columns(self):
        before, after = self.dir / "before.xlsx", self.dir / "after.xlsx"
        xlsx(before, [["거래처코드", "공급가액", "세액"], ["00123", 1, 100], ["00456", 2500, 250], ["00789", 300, 30]],
             formula_rows=(2,))
        xlsx(after, [["거래처코드", "세액", "공급가액"], [123, 100, 1000], [456, 250, 2500]])
        kinds = [k for k, _ in sheets.findings("after.xlsx", sheets.summary(after), sheets.summary(before))]
        self.assertEqual(sorted(kinds), ["columns", "formulas", "number-ids", "rows", "zeros"])
        line = sheets.totals(sheets.summary(after), sheets.summary(before))[0]
        self.assertIn("매입: 2 rows (before 3)", line)
        self.assertIn("공급가액 total 3,500 (before 2,801)", line)

    def test_csv_encodings(self):
        source, output, broken = self.dir / "in.csv", self.dir / "out.csv", self.dir / "broken.csv"
        source.write_bytes("사업자번호,금액\n0123456789,\"1,000\"\n".encode("cp949"))
        output.write_text("사업자번호,금액\n123456789,1000\n", encoding="utf-8")
        broken.write_text("이름\n" + "홍길동".encode("utf-8").decode("latin-1") + "\n", encoding="utf-8-sig")
        self.assertEqual(sheets.summary(source)["encoding"], "cp949")
        kinds = {k for k, _ in sheets.findings("out.csv", sheets.summary(output), sheets.summary(source))}
        self.assertEqual(kinds, {"no-bom", "zeros"})
        self.assertEqual([k for k, _ in sheets.findings("broken.csv", sheets.summary(broken))], ["broken-text"])
        self.assertEqual(sheets.summary_of(source.read_bytes(), "in.csv"), sheets.summary(source))

    def test_unreadable_files_have_no_summary(self):
        (self.dir / "bad.xlsx").write_bytes(b"not a zip")
        self.assertIsNone(sheets.summary(self.dir / "bad.xlsx"))
        self.assertIsNone(sheets.summary(self.dir / "missing.csv"))
        self.assertIsNone(sheets.summary_of(b"x", "notes.txt"))


class FileHistory(Folder):
    def test_undo_restores_changed_and_deleted_files_and_leaves_new_ones(self):
        a, b = self.folder / "a.csv", self.folder / "sub" / "b.xlsx"
        b.parent.mkdir()
        a.write_text("x,1\n")
        b.write_bytes(b"original")
        self.assertEqual(history.sync(self.db, self.scope), 2)
        time.sleep(0.01)
        a.write_text("x,2\n")
        b.unlink()
        (self.folder / "new.txt").write_text("new")
        history.sync(self.db, self.scope)
        result = history.undo(self.db, self.scope)
        self.assertEqual(result["restored"], ["a.csv", "sub/b.xlsx"])
        self.assertEqual(result["created_since_and_left"], ["new.txt"])
        self.assertEqual((a.read_text(), b.read_bytes()), ("x,1\n", b"original"))
        self.assertTrue((self.folder / "new.txt").exists())

    def test_restore_keeps_the_current_content_first(self):
        a = self.folder / "a.csv"
        a.write_text("one")
        history.sync(self.db, self.scope)
        first = history.versions(self.db, self.scope, "a.csv")[0]["version"]
        a.write_text("two")
        history.restore(self.db, self.scope, first)
        self.assertEqual(a.read_text(), "one")
        kept = [history.content(r[0]) for r in self.db.execute("SELECT sha FROM history_versions WHERE sha IS NOT NULL")]
        self.assertIn(b"two", kept)
        with self.assertRaises(history.Unavailable):
            history.restore(self.db, self.scope, 999)

    def test_an_oversized_file_is_not_taken_for_deleted(self):
        big = self.folder / "big.bin"
        big.write_bytes(b"x")
        history.sync(self.db, self.scope)
        with patch.object(history, "MAX_FILE", 0):
            history.sync(self.db, self.scope)
        self.assertFalse(any(v["deleted"] for v in history.versions(self.db, self.scope)))

    def test_the_home_folder_keeps_only_edit_targets(self):
        with patch.object(history.Path, "home", return_value=self.folder):
            self.assertIsNone(history.sync(self.db, self.scope))
            target = self.folder / "note.txt"
            target.write_text("before")
            self.assertTrue(history.keep_target(self.db, self.scope, target))
            target.write_text("after")
            history.sync(self.db, self.scope)   # the next prompt: only its mark is kept
            result = history.undo(self.db, self.scope, 1)
            self.assertEqual(history.mode(self.db, self.scope), "targets")
        self.assertEqual(result["restored"], ["note.txt"])
        self.assertEqual(target.read_text(), "before")

    def test_prune_spares_a_fresh_copy_another_sync_may_still_commit(self):
        fresh = history._put(b"written by a sync that has not committed yet")
        stale = history._put(b"nothing refers to this any more")
        old = time.time() - 2 * 86400
        for path in (history.store() / "objects").glob("*/*"):
            if path.name.startswith(stale):
                os.utime(path, (old, old))
        history.prune(self.db)
        names = {p.name.split(".")[0] for p in (history.store() / "objects").glob("*/*")}
        self.assertEqual(names, {fresh})

    def test_cloud_only_files_are_present_but_not_downloaded(self):
        class Stat:
            st_size, st_mtime_ns, st_flags = 10, 1, history.DATALESS
        self.assertTrue(history.cloud_only(Stat()))
        Stat.st_flags = 0
        self.assertFalse(history.cloud_only(Stat()))
        windows = type("WindowsStat", (), {"st_file_attributes": 0x400000})()
        self.assertTrue(history.cloud_only(windows))
        (self.folder / "a.csv").write_text("x")
        history.sync(self.db, self.scope)
        with patch.object(history, "cloud_only", return_value=True):
            history.sync(self.db, self.scope)
        self.assertFalse(any(v["deleted"] for v in history.versions(self.db, self.scope)))

    def test_prune_keeps_each_files_latest_copy(self):
        a = self.folder / "a.csv"
        for text in ("1", "2", "3"):
            a.write_text(text)
            history.sync(self.db, self.scope)
        history.prune(self.db, now=time.time() + 31 * 86400)
        rows = self.db.execute("SELECT sha FROM history_versions").fetchall()
        self.assertEqual([history.content(r[0]) for r in rows], [b"3"])
        self.assertEqual(len(list((history.store() / "objects").glob("*/*"))), 1)

    def test_dispatch_keeps_copies_and_explains_how_to_undo(self):
        self.enable("file-history")
        (self.folder / "a.csv").write_text("x")
        self.assertEqual(self.context(self.prompt("엑셀 정리해 줘")), "")
        self.assertEqual(len(history.versions(self.db, self.scope)), 1)
        hint = self.context(self.prompt("방금 바꾼 거 되돌려 줘"))
        self.assertIn("history undo", hint)
        self.assertIn(Path(self.scope).as_posix(), hint)
        target = self.folder / "a.csv"
        target.write_text("changed by the person")
        self.event("PreToolUse", tool_name="Write", tool_input={"file_path": str(target), "content": "y"})
        self.assertEqual(history.versions(self.db, self.scope)[0]["kept"], "edit")

    def test_history_command(self):
        self.enable("file-history")
        (self.folder / "a.csv").write_text("x")
        history.sync(self.db, self.scope)
        args = argparse.Namespace(action="history", operation="status", version=None, project=str(self.folder),
                                  file=None, steps=1, limit=30)
        self.assertEqual(app.execute(args, self.db)["versions"], 1)
        args.operation = "undo"
        self.assertIn("error", app.execute(args, self.db))


class SendGuard(Folder):
    def test_tool_names(self):
        for name in ("mcp__slack__slack_send_message", "mcp__x__chat_postMessage", "mcp__gmail__reply_to_thread",
                     "mcp__notion__notion-create-comment", "mcp__gcal__create_event", "mcp__drive__share_file"):
            self.assertTrue(outbound.sends(name), name)
        for name in ("mcp__slack__slack_send_message_draft", "mcp__slack__slack_read_channel", "Bash",
                     "mcp__notion__notion-create-pages", "mcp__gmail__list_messages"):
            self.assertFalse(outbound.sends(name), name)

    def test_what_counts_as_asking_to_send(self):
        for prompt in ("보내", "좋아 보내 줘", "슬랙에 올려 줘~", "답장해 주세요", "댓글 달아 줘", "send it",
                       "ok send", "Please post this to the channel.", "초안 고쳤어. 이제 보내"):
            self.assertTrue(outbound.asked(prompt), prompt)
        for prompt in ("답장 초안 써 줘", "보내기 전에 보여 줘", "보내지 마", "아직 보내지 말고 초안만", "매출 올리는 방법 정리해 줘",
                       "Draft a reply to John", "don't send it yet", "send it after I check", "공지 초안 써 줘",
                       "나중에 보내"):
            self.assertFalse(outbound.asked(prompt), prompt)

    def test_a_send_needs_the_latest_message_to_ask(self):
        self.enable("send-guard")
        send = dict(tool_name="mcp__slack__slack_send_message", tool_input={"text": "hi"})
        self.prompt("팀 채널에 올릴 공지 초안 써 줘")
        self.assertIn("did not ask for a send", self.denial(self.event("PreToolUse", **send)))
        self.prompt("좋아 보내")
        self.assertIsNone(self.event("PreToolUse", **send))
        self.prompt("다음 주제로 넘어가자")
        self.assertTrue(self.denial(self.event("PreToolUse", **send)))

    def test_a_yes_right_after_claude_asked_to_send(self):
        self.enable("send-guard")
        transcript = self.root / "t.jsonl"
        transcript.write_text(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "text", "text": "초안은 위와 같아요. 이대로 보낼까요?"}]}}) + "\n")
        self.prompt("응", transcript_path=str(transcript))
        self.assertIsNone(self.event("PreToolUse", tool_name="mcp__slack__slack_send_message", tool_input={}))


class PersonalNumbers(Folder):
    def test_counting_and_masking(self):
        number = resident()
        text = f"{number} {number.replace('-', '')} 4111-1111-1111-1111 1234-5678-9012-3456 2026121212345"
        self.assertEqual(privacy.count(text), {"resident": 2, "card": 1})
        masked = privacy.mask(text)
        self.assertNotIn(number, masked)
        self.assertIn(number[:8] + "******", masked)
        self.assertIn("****-****-****-1111", masked)

    def test_files_and_commands(self):
        clients = self.folder / "clients.csv"
        clients.write_bytes(f"이름,주민번호\n홍길동,{resident()}\n".encode("cp949"))
        book = self.folder / "clients.xlsx"
        xlsx(book, [["이름", "주민번호"], ["홍길동", resident("900101", "2")]])
        self.assertEqual(privacy.in_file(clients), {"resident": 1, "card": 0})
        self.assertEqual(privacy.in_file(book)["resident"], 1)
        self.assertEqual(privacy.shown_files("cat clients.csv | head -3; python3 x.py", self.folder), [clients])

    def test_dispatch_denies_opening_and_flags_output(self):
        self.enable("personal-id")
        clients = self.folder / "clients.csv"
        clients.write_text(f"주민번호\n{resident()}\n")
        reason = self.denial(self.event("PreToolUse", tool_name="Read", tool_input={"file_path": str(clients)}))
        self.assertIn("holds 1 resident registration number.", reason)
        self.assertNotIn(resident(), reason)
        self.assertTrue(self.denial(self.event("PreToolUse", tool_name="Bash", tool_input={"command": "head clients.csv"})))
        hint = self.context(self.event("PostToolUse", tool_name="Bash", tool_input={"command": "python3 x.py"},
                                       tool_response={"stdout": resident()}))
        self.assertIn("masked values", hint)

    def test_output_with_numbers_is_a_signal_to_offer(self):
        self.event("PostToolUse", tool_name="Bash", tool_input={"command": "x"}, tool_response={"stdout": resident()})
        self.assertIn("personal-ids", catalog.signals(self.db, self.scope))


class SpreadsheetCheck(Folder):
    def test_a_script_that_drops_rows_and_zeros_is_reported(self):
        self.enable("file-history", "spreadsheet-check")
        source = self.folder / "매입.csv"
        source.write_bytes("거래처코드,금액\n00123,1000\n00456,2000\n".encode("cp949"))
        hint = self.context(self.prompt("이 엑셀 정리해 줘"))
        self.assertIn("utf-8-sig", hint)   # the instruction comes with the first spreadsheet request
        source.write_text("거래처코드,금액\n123,1000\n", encoding="utf-8")
        report = self.context(self.event("PostToolUse", tool_name="Bash", tool_input={"command": "python3 fix.py"},
                                         tool_response={"stdout": ""}))
        self.assertIn("- 매입.csv: 1 row (before 2); 금액 total 1,000 (before 3,000)", report)
        self.assertIn("lost its leading zeros", report)
        self.assertIn("without a byte order mark", report)
        events = {r[0] for r in self.db.execute("SELECT event FROM catalog_events WHERE piece='spreadsheet-check'")}
        self.assertTrue({"found:rows", "found:zeros", "found:no-bom"} <= events)
        self.assertEqual(self.context(self.event("PostToolUse", tool_name="Bash", tool_input={"command": "ls"},
                                                 tool_response={"stdout": ""})), "")


class Language(Folder):
    def test_reply_language_follows_what_was_typed(self):
        self.enable("reply-language")
        self.assertIn("Reply in Korean", self.context(self.prompt("보고서 초안 써 줘")))
        self.assertEqual(self.context(self.prompt("write the report")), "")

    def test_plain_words_is_a_trial(self):
        self.assertTrue(catalog.ENTRIES["plain-words"].trial)
        self.assertFalse(catalog.ENTRIES["reply-language"].trial)
        self.enable("plain-words")
        with patch("runner.secrets.randbelow", return_value=1):
            self.assertIn("does not write code", self.context(self.prompt("이거 뭐야?")))

    def test_ui_language(self):
        with patch.dict(os.environ, {"HARNESS_TRIALS_LANGUAGE": ""}), \
                patch.object(texts, "_claude_setting", return_value=None), \
                patch.object(texts, "_system_locale", return_value="en_US.UTF-8"):
            self.assertEqual(texts.language(self.db), "en")
            texts.remember(self.db, "엑셀 정리해 줘")
            self.assertEqual(texts.language(self.db), "ko")
            texts.remember(self.db, "Traceback (most recent call last): File main.py, line 3")
            self.assertEqual(texts.language(self.db), "ko")   # a pasted English error keeps Korean offers
            with patch.object(texts, "_claude_setting", return_value="english"):
                self.assertEqual(texts.language(self.db), "en")
        self.assertEqual(texts.written("こんにちは"), "ja")
        self.assertIsNone(texts.written("hello"))
        for reply in ("네", "응", "yes", "켜 주세요", "ㅇㅇ", "네, 켜 주세요", "예 좋아요", "네네 부탁해요", "ok!"):
            self.assertTrue(texts.YES.match(reply), reply)
        for reply in ("아니요", "엑셀 정리해 줘", "네 그런데 먼저 이거 해 줘"):
            self.assertFalse(texts.YES.match(reply), reply)


class Offers(Folder):
    def setUp(self):
        super().setUp()
        self.db.execute("DELETE FROM metadata WHERE key='welcomed'")

    def test_first_start_welcomes_and_offers_the_basics_together(self):
        with patch.dict(os.environ, HARNESS_TRIALS_LANGUAGE="ko"):
            message = catalog.offer(self.db, self.scope, "s1")["systemMessage"]
            self.assertIn("harness-trials가 준비됐어요", message)
            self.assertIn("기본 설정 5가지", message)
            for piece in catalog.BASICS:
                self.assertIn(texts.NAMES_KO[piece], message)
            reply = catalog.answer(self.db, self.scope, "s1", "네")
        self.assertIn("기본 설정 5가지를 켰어요", reply["systemMessage"])
        self.assertIn("turned on", reply["hookSpecificOutput"]["additionalContext"])
        enabled = {r[0] for r in self.db.execute("SELECT piece FROM catalog_choices WHERE enabled=1")}
        self.assertEqual(enabled, {*catalog.BASICS, "reply-language"})
        self.assertNotIn("준비됐어요", (catalog.offer(self.db, self.scope, "s2") or {}).get("systemMessage", ""))

    def test_a_folder_with_spreadsheets_gets_the_check_in_the_first_offer(self):
        (self.folder / "2026").mkdir()
        (self.folder / "2026" / "매입.xlsx").write_bytes(b"x")
        message = catalog.offer(self.db, self.scope, "s1")["systemMessage"]
        self.assertIn("- spreadsheet-check", message)
        with patch.object(history, "sync_detached") as first_copy:
            reply = app.answered(self.db, {"session_id": "s1", "cwd": self.scope, "prompt": "yes"})
        self.assertIn("spreadsheet-check", reply["systemMessage"])
        first_copy.assert_called_once_with(self.scope)

    def test_a_git_project_keeps_single_offers(self):
        (self.folder / ".git").mkdir()
        message = catalog.offer(self.db, self.scope, "s1")["systemMessage"]
        self.assertIn("harness-trials is ready", message)
        self.assertIn("Turn on secret-before-push", message)

    def test_a_no_answers_the_whole_bundle(self):
        catalog.offer(self.db, self.scope, "s1")
        self.assertIsNone(catalog.answer(self.db, self.scope, "s1", "아니요"))
        self.assertFalse(self.db.execute("SELECT 1 FROM catalog_choices WHERE enabled=1").fetchone())

    def test_codex_answers_through_its_prompt_hook(self):
        catalog.offer(self.db, self.scope, "s1", agent="codex")
        event = {"session_id": "s1", "hook_event_name": "UserPromptSubmit", "cwd": self.scope, "prompt": "yes"}
        self.assertIn("Enabled", app.codex_catalog(self.db, event)["systemMessage"])

    def test_every_offered_piece_has_korean_words(self):
        for entry in catalog.PIECES:
            self.assertIn(entry.id, texts.NAMES_KO)
            self.assertIn(entry.id, texts.PLAIN_KO)


class Windows(unittest.TestCase):
    @unittest.skipIf(os.name == "nt" or not shutil.which("sh"), "simulates Windows from a Unix shell")
    def test_launcher_skips_the_store_shortcut_and_remembers_py(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir, state = Path(tmp) / "bin", Path(tmp) / "state"
            bin_dir.mkdir()
            for name in ("python3", "python"):   # the Microsoft Store shortcut: a hint, then a failure
                (bin_dir / name).write_text("#!/bin/sh\necho 'Python was not found' >&2\nexit 9009\n")
            (bin_dir / "py").write_text(f'#!/bin/sh\n[ "$1" = -3 ] && shift\nexec "{shutil.which("python3")}" "$@"\n')
            for item in bin_dir.iterdir():
                item.chmod(0o755)
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": tmp, "OS": "Windows_NT",
                   "HARNESS_TRIALS_HOME": str(state), "HARNESS_TRIALS_LANGUAGE": "en"}
            event = json.dumps({"session_id": "w", "hook_event_name": "SessionStart", "cwd": tmp})
            run = subprocess.run(["sh", str(ROOT / "scripts/run.sh"), "hook", "start"], input=event, env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertIn("harness-trials is ready", run.stdout)
            self.assertEqual((state / "python").read_text().strip(), "py")
            (bin_dir / "py").unlink()
            (state / "python").unlink()
            run = subprocess.run(["sh", str(ROOT / "scripts/run.sh"), "hook", "start"], input=event, env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertIn("needs Python 3.9 or later", run.stdout)
            run = subprocess.run(["sh", str(ROOT / "scripts/run.sh"), "hook", "catalog"], input=event, env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual((run.returncode, run.stdout), (0, ""))

    def test_every_claude_hook_goes_through_the_launcher_and_never_blocks_on_failure(self):
        groups = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]
        for event, entries in groups.items():
            for group in entries:
                for hook in group["hooks"]:
                    self.assertTrue(hook["command"].startswith('sh "${CLAUDE_PLUGIN_ROOT}/scripts/run.sh" hook '), event)
                    self.assertEqual(hook["onFailure"], "continue", event)
        matcher = groups["PreToolUse"][0]["matcher"]
        self.assertIn("Read", matcher.split("|"))
        self.assertIn("mcp__.*", matcher.split("|"))

    def test_a_held_lock_is_reported_not_waited_for(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lock"
            with locks.exclusive(path):
                child = subprocess.run(
                    [shutil.which("python3") or "python3", "-c",
                     "import sys; sys.path.insert(0, sys.argv[1]); import locks\n"
                     "try:\n    locks.exclusive(sys.argv[2], wait=False).__enter__()\nexcept BlockingIOError:\n    sys.exit(3)",
                     str(ROOT / "scripts"), str(path)], timeout=30)
            self.assertEqual(child.returncode, 3)


if __name__ == "__main__":
    unittest.main()
