"""Streaming, content-free counters for local Claude Code transcripts and Codex rollouts."""
import json
import re
from collections import Counter
from datetime import datetime

import habits

REEXPLAIN = re.compile(
    r"(핵심만|쉽게\s*설명|간단히\s*설명|간결(하게|히)|이해할\s*수\s*있게|이해하기\s*쉽게"
    r"|쉬운\s*말|풀어서\s*설명|다시\s*설명|무슨\s*말이(야|지|냐)|뭔\s*말이(야|지)"
    r"|이해가\s*안|모르겠(어|다|네)|어렵다|어려워"
    r"|explain (it |this )?(again|simply|in plain)|what do you mean|i don'?t (get|follow|understand)"
    r"|simpler|too (long|dense|complex))", re.IGNORECASE)
CONFUSION = re.compile(r"(무슨\s*말|뭔\s*말|이해가\s*(잘\s*)?안|모르겠(어|다|네)|어렵다|어려워|정리가\s*안)", re.IGNORECASE)
COMPRESS = r"(핵심만|간결하게|간결히|간결하고|간단하게|간단히|간단하고|간략하게|간략히|쉽게|쉬운\s*말로?)"
EXPLAIN_ASK = re.compile(COMPRESS + r"[^.?!\n]{0,15}?(설명|요약|말해|알려)", re.IGNORECASE)
WRITE_SPEC = re.compile(COMPRESS + r"[^.?!\n]{0,15}?(작성|생성|써\s*(줘|봐|라|$)|다듬|만들어)", re.IGNORECASE)
DRAFT_CTX = re.compile(r"(\bpolish\b|초안)", re.IGNORECASE)
APPROVAL = re.compile(
    r"^\W*(go|ㄱㄱ|ㅇㅇ|ㅇ|네+|넵|응+|어+|예|yes|yep|ok|okay|sure|good|좋아|좋아요|그래"
    r"|해|해줘|해라|하자|다\s*해|다해|진행|진행해|진행해줘|계속|계속해|계속해줘|이어서"
    r"|올려|올려줘|만들어|만들어줘|가자|고|do it|proceed|continue|go ahead|please do"
    r"|묻지\s*말고.*|물어보지\s*말고.*|알아서\s*해.*|그냥\s*해.*)\W*$", re.IGNORECASE)
IMPERATIVE = re.compile(
    r"^\W*(랜드|랜딩|커밋|푸시|push|land|머지|merge|배포|deploy|적용|정리|진행|생성|올려"
    r"|제안\s*(수락|수용)|그대로|작업한\s*거?|필요한\s*작업)"
    r"[\s\w가-힣]{0,20}(해|해줘|해봐|하자|시켜|시켜줘|달아줘|다\s*해|까지\s*진행해?)?\W*$", re.IGNORECASE)
LINE = re.compile(r"실행해 \(승인 ([0-9a-f]{8})\): ?([^\n`]*)")

NEW_TOPIC = re.compile(r"(?:다음|새로운|다른)\s*주제|이해했(?:어|습니다|어요)|\b(?:new topic|next topic|got it)\b", re.I)
CONSENT = re.compile(
    r"(?:보내|보낼|발송|전송|공유|게시|초대|배포|삭제|결제|승인|권한|되돌릴 수 없|"
    r"\b(?:send|publish|deploy|delete|charge|permission|approve|invite|share)\b)[^.!?\n？]{0,120}[?？]\s*$", re.I)
RECURRENCE = re.compile(r"(?:여전히|아직|똑같이|계속|다시)\s*(?:같은\s*)?(?:안\s*돼|안\s*되|오류|에러|실패|깨져|터져)"
                        r"|(?:같은|동일한)\s*(?:오류|증상|문제|에러)|\b(?:still (?:fails?|broken|crashes|doesn't work)"
                        r"|same (?:bug|error|issue))\b", re.I)
CLOCK = re.compile(r"^\s*(?:(?:/usr)?/bin/)?date(?:\s|$)")
TAGS = re.compile(r"<[^>]+>.*?</[^>]+>", re.DOTALL)
METRICS = {"reasks": "readable_replies", "handbacks": "answered_turns",
           "clock_reads": "assistant_turns"}


def instant(value):
    """Accept ISO timestamps. A timezone-free bound uses the machine's local timezone."""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def is_reask(message):
    draft = WRITE_SPEC.search(message) or DRAFT_CTX.search(message)
    wants_explanation = EXPLAIN_ASK.search(message) or CONFUSION.search(message)
    return bool(REEXPLAIN.search(message) and (not draft or wants_explanation)
                and (not NEW_TOPIC.search(message) or CONFUSION.search(message)))


def is_handback(reply, previous):
    cleaned = TAGS.sub("", reply).strip()
    if cleaned.endswith(("?", "？")) or CONSENT.search(previous):
        return False
    if APPROVAL.match(cleaned[:80]) or (len(cleaned) < 45 and IMPERATIVE.match(cleaned)):
        return True
    compact = re.sub(r"\s+", "", reply)
    return any("승인" + token in compact for token, _ in LINE.findall(previous))


def feedback(result, reply, previous):
    """Count user feedback without treating approval of a consequential action as friction."""
    result["answered_turns"] += 1
    result["handbacks"] += int(is_handback(reply, previous))
    result["corrections"] += int(habits.is_correction(reply))
    result["recurrences"] += int(bool(RECURRENCE.search(reply)))


def records(path):
    """Ignore partial records left by an active writer."""
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def headless(path):
    """Whether nobody drove a session: a Claude transcript whose first entrypoint starts with "sdk"
    (claude -p, the SDK), or a Codex rollout started by codex exec. Such sessions are not measured."""
    for row in records(path):
        entry = row.get("entrypoint")
        if isinstance(entry, str):
            return entry.startswith("sdk")
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if row.get("type") == "session_meta":
            return payload.get("source") == "exec" or payload.get("originator") == "codex_exec"
    return False


def counts(path, start, end, exclusions=(), *, trial=False):
    """Count the user's next reply against the answer it follows, one file per session."""
    result = Counter()
    answer = None
    turn = None

    def in_window(row):
        try:
            ts = instant(row.get("timestamp", ""))
        except (ValueError, TypeError, AttributeError):
            return False
        return start <= ts < end and not any(a <= ts < b for a, b in exclusions)

    def finish(reply=None):
        if turn and turn["eligible"] and turn["answered"]:
            result["assistant_turns"] += 1
            result["clock_reads"] += int(turn["clock"])
            if reply is not None:
                feedback(result, reply, turn["last"])

    for row in records(path):
        if row.get("isSidechain"):
            continue
        role = row.get("type")
        content = (row.get("message") or {}).get("content")
        if role == "assistant":
            if trial and not in_window(row):
                continue
            blocks = content if isinstance(content, list) else []
            text = content if isinstance(content, str) else "\n".join(
                b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
            if answer is not None and text.strip():
                answer = text
            if turn is not None:
                if trial:
                    turn["eligible"] = True
                turn["answered"] = True
                if text.strip():
                    turn["last"] = text
                for block in blocks:
                    if (isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == "Bash"
                            and CLOCK.match((block.get("input") or {}).get("command") or "")):
                        turn["clock"] = True
        elif role == "user":
            eligible = in_window(row)
            if isinstance(content, str) and not row.get("isMeta"):
                if answer and eligible and not content.startswith("<") and len(content) < 600:
                    result["readable_replies"] += 1
                    result["reasks"] += int(is_reask(content))
                answer = ""
            origin = (row.get("origin") or {}).get("kind")
            legacy_human = (trial and not origin and isinstance(content, str)
                            and not row.get("isMeta") and not content.startswith("<"))
            if origin == "human" or legacy_human:
                reply = content if isinstance(content, str) else "\n".join(
                    b.get("text", "") for b in (content or []) if isinstance(b, dict) and b.get("type") == "text")
                finish(reply if eligible or not trial else None)
                turn = {"eligible": eligible, "last": "", "answered": False, "clock": False}
    finish()
    return result


def _codex_text(content):
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and isinstance(c.get("text"), str))
    return content if isinstance(content, str) else ""


def _codex_command(item):
    cmd = item.get("command")
    if isinstance(cmd, list) and all(isinstance(x, str) for x in cmd):
        return cmd[2] if len(cmd) == 3 and cmd[1] in ("-lc", "-c") else " ".join(cmd)
    return cmd if isinstance(cmd, str) else ""


def codex_counts(path, start, end, exclusions=()):
    """The counts() of one Codex rollout. A turn opens at each completed UserMessage; the owner's
    next message is read against the last AgentMessage before it, and a completed
    CommandExecution of `date` is a clock read. A child rollout (its own session_meta names a
    subagent) has no owner messages of its own and is skipped."""
    result = Counter()
    answer, turn, first_meta = None, None, True

    def in_window(row):
        try:
            ts = instant(row.get("timestamp", ""))
        except (ValueError, TypeError, AttributeError):
            return False
        return start <= ts < end and not any(a <= ts < b for a, b in exclusions)

    def finish(reply=None):
        if turn and turn["eligible"] and turn["answered"]:
            result["assistant_turns"] += 1
            result["clock_reads"] += int(turn["clock"])
            if reply is not None:
                feedback(result, reply, turn["last"])

    for row in records(path):
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if row.get("type") == "session_meta" and first_meta:
            first_meta = False
            source = payload.get("source")
            if isinstance(source, dict) and "subagent" in source or source == "exec" \
                    or payload.get("originator") == "codex_exec":
                return Counter()
            continue
        if row.get("type") != "event_msg" or payload.get("type") != "item_completed":
            continue
        item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
        kind = item.get("type")
        if kind == "AgentMessage" and turn is not None:
            text = _codex_text(item.get("content"))
            turn["answered"] = True
            if text.strip():
                turn["last"] = answer = text
        elif kind == "CommandExecution" and turn is not None and CLOCK.match(_codex_command(item)):
            turn["clock"] = True
        elif kind == "UserMessage":
            eligible = in_window(row)
            content = _codex_text(item.get("content"))
            if answer and eligible and not content.startswith("<") and len(content) < 600:
                result["readable_replies"] += 1
                result["reasks"] += int(is_reask(content))
            finish(content if eligible else None)
            turn = {"eligible": eligible, "last": "", "answered": False, "clock": False}
            answer = ""
    finish()
    return result


def diagnose(projects, ledger, start, end, exclusions=(), *, recent_only=False, codex_sessions=None):
    """Totals over the agents present, and the same counts per agent under "by_agent". `projects`
    is Claude's transcript folder and `codex_sessions` Codex's; a missing folder is an agent this
    machine does not use."""
    if not projects.is_dir() and not (codex_sessions and codex_sessions.is_dir()):
        raise ValueError("No Claude transcripts or Codex sessions are available")
    keys = [key for pair in METRICS.items() for key in pair] + ["corrections", "recurrences"]
    by_agent = {}
    if projects.is_dir():
        totals = Counter()
        for path in projects.rglob("*.jsonl"):
            if "subagents" in path.relative_to(projects).parts:
                continue
            try:
                if recent_only and path.stat().st_mtime < start:
                    continue
                if headless(path):
                    continue
                totals.update(counts(path, start, end, exclusions))
            except FileNotFoundError:
                continue
        by_agent["claude"] = {key: totals[key] for key in keys}
    if codex_sessions and codex_sessions.is_dir():
        totals = Counter()
        for path in codex_sessions.rglob("rollout-*.jsonl"):
            try:
                if path.stat().st_mtime < start:
                    continue
                totals.update(codex_counts(path, start, end, exclusions))
            except FileNotFoundError:
                continue
        by_agent["codex"] = {key: totals[key] for key in keys}
    report = {key: sum(agent[key] for agent in by_agent.values()) for key in keys}
    report["by_agent"] = by_agent
    report["permission_prompts"] = None
    if ledger and ledger.is_file():
        prompts = 0
        for row in records(ledger):
            if row.get("raw_message") == "Session paused":
                continue
            try:
                prompts += start <= instant(row.get("ts", "")) < end
            except (TypeError, ValueError, AttributeError):
                continue
        report["permission_prompts"] = prompts
    return report
