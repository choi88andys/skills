"""Words the person reads: offers, confirmations, notices and the first-run welcome, in English or
Korean. A Korean speaker who cannot read an offer cannot answer it, so the language follows the
person: an explicit override, the reply language set in Claude Code, the Korean they have typed
here before, then the system locale. Text for Claude (hints, denial reasons) stays English."""
import json
import locale
import os
import re

import environment

HANGUL = re.compile(r"[가-힣]")
KANA = re.compile(r"[぀-ヿ]")
HAN = re.compile(r"[一-鿿]")
LATIN = re.compile(r"[A-Za-z]")

NAMES_KO = {
    "file-history": "바뀌기 전 파일 보관",
    "send-guard": "보내기 전 확인",
    "dangerous-command": "위험한 명령 막기",
    "personal-id": "주민등록번호 가리기",
    "spreadsheet-check": "엑셀과 CSV 점검",
    "reply-language": "한국어로 답하기",
    "plain-words": "쉬운 말로 설명하기",
    "answer-first": "답부터 말하기",
    "secret-before-push": "올리기 전 비밀 정보 검사",
    "protected-write": "주 브랜치 보호",
    "main-checkout": "주 작업 폴더 유지",
    "test-outcomes": "테스트 통과 확인",
    "instruction-change": "지시 파일 변경 알림",
    "compaction-checkpoint": "대화 줄이기 전 저장",
    "commit-review": "커밋 전 검토",
    "investigation": "원인부터 확인하기",
    "unbacked-claims": "근거 없는 답 기록",
    "subagent-questions": "도우미 질문 돌려받기",
    "subagent-readonly": "도우미 읽기 전용",
}
PLAIN_KO = {
    "file-history": "메시지를 보낼 때마다 이 폴더에서 바뀐 파일을 이 컴퓨터에 보관해요. "
                    "'되돌려 줘'라고 하면 Claude가 바꾸기 전으로 돌려 드려요.",
    "send-guard": "슬랙 메시지, 메일, 댓글, 일정 초대처럼 다른 사람이 받는 것은 '보내'라고 말할 때만 보내요. "
                  "그 전에는 초안을 먼저 보여 드려요.",
    "dangerous-command": "작업을 되살릴 수 없게 지우거나 파일을 컴퓨터 밖으로 보내는 명령을 실행 전에 막아요.",
    "personal-id": "Claude가 주민등록번호나 카드번호가 든 파일을 그대로 열지 않고, 번호를 가린 채 작업해요. "
                   "모든 경우를 막지는 못해요.",
    "spreadsheet-check": "Claude가 엑셀이나 CSV를 바꾸면 빠진 데이터, 사라진 앞자리 0, 엑셀에서 깨질 한글이 "
                         "없는지 바로 확인해요.",
    "reply-language": "Claude가 답과 문서를 한국어로 써요.",
    "plain-words": "Claude가 전문 용어와 명령어 없이 쉬운 말로 설명하고, 도움이 될 기능은 그때그때 알려 드려요.",
    "answer-first": "Claude가 답부터 한 문장으로 말하고, 자세한 내용은 그다음에 말해요.",
    "secret-before-push": "작업을 공유 서버에 올리기 전에 비밀번호나 키가 섞였는지 확인하고, 찾으면 올리지 않아요.",
    "protected-write": "Claude가 프로젝트의 주 브랜치(main, master, develop)를 직접 고치지 않아요.",
    "main-checkout": "다른 작업으로 바꿔도 주 프로젝트 폴더는 주 브랜치에 그대로 있어요.",
    "test-outcomes": "프로젝트를 바꾼 뒤에는 Claude가 테스트를 돌려 통과를 확인하고 나서 끝났다고 말해요.",
    "instruction-change": "대화 중에 지시 파일이 바뀌면 Claude에게 알려서 예전 규칙을 따르지 않게 해요.",
    "compaction-checkpoint": "긴 대화를 줄이기 전에 정한 것과 하신 말씀을 저장하고, 줄인 뒤 Claude에게 다시 알려요.",
    "commit-review": "Claude가 변경 내용을 기록(커밋)하기 전에 위험한 변경을 먼저 검토해요.",
    "investigation": "무언가 고장 나면 Claude가 원인부터 확인하고, 고친 뒤 처음 문제가 사라졌는지 봐요.",
    "unbacked-claims": "근거 없이 테스트가 통과했다거나 나중에 하겠다고 하는 답을 기록해요. "
                       "막아 달라고 하기 전에는 기록만 해요.",
    "subagent-questions": "Claude가 일을 나눠 맡긴 도우미는 결정이 필요하면 대신 정하지 않고 질문을 가져와요. "
                          "Claude Code에서만 돼요.",
    "subagent-readonly": "도우미는 저장, 게시, 전송을 하지 못하고, Claude가 결과를 읽은 뒤에 직접 해요. "
                         "Claude Code에서만 돼요.",
}
TERMS = {
    "en": " Claude uses it in about four of five sessions to compare, and turns it off by itself after "
          "four weeks without a clear improvement.",
    "ko": " 다섯 번 중 한 번은 꺼 두고 차이를 비교해요. 4주 동안 뚜렷한 차이가 없으면 알아서 꺼요.",
}
VERDICTS = {
    "en": {"better": "it helped, so it stays on", "worse": "it made things worse, so it is now off",
           "no effect": "no clear difference after the trial, so it is now off"},
    "ko": {"better": "도움이 돼서 계속 켜 둘게요", "worse": "오히려 나빠져서 껐어요",
           "no effect": "4주 동안 써 봤는데 뚜렷한 차이가 없어서 껐어요"},
}
# A reply made only of yes words: "네", "네, 켜 주세요", "예 좋아요", "ok". A task in the reply is not a yes.
AFFIRM = (r"(?:yes|y|ok|okay|sure|네+|넵|예|응+|ㅇㅇ|좋아요?|좋습니다|그래요?|켜\s*(?:줘|주세요|요)?|"
          r"부탁(?:해요?|합니다|드려요)|please)")
# "네?" and "응?" ask what was meant, so a question mark at the end is not a yes.
YES = re.compile(rf"^[^\w?？]*{AFFIRM}(?:[\s,.!~]+{AFFIRM})*[\s,.!~]*$", re.IGNORECASE)


def _claude_setting():
    try:
        value = json.loads((environment.claude_home() / "settings.json").read_text(encoding="utf-8")).get("language")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) else None


def _system_locale():
    if os.name == "nt":
        try:   # Git Bash may set LANG to English on a Korean Windows; the UI language is the truth
            import ctypes
            if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x12:
                return "ko"
        except (AttributeError, OSError):
            pass
    for key in ("LC_ALL", "LC_CTYPE", "LANG"):
        if os.environ.get(key):
            return os.environ[key]
    try:
        return locale.getlocale()[0] or ""   # Windows: ("Korean_Korea", "949")
    except ValueError:
        return ""


def language(db=None):
    """"ko" or "en" for what the person reads."""
    forced = os.environ.get("HARNESS_TRIALS_LANGUAGE", "").casefold()
    if forced in ("ko", "en"):
        return forced
    setting = (_claude_setting() or "").casefold()
    if setting:
        return "ko" if ("korean" in setting or "한국" in setting or setting.startswith("ko")) else "en"
    if db is not None:
        row = db.execute("SELECT value FROM metadata WHERE key='typed_language'").fetchone()
        if row:
            return "ko" if row[0] == "ko" else "en"
    return "ko" if _system_locale().casefold().startswith(("ko", "korean")) else "en"


def written(text):
    """The language a prompt is written in, judged by its letters: ko, ja, zh, or None."""
    letters = HANGUL.findall(text), KANA.findall(text), HAN.findall(text), LATIN.findall(text)
    hangul, kana, han, latin = (len(found) for found in letters)
    if hangul and hangul >= latin:
        return "ko"
    if kana and kana + han >= latin:
        return "ja"
    if han and han >= latin:
        return "zh"
    return None


def remember(db, prompt):
    """Keep the language the person types in, so a later offer can be read. Korean, once typed, stays:
    a Korean speaker pastes English error messages, and an English speaker rarely types Hangul."""
    typed = written(prompt)
    if typed in ("ko", "ja", "zh"):
        db.execute("INSERT OR REPLACE INTO metadata VALUES('typed_language', ?)", (typed,))
    elif typed is None and LATIN.search(prompt) and len(prompt) > 20:
        db.execute("INSERT OR IGNORE INTO metadata VALUES('typed_language', 'en')")


def name(piece, lang):
    return NAMES_KO.get(piece, piece) if lang == "ko" else piece


def offer(entry, lang, trial):
    if lang == "ko" and entry.id in PLAIN_KO:
        terms = TERMS["ko"] if trial else ""
        return f"이 폴더에서 '{NAMES_KO[entry.id]}' 기능을 켤까요? {PLAIN_KO[entry.id]}{terms} 네 또는 아니요로 답해 주세요."
    description = entry.plain or (entry.instruction if entry.kind == "check" else entry.check)
    return f"Turn on {entry.id} in this project? {description}{TERMS['en'] if trial else ''} Reply yes or no."


def bundle(pieces, lang):
    """One offer for several protections, one per line: a list in a sentence is read twice."""
    if lang == "ko":
        listed = "\n".join("- " + NAMES_KO[p] for p in pieces)
        return (f"이 폴더에는 버전 기록이 없어서 Claude가 바꾼 파일을 되돌릴 방법이 없어요. "
                f"아래 기본 설정 {len(pieces)}가지를 켤까요? 네 또는 아니요로 답해 주세요.\n{listed}")
    listed = "\n".join("- " + p for p in pieces)
    return (f"This folder has no version history, so a file Claude changed cannot be brought back. "
            f"Turn on the {len(pieces)} basic settings below? Reply yes or no.\n{listed}")


def welcome(lang, agent):
    if lang == "ko":
        back = ("결과가 이상하면 Esc를 두 번 눌러 되돌릴 수 있어요. " if agent == "claude"
                else "결과가 이상하면 '되돌려 줘'라고 말해 주세요. ")
        fresh = "/clear" if agent == "claude" else "/new"
        return (f"harness-trials가 준비됐어요. 한국어로 편하게 말하면 돼요. {back}"
                f"다른 일을 시작할 때 {fresh}를 입력하면 앞 대화가 섞이지 않아요.")
    back = "press Esc twice to go back" if agent == "claude" else "ask Codex to restore the files"
    fresh = "/clear" if agent == "claude" else "/new"
    return (f"harness-trials is ready. Talk in any language. If a result looks wrong, {back}; "
            f"type {fresh} before starting something unrelated so the earlier conversation does not mix in.")


def enabled(pieces, lang):
    if lang == "ko":
        if len(pieces) == 1:
            return f"'{NAMES_KO.get(pieces[0], pieces[0])}' 기능을 켰어요."
        return f"기본 설정 {len(pieces)}가지를 켰어요."
    return f"Enabled {', '.join(pieces)} in this project."


def choose_test(lang):
    if lang == "ko":
        return "테스트 확인을 켜려면 /harness-trials:review에서 테스트 명령을 골라 주세요."
    return "Choose a foreground test command with /harness-trials:review to enable test verification."


def verdict(piece, state, count, lang):
    if lang == "ko":
        if count > 1:
            return f"써 보던 기능 {count}개의 결과가 나왔어요. 결과는 /harness-trials:review에서 볼 수 있어요."
        return f"'{name(piece, lang)}': {VERDICTS['ko'][state]}. 결과는 /harness-trials:review에서 볼 수 있어요."
    single = f"{piece}: {VERDICTS['en'][state]}" if count == 1 else f"{count} trials finished"
    return single + ". View results with /harness-trials:review."
