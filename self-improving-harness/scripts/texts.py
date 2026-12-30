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
    "repeated-commands": "되풀이되는 명령을 스크립트로",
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
    "about-me": "하는 일 알려 두기",
    "restate-goal": "이해한 내용 먼저 말하기",
    "samples-first": "몇 건 먼저 해 보기",
    "brief-first": "쓰기 전에 먼저 묻기",
    "work-folder": "작업 폴더에서 시작하기",
    "fresh-start": "새 대화로 넘어갈 때 알려 주기",
    "wait-alerts": "기다릴 때 알림 받기",
    "autonomy": "멈추지 않고 일하기",
    "routines": "매달 하는 일을 루틴으로",
    "standing-rules": "반복하는 지시를 파일에 적기",
    "change-receipt": "바꾼 곳을 영수증처럼 말하기",
    "cite-law": "세법 답에 출처와 기준일 붙이기",
    "scan-totals": "스캔 숫자는 합계와 맞춰 보기",
    "excel-open": "열린 파일에 쓰지 않기",
    "keep-originals": "원본 지키기",
    "whole-file": "큰 파일은 전체로 계산하기",
    "color-meaning": "색의 뜻은 column으로 남기기",
    "money-rounding": "금액은 반올림 규칙대로",
    "pdf-tools": "긴 PDF 읽을 준비",
    "reader-first": "읽을 사람부터 밝히기",
    "fill-gaps": "자료에 없는 내용은 지어내지 않기",
    "fresh-eyes": "보내기 전에 새 눈으로 읽기",
}
PLAIN_KO = {
    "file-history": "메시지를 보낼 때마다 이 폴더에서 바뀐 파일을 이 컴퓨터에 보관해요. "
                    "'되돌려 줘'라고 하면 Claude가 바꾸기 전으로 돌려 드려요.",
    "send-guard": "슬랙 메시지, 메일, 댓글, 일정 초대처럼 다른 사람이 받는 것은 '보내'라고 말할 때만 보내요. "
                  "그 전에는 초안을 먼저 보여 드려요.",
    "dangerous-command": "작업을 되살릴 수 없게 지우거나 파일을 컴퓨터 밖으로 보내는 명령을 실행 전에 막아요.",
    "repeated-commands": "Claude가 같은 긴 명령을 다른 대화에서 또 쓰면 이 폴더에 스크립트 파일로 저장해요. "
                         "그다음부터는 그 파일을 실행해서, 같은 일이 매번 같은 방식으로 돌아가요.",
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
    "about-me": "어떤 일을 하는지, 어떤 프로그램과 단위를 쓰는지 Claude가 짧게 물어요. "
                "답은 모든 대화에서 읽는 파일에 적어 둬요. 다음부터는 다시 말하지 않아도 거기에 맞춰 답해요.",
    "restate-goal": "짧은 요청을 받으면 Claude가 목표와 끝난 모습, 그대로 둘 것을 한 줄로 먼저 말해요. "
                    "그리고 기다리지 않고 바로 시작해요.",
    "samples-first": "여러 파일이나 row를 한꺼번에 바꿀 때 Claude가 2~3건을 먼저 바꿔 확인해요. "
                     "결과를 보여 드린 뒤 나머지를 계속해요. 이상하면 거기서 멈춰요.",
    "brief-first": "참고 파일 없이 기획서나 PRD를 써 달라고 하면 Claude가 먼저 객관식 질문을 몇 개 해요. "
                   "답은 BRIEF.md에 모아 둬요. 그다음 새 대화에서 그 파일을 보고 써요.",
    "work-folder": "홈 폴더나 바탕화면에서 대화를 시작하면 작업 폴더를 만들자고 한 줄로 알려 드려요. "
                   "작업 폴더에서 시작하면 폴더를 믿어도 되는지 다시 묻지 않아요.",
    "fresh-start": "같은 정정이 계속 통하지 않거나 긴 대화에서 다른 일을 시키면 Claude가 새 대화를 권해요. "
                   "이전 대화는 /resume으로 다시 열 수 있어요.",
    "wait-alerts": "Claude가 확인을 기다리거나 답을 마치면 컴퓨터 알림을 보내 드려요. 그동안 다른 프로그램을 써도 돼요.",
    "autonomy": "Claude가 단계마다 허락을 구하지 않고 일을 이어 가요. 다만 파일을 되살릴 수 없게 지우거나, 시키지 "
                "않았는데 무언가를 보내려고 하면 그 자리에서 멈춰요. 바뀌기 전 파일도 대부분 30일 동안 보관해서, '되돌려 줘'라고 "
                "하면 돌려 드려요.",
    "routines": "'루틴으로 저장해 줘'라고 하면 이번 일의 순서를 파일로 적어 둬요. "
                "다음 달에 그 이름으로 부르면 같은 순서로 해요.",
    "standing-rules": "여러 대화에서 같은 지시를 하면 Claude가 지시 파일에 한 줄로 적어 두자고 해요. "
                      "그다음부터는 다시 말하지 않아도 돼요.",
    "change-receipt": "Claude가 파일을 바꾸면 어느 파일의 어디를 어떻게 바꿨는지 영수증처럼 말해요.",
    "cite-law": "세법, 공제, 신고 기한을 물으면 Claude가 규칙마다 출처와 기준일을 붙여요. "
                "확인하지 못한 것은 확인하지 않았다고 말해요.",
    "scan-totals": "스캔이나 사진에서 숫자를 옮기면 Claude가 문서에 찍힌 합계와 맞춰 봐요. "
                   "직접 확인할 값은 목록으로 보여 드려요.",
    "excel-open": "엑셀이나 워드에서 열어 둔 파일에는 쓰지 않고, 먼저 닫아 달라고 해요.",
    "keep-originals": "받은 스프레드시트는 그대로 두고, 결과는 날짜를 붙인 새 파일에 저장해요. "
                      "다른 사람의 워드 파일은 변경 내용 추적으로 고쳐요.",
    "whole-file": "파일이 너무 커서 한 번에 다 읽지 못하면, Claude가 일부만 보고 계산하지 않고 전체로 계산해요.",
    "color-meaning": "색칠한 cell을 말하면 Claude가 파일에서 그 cell을 찾아요. 색의 뜻을 적어 둘 column도 제안해요.",
    "money-rounding": "금액을 계산할 때 정해 둔 반올림 규칙을 써요. 그래서 합계가 회계 프로그램과 원 단위까지 맞아요.",
    "pdf-tools": "긴 PDF를 나눠 읽는 데 필요한 프로그램이 없으면, 무엇을 설치할지 알려 드려요.",
    "reader-first": "문서를 쓰기 전에 Claude가 누가 읽을지, 무엇에 쓸지, 얼마나 길게 쓸지 한 줄로 먼저 말해요.",
    "fill-gaps": "파일을 주고 문서를 부탁하면, Claude가 파일에 없는 숫자나 날짜, 이름을 지어내지 않게 해요. "
                 "그런 곳에는 [확인 필요]라고 적고, 대답 끝에 모아서 알려 드려요. 표시가 없는 곳도 보내기 전에 한 번 확인해 주세요.",
    "fresh-eyes": "보내기 전에 새로 읽는 사람이 한 번 훑어보고, 헷갈리거나 오해할 부분만 알려 드려요.",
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
# The other answers to an offer, each a reply made only of its words. "never" stops the offers; "later"
# and a bare "no" bring the offer back after a wait (catalog.LATER).
NO_WORDS = r"(?:아니(?:요|오)?|아뇨|싫어요?|ㄴㄴ|no|nope)"
LATER_WORDS = (r"(?:나중에|다음에|이따가?|later|not now|ask (?:me )?later)"
               r"(?:\s*(?:요|해\s*(?:줘|주세요)|(?:다시\s*)?물어\s*(?:봐|줘|주세요)(?:\s*요)?))?")
NEVER_WORDS = (r"(?:다시\s*묻지\s*(?:마(?:세요|요)?|말아\s*(?:줘|주세요)|않아도\s*돼요?)|그만\s*물어(?:\s*(?:봐|요))?|"
               r"그만(?:\s*요)?|필요\s*없어요?|never|don'?t ask(?: again)?|stop asking)")
NEVER = re.compile(rf"^[^\w?？]*(?:{NO_WORDS}[\s,.!~]+)?{NEVER_WORDS}[\s,.!~]*$", re.IGNORECASE)
LATER = re.compile(rf"^[^\w?？]*(?:{NO_WORDS}[\s,.!~]+)?{LATER_WORDS}[\s,.!~]*$", re.IGNORECASE)
NO = re.compile(rf"^[^\w?？]*{NO_WORDS}[\s,.!~]*$", re.IGNORECASE)
# How long "later" waits, by how many times the offer was put off: catalog.LATER in words.
WAITS = {"en": ("2 hours", "a day", "a week", "4 weeks"), "ko": ("2시간", "하루", "1주일", "4주")}
# What an offer rests on: what the plugin counted here ({n} times), or a fact about the folder.
SEEN = {
    "test-requests": ("Requests here to run or check tests: {n}.", "여기서 테스트 실행이나 확인을 {n}번 요청하셨어요."),
    "evidence-requests": ("Requests here to check or show evidence: {n}.", "여기서 근거 확인을 {n}번 요청하셨어요."),
    "instruction-edits": ("Edits to instruction files here: {n}.", "여기서 지시 파일을 {n}번 수정했어요."),
    "repeated-commands": ("Long commands repeated in 3 or more conversations here: {n}.",
                          "이 폴더의 대화 3개 이상에서 같은 긴 명령을 다시 쓴 것이 {n}가지 있어요."),
    "debugging": ("You asked to fix something broken {n} times.", "고장 난 것을 고쳐 달라는 요청이 {n}번 있었어요."),
    "commit": ("You asked for a commit {n} times.", "커밋해 달라는 요청이 {n}번 있었어요."),
    "subagents": ("Claude handed work to a helper {n} times.", "Claude가 도우미에게 일을 {n}번 맡겼어요."),
    "compact": ("A long conversation was shortened {n} times.", "긴 대화를 {n}번 줄였어요."),
    "broken-glyphs": ("You said characters looked broken {n} times.", "글자가 깨져 보인다는 말씀이 {n}번 있었어요."),
    "sheet-edits": ("Spreadsheet edits here: {n}.", "이 폴더에서 스프레드시트를 {n}번 수정했어요."),
    "reasks": ("Recent conversations had {n} requests for another explanation.",
               "최근 대화에서 다시 설명해 달라는 요청이 {n}번 있었어요."),
    "corrections": ("Short edit requests or corrections such as \"no, that's not it\" came up here {n} times.",
                    "이 폴더에서 짧은 수정 요청이나 '아니 그게 아니라' 같은 정정이 {n}번 있었어요."),
    "bulk": ("Changes to many files or rows at once came up here {n} times.",
             "이 폴더에서 여러 파일이나 row를 한꺼번에 바꾸는 일이 {n}번 있었어요."),
    "drafting": ("You asked for a plan or PRD without a reference file {n} times.",
                 "참고 파일 없이 기획서나 PRD를 써 달라는 요청이 {n}번 있었어요."),
    "repeat-corrections": ("Conversations here with two corrections in a row: {n}.",
                           "이 폴더에서 정정이 연달아 두 번 나온 대화가 {n}번 있었어요."),
    "long-sessions": ("Conversations here that went past 20 messages: {n}.", "이 폴더에서 메시지가 20번을 넘은 대화가 {n}번 있었어요."),
    "slow-replies": ("Answers you gave more than 3 minutes after a reply: {n}.",
                     "답변을 받고 3분 넘게 지나서 답한 일이 {n}번 있었어요."),
    "period-steps": ("Conversations here with a multi-step request naming a month or a period: {n}.",
                     "이 폴더에서 월이나 기간을 넣은 여러 단계 요청이 {n}개 대화에서 있었어요."),
    "repeated-rules": ("The same standing instruction came up in 3 or more conversations here: {n}.",
                       "이 폴더의 대화 3개 이상에서 같은 지시를 다시 한 것이 {n}가지 있어요."),
    "unnamed-changes": ("Replies here that changed files without naming where: {n}.",
                        "이 폴더에서 파일을 바꾸고도 어디를 바꿨는지 말하지 않은 답이 {n}번 있었어요."),
    "law-questions": ("Requests here about tax or law: {n}.", "이 폴더에서 세법이나 법을 묻는 요청이 {n}번 있었어요."),
    "scan-reads": ("PDFs or images Claude read here: {n}.", "이 폴더에서 Claude가 PDF나 사진을 읽은 일이 {n}번 있었어요."),
    "open-files": ("Writes here to a file open in another program: {n}.",
                   "이 폴더에서 다른 프로그램에 열린 파일에 쓰려 한 일이 {n}번 있었어요."),
    "original-writes": ("Writes here over a file that was here before the conversation: {n}.",
                        "이 폴더에서 대화 전부터 있던 파일 위에 쓰려 한 일이 {n}번 있었어요."),
    "partial-reads": ("Files here read only in part: {n}.", "이 폴더에서 파일을 일부만 읽은 일이 {n}번 있었어요."),
    "color-requests": ("Spreadsheet requests here about cell colors: {n}.",
                       "이 폴더에서 cell 색을 말한 스프레드시트 요청이 {n}번 있었어요."),
    "float-money": ("Scripts here that wrote a spreadsheet with round() or float(): {n}.",
                    "이 폴더에서 반올림 규칙 없이 금액을 계산해 파일에 쓴 스크립트가 {n}번 있었어요."),
    "long-pdfs": ("PDFs here over 10 pages without a tool to split them: {n}.",
                  "이 폴더에 아직 나눠 읽지 못하는 10쪽 넘는 PDF가 {n}개 있어요."),
    "doc-requests": ("Requests here to draft a document: {n}.", "이 폴더에서 문서를 써 달라는 요청이 {n}번 있었어요."),
    "permission-waits": ("In the last 7 days Claude stopped {n} times to wait for your permission.",
                         "지난 7일 동안 Claude가 허락을 기다리며 멈춘 일이 {n}번 있었어요."),
    "source-drafts": ("Requests here to write a document from files you named: {n}. This works on such requests.",
                      "이 폴더에서 파일을 주고 문서를 써 달라고 한 일이 {n}번 있었어요. 이 기능은 그럴 때 작동해요."),
    "send-checks": ("Checks before sending, asked for or held here: {n}.",
                    "이 폴더에서 보내기 전에 확인하거나 보내기를 멈춘 일이 {n}번 있었어요."),
}
FACTS = {
    "safety-setup": ("This is a preventive setup option. No risky command needs to have occurred.",
                     "처음 설정할 때 안내하는 예방 기능이에요. 위험한 명령을 발견했다는 뜻은 아니에요."),
    "git": ("This folder keeps its history in Git.", "이 폴더는 Git으로 기록을 관리해요."),
    "nogit": ("This folder has no version history such as Git.", "이 폴더에는 Git 같은 버전 기록이 없어요."),
    "about-me": ("No work profile was found in the instructions loaded for every conversation.",
                 "모든 대화에서 읽는 지시 파일에서 업무 소개를 찾지 못했어요."),
    "non-developer": ("You said you do not write code.", "코드를 쓰지 않는다고 하셨어요."),
    "loose-folder": ("This conversation started outside a work folder, such as the home folder or the Desktop.",
                     "이번 대화를 작업 폴더가 아닌 곳(홈 폴더나 바탕화면 같은)에서 시작했어요."),
}
RULE_SEEN = ("{n} places in the instruction files do not follow it.", "지시 파일에서 이 규칙에 맞지 않는 곳이 {n}곳 있어요.")
LANGUAGE_NAMES = {"ko": ("Korean", "한국어"), "ja": ("Japanese", "일본어"), "zh": ("Chinese", "중국어")}
# Why a piece helps, where a source or a measurement says so; a piece without one shows what was seen only.
REASONS = {
    "file-history": ("Claude Code's rewind does not restore files that commands changed (Anthropic docs).",
                     "Claude Code의 되돌리기는 명령으로 바뀐 파일을 돌려놓지 못해요(Anthropic 문서)."),
    "send-guard": ("People approve 93% of permission prompts, so a prompt alone rarely stops a wrong send (Anthropic).",
                   "사람들은 권한 확인 창의 93%를 그냥 허용해서, 확인 창만으로는 잘못 보내는 일을 막기 어려워요(Anthropic)."),
    "repeated-commands": ("A command joined with pipes or && runs without asking only when every part of it is "
                          "allowed, while one script approved once stays approved in that project (Claude Code docs).",
                          "파이프나 &&로 이은 명령은 모든 부분이 허용돼야 묻지 않고 돌아가요. "
                          "스크립트는 한 번 허용하면 그 폴더에서 계속 허용돼요(Claude Code 문서)."),
    "spreadsheet-check": ("Excel keeps only 15 digits of a number and drops leading zeros (Microsoft docs).",
                          "엑셀은 숫자를 15자리까지만 저장하고, 앞자리 0을 지워요(Microsoft 문서)."),
    "reply-language": ("", "Claude는 한국어로 일해도 영어로 일할 때 성능의 97% 이상을 내요(Anthropic 문서)."),
    "subagent-questions": ("On a task with two conflicting values, two of three helpers guessed without it, and all "
                           "three brought the question back with it (this plugin's test).",
                           "값이 서로 다른 과제를 줬을 때, 이 문장이 없으면 도우미 3번 중 2번이 값을 짐작했어요. "
                           "문장을 넣으니 3번 모두 질문을 가져왔어요(이 플러그인의 테스트)."),
    "about-me": ("Anthropic's designers told Claude they had little coding experience and needed detailed "
                 "explanations, and say its answers got much better (Anthropic).",
                 "Anthropic의 디자이너들은 코딩 경험이 적다고 Claude에게 적어 두자 답이 훨씬 좋아졌다고 해요(Anthropic)."),
    "restate-goal": ("Saying what done looks like up front usually saves a round of corrections (Claude Code docs).",
                     "끝난 모습을 먼저 말해 두면 고쳐 달라는 말이 보통 한 번 줄어요(Claude Code 문서)."),
    "samples-first": ("For a large change, try it on a few files first, fix what goes wrong, then run the rest "
                      "(Claude Code docs).",
                      "많이 바꿀 때는 몇 개에 먼저 해 보고 고친 뒤에 나머지를 하라고 해요(Claude Code 문서)."),
    "brief-first": ("Have it challenge your assumptions and make a fuzzy idea concrete before it writes (OpenAI docs).",
                    "쓰기 전에 가정을 따져 묻고, 막연한 생각을 구체적으로 만들라고 해요(OpenAI 문서)."),
    "work-folder": ("Started in the home folder, Claude Code keeps your trust answer for that conversation only "
                    "(Claude Code docs).",
                    "홈 폴더에서 시작하면 Claude Code가 믿어도 된다는 답을 그 대화에서만 기억해요(Claude Code 문서)."),
    "fresh-start": ("A third correction mostly adds to a conversation that already holds two failed attempts "
                    "(Claude Code docs).",
                    "세 번째 정정은 실패한 두 시도가 든 대화에 더해질 뿐이라고 해요(Claude Code 문서)."),
    "wait-alerts": ("Claude Code shows desktop notifications by itself only in Ghostty, Kitty and iTerm2 (Claude Code docs).",
                    "Claude Code는 Ghostty, Kitty, iTerm2에서만 스스로 알림을 띄워요(Claude Code 문서)."),
    "routines": ("Anthropic's finance team ran data work from plain text step files, and Claude asked for inputs "
                 "such as dates (Anthropic).",
                 "Anthropic 재무팀은 작업 순서를 글 파일로 적어 맡겼고, 날짜 같은 입력은 Claude가 물었어요(Anthropic)."),
    "standing-rules": ("Claude Code's guide says to write a rule down when you type the correction you typed last "
                       "session (Claude Code docs).",
                       "지난 대화에서 한 정정을 또 하고 있다면 지시 파일에 적을 때라고 해요(Claude Code 문서)."),
    "change-receipt": ("Claude respects scope when scope is stated, and a diff shows what changed (Claude Code docs).",
                       "바꾼 내용을 보여 달라고 하면 Claude가 범위를 지킨다고 해요(Claude Code 문서)."),
    "cite-law": ("Making Claude cite a source for each claim makes its answer checkable (Anthropic docs).",
                 "주장마다 출처를 달게 하면 답을 확인할 수 있다고 해요(Anthropic 문서)."),
    "scan-totals": ("Anthropic advises human oversight when reading images needs perfect precision (Anthropic docs).",
                    "숫자를 정확히 읽어야 하는 이미지 작업은 사람이 확인하라고 해요(Anthropic 문서)."),
    "excel-open": ("Excel keeps a lock file beside a file it has open (Microsoft docs).",
                   "엑셀은 연 파일 옆에 잠금 파일을 만들어요(Microsoft 문서)."),
    "keep-originals": ("Keeping raw files untouched lets you rerun the work from the start (PLOS Computational Biology).",
                       "원본 자료를 그대로 둬야 처음부터 다시 할 수 있다고 해요(PLOS Computational Biology)."),
    "whole-file": ("Over the size limit, Claude gets only the first page of a file with a PARTIAL view notice "
                   "(Claude Code docs).",
                   "파일이 크면 Claude는 앞부분만 받고, 일부만 읽었다는 표시가 붙어요(Claude Code 문서)."),
    "color-meaning": ("A color carries no meaning another program can read; a column with an indicator does "
                      "(Karl Broman, data organization).",
                      "색은 다른 프로그램이 읽지 못해서, 뜻을 담은 column을 따로 두라고 해요(Karl Broman)."),
    "money-rounding": ("Python's decimal is preferred in accounting, which needs exact equality (Python docs).",
                       "회계처럼 정확히 맞아야 하는 계산에는 decimal을 쓰라고 해요(Python 문서)."),
    "pdf-tools": ("Claude Code reads a PDF over 10 pages in parts, and that needs pdftoppm (Claude Code docs).",
                  "10쪽 넘는 PDF는 나눠 읽는데, 그러려면 pdftoppm이 있어야 해요(Claude Code 문서)."),
    "reader-first": ("Saying how you will use the result helps choose its length, detail and order (OpenAI docs).",
                     "결과를 어디에 쓸지 밝히면 길이와 순서를 맞추기 쉽다고 해요(OpenAI 문서)."),
    "autonomy": ("Anthropic, which makes Claude, says people approve 93% of permission requests; a request that is "
                 "nearly always approved filters out few mistakes.",
                 "Claude를 만든 Anthropic에 따르면, 사람들은 허락 요청의 93%를 그냥 허용한다고 해요. "
                 "사람들이 거의 다 허용하니, 허락 요청으로는 Claude의 실수를 걸러 내기 어려워요."),
    "fill-gaps": ("Anthropic, which makes Claude, says that keeping Claude to the material it was given reduces "
                  "made-up content.",
                  "Claude를 만든 Anthropic은, 준 자료만 참고하게 하면 지어낸 내용이 줄어든다고 해요."),
    "fresh-eyes": ("A second session is the easiest independent reviewer you can get (Claude Code docs).",
                   "새 대화가 가장 쉽게 얻는 독립된 검토자라고 해요(Claude Code 문서)."),
}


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


def shown_language(piece, lang):
    """The language an offer for this piece is written in: Korean only where the piece has Korean words."""
    return "ko" if lang == "ko" and piece in PLAIN_KO else "en"


def reply_kind(prompt):
    """How a prompt answers an offer: "yes", "never", "later", "no", or None for a prompt about something else."""
    text = prompt.strip()
    for kind, pattern in (("yes", YES), ("never", NEVER), ("later", LATER), ("no", NO)):
        if pattern.match(text):
            return kind
    return None


def named_reply_kind(prompt, piece):
    """A decision addressed to a specific offered feature. Only a full, explicit yes can enable it."""
    for label in {piece, name(piece, "ko")}:
        words = r"\s*".join(re.escape(word) for word in label.split())
        match = re.match(rf"^[`'\"]?{words}[`'\"]?(?:\s+기능)?(?:\s+|\s*[:,]\s*)(.+)$",
                         prompt.strip(), re.I | re.S)
        if not match:
            continue
        answer = match[1]
        kind = reply_kind(answer)
        if kind:
            return kind
        first_sentence = re.split(r"[.!\n]", answer, maxsplit=1)[0]
        kind = reply_kind(first_sentence)
        if kind in ("never", "later", "no"):
            return kind
    return None


def _actor(text, agent):
    """Localize the actor only in feature copy, keeping product names and source attributions intact."""
    return re.sub(r"Claude(?! Code)", "Codex", text) if agent == "codex" else text


def observation(signal, count, lang, typed=None, rule=False):
    """What was seen that the offer rests on, in one sentence, or "" when nothing was."""
    i = 1 if lang == "ko" else 0
    if rule:
        return RULE_SEEN[i].format(n=count) if count else ""
    if signal == "other-language":
        if typed in LANGUAGE_NAMES:
            return (f"You write in {LANGUAGE_NAMES[typed][0]}.", f"{LANGUAGE_NAMES[typed][1]}로 쓰고 계세요.")[i]
        return ("This computer's language is Korean.", "이 컴퓨터의 언어가 한국어예요.")[i]
    if count and signal in SEEN:
        return SEEN[signal][i].format(n=count)
    return FACTS[signal][i] if signal in FACTS else ""


def reason(piece, lang):
    pair = REASONS.get(piece)
    return pair[1 if lang == "ko" else 0] if pair else ""


def offer(entry, lang, trial, evidence="", step=0, folder="", agent="claude"):
    """An offer: what changes for the person, what it rests on, and the three answers to it. A piece
    asked once for the computer says so; in Korean, one for a folder names it, since a person new to
    the terminal rarely knows which folder it is in (first-reader test, 2026-12-14)."""
    if lang == "ko" and entry.id in PLAIN_KO:
        terms = TERMS["ko"] if trial else ""
        why = f"\n근거: {evidence}" if evidence else ""
        where = "이 컴퓨터에서" if entry.everywhere else (f"이 폴더({folder})에서" if folder else "이 폴더에서")
        return (f"{where} '{NAMES_KO[entry.id]}' 기능을 켤까요? {_actor(PLAIN_KO[entry.id], agent)}{terms}{why}\n"
                f"'네'라고 하면 켜요. '나중에'라고 하면 {WAITS['ko'][step]} 뒤에 다시 물어볼게요. "
                "이 제안을 다시 받지 않으려면 '다시 묻지 마세요'라고 답해 주세요. "
                "다른 일을 하다가 답하려면 기능 이름도 함께 적어 주세요.")
    description = entry.plain or (entry.instruction if entry.kind == "check" else entry.check)
    why = f"\nWhy: {evidence}" if evidence else ""
    where = "on this computer" if entry.everywhere else "in this project"
    return (f"Turn on {entry.id} {where}? {_actor(description, agent)}{TERMS['en'] if trial else ''}{why}\n"
            f"Reply yes to turn it on, later to be asked again in {WAITS['en'][step]}, or never to stop asking. "
            "If you do other work first, include the feature name in your reply.")


def _quoted(pieces, lang):
    return ", ".join(f"'{name(p, lang)}'" for p in pieces)


def later(pieces, step, lang):
    if lang == "ko":
        return (f"{_quoted(pieces, lang)} 기능은 {WAITS['ko'][step]} 뒤에 다시 물어볼게요. "
                "그때 이 제안을 다시 받지 않으려면 '다시 묻지 마세요'라고 답해 주세요.")
    return f"{', '.join(pieces)} will be offered again in {WAITS['en'][step]}. Reply never then to stop the offers."


def never(pieces, lang):
    if lang == "ko":
        return (f"{_quoted(pieces, lang)} 기능은 다시 묻지 않을게요. "
                "켜고 싶으면 /self-improving-harness:review에서 켜 달라고 말해 주세요.")
    return f"{', '.join(pieces)} will not be offered again. To turn it on, ask for it in /self-improving-harness:review."


def welcome(lang, agent):
    if lang == "ko":
        back = ("결과가 이상하면 Esc를 두 번 눌러 되돌릴 수 있어요. " if agent == "claude"
                else "결과가 이상하면 '되돌려 줘'라고 말해 주세요. ")
        fresh = "/clear" if agent == "claude" else "/new"
        return (f"self-improving-harness가 준비됐어요. 한국어로 편하게 말하면 돼요. {back}"
                f"다른 일을 시작할 때 {fresh}를 입력하면 앞 대화가 섞이지 않아요.")
    back = "press Esc twice to go back" if agent == "claude" else "ask Codex to restore the files"
    fresh = "/clear" if agent == "claude" else "/new"
    return (f"self-improving-harness is ready. Talk in any language. If a result looks wrong, {back}; "
            f"type {fresh} before starting something unrelated so the earlier conversation does not mix in.")


def agent_name(agent):
    return "Codex" if agent == "codex" else "Claude Code"


ALERTS = {
    "permission": ("Claude is waiting for your approval.", "Claude가 확인을 기다려요."),
    "finished": ("Claude finished and is waiting for you.", "Claude가 답을 마쳤어요."),
    "paused": ("Claude paused; it carries on when the background work is done.",
               "백그라운드 작업이 끝나면 Claude가 이어서 해요."),
}


def alert(moment, lang):
    return ALERTS[moment][1 if lang == "ko" else 0]


def pdf_tools(lang):
    """pdf-tools' line at a session start in a folder with a long PDF and no pdftoppm."""
    if lang == "ko":
        return ("이 폴더에 10쪽이 넘는 PDF가 있는데, 나눠 읽는 데 필요한 pdftoppm이 없어요. "
                "설치해 달라고 하면 Claude가 도와 드려요.")
    return ("This folder has a PDF over 10 pages, and pdftoppm, which reading it in parts needs, is missing. Ask "
            "Claude to install it.")


def work_folder(lang, agent):
    """work-folder's line at a session start outside a work folder."""
    who = agent_name(agent)
    if lang == "ko":
        return (f"작업 폴더가 아닌 곳에서 시작했어요. 일마다 폴더를 만들어 그 안에서 {who}를 시작하면 "
                "폴더를 믿어도 되는지 다시 묻지 않아요. 폴더를 만들어 달라고 하면 도와 드려요.")
    return (f"This conversation started outside a work folder. Start {who} in a folder made for the job and it stops "
            "asking whether to trust the folder. Ask and Claude makes one for you.")


def enabled(pieces, lang):
    if lang == "ko":
        return f"{_quoted(pieces, lang)} 기능을 켰어요."
    return f"Enabled {', '.join(pieces)} in this project."


def choose_test(lang):
    if lang == "ko":
        return "테스트 확인을 켜려면 /self-improving-harness:review에서 테스트 명령을 골라 주세요."
    return "Choose a foreground test command with /self-improving-harness:review to enable test verification."


def verdict(piece, state, count, lang):
    if lang == "ko":
        if count > 1:
            return f"써 보던 기능 {count}개의 결과가 나왔어요. 결과는 /self-improving-harness:review에서 볼 수 있어요."
        return f"'{name(piece, lang)}': {VERDICTS['ko'][state]}. 결과는 /self-improving-harness:review에서 볼 수 있어요."
    single = f"{piece}: {VERDICTS['en'][state]}" if count == 1 else f"{count} trials finished"
    return single + ". View results with /self-improving-harness:review."


def project_options(rows, lang):
    """The person can pick a subset by number without typing folder names or granting future access."""
    ko = lang == "ko"
    lines = []
    if len(rows) > 1:
        lines.append("함께 켜기 좋은 저장소예요." if ko else "Recommended repositories")
        lines.extend(f"{i}. {label} ({why})" for i, (label, why) in enumerate(rows, 1))
        lines.append("‘추천 전체’로 목록 전체에 켜거나 ‘선택 1,2’처럼 번호를 골라 주세요." if ko else
                     "Reply recommended for the whole list or select 1,2 to choose numbers.")
    lines.append("‘여기만’이나 ‘네’는 이 저장소에만 켜요. 다른 저장소에서는 다시 묻지 않아요." if ko else
                 "Here only or yes enables just this repository. This offer stops across projects.")
    lines.append("‘자동 적용’은 목록 전체와 앞으로 조건이 맞는 Git 저장소에도 켜요." if ko else
                 "Reply auto apply for the list and future eligible Git repositories on this computer.")
    return "\n".join(lines)


def applied_projects(labels, future, lang):
    if lang == "ko":
        return "적용한 저장소는 " + ", ".join(labels) + "입니다." + (
            " 앞으로 조건이 맞는 저장소에도 자동으로 켜요." if future else "")
    return "Enabled in " + ", ".join(labels) + "." + (
        " Future eligible repositories will be included automatically." if future else "")


def auto_notice(features, lang):
    names = ", ".join(features)
    if lang == "ko":
        return f"자동 적용 설정에 따라 이 저장소에도 켰어요. {names}"
    return f"Your automatic choice enabled these features here. {names}"
