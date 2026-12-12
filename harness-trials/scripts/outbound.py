"""send-guard: a message other people receive leaves only when the person's latest message asks.

People approve almost every confirmation dialog they see (Anthropic measured 93% for Claude Code
permission prompts), so a dialog is no guard for a send that cannot be taken back. A connector
tool that sends, posts, replies, comments, invites or shares is denied unless the latest prompt
asked for a send in words, or answered yes right after Claude asked whether to send. Claude is
told to show the draft instead."""
import re
from pathlib import Path

import workflows
from metrics import APPROVAL, records

# The verb in a connector tool's own name (mcp__<server>__<tool>) that delivers to other people.
SENDS = re.compile(r"(?:^|[_-])(?:send|post|reply|respond|comment|invite|share|publish|forward|schedule|"
                   r"react|reaction|notify|announce|broadcast|dm|create_event|update_event|add_attendees?)"
                   r"(?:$|[_-])", re.IGNORECASE)
# Names that only prepare or read; a draft stays with the person.
SAFE = re.compile(r"(?:^|[_-])(?:draft|drafts|get|list|read|search|query|fetch|find|view|describe|preview|"
                  r"lookup|retrieve|history|status)(?:$|[_-])", re.IGNORECASE)
# A clause that ends in a send verb ("보내", "슬랙에 올려 줘", "답장해 주세요"). A noun ("답장 초안 써 줘")
# or a verb that goes on ("보내기 전에 보여 줘", "보내지 마") asks for no send.
ASKED_KO = re.compile(r"(?:보내|발송해|전송해|게시해|올려|공유해|답장해|회신해|초대해|포스팅해|예약\s*(?:전송|발송)해|"
                      r"(?:댓글|코멘트)\s*(?:달아|남겨))\s*(?:줘|주세요|줄래요?|주라|요|라|봐|버려|도\s*(?:돼|좋아))?$")
# English: a send verb that opens the clause or takes its object at once ("send it", "please post this").
ASKED_EN = re.compile(r"^(?:ok(?:ay)?,?\s+|yes,?\s+|please\s+|go\s+ahead\s+and\s+)?(?:send|post|reply|share|publish|"
                      r"forward|invite)\b|\b(?:send|post|share|publish|forward)\s+(?:it|this|that|them|now)\b",
                      re.IGNORECASE)
# A send that is refused or put off: "보내지 마", "나중에 보내", "send it after I check".
NEGATED = re.compile(r"지\s*마|지\s*말|말고|않|아직|나중에|이따|\b(?:don'?t|do\s+not|never|not|wait|hold\s+off|until|"
                     r"after|later|once|when\s+i)\b", re.IGNORECASE)
OFFERED = re.compile(r"보낼까요|보내도\s*될까요|보내\s*드릴까요|게시할까요|올릴까요|전송할까요|공유할까요|"
                     r"답장할까요|초대할까요|\b(?:send|post|share|publish) (?:it|this|the)\b|shall i send", re.IGNORECASE)
REASON = ("This tool delivers to other people, and the user's latest message did not ask for a send. "
          "Show the user the complete draft in the chat, say where it would go, and send it only after "
          "they reply that you should send it (for example '보내' or 'send').")


def sends(tool):
    """Whether a connector tool delivers something to other people, judged by its own name."""
    if not tool or not tool.startswith("mcp__"):
        return False
    action = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", tool.rsplit("__", 1)[-1])   # postMessage -> post_Message
    return bool(SENDS.search(action)) and not SAFE.search(action)


def last_reply(transcript):
    """The text of the assistant message before the current prompt, from a Claude transcript or a
    Codex rollout; "" when there is none."""
    text = ""
    try:
        for row in records(Path(transcript)):
            content = (row.get("message") or {}).get("content")
            if row.get("type") == "assistant":
                blocks = content if isinstance(content, list) else []
                found = content if isinstance(content, str) else "\n".join(
                    b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
                text = found or text
            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
            if item.get("type") == "AgentMessage":
                parts = item.get("content")
                found = "\n".join(c.get("text", "") for c in parts if isinstance(c, dict)) \
                    if isinstance(parts, list) else (parts if isinstance(parts, str) else "")
                text = found or text
    except (OSError, ValueError):
        return ""
    return text


def asked(prompt):
    """Whether a clause of the prompt tells Claude to send, and is not negated."""
    for clause in re.split(r"[.!?\n,;。！？]+", prompt):
        clause = re.sub(r"[\s~^:)(ㅎㅋ]+$", "", clause.strip())
        if clause and (ASKED_KO.search(clause) or ASKED_EN.search(clause)) and not NEGATED.search(clause):
            return True
    return False


def remember(db, scope, sid, event):
    """At each prompt: does it authorize a send?"""
    prompt = event.get("prompt") or ""
    allowed = asked(prompt)
    if not allowed and APPROVAL.match(prompt.strip()[:80]) and event.get("transcript_path"):
        allowed = bool(OFFERED.search(last_reply(event["transcript_path"])[-1500:]))
    workflows.put(db, scope, sid, "send-allowed", allowed)


def check(db, scope, sid, tool):
    if not sends(tool):
        return None
    if workflows.get(db, scope, sid, "send-allowed"):
        return None
    return REASON
