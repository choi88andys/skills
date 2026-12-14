"""Checking results, office files and documents for other people (owner review, sections C to E,
2026-12-14): each piece rests on what was counted here and acts at its own moment."""
import json
import os
import time
import zipfile
from unittest.mock import patch

from test_nondeveloper import Folder
import catalog
import sheets
import texts
import workfiles

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def workbook(path, sheet_names, styled=0, comments=0, drawing=False):
    """A minimal xlsx: one row per sheet, `styled` cells with a style of their own, optional comments
    and a drawing."""
    sheets_xml = "".join(f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(sheet_names, 1))
    rels = "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheet_names) + 1))
    cells = "".join(f'<c r="A{r}" s="{3 if r <= styled else 0}"><v>{r}</v></c>' for r in range(1, max(styled, 1) + 1))
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml", f"<workbook {NS} {REL}><sheets>{sheets_xml}</sheets></workbook>")
        archive.writestr("xl/_rels/workbook.xml.rels",
                         f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>')
        for i in range(1, len(sheet_names) + 1):
            archive.writestr(f"xl/worksheets/sheet{i}.xml", f"<worksheet {NS}><sheetData><row r=\"1\">{cells}</row>"
                             "</sheetData></worksheet>")
        if comments:
            archive.writestr("xl/comments1.xml", f"<comments {NS}><commentList>" +
                             "<comment ref=\"A1\"><text><t>확인</t></text></comment>" * comments + "</commentList></comments>")
        if drawing:
            archive.writestr("xl/drawings/drawing1.xml", "<xdr:wsDr xmlns:xdr=\"x\"/>")


def docx(path, creator, last):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("docProps/core.xml",
                         '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                         f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>{creator}</dc:creator>'
                         f"<cp:lastModifiedBy>{last}</cp:lastModifiedBy></cp:coreProperties>")
        archive.writestr("word/document.xml", "<w:document/>")


class Results(Folder):
    def setUp(self):
        super().setUp()
        many = patch.object(catalog, "WEEKLY_OFFERS", 100)
        many.start()
        self.addCleanup(many.stop)

    def old(self, name, content="a,b\n1,2\n"):
        """A file that was in the folder before the conversation."""
        path = self.folder / name
        if isinstance(content, str):
            path.write_text(content, encoding="utf-8")
        past = time.time() - 3600
        os.utime(path, (past, past))
        return path

    def tool(self, tool, sid="s1", **tool_input):
        return self.event("PreToolUse", sid, tool_name=tool, tool_input=tool_input)

    def stopped(self, reason):
        return (reason or {}).get("decision") == "block"

    def count(self, signal):
        return catalog.observed(self.db, self.scope, signal)

    def test_change_receipt_sends_back_a_reply_that_does_not_say_where(self):
        self.prompt("3월 시트 정리해 줘")
        self.event("PostToolUse", tool_name="Write", tool_input={"file_path": str(self.folder / "매입.csv")})
        self.assertIsNone(self.event("Stop", last_assistant_message="수정 완료했습니다."))
        self.assertEqual(self.count(catalog.UNNAMED_CHANGES), 1)
        self.enable("change-receipt")
        self.prompt("다시 정리해 줘")
        self.event("PostToolUse", tool_name="Write", tool_input={"file_path": str(self.folder / "매입.csv")})
        back = self.event("Stop", last_assistant_message="수정 완료했습니다.")
        self.assertTrue(self.stopped(back))
        self.assertIn("You changed 매입.csv in this turn", back["reason"])
        self.assertIsNone(self.event("Stop", last_assistant_message="네.", stop_hook_active=True))
        self.assertIsNone(self.event("Stop", last_assistant_message="매입.csv의 B2:B14, 13곳의 날짜를 바꿨어요."))

    def test_cite_law_reaches_tax_questions(self):
        self.prompt("부가세 신고기한이 언제야?")
        self.assertEqual(self.count(catalog.LAW_QUESTIONS), 1)
        self.enable("cite-law")
        self.assertIn("give its source", self.context(self.prompt("종합소득세 공제 한도 알려 줘")))
        self.assertEqual(self.context(self.prompt("이 파일 열어 줘")), "")

    def test_scan_totals_comes_once_a_turn_after_reading_a_scan(self):
        read = lambda name: self.event("PostToolUse", tool_name="Read", tool_input={"file_path": str(self.folder / name)})
        self.prompt("영수증 정리해 줘")
        read("영수증.pdf")
        self.assertEqual(self.count(catalog.SCAN_READS), 1)
        self.enable("scan-totals")
        self.prompt("다음 영수증도")
        self.assertIn("compare the sum with the total printed", self.context(read("영수증2.jpg")))
        self.assertEqual(self.context(read("영수증3.jpg")), "")
        self.prompt("하나 더")
        self.assertIn("compare the sum", self.context(read("영수증4.png")))
        self.assertEqual(self.context(read("메모.txt")), "")

    def test_excel_open_stops_a_write_to_a_file_excel_holds(self):
        (self.folder / "장부.xlsx").write_bytes(b"x")
        (self.folder / "~$장부.xlsx").write_bytes(b"lock")
        self.prompt("장부 고쳐 줘")
        command = "python3 -c \"import pandas as pd; pd.read_excel('장부.xlsx').to_excel('장부.xlsx')\""
        self.assertIsNone(self.denial(self.tool("Bash", command=command)))
        self.assertEqual(self.count(catalog.OPEN_FILES), 1)
        self.enable("excel-open")
        self.assertIn("장부.xlsx is open in another program", self.denial(self.tool("Bash", command=command)))
        reading = "python3 -c \"import pandas as pd; print(pd.read_excel('장부.xlsx').head())\""
        self.assertIsNone(self.denial(self.tool("Bash", command=reading)))   # reading an open file is fine
        (self.folder / "~$장부.xlsx").unlink()
        self.assertIsNone(self.denial(self.tool("Bash", command="python3 -c \"x.to_excel('장부_정리.xlsx')\"")))
        (self.folder / "보고서초안.docx").write_bytes(b"x")
        (self.folder / "~$서초안.docx").write_bytes(b"lock")   # Word replaces the first two letters with ~$
        self.assertIn("보고서초안.docx is open in another program",
                      self.denial(self.tool("Bash", command="python3 -c \"d.save('보고서초안.docx')\"")))

    def test_keep_originals_sends_results_to_a_new_file(self):
        original = self.old("매입.csv")
        self.prompt("매입 정리해 줘")
        self.assertIsNone(self.denial(self.tool("Edit", file_path=str(original))))
        self.assertEqual(self.count(catalog.ORIGINAL_WRITES), 1)
        self.enable("keep-originals")
        reason = self.denial(self.tool("Edit", file_path=str(original)))
        self.assertIn("매입.csv existed before this conversation", reason)
        self.assertIn("매입_수정_" + time.strftime("%Y%m%d") + ".csv", reason)
        made = self.folder / "매입_수정.csv"
        made.write_text("a\n", encoding="utf-8")   # Claude's own output, newer than the conversation
        self.assertIsNone(self.denial(self.tool("Edit", file_path=str(made))))
        self.prompt("원본에 바로 고쳐 줘")
        self.assertIsNone(self.denial(self.tool("Edit", file_path=str(original))))
        self.prompt("합계도 넣어 줘")
        workbook(self.folder / "매출.xlsx", ["매출"])
        os.utime(self.folder / "매출.xlsx", (time.time() - 3600,) * 2)
        self.assertIn("매출.xlsx existed before",
                      self.denial(self.tool("Bash", command="python3 -c \"df.to_excel('매출.xlsx')\"")))
        self.assertIsNone(self.denial(self.tool("Bash", command="python3 -c \"df.to_excel('매출_합계.xlsx')\"")))

    def test_keep_originals_asks_once_for_tracked_changes_in_someone_elses_document(self):
        docx(self.folder / "계약서.docx", "김대리", "박과장")
        os.utime(self.folder / "계약서.docx", (time.time() - 3600,) * 2)
        self.enable("keep-originals")
        self.prompt("계약서 문구 다듬어 줘")
        command = "python3 -c \"from docx import Document; d = Document('계약서.docx'); d.save('계약서.docx')\""
        reason = self.denial(self.tool("Bash", command=command))
        self.assertIn("written by 김대리 and last saved by 박과장", reason)
        self.assertIn("tracked changes", reason)
        self.assertIsNone(self.denial(self.tool("Bash", command=command)))   # only once

    def test_whole_file_answers_a_read_cut_short(self):
        partial = {"type": "text", "file": {"content": "a,b\n1,2", "notice": "PARTIAL view: lines 1-2000 of 90000"}}
        self.event("PostToolUse", tool_name="Read", tool_input={"file_path": "big.csv"}, tool_response=partial)
        self.assertEqual(self.count(catalog.PARTIAL_READS), 1)
        self.enable("whole-file")
        hint = self.context(self.event("PostToolUse", tool_name="Read", tool_input={"file_path": "big.csv"},
                                       tool_response=partial))
        self.assertIn("Compute them over the whole file", hint)
        self.assertEqual(self.context(self.event("PostToolUse", tool_name="Read", tool_input={"file_path": "a.csv"},
                                                 tool_response={"type": "text"})), "")

    def test_color_meaning_reaches_requests_about_colored_cells(self):
        self.prompt("엑셀에서 노란색 칠한 행 고쳐 줘")
        self.prompt("노란 옷 사진 정리해 줘")
        self.assertEqual(self.count(catalog.COLOR_REQUESTS), 1)
        self.enable("color-meaning")
        self.assertIn("read them with openpyxl", self.context(self.prompt("시트에서 빨간 cell만 모아 줘")))

    def test_money_rounding_stops_a_float_script_once(self):
        command = "python3 -c \"df['세액'] = df['공급가'].apply(lambda x: round(x * 0.1)); df.to_excel('세액.xlsx')\""
        self.prompt("세액 계산해 줘")
        self.assertIsNone(self.denial(self.tool("Bash", command=command)))
        self.assertEqual(self.count(catalog.FLOAT_MONEY), 1)
        self.enable("money-rounding")
        self.assertIn("Use decimal.Decimal with the user's rounding rule", self.denial(self.tool("Bash", command=command)))
        self.assertIsNone(self.denial(self.tool("Bash", command=command)))
        self.assertIsNone(self.denial(self.tool("Bash", command="python3 -c \"print(round(2.5))\"", sid="s2")))

    def test_pdf_tools_says_what_to_install_once_a_day(self):
        long_pdf = self.folder / "결산.pdf"
        long_pdf.write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Pages /Kids [] /Count 12 >> endobj\n")
        short = self.folder / "영수증.pdf"
        short.write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Pages /Count 2 >> endobj\n")
        self.assertEqual((workfiles.pdf_pages(long_pdf), workfiles.pdf_pages(short)), (12, 2))
        with patch.object(workfiles, "pdftoppm_missing", return_value=True):
            self.assertEqual(catalog.note_long_pdfs(self.db, self.scope, [long_pdf, short]), 1)
            self.assertIn(catalog.LONG_PDFS, catalog.signals(self.db, self.scope))
            self.enable("pdf-tools")
            first = catalog.offer(self.db, self.scope, "o1")["systemMessage"]
            self.assertIn("pdftoppm, which reading it in parts needs, is missing", first)
            self.assertNotIn("pdftoppm", (catalog.offer(self.db, self.scope, "o2") or {}).get("systemMessage", ""))
        with patch.object(workfiles, "pdftoppm_missing", return_value=False):
            self.assertEqual(catalog.note_long_pdfs(self.db, self.scope, [long_pdf]), 0)
            self.assertNotIn(catalog.LONG_PDFS, catalog.signals(self.db, self.scope))

    def test_reader_first_steps_aside_for_brief_first(self):
        self.prompt("고객 공지 메일 써 줘")
        self.assertEqual(self.count(catalog.DOC_REQUESTS), 1)
        self.enable("reader-first")
        self.assertIn("the reader you have in mind", self.context(self.prompt("회의록 정리해서 써 줘")))
        self.enable("brief-first")
        hint = self.context(self.prompt("신규 기능 기획서 써 줘"))
        self.assertIn("BRIEF.md", hint)
        self.assertNotIn("the reader you have in mind", hint)

    def test_fresh_eyes_before_sending(self):
        self.prompt("보내기 전에 한 번 봐 줘")
        self.assertEqual(self.count(catalog.SEND_CHECKS), 1)
        self.enable("fresh-eyes")
        self.assertIn("read-only helper", self.context(self.prompt("이 메일 보내도 될까?")))
        self.enable("send-guard")
        self.prompt("초안 다듬어 줘")
        reason = self.denial(self.tool("mcp__slack__slack_send_message"))
        self.assertIn("read-only helper", reason)
        self.assertEqual(self.count(catalog.SEND_CHECKS), 3)

    def test_spreadsheet_check_names_what_a_rewritten_workbook_dropped(self):
        before, after = self.folder / "before.xlsx", self.folder / "after.xlsx"
        workbook(before, ["매출", "메모"], styled=30, comments=2, drawing=True)
        workbook(after, ["매출"], styled=0)
        found = dict(sheets.findings("결산.xlsx", sheets.summary(after), sheets.summary(before)))
        self.assertIn("lost the sheets 메모", found["sheets"])
        self.assertIn("0 cell comments, 2 before", found["comments"])
        self.assertIn("charts, shapes or images", found["drawings"])
        self.assertIn("formatting on 0 cells, 60 before", found["formats"])   # both sheets of the workbook
        self.assertEqual(sheets.findings("결산.xlsx", sheets.summary(before), sheets.summary(before)), [])

    def test_every_new_piece_speaks_korean(self):
        for piece in ("change-receipt", "cite-law", "scan-totals", "excel-open", "keep-originals", "whole-file",
                      "color-meaning", "money-rounding", "pdf-tools", "reader-first", "fresh-eyes"):
            self.assertIn(piece, texts.NAMES_KO)
            self.assertIn(piece, texts.PLAIN_KO)
            self.assertTrue(texts.reason(piece, "ko"))
            self.assertFalse(catalog.ENTRIES[piece].trial)
        self.assertNotIn("e2", json.dumps(list(catalog.ENTRIES)))
