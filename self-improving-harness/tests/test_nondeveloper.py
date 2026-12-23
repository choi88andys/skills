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
        return catalog.dispatch(self.db, {"session_id": sid, "hook_event_name": name, "cwd": self.scope, **data})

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
        many = patch.object(catalog, "WEEKLY_OFFERS", 100)   # these tests offer more often than once a week
        many.start()
        self.addCleanup(many.stop)

    def asks(self, piece):
        row = self.db.execute("SELECT declines, until, never FROM catalog_asks WHERE project=? AND piece=?",
                              (self.scope, piece)).fetchone()
        return tuple(row) if row else None

    def test_first_start_welcomes_and_offers_one_piece_with_its_evidence(self):
        with patch.dict(os.environ, HARNESS_TRIALS_LANGUAGE="ko"):
            message = catalog.offer(self.db, self.scope, "s1")["systemMessage"]
            self.assertIn("self-improving-harness가 준비됐어요", message)
            self.assertIn("'바뀌기 전 파일 보관' 기능을 켤까요?", message)
            self.assertIn("근거: 이 폴더에는 Git 같은 버전 기록이 없어요.", message)
            self.assertIn("Anthropic 문서", message)
            self.assertIn("'나중에'라고 하면 2시간 뒤에", message)
            self.assertIn("'다시 묻지 마세요'", message)
            reply = catalog.answer(self.db, self.scope, "s1", "네")
        self.assertIn("'바뀌기 전 파일 보관' 기능을 켰어요", reply["systemMessage"])
        # Claude confirms by the name the person read, never the id (0.11.1).
        self.assertIn("turned on: 바뀌기 전 파일 보관", reply["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("file-history", reply["hookSpecificOutput"]["additionalContext"])
        enabled = {r[0] for r in self.db.execute("SELECT piece FROM catalog_choices WHERE enabled=1")}
        self.assertEqual(enabled, {"file-history"})
        self.assertNotIn("준비됐어요", (catalog.offer(self.db, self.scope, "s2") or {}).get("systemMessage", ""))

    def test_later_waits_longer_each_time_and_never_stops_asking(self):
        now = time.time()
        waits = []
        for step, reply in enumerate(("나중에", "아니요", "later", "나중에요", "no")):
            with patch("time.time", return_value=now):
                message = catalog.offer(self.db, self.scope, f"s{step}")["systemMessage"]
                self.assertIn("Turn on file-history", message)
                self.assertIn(("2 hours", "a day", "a week", "4 weeks", "4 weeks")[step], message)
                answered = catalog.answer(self.db, self.scope, f"s{step}", reply)
            declines, until, never = self.asks("file-history")
            waits.append(round(until - now))
            self.assertEqual((declines, never), (step + 1, 0))
            self.assertIn("offered again", answered["hookSpecificOutput"]["additionalContext"])
            with patch("time.time", return_value=until - 1):
                held = catalog.offer(self.db, self.scope, f"h{step}") or {}
                self.assertNotIn("file-history", held.get("systemMessage", ""))
                catalog.answer(self.db, self.scope, f"h{step}", "never")   # whatever was offered instead
            now = until + 1
        self.assertEqual(waits, [2 * 3600, 86400, 7 * 86400, 28 * 86400, 28 * 86400])
        with patch("time.time", return_value=now):
            self.assertIn("file-history", catalog.offer(self.db, self.scope, "last")["systemMessage"])
            self.assertIn("not be offered again", catalog.answer(self.db, self.scope, "last", "다시 묻지 마")["systemMessage"])
        with patch("time.time", return_value=now + 365 * 86400):
            self.assertNotIn("file-history", (catalog.offer(self.db, self.scope, "year") or {}).get("systemMessage", ""))
        self.assertEqual(self.asks("file-history")[2], 1)

    def test_a_prompt_that_ignores_the_offer_leaves_it_answerable_by_name(self):
        catalog.offer(self.db, self.scope, "s1")
        self.assertIsNone(catalog.answer(self.db, self.scope, "s1", "엑셀 정리해 줘"))
        self.assertIsNone(catalog.answer(self.db, self.scope, "s1", "yes"))
        self.assertFalse(self.db.execute("SELECT 1 FROM catalog_asks WHERE piece='file-history'").fetchone())
        self.assertFalse(self.db.execute("SELECT 1 FROM catalog_choices WHERE enabled=1").fetchone())
        self.assertIn("not be offered again", catalog.answer(self.db, self.scope, "s1",
                                                            "file-history never. Explain why.")["systemMessage"])
        self.assertEqual(self.asks("file-history")[2], 1)

    def test_an_offer_no_session_answered_counts_as_put_off(self):
        now = time.time()
        with patch("time.time", return_value=now):
            catalog.offer(self.db, self.scope, "closed")
            # another session soon after does not take the offer the first one may still answer
            self.assertNotIn("file-history", (catalog.offer(self.db, self.scope, "other") or {}).get("systemMessage", ""))
        with patch("time.time", return_value=now + 2 * 3600 + 1):
            catalog.offer(self.db, self.scope, "later-session")
        self.assertEqual(self.asks("file-history")[0], 1)

    def test_counted_evidence_comes_before_a_fact_about_the_folder(self):
        for _ in range(3):
            catalog.operational_signals(self.db, self.scope, {"hook_event_name": "UserPromptSubmit",
                                                              "prompt": "왜 안 돼? 에러 고쳐 줘"})
        message = catalog.offer(self.db, self.scope, "s1")["systemMessage"]
        self.assertIn("Turn on investigation", message)
        self.assertIn("Why: You asked to fix something broken 3 times.", message)

    def test_commands_do_not_trigger_or_prioritize_an_offer(self):
        def candidates():
            return catalog.eligible(self.db, self.scope, catalog.signals(self.db, self.scope), "codex")

        before = candidates()
        self.event("PreToolUse", tool_name="Bash", tool_input={"command": "git status"})
        self.assertEqual(before, candidates())
        catalog.bump(self.db, self.scope, "commands", 776)   # pre-upgrade data
        self.assertEqual(before, candidates())
        entry = catalog.ENTRIES["dangerous-command"]
        self.assertIn(entry, before)
        self.assertIn("preventive", catalog.evidence(self.db, self.scope, entry, "en"))
        self.assertNotIn("776", catalog.evidence(self.db, self.scope, entry, "ko"))
        catalog.offer(self.db, self.scope, "first")
        with patch("time.time", return_value=time.time() + catalog.SETUP_WINDOW + 1):
            self.assertNotIn(entry, candidates())

    def test_a_busy_registry_does_not_cost_the_decision(self):
        self.enable("dangerous-command")
        self.db.commit()
        holder = __import__("sqlite3").connect(trials.data_dir() / "trials.sqlite3", timeout=1)
        holder.execute("BEGIN IMMEDIATE")   # file-history copying a large folder in another process
        try:
            event = json.dumps({"session_id": "s1", "hook_event_name": "PreToolUse", "cwd": self.scope,
                                "tool_name": "Bash", "tool_input": {"command": "git reset --hard"}})
            started = time.monotonic()
            run = subprocess.run([shutil.which("python3") or "python3", "-B", str(ROOT / "scripts/app.py"), "hook",
                                  "catalog"], input=event, capture_output=True, text=True, timeout=60,
                                 env=dict(os.environ))
            self.assertIn('"permissionDecision": "deny"', run.stdout)
            self.assertLess(time.monotonic() - started, 5)
        finally:
            holder.rollback()
            holder.close()

    def test_reply_language_is_not_offered_where_a_reply_language_is_set(self):
        home = self.root / "claude-home"
        home.mkdir()
        shared = self.root / "shared.md"
        shared.write_text("## Language\n**Replies to the user are Korean** (chat, notes).\n")
        (home / "CLAUDE.md").write_text(f"# Global\n@{shared}\n")
        self.db.execute("INSERT OR REPLACE INTO metadata VALUES('typed_language', 'ko')")
        for piece in ("file-history", "send-guard", "plain-words"):
            catalog.configure(self.db, self.scope, piece, True)
        with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(home), CODEX_HOME=str(home)):
            self.assertTrue(catalog.reply_language_set(self.scope))
            self.assertNotIn("reply-language", (catalog.offer(self.db, self.scope, "s1") or {}).get("systemMessage", ""))
        (home / "CLAUDE.md").write_text("# Global\nKeep commits small.\n")
        with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(home), CODEX_HOME=str(home)):
            self.assertFalse(catalog.reply_language_set(self.scope))
            (home / "settings.json").write_text(json.dumps({"language": "korean"}))
            self.assertTrue(catalog.reply_language_set(self.scope))
            (home / "settings.json").write_text("{}")
            message = catalog.offer(self.db, self.scope, "s2")["systemMessage"]
        self.assertIn("reply-language", message)

    def test_only_repeated_spreadsheet_edits_bring_the_check(self):
        (self.folder / "2026").mkdir()
        (self.folder / "2026" / "매입.xlsx").write_bytes(b"x")
        catalog.configure(self.db, self.scope, "file-history", True)
        catalog.configure(self.db, self.scope, "send-guard", True)
        def edit():
            self.event("PostToolUse", tool_name="Write", tool_input={"file_path": "매입.xlsx"})

        edit()
        self.assertNotIn("spreadsheet-check", catalog.offer(self.db, self.scope, "other")["systemMessage"])
        edit()
        message = catalog.offer(self.db, self.scope, "s1")["systemMessage"]
        self.assertIn("Turn on spreadsheet-check", message)
        self.assertIn("Spreadsheet edits here: 2", message)
        with patch.object(history, "sync_detached") as first_copy:
            reply = app.answered(self.db, {"session_id": "s1", "cwd": self.scope, "prompt": "yes"})
        self.assertIn("spreadsheet-check", reply["systemMessage"])
        first_copy.assert_not_called()

    def test_a_git_project_starts_with_its_own_pieces(self):
        (self.folder / ".git").mkdir()
        message = catalog.offer(self.db, self.scope, "s1")["systemMessage"]
        self.assertIn("self-improving-harness is ready", message)
        self.assertIn("Turn on secret-before-push", message)
        self.assertIn("Why: This folder keeps its history in Git.", message)

    def test_codex_answers_through_its_prompt_hook(self):
        catalog.offer(self.db, self.scope, "s1", agent="codex")
        event = {"session_id": "s1", "hook_event_name": "UserPromptSubmit", "cwd": self.scope, "prompt": "yes"}
        with patch.object(history, "sync_detached") as first_copy:
            self.assertIn("Enabled", app.codex_catalog(self.db, event)["systemMessage"])
        first_copy.assert_called_once_with(self.scope)

    def test_replies(self):
        cases = {"yes": ("네", "yes", "켜 주세요"), "never": ("다시 묻지 마", "아니요, 다시 묻지 마세요", "그만", "never",
                                                          "필요 없어요"),
                 "later": ("나중에", "나중에요", "나중에 다시 물어봐", "later", "not now"), "no": ("아니요", "no", "싫어요"),
                 None: ("엑셀 정리해 줘", "나중에?", "네 그런데 먼저 이거 해 줘")}
        for kind, replies in cases.items():
            for reply in replies:
                self.assertEqual(texts.reply_kind(reply), kind, reply)

    def test_an_offer_declined_before_this_version_counts_as_one_later(self):
        self.db.execute("INSERT INTO catalog_offers VALUES(?,?,?,NULL)", (self.scope, "send-guard", 1.0))
        self.db.execute("INSERT INTO catalog_choices VALUES(?,?,1,NULL)", (self.scope, "personal-id"))
        self.db.execute("PRAGMA user_version=0")
        self.db.commit()
        with trials.database() as db:
            self.assertEqual(tuple(db.execute("SELECT declines, never FROM catalog_asks WHERE piece='send-guard'")
                                   .fetchone()), (1, 0))
            self.assertIsNone(db.execute("SELECT 1 FROM catalog_choices WHERE piece='personal-id'").fetchone())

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
            self.assertIn("self-improving-harness is ready", run.stdout)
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
        self.assertIn("mcp__.*", matcher.split("|"))
        self.assertNotIn("Read", matcher.split("|"))   # only the removed personal-id judged Read and Grep

    @unittest.skipIf(not shutil.which("git") or not shutil.which("sh"), "needs git and sh")
    def test_a_crlf_default_checkout_keeps_the_launcher_runnable(self):
        """Git for Windows checks text out with CRLF by default; sh then cannot parse run.sh and exits
        with code 2, which Claude Code reads as a block of every prompt and tool call."""
        if not (ROOT.parent / ".git").exists():
            self.skipTest("an installed copy carries no repository attributes")
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "scripts").mkdir()
            if (ROOT.parent / ".gitattributes").is_file():
                shutil.copy(ROOT.parent / ".gitattributes", repo / ".gitattributes")
            script = repo / "scripts/run.sh"
            shutil.copy(ROOT / "scripts/run.sh", script)
            git = ["git", "-C", str(repo), "-c", "core.autocrlf=true"]
            subprocess.run([*git, "init", "-q"], check=True, env=env)
            subprocess.run([*git, "add", "-A"], check=True, env=env)
            script.unlink()
            subprocess.run([*git, "checkout-index", "-f", "--", "scripts/run.sh"], check=True, env=env)
            self.assertNotIn(b"\r", script.read_bytes())
            run = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)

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



class ReviewFindings(Folder):
    """What an independent review reproduced before 0.5.0 shipped, one test per finding."""

    def write_turns(self, *contents, name="a.csv"):
        """One prompt per content: the file holds each content during the turn before the next prompt."""
        path = self.folder / name
        for text in contents:
            path.write_text(text)
            history.sync(self.db, self.scope)
            time.sleep(0.01)
        return path

    def test_a_protection_decides_while_another_process_writes(self):
        self.enable("send-guard")
        self.prompt("초안만 써 줘")
        self.db.commit()
        holder = __import__("sqlite3").connect(trials.data_dir() / "trials.sqlite3", timeout=1)
        holder.execute("BEGIN IMMEDIATE")   # file-history copying a large folder in another process
        try:
            event = json.dumps({"session_id": "s1", "hook_event_name": "PreToolUse", "cwd": self.scope,
                                "tool_name": "mcp__slack__slack_send_message", "tool_input": {}})
            started = time.monotonic()
            run = subprocess.run([shutil.which("python3") or "python3", "-B", str(ROOT / "scripts/app.py"), "hook",
                                  "catalog"], input=event, capture_output=True, text=True, timeout=60,
                                 env=dict(os.environ))
            self.assertIn('"permissionDecision": "deny"', run.stdout)
            self.assertLess(time.monotonic() - started, 8)
        finally:
            holder.rollback()
            holder.close()

    def test_a_subfolder_keeps_the_folder_choices(self):
        self.enable("send-guard", "file-history")
        sub = self.folder / "2026" / "client"
        sub.mkdir(parents=True)
        self.assertEqual(catalog.scope_for(self.db, sub), self.scope)
        self.prompt("초안 써 줘", cwd=str(sub))
        reason = self.denial(catalog.dispatch(self.db, {"session_id": "s1", "hook_event_name": "PreToolUse",
                                                         "cwd": str(sub), "tool_name": "mcp__slack__slack_send_message"}))
        self.assertIn("did not ask for a send", reason)
        deep = sub / "deep.csv"
        deep.write_text("before")
        self.event("PreToolUse", tool_name="Write", tool_input={"file_path": str(deep), "content": "after"})
        self.assertEqual(history.versions(self.db, self.scope, str(deep))[0]["kept"], "edit")

    def test_damaged_files_never_end_a_hook(self):
        broken = self.folder / "old.xlsx"
        broken.write_bytes(b"PK\x03\x04" + b"\x00" * 30)
        self.assertIsNone(sheets.summary_of(b"PK\x03\x04garbage", "old.xlsx"))
        self.enable("spreadsheet-check")
        self.prompt("엑셀 정리해 줘")
        result = self.event("PostToolUse", tool_name="Write", tool_input={"file_path": str(broken)})
        self.assertNotIn("Traceback", json.dumps(result or {}))

    def test_more_send_tools_and_a_retracted_ask(self):
        for name in ("mcp__notion__notion-calendar-create-events", "mcp__x__create_calendar_event",
                     "mcp__x__create_tweet", "mcp__gmail__send_draft", "mcp__x__post_status"):
            self.assertTrue(outbound.sends(name), name)
        for name in ("mcp__x__list_comments", "mcp__x__get_post", "mcp__gcal__list_events"):
            self.assertFalse(outbound.sends(name), name)
        self.assertFalse(outbound.asked("김대리한테 보내 줘. 아니, 아직 보내지 마"))
        self.assertTrue(outbound.asked("보내지 마. 아니다, 보내"))

    def test_a_failing_copy_does_not_keep_the_last_send_approval(self):
        self.enable("send-guard", "file-history")
        self.prompt("슬랙에 보내 줘")
        with patch.object(history, "sync", side_effect=OSError("disk full")):
            self.prompt("엑셀 정리해 줘")
        self.assertTrue(self.denial(self.event("PreToolUse", tool_name="mcp__slack__slack_send_message")))

    def test_undo_is_all_or_nothing_and_a_retry_still_goes_back(self):
        a, b = self.folder / "a.csv", self.folder / "locked" / "b.csv"
        b.parent.mkdir()
        a.write_text("a good")
        b.write_text("b good")
        history.sync(self.db, self.scope)
        time.sleep(0.01)
        a.write_text("a BROKEN")
        b.write_text("b BROKEN")
        history.sync(self.db, self.scope)
        time.sleep(0.01)
        with patch.object(history, "_writable", side_effect=lambda scope, relative: not relative.endswith("b.csv")):
            with self.assertRaises(history.Unavailable):
                history.undo(self.db, self.scope)
        self.assertEqual((a.read_text(), b.read_text()), ("a BROKEN", "b BROKEN"))
        history.sync(self.db, self.scope)   # the next prompt: "닫았어, 다시 해 줘"
        history.undo(self.db, self.scope)
        self.assertEqual((a.read_text(), b.read_text()), ("a good", "b good"))
        history.sync(self.db, self.scope)   # asking again changes nothing more; it never redoes
        self.assertEqual(history.undo(self.db, self.scope)["restored"], [])
        self.assertEqual(a.read_text(), "a good")

    def test_steps_go_further_back(self):
        a = self.write_turns("v1", "v2", "v3")
        self.assertEqual(history.undo(self.db, self.scope, 2)["restored"], ["a.csv"])
        self.assertEqual(a.read_text(), "v1")

    def test_targets_mode_finds_an_edit_after_a_rejected_one(self):
        self.db.execute("INSERT INTO history_targets VALUES(?,?)", (self.scope, time.time() + 3600))
        x = self.folder / "x.csv"
        x.write_text("good")
        history.sync(self.db, self.scope)
        history.keep_target(self.db, self.scope, x)   # an edit the person rejected
        time.sleep(0.01)
        history.sync(self.db, self.scope)
        history.keep_target(self.db, self.scope, x)   # the edit that happened
        x.write_text("BROKEN")
        time.sleep(0.01)
        history.sync(self.db, self.scope)
        self.assertEqual(history.undo(self.db, self.scope)["restored"], ["x.csv"])
        self.assertEqual(x.read_text(), "good")

    def test_a_slow_scan_is_retried_later(self):
        (self.folder / "r.csv").write_text("v1")
        with patch.object(history, "SCAN_SECONDS", -1):
            self.assertIsNone(history.sync(self.db, self.scope))
        self.assertEqual(history.mode(self.db, self.scope), "targets")
        with patch.object(history.time, "time", return_value=time.time() + history.RETRY + 1):
            self.assertEqual(history.mode(self.db, self.scope), "folder")

    def test_undo_keeps_what_it_overwrites_even_when_the_scan_fails(self):
        c = self.write_turns("c v1", "c v2")
        c.write_text("c v3: work done in this turn")
        with patch.object(history, "SCAN_SECONDS", -1):
            history.undo(self.db, self.scope)
        kept = [history.content(r[0]) for r in self.db.execute("SELECT sha FROM history_versions WHERE sha IS NOT NULL")]
        self.assertIn(b"c v3: work done in this turn", kept)

    def test_a_copy_beside_a_turn_dates_what_it_read_then(self):
        y = self.write_turns("y v0")
        y.write_text("y v1")
        started = time.time()   # a daily copy starts here, before the prompt
        time.sleep(0.01)
        history.sync(self.db, self.scope)   # the prompt's own copy keeps y v1
        y.write_text("y v2 changed in the turn")
        real, calls = time.time, []

        def clock():   # the daily copy took its start time before the prompt and reads y only now
            calls.append(1)
            return started if len(calls) == 1 else real()
        with patch.object(history.time, "time", side_effect=clock):
            history.sync(self.db, self.scope, reason="daily", mark=False)
        time.sleep(0.01)
        history.sync(self.db, self.scope)   # "되돌려 줘"
        history.undo(self.db, self.scope)
        self.assertEqual(y.read_text(), "y v1")

    def test_restore_keeps_the_file_mode(self):
        script = self.folder / "run.sh"
        script.write_text("echo v1")
        os.chmod(script, 0o755)
        history.sync(self.db, self.scope)
        first = history.versions(self.db, self.scope, "run.sh")[0]["version"]
        script.write_text("echo v2")
        history.restore(self.db, self.scope, first)
        self.assertEqual(script.stat().st_mode & 0o777, 0o755)

    def test_the_spreadsheet_check_compares_only_with_this_prompts_copy(self):
        sheet = self.folder / "list.csv"
        sheet.write_text("a,b\n" + "1,2\n" * 10)
        history.sync(self.db, self.scope)   # kept weeks ago, when file-history was on
        sheet.write_text("a,b\n" + "1,2\n" * 5)   # the person removed rows themselves
        self.enable("spreadsheet-check")
        self.prompt("엑셀 봐 줘")
        sheet.write_text("a,b\n" + "1,2\n" * 5 + "3,4\n")
        report = self.context(self.event("PostToolUse", tool_name="Bash", tool_input={"command": "x"},
                                         tool_response={}))
        self.assertIn("6 rows", report)
        self.assertNotIn("fewer", report)

    def test_a_question_is_not_a_yes(self):
        for reply in ("네?", "응?", "예?"):
            self.assertFalse(texts.YES.match(reply), reply)
        self.enable("send-guard")
        transcript = self.root / "t.jsonl"
        transcript.write_text(json.dumps({"type": "assistant", "message": {"content": "이대로 보낼까요?"}}) + "\n")
        self.prompt("응?", transcript_path=str(transcript))
        self.assertTrue(self.denial(self.event("PreToolUse", tool_name="mcp__slack__slack_send_message")))

    def test_a_folder_larger_than_its_budget_is_copied_edit_by_edit(self):
        (self.folder / "photo.jpg").write_bytes(b"x" * 2048)
        with patch.object(history, "PROJECT_BUDGET", 1024):
            self.assertIsNone(history.sync(self.db, self.scope))
        self.assertEqual(history.mode(self.db, self.scope), "targets")
        self.assertFalse(list((history.store() / "objects").glob("*/*")) if history.store().exists() else [])


class SecondReview(Folder):
    """What a second independent review reproduced in the fixes, one test per finding."""

    def turns(self, *contents, name="a.csv", session=None):
        path = self.folder / name
        for text in contents:
            path.write_text(text)
            history.sync(self.db, self.scope, session=session)
            time.sleep(0.01)
        return path

    def test_undo_never_overwrites_what_it_cannot_keep(self):
        ledger = self.turns("v1", "v2")
        ledger.write_text("v3 grown past the copy limit")
        with patch.object(history, "MAX_FILE", 5):
            history.undo(self.db, self.scope)
        kept = [history.content(r[0]) for r in self.db.execute("SELECT sha FROM history_versions WHERE sha IS NOT NULL")]
        self.assertIn(b"v3 grown past the copy limit", kept)
        ledger.write_text("v4")
        with patch.object(history, "_put", side_effect=OSError("no room")):
            with self.assertRaises(history.Unavailable):
                history.undo(self.db, self.scope)
        self.assertEqual(ledger.read_text(), "v4")

    def test_a_yes_in_the_home_folder_does_not_claim_the_folders_below(self):
        with patch.object(history.Path, "home", return_value=self.root):
            catalog.configure(self.db, str(self.root), "file-history", True)
            self.assertEqual(catalog.scope_for(self.db, self.folder), self.scope)

    def test_a_removed_working_folder_still_gets_a_decision(self):
        self.enable("send-guard")
        gone = self.folder / "renamed-away"
        reason = self.denial(catalog.dispatch(self.db, {"session_id": "s1", "hook_event_name": "PreToolUse",
                                                         "cwd": str(gone), "tool_name": "mcp__slack__slack_send_message"}))
        self.assertTrue(reason)

    def test_a_renamed_folder_keeps_its_choices_and_its_copies(self):
        self.enable("send-guard", "file-history")
        (self.folder / "a.csv").write_text("a")
        history.sync(self.db, self.scope)
        moved = self.folder.with_name("office-2026")
        self.folder.rename(moved)
        reason = self.denial(catalog.dispatch(self.db, {"session_id": "s1", "hook_event_name": "PreToolUse",
                                                         "cwd": self.scope, "tool_name": "mcp__slack__slack_send_message"}))
        self.assertTrue(reason)
        self.assertIsNone(history.sync(self.db, self.scope))
        self.assertFalse(any(v["deleted"] for v in history.versions(self.db, self.scope)))

    def test_a_file_unknown_at_the_point_is_left_and_named(self):
        a = self.turns("a v1")
        b = self.folder / "b.csv"
        b.write_text("b v1")
        history.sync(self.db, self.scope)
        mark = history.latest_mark(self.db, self.scope)
        self.db.execute("INSERT INTO history_unknown VALUES(?,?,?)", (self.scope, mark, "b.csv"))
        time.sleep(0.01)
        a.write_text("a v2")
        b.write_text("b v2")
        history.sync(self.db, self.scope)
        result = history.undo(self.db, self.scope)
        self.assertEqual(result["unknown_and_left"], ["b.csv"])
        self.assertEqual((a.read_text(), b.read_text()), ("a v1", "b v2"))

    def test_an_unfinished_copy_is_not_a_point(self):
        self.turns("v1")
        with patch.object(history, "_put", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                self.turns("v2")
        self.turns("v3")
        with self.assertRaises(history.Unavailable):
            history.undo(self.db, self.scope)

    def test_an_undo_steps_through_its_own_sessions_prompts(self):
        a = self.turns("a v1", session="A")
        b = self.folder / "b.csv"
        b.write_text("b v1")
        history.sync(self.db, self.scope, session="B")
        time.sleep(0.01)
        a.write_text("a v2 by session A")
        history.sync(self.db, self.scope, session="A")   # A asks for an undo
        self.assertEqual(history.undo(self.db, self.scope, session="A")["restored"], ["a.csv"])
        self.assertEqual(a.read_text(), "a v1")

    def test_a_change_in_the_asking_turn_does_not_move_the_point(self):
        sales = self.turns("good")
        temp = self.folder / "check_tmp.py"
        sales.write_text("BROKEN")
        temp.write_text("print(1)")
        history.sync(self.db, self.scope)   # "되돌려 줘"
        temp.unlink()                        # Claude tidies up first, then undoes
        history.undo(self.db, self.scope)
        self.assertEqual(sales.read_text(), "good")
        self.assertFalse(temp.exists())

    def test_a_late_first_copy_still_counts_as_a_change(self):
        a = self.turns("v1")
        mark = history.latest_mark(self.db, self.scope)
        a.write_text("v2 changed in the turn")
        history.sync(self.db, self.scope, reason="first copy", mark=False)   # the detached first copy, late
        time.sleep(0.01)
        history.sync(self.db, self.scope)
        self.assertEqual(history.undo(self.db, self.scope)["restored"], ["a.csv"])
        self.assertEqual(a.read_text(), "v1")
        self.assertIsNotNone(mark)

    def test_a_write_failing_midway_puts_back_what_was_written(self):
        a, b = self.folder / "a.csv", self.folder / "b.csv"
        a.write_text("a v1")
        b.write_text("b v1")
        history.sync(self.db, self.scope)
        time.sleep(0.01)
        a.write_text("a v2")
        b.write_text("b v2")
        history.sync(self.db, self.scope)
        real = history._write

        def flaky(scope, relative, data):
            if relative == "b.csv" and data == b"b v1":
                raise OSError("disk full")
            return real(scope, relative, data)
        with patch.object(history, "_write", side_effect=flaky):
            with self.assertRaises(history.Unavailable):
                history.undo(self.db, self.scope)
        self.assertEqual((a.read_text(), b.read_text()), ("a v2", "b v2"))
        reports = self.folder / "reports"
        (reports / "x.csv").parent.mkdir()
        (reports / "x.csv").write_text("x v1")
        history.sync(self.db, self.scope)
        time.sleep(0.01)
        (reports / "x.csv").unlink()
        reports.rmdir()
        reports.write_text("a file where the folder was")
        history.sync(self.db, self.scope)
        with self.assertRaises(history.Unavailable):
            history.undo(self.db, self.scope)
        self.assertEqual(reports.read_text(), "a file where the folder was")

    def test_more_tools_that_notify_people(self):
        for name in ("mcp__notion__notion-calendar-cancel-events", "mcp__gcal__delete_event",
                     "mcp__discord__create_message", "mcp__slack__slack_update_message"):
            self.assertTrue(outbound.sends(name), name)
        self.assertFalse(outbound.sends("mcp__x__create_message_draft"))

if __name__ == "__main__":
    unittest.main()
