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

# The words of a connector tool's own name (mcp__<server>__<tool>) that deliver to other people.
SEND_WORDS = {"send", "post", "reply", "respond", "comment", "invite", "share", "publish", "forward", "schedule",
              "react", "reaction", "notify", "announce", "broadcast", "dm", "tweet", "toot", "rsvp"}
# Creating, changing or cancelling a calendar event notifies its attendees; answering an invitation
# notifies its organizer.
EVENT_VERBS = {"create", "update", "add", "insert", "move", "reschedule", "cancel", "delete", "remove", "accept",
               "decline"}
EVENT_NOUNS = {"event", "events", "meeting", "meetings", "invitation", "invitations", "attendee", "attendees"}
# Creating or editing a message others read.
MESSAGE_VERBS = {"create", "update", "edit"}
MESSAGE_NOUNS = {"message", "messages", "post", "posts", "chat", "chats", "reply", "replies", "thread", "threads"}
READ_WORDS = {"get", "list", "read", "search", "query", "fetch", "find", "view", "describe", "preview", "lookup",
              "retrieve", "history", "count"}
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
    """Whether a connector tool delivers something to other people, judged by the words of its own
    name: a send word, or a calendar event created or changed. A read word before them makes it a
    read ("list_comments"); a name that ends in a draft makes one ("send_message_draft"), unless
    the draft is what it sends ("send_draft")."""
    if not tool or not tool.startswith("mcp__"):
        return False
    action = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", tool.rsplit("__", 1)[-1]).lower()   # postMessage -> post_message
    words = [w for w in re.split(r"[_\-.]+", action) if w]
    for i, word in enumerate(words):
        if word in READ_WORDS:
            return False
        rest = set(words[i + 1:])
        if word in SEND_WORDS or (word in EVENT_VERBS and EVENT_NOUNS & rest) or \
                (word in MESSAGE_VERBS and MESSAGE_NOUNS & rest):
            if words[-1] in ("draft", "drafts") and not (len(words) >= 2 and words[-2] in SEND_WORDS):
                return False
            return True
    return False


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


SEND_STEMS = re.compile(r"보내|발송|전송|게시|올려|올리|공유|답장|회신|초대|포스팅|댓글|코멘트|\b(?:send|post|reply|share|publish|"
                        r"forward|invite)", re.IGNORECASE)


def asked(prompt):
    """Whether the prompt tells Claude to send: the last clause that speaks of sending decides, so
    "보내 줘. 아니, 아직 보내지 마" asks for nothing."""
    allowed = False
    for clause in re.split(r"[.!?\n,;。！？]+", prompt):
        clause = re.sub(r"[\s~^:)(ㅎㅋ]+$", "", clause.strip())
        if not clause or not SEND_STEMS.search(clause):
            continue
        if NEGATED.search(clause):
            allowed = False
        elif ASKED_KO.search(clause) or ASKED_EN.search(clause):
            allowed = True
    return allowed


def remember(db, scope, sid, event):
    """At each prompt: does it authorize a send?"""
    prompt = event.get("prompt") or ""
    allowed = asked(prompt)
    # "네?" and "응?" ask what was meant; they approve nothing.
    question = prompt.strip().endswith(("?", "？"))
    if not allowed and not question and APPROVAL.match(prompt.strip()[:80]) and event.get("transcript_path"):
        allowed = bool(OFFERED.search(last_reply(event["transcript_path"])[-1500:]))
    workflows.put(db, scope, sid, "send-allowed", allowed)


def check(db, scope, sid, tool):
    if not sends(tool):
        return None
    if workflows.get(db, scope, sid, "send-allowed"):
        return None
    return REASON
