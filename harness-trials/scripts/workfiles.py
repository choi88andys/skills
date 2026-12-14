"""What the result pieces read about work files and requests (the owner's review of basic pieces,
sections C to E, 2026-12-14): an office file another program holds open, who wrote a Word document,
how long a PDF is, and the words that mark a tax or law question, a cell color, a document to draft,
a check before sending or a change in place. Reads only; catalog.py counts and delivers.
"""
import re
import shutil
import zipfile
from pathlib import Path
from xml.etree import ElementTree

SHEETS = {".xlsx", ".xlsm", ".csv", ".tsv"}
OFFICE = SHEETS | {".xls", ".docx", ".doc", ".pptx", ".ppt"}
SCANS = {".pdf", ".png", ".jpg", ".jpeg", ".heic", ".webp", ".tif", ".tiff"}
LAW = re.compile(r"세법|세율|공제|감면|가산세|신고\s*기한|납부\s*기한|부가세|부가가치세|소득세|법인세|원천\s*징수|"
                 r"종합\s*소득|양도\s*소득|상속세|증여세|시행령|시행\s*규칙|조문|예규|판례|국세청|홈택스|"
                 r"\b(?:tax\s+(?:law|code|rule|rate|deduction|credit|deadline)s?|statutes?|case\s+law)\b", re.IGNORECASE)
COLOR = re.compile(r"노란|노랑|빨간|빨강|초록|파란|파랑|주황|분홍|색칠|칠한|칠해|형광|색깔|"
                   r"\b(?:highlight(?:ed|s)?|yellow|red|green|colou?red)\b", re.IGNORECASE)
DOCUMENT = re.compile(r"(?:문서|보고서|메일|공지|안내문|회의록|요약본|제안서|기획서|보도\s*자료|초안|"
                      r"\b(?:email|memo|announcement|report|draft|minutes)\b)"
                      r"[^\n]{0,30}?(?:써|작성|만들어|정리해|다듬|\b(?:write|draft|prepare)\b)", re.IGNORECASE)
SEND_CHECK = re.compile(r"보내기\s*전에?\s*(?:한\s*번\s*)?(?:봐|검토|확인|읽어)|보내도\s*(?:될까|돼|되나|괜찮)|"
                        r"\b(?:review|check|read)\s+(?:this|it)\s+before\s+(?:i\s+)?send", re.IGNORECASE)
OVERWRITE = re.compile(r"덮어\s*(?:써|쓰|씌)|원본(?:을|에)\s*(?:바로|직접|그대로)?\s*(?:고쳐|수정|바꿔)|"
                       r"(?:그|이)\s*파일(?:을|에)\s*(?:바로|직접)\s*(?:고쳐|수정|바꿔)|\b(?:overwrite|in place)\b",
                       re.IGNORECASE)
WRITES_SHEET = re.compile(r"to_excel|to_csv|\.save\(|openpyxl|xlsxwriter|csv\.writer", re.IGNORECASE)
FLOAT_MONEY = re.compile(r"\bround\(|\bfloat\(")
PARTIAL = "PARTIAL view"
CORE = {"dc": "http://purl.org/dc/elements/1.1/",
        "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"}
PAGES = re.compile(rb"/Type\s*/Pages\b[^>]{0,200}?/Count\s+(\d+)")
PAGE = re.compile(rb"/Type\s*/Page(?![A-Za-z])")
LONG_PDF = 10
# A page count reads the start and the end of a PDF, where its page tree usually sits, not all of it.
PDF_HEAD = 16 * 1024 * 1024
PDF_TAIL = 4 * 1024 * 1024


def held_open(path):
    """The lock file an office program keeps beside a file it has open, or None: Excel's and Word's
    "~$" + name (Word drops the first two letters of a longer name), LibreOffice's ".~lock.name#"."""
    path = Path(path)
    for name in ("~$" + path.name, "~$" + path.name[2:], ".~lock." + path.name + "#"):
        candidate = path.with_name(name)
        if len(name) > 2 and candidate != path and candidate.exists():
            return candidate
    return None


def docx_people(path):
    """(author, last editor) from a Word document's properties, each None when unknown."""
    try:
        with zipfile.ZipFile(path) as archive:
            root = ElementTree.fromstring(archive.read("docProps/core.xml"))
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError):
        return None, None
    return (root.findtext("dc:creator", namespaces=CORE) or None,
            root.findtext("cp:lastModifiedBy", namespaces=CORE) or None)


def pdf_pages(path):
    """A PDF's page count, best effort: the page tree's /Count, else the page objects in plain view;
    None when a compressed file hides both."""
    try:
        with open(path, "rb") as stream:
            data = stream.read(PDF_HEAD)
            size = stream.seek(0, 2)
            if size > PDF_HEAD:
                stream.seek(max(PDF_HEAD, size - PDF_TAIL))
                data += stream.read(PDF_TAIL)
    except OSError:
        return None
    counts = [int(n) for n in PAGES.findall(data)]
    if counts:
        return max(counts)
    pages = len(PAGE.findall(data))
    return pages or None


def long_pdf(files):
    """Whether one of these PDFs is longer than LONG_PDF pages."""
    return any((pdf_pages(path) or 0) > LONG_PDF for path in files if Path(path).suffix.lower() == ".pdf")


def pdftoppm_missing():
    return shutil.which("pdftoppm") is None


def renamed(path, today):
    """Where a result goes instead of over the original: NAME_수정_YYYYMMDD.ext beside it."""
    path = Path(path)
    return path.with_name(f"{path.stem}_수정_{today}{path.suffix}")
