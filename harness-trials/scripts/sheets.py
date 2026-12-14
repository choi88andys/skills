"""Facts about spreadsheet files (xlsx, xlsm, csv, tsv), read with the standard library only.

Someone who hands Claude an accounting export gets a changed file back and cannot see what a
script did to it: a row that went missing, an ID that lost its leading zero, Korean text that
Excel will show as broken characters, formulas replaced by their values, and what a script that
writes a new workbook drops: other sheets, cell comments, charts and images, colors and formats.
summary() reads one file; findings() names those changes against an earlier summary of it."""
import csv
import io
import re
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree

SUFFIXES = {".xlsx", ".xlsm", ".csv", ".tsv"}
MAX_BYTES = 50 * 1024 * 1024
MAX_CELLS = 3_000_000
MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DOC_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
NUMBER = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
LEADING_ZERO = re.compile(r"0\d+")
HANGUL = re.compile(r"[가-힣]")
# UTF-8 bytes decoded as Latin-1 or Windows-1252 ("ì•ˆ" for "안"), and bytes no codec could read.
MOJIBAKE = re.compile("�|[À-ÿ][\u0080-¿–-›€ŒœŠš"
                      "ŸŽžƒˆ˜]")
# Columns whose leading zeros and hyphens carry meaning: phone, account, registration and
# postal numbers, and the zero-padded customer or account codes of Korean accounting software.
ID_HEADER = re.compile(r"코드|우편|전화|휴대|연락처|계좌|주민|사업자|법인등록|카드번호|"
                       r"\b(?:zip|postal|phone|account|code)\b", re.IGNORECASE)
AMOUNT_HEADER = re.compile(r"금액|합계|공급가|세액|부가세|잔액|입금|출금|차변|대변|단가|수량|"
                           r"amount|total|price|tax|debit|credit|balance", re.IGNORECASE)


def _decimal(text):
    if not NUMBER.fullmatch(text):
        return None
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


def _letter_index(reference):
    """0-based column of a cell reference such as "AB12", or None without one."""
    letters = re.match(r"[A-Z]+", reference or "")
    if not letters:
        return None
    index = 0
    for char in letters.group():
        index = index * 26 + ord(char) - 64
    return index - 1


class _Sheet:
    """Running facts for one sheet: data rows below the first non-empty row, and per column the
    numeric total, the count of numbers stored as numbers, and text values with a leading zero."""

    def __init__(self, name):
        self.name = name
        self.header = None
        self.rows = 0
        self.columns = {}
        self.cells = 0

    def add(self, cells):
        """cells: {column index: (text, stored)}, where stored is "number", "text" or None (CSV)."""
        if not any(text.strip() for text, _ in cells.values()):
            return
        if self.header is None:
            self.header = {i: text.strip() for i, (text, _) in cells.items() if text.strip()}
            return
        self.rows += 1
        for i, (text, stored) in cells.items():
            text = text.strip()
            if not text:
                continue
            self.cells += 1
            name = self.header.get(i) or f"column {i + 1}"
            column = self.columns.setdefault(name, {"filled": 0, "stored_numbers": 0, "zeros": 0, "total": Decimal(0)})
            column["filled"] += 1
            if stored == "number":
                column["stored_numbers"] += 1
            if stored != "number" and LEADING_ZERO.fullmatch(text):
                column["zeros"] += 1
                continue
            value = _decimal(text) if stored != "text" or "," in text or text.lstrip("-").isdigit() else None
            if value is not None:
                column["total"] += value

    def facts(self):
        header = [self.header[i] for i in sorted(self.header)] if self.header else []
        return {"name": self.name, "rows": self.rows, "header": header,
                "columns": {name: {**c, "total": str(c["total"])} for name, c in self.columns.items()}}


def _sheet_members(archive, names):
    """(sheet name, member path) in workbook order; numbered fallback names when unreadable."""
    try:
        workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {r.get("Id"): r.get("Target", "") for r in rels.iter(PKG_REL)}
        result = []
        for sheet in workbook.iter(MAIN + "sheet"):
            target = targets.get(sheet.get(DOC_REL), "").lstrip("/")
            member = target if target.startswith("xl/") else "xl/" + target
            if member in names:
                result.append((sheet.get("name") or member, member))
        if result:
            return result
    except (KeyError, ElementTree.ParseError):
        pass
    found = sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
    return [(Path(n).stem, n) for n in found]


def _xlsx(stream):
    with zipfile.ZipFile(stream) as archive:
        names = set(archive.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            for _, element in ElementTree.iterparse(archive.open("xl/sharedStrings.xml")):
                if element.tag == MAIN + "si":
                    shared.append("".join(t.text or "" for t in element.iter(MAIN + "t")))
                    element.clear()
        sheets, formulas, text_seen, truncated, budget, styled = [], 0, [], False, MAX_CELLS, 0
        for name, member in _sheet_members(archive, names):
            sheet = _Sheet(name)
            for _, element in ElementTree.iterparse(archive.open(member)):
                if element.tag != MAIN + "row":
                    continue
                cells = {}
                for cell in element.iter(MAIN + "c"):
                    column = _letter_index(cell.get("r"))
                    column = len(cells) if column is None else column
                    kind = cell.get("t", "n")
                    if cell.get("s") not in (None, "0"):
                        styled += 1   # a fill, a border, or a number or date format of its own
                    if cell.find(MAIN + "f") is not None:
                        formulas += 1
                    value = cell.find(MAIN + "v")
                    raw = value.text if value is not None and value.text else ""
                    if kind == "s":
                        text = shared[int(raw)] if raw.isdigit() and int(raw) < len(shared) else ""
                        cells[column] = (text, "text")
                    elif kind == "inlineStr":
                        cells[column] = ("".join(t.text or "" for t in cell.iter(MAIN + "t")), "text")
                    elif kind in ("str", "e", "b"):
                        cells[column] = (raw, "text")
                    else:
                        cells[column] = (raw, "number" if raw else None)
                    if kind in ("s", "inlineStr", "str"):
                        text_seen.append(cells[column][0])
                sheet.add(cells)
                element.clear()
                if sheet.cells >= budget:
                    truncated = True
                    break
            budget -= sheet.cells
            sheets.append(sheet)
            if truncated:
                break
        comments = 0
        for member in names:
            if re.fullmatch(r"xl/comments\d*\.xml|xl/threadedComments/threadedComment\d*\.xml", member):
                for _, element in ElementTree.iterparse(archive.open(member)):
                    if element.tag.endswith("}comment") or element.tag.endswith("}threadedComment"):
                        comments += 1
                    element.clear()
        drawings = sum(1 for member in names
                       if re.fullmatch(r"xl/(?:drawings/drawing\d+\.xml|charts/chart\d+\.xml|media/[^/]+)", member))
    text = "".join(text_seen[:200000])
    return {"kind": "xlsx", "encoding": None, "bom": False, "formulas": formulas, "styled": styled,
            "comments": comments, "drawings": drawings,
            "hangul": bool(HANGUL.search(text)), "broken": len(MOJIBAKE.findall(text)),
            "sheets": [s.facts() for s in sheets], "truncated": truncated}


def _csv(raw, name):
    bom = raw.startswith(b"\xef\xbb\xbf")
    encoding = None
    for candidate in ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(candidate)
            encoding = candidate
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    if encoding == "utf-8-sig" and not bom:
        encoding = "utf-8"
    sheet = _Sheet(name)
    delimiter = "\t" if name.lower().endswith(".tsv") else ","
    truncated = False
    for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
        sheet.add({i: (value, None) for i, value in enumerate(row)})
        if sheet.cells >= MAX_CELLS:
            truncated = True
            break
    return {"kind": "csv", "encoding": encoding, "bom": bom, "formulas": 0,
            "hangul": bool(HANGUL.search(text)), "broken": len(MOJIBAKE.findall(text)),
            "sheets": [sheet.facts()], "truncated": truncated}


def present(folder, limit=2000):
    """Whether a spreadsheet sits in the folder or one level below, within `limit` entries."""
    seen = 0
    pending = [(Path(folder), 0)]
    while pending:
        current, depth = pending.pop()
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            seen += 1
            if seen > limit:
                return False
            if entry.name.startswith("."):
                continue
            if entry.suffix.lower() in SUFFIXES | {".xls"}:
                return True
            if depth < 1 and entry.is_dir() and not entry.is_symlink():
                pending.append((entry, depth + 1))
    return False


def summary(path):
    """Facts about one spreadsheet, or None for a file this module does not read (another type,
    too large, unreadable, or locked by the program that has it open)."""
    path = Path(path)
    try:
        if path.suffix.lower() not in SUFFIXES or not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        return summary_of(path.read_bytes(), path.name)
    except OSError:
        return None


def summary_of(data, name):
    """summary() of a file's content, such as a copy file-history kept."""
    suffix = Path(name).suffix.lower()
    if suffix not in SUFFIXES or len(data) > MAX_BYTES:
        return None
    try:
        return _xlsx(io.BytesIO(data)) if suffix in (".xlsx", ".xlsm") else _csv(data, Path(name).name)
    except Exception:   # a damaged or encrypted workbook raises zlib.error, EOFError or RuntimeError too
        return None


def _id_columns(sheet):
    return [name for name, c in sheet["columns"].items() if ID_HEADER.search(name) and c["stored_numbers"]]


def findings(label, after, before=None):
    """[(kind, sentence)] for one file: what a person would want to know before trusting it.
    `before` is the summary of the same file earlier in the conversation, when one exists."""
    result = []
    if after["kind"] == "csv" and after["encoding"] == "utf-8" and after["hangul"]:
        result.append(("no-bom", f"{label} is saved as UTF-8 without a byte order mark, so Excel opens its "
                       "Korean text as broken characters. Save it with the encoding utf-8-sig."))
    grown = after["broken"] - (before["broken"] if before else 0)
    if grown > 0:
        result.append(("broken-text", f"{label} has {grown} broken characters (text read or written in the "
                       "wrong encoding). Korean files from Korean software are often cp949."))
    earlier = {s["name"]: s for s in before["sheets"]} if before else {}
    for sheet in after["sheets"]:
        where = label if len(after["sheets"]) == 1 else f"{label}, sheet {sheet['name']}"
        old = earlier.get(sheet["name"])
        if old is None and before and len(before["sheets"]) == 1 == len(after["sheets"]):
            old = before["sheets"][0]
        for name in _id_columns(sheet):
            if not old or name not in _id_columns(old):
                result.append(("number-ids", f"In {where} the column {name} holds numbers stored as numbers, "
                               "so leading zeros, hyphens and digits after the 15th are lost. Store that column as text."))
        if not old:
            continue
        if old.get("header") and sheet.get("header") and old["header"] != sheet["header"]:
            added = [h for h in sheet["header"] if h not in old["header"]]
            removed = [h for h in old["header"] if h not in sheet["header"]]
            change = "; ".join(filter(None, (added and "added " + ", ".join(added),
                                             removed and "removed " + ", ".join(removed)))) or "reordered"
            result.append(("columns", f"The columns of {where} changed ({change}). An upload template "
                           "accepts only its own columns in its own order."))
        if sheet["rows"] < old["rows"]:
            rows = f"{sheet['rows']} data row" + ("" if sheet["rows"] == 1 else "s")
            result.append(("rows", f"{where} has {rows}, {old['rows'] - sheet['rows']} fewer than before ({old['rows']})."))
        for name, column in old["columns"].items():
            now = sheet["columns"].get(name)
            if column["zeros"] and now is not None and not now["zeros"]:
                result.append(("zeros", f"In {where} the column {name} lost its leading zeros "
                               f"({column['zeros']} values such as 0123 before, none now)."))
    if before and before["formulas"] > after["formulas"]:
        result.append(("formulas", f"{label} has {after['formulas']} formulas, {before['formulas']} before: "
                       "the others became fixed values."))
    if before and before["kind"] == after["kind"] == "xlsx":
        result += _workbook_losses(label, after, before)
    return result


def _workbook_losses(label, after, before):
    """What a script that writes a new workbook from the data drops: the sheets it did not read, cell
    comments, charts and images, and the colors and number or date formats of the cells."""
    found = []
    lost = [s["name"] for s in before["sheets"] if s["name"] not in {t["name"] for t in after["sheets"]}]
    if lost and after["sheets"] and len(before["sheets"]) > 1:
        found.append(("sheets", f"{label} lost the sheets {', '.join(lost)}. Write the result into a copy of the "
                      "original workbook so the other sheets stay."))
    for key, words in (("comments", "cell comments"), ("drawings", "charts, shapes or images")):
        if before.get(key, 0) > after.get(key, 0):
            found.append((key, f"{label} has {after.get(key, 0)} {words}, {before[key]} before."))
    if before.get("styled", 0) >= 20 and after.get("styled", 0) * 2 < before["styled"]:
        found.append(("formats", f"{label} has formatting on {after.get('styled', 0)} cells, {before['styled']} "
                      "before: fill colors and number or date formats were dropped."))
    return found


def totals(after, before=None, limit=4):
    """Short sentences with row counts and amount totals, before and after when both exist."""
    lines = []
    earlier = {s["name"]: s for s in before["sheets"]} if before else {}
    for sheet in after["sheets"][:3]:
        old = earlier.get(sheet["name"]) or (before["sheets"][0] if before and len(before["sheets"]) == 1 else None)
        rows = f"{sheet['rows']} row{'' if sheet['rows'] == 1 else 's'}" + (
            f" (before {old['rows']})" if old and old["rows"] != sheet["rows"] else "")
        amounts = [(name, c) for name, c in sheet["columns"].items()
                   if AMOUNT_HEADER.search(name) and Decimal(c["total"])][:limit]
        parts = []
        for name, column in amounts:
            then = old["columns"].get(name) if old else None
            change = f" (before {_money(then['total'])})" if then and then["total"] != column["total"] else ""
            parts.append(f"{name} total {_money(column['total'])}{change}")
        name = "" if after["kind"] == "csv" else sheet["name"] + ": "   # a CSV's only sheet is the file
        lines.append(f"{name}{rows}" + ("; " + "; ".join(parts) if parts else ""))
    return lines


def _money(value):
    number = Decimal(value)
    return f"{number:,.2f}".rstrip("0").rstrip(".") if number % 1 else f"{number:,.0f}"
