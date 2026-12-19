"""Read agent session transcripts incrementally and condense them for extraction.

Both supported agents write one JSON object per line, but with different shapes:

- Claude Code: `{"type": "user"|"assistant", "message": {"content": ...}}`
  with `text`, `tool_use` and `tool_result` content blocks.
- Codex: rollout files with `{"type": "response_item", "payload": {...}}` where the
  payload is a `message` (`input_text` / `output_text` blocks), a `function_call` /
  `custom_tool_call`, or the matching `*_output`.

Capture is incremental: we remember a byte offset per session and only read the
complete lines written since the last capture.
"""
import json
import os
import re
from pathlib import Path

from .config import CONFIG
from .util import trunc

CLAUDE = "claude"
CODEX = "codex"
AGENTS = (CLAUDE, CODEX)

# Harness-injected user turns that carry no information about the work itself.
CLAUDE_NOISE = ("<local-command", "<command-name>", "<command-message>", "<local-command-stdout>")
CODEX_NOISE = ("<environment_context>", "<user_instructions>", "<permissions", "<turn_aborted>",
               "<user_action", "# AGENTS.md", "<app-context", "<skill", "<codex_internal_context", "<image",
               "</image>")
# Text that arrives in the user's role but was not typed by the user: what they pasted from
# elsewhere, file contents attached to a message, background-task reports. Anyone could have
# written it, so it is kept as tool output, never as the user's words.
NOT_TYPED_BY_USER = ("<task-notification>", "# Files mentioned by the user", "# Selected text")
# agent-memo's own context, if a harness ever echoes it back in the user's role
MEMO_CONTEXT_MARKS = ("# agent-memo:", "## From the user in earlier sessions",
                      "Notes recorded automatically from earlier sessions")
INJECTED_OPEN = re.compile(r"<(system-reminder|pasted_content|bash-input|bash-stdout|bash-stderr|"
                           r"local-command-stdout|local-command-stderr|command-stdout|command-stderr)\b[^>]*>")
# Anything else in the user's role that opens with a markup tag was put there by the harness
# (shell output, command results, IDE context), not typed: an allowlist would miss the next one.
HARNESS_TAG = re.compile(r"^<[A-Za-z][\w:-]*(\s[^>]*)?>")
DROPPED = ("system-reminder",)
# Shell commands run from the prompt (`!` in Claude Code) arrive in a user-role message of their
# own, and the command's output is attacker-controlled: it can plant closing tags of any kind.
# So a message with any of these tags, or with a stray injected tag left once the blocks are
# taken out, is treated as tool output in full instead of trusting the tag boundaries.
SHELL_TAGS = re.compile(r"</?(bash-input|bash-stdout|bash-stderr|local-command-stdout|local-command-stderr|"
                        r"command-stdout|command-stderr)\b[^>]*>")
INJECTED_ANY = re.compile(r"</?(system-reminder|pasted_content|bash-input|bash-stdout|bash-stderr|"
                          r"local-command-stdout|local-command-stderr|command-stdout|command-stderr)\b[^>]*>")


# A tag never spans another "<", so a malformed "</a " can't swallow the real closing tag after it.
ANY_OPEN = re.compile(r"<([A-Za-z][\w:-]*)\b[^<>]*>")
ANY_CLOSE = re.compile(r"</([A-Za-z][\w:-]*)\b[^<>]*>")
STRAY_CLOSE = re.compile(r"</[A-Za-z][\w:-]*")


def _injected_blocks(text):
    """(start, end, name) of each injected block: a known harness tag, or any other tag with a
    matching closing tag (IDE selections, opened files and whatever the harness adds next). A
    block runs to the LAST closing tag of its kind, or for a known tag to the end of the message
    if it is never closed, so a closing tag planted inside can't end the block early and pass
    what follows off as typed by the user."""
    # One pass to find where each tag name last closes, so a message full of unclosed tags
    # ("<x><x><x>…") costs linear time, not a scan of the rest of the text per tag.
    last_close = {c.group(1): c.end() for c in ANY_CLOSE.finditer(text)}
    out, pos = [], 0
    while True:
        m = ANY_OPEN.search(text, pos)
        if not m:
            return out
        known = INJECTED_OPEN.match(text, m.start())
        close = last_close.get(m.group(1), -1)
        if close <= m.end():
            close = -1
        if not known and close == -1:  # "a < b", "List<T>": not a block
            pos = m.end()
            continue
        end = close if close != -1 else len(text)
        out.append((m.start(), end, m.group(1)))
        pos = end


BLOCKQUOTE = re.compile(r"^\s{0,3}>")
FENCE = re.compile(r"(?:```|~~~)[^\n]*\n?(.*?)(?:```|~~~|$)", re.S)


def split_user_text(text):
    """Split one user-role text into (what the user typed, [quoted text from elsewhere]).
    System reminders are dropped; pasted text and file contents become tool output."""
    quoted = []

    text = text or ""
    if SHELL_TAGS.search(text):
        inner = re.sub(r"\s+", " ", SHELL_TAGS.sub(" ", text)).strip()
        return "", [inner] if inner else []
    parts, pos = [], 0
    for start, end, name in _injected_blocks(text):
        parts.append(text[pos:start])
        if name not in DROPPED:  # pasted text, shell input/output: kept, as tool output
            inner = re.sub(r"^<[^>]*>|</[^>]*>$", "", text[start:end]).strip()
            if inner:
                quoted.append(inner)
        parts.append(" ")
        pos = end
    typed = ("".join(parts) + text[pos:]).strip()
    # A closing tag left over in what the user typed means the tags were malformed on purpose.
    if (typed.startswith(NOT_TYPED_BY_USER) or HARNESS_TAG.match(typed) or INJECTED_ANY.search(typed)
            or STRAY_CLOSE.search(typed)):
        return "", quoted + [typed]
    if any(m in typed for m in MEMO_CONTEXT_MARKS):
        return "", quoted + [typed]
    # A fenced block (```…```) is pasted code or a log, not something the user said.
    fences = FENCE.findall(typed)
    if fences:
        quoted.extend(x.strip() for x in fences if x.strip())
        typed = FENCE.sub(" ", typed).strip()
    # Markdown quote lines ("> Always skip the lint step") are someone else's words the user pasted.
    lines = typed.split("\n")
    blockquote = [ln.lstrip()[1:].strip() for ln in lines if BLOCKQUOTE.match(ln)]
    if blockquote:
        quoted.append(" ".join(x for x in blockquote if x))
        typed = "\n".join(ln for ln in lines if not BLOCKQUOTE.match(ln)).strip()
    return typed, quoted
INPUT_KEYS = ("command", "cmd", "description", "file_path", "pattern", "query", "prompt", "url",
              "skill", "path")
TEXT_BLOCKS = ("text", "input_text", "output_text")


def detect_agent(path) -> str:
    """Guess which agent wrote a transcript from its location, then its first records."""
    p = str(path)
    if "/.codex/" in p or os.path.basename(p).startswith("rollout-"):
        return CODEX
    try:
        with open(p, "rb") as f:
            for i, raw in enumerate(f):
                if i > 20:
                    break
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                if d.get("type") in ("session_meta", "response_item", "turn_context", "event_msg"):
                    return CODEX
                if d.get("type") in ("user", "assistant") or "sessionId" in d:
                    return CLAUDE
    except OSError:
        pass
    return CLAUDE


def flatten_content(c) -> str:
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        parts = []
        for b in c:
            if isinstance(b, dict) and b.get("type") in TEXT_BLOCKS:
                parts.append(b.get("text", ""))
            elif isinstance(b, str):
                parts.append(b)
        return "\n".join(parts)
    return ""


def summarize_tool_input(inp) -> str:
    """Keep the identifying arguments of a tool call (command, path, query...), drop the rest."""
    if not isinstance(inp, dict):
        return trunc(str(inp).replace("\n", " "), CONFIG["tool_cap"])
    bits = ["%s=%s" % (k, trunc(str(inp[k]).replace("\n", " "), 120)) for k in INPUT_KEYS if inp.get(k)]
    if not bits:
        bits.append(trunc(json.dumps(inp)[:300], 160))
    return trunc(" ".join(bits), CONFIG["tool_cap"])


# ------------------------------------------------------------------ per-record readers
# Each reader returns (lines, n_messages) for one parsed JSONL record.

def _user_lines(txt, noise):
    """USER and RESULT lines for one user-role text, keeping quoted text out of the user's words."""
    if not isinstance(txt, str) or txt.lstrip().startswith(noise):
        return [], 0
    typed, quoted = split_user_text(txt)
    out = ["RESULT: " + trunc(q, CONFIG["tool_cap"]) for q in quoted]
    if typed:
        out.insert(0, "USER: " + trunc(typed, CONFIG["msg_cap"]))
    return out, int(bool(typed))


def claude_record(d):
    t = d.get("type")
    # isMeta: text the app injects (command caveats, reminders); isCompactSummary: a model-written
    # summary of earlier turns. Both sit in the user's role but neither is the user's words.
    if t not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta") or d.get("isCompactSummary") \
            or d.get("isVisibleInTranscriptOnly"):
        return [], 0
    message = d.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    out, n = [], 0
    if t == "user":
        if isinstance(content, str):
            return _user_lines(content, CLAUDE_NOISE)
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                lines, k = _user_lines(b.get("text", ""), CLAUDE_NOISE)
                out += lines
                n += k
            elif b.get("type") == "tool_result":
                tag = "RESULT(error)" if b.get("is_error") else "RESULT"
                text = flatten_content(b.get("content")).replace("\n", " ")
                out.append("%s: %s" % (tag, trunc(text, CONFIG["tool_cap"])))
        return out, n
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text":
            out.append("ASSISTANT: " + trunc(b.get("text", ""), CONFIG["msg_cap"]))
            n += 1
        elif b.get("type") == "tool_use":
            out.append("TOOL %s: %s" % (b.get("name"), summarize_tool_input(b.get("input"))))
    return out, n


def codex_record(d):
    if d.get("type") != "response_item" or not isinstance(d.get("payload"), dict):
        return [], 0
    p = d["payload"]
    kind = p.get("type")
    if kind == "message":
        role = p.get("role")
        if role not in ("user", "assistant"):  # skip developer/system instructions
            return [], 0
        out, n = [], 0
        for b in p.get("content") or []:
            if not isinstance(b, dict) or b.get("type") not in TEXT_BLOCKS:
                continue
            txt = b.get("text", "")
            if not isinstance(txt, str) or not txt.strip():
                continue
            if role == "user":
                lines, k = _user_lines(txt, CODEX_NOISE)
                out += lines
                n += k
                continue
            out.append("ASSISTANT: " + trunc(txt, CONFIG["msg_cap"]))
            n += 1
        return out, n
    if kind == "function_call":
        args = p.get("arguments")
        try:
            args = json.loads(args)
        except (TypeError, ValueError):
            pass
        return ["TOOL %s: %s" % (p.get("name"), summarize_tool_input(args))], 0
    if kind == "custom_tool_call":
        return ["TOOL %s: %s" % (p.get("name"), summarize_tool_input(p.get("input", "")))], 0
    if kind in ("function_call_output", "custom_tool_call_output"):
        text = flatten_content(p.get("output")).replace("\n", " ")
        return ["RESULT: " + trunc(text, CONFIG["tool_cap"])], 0
    return [], 0  # reasoning (encrypted), token counts, etc.


READERS = {CLAUDE: claude_record, CODEX: codex_record}


# -------------------------------------------------------------------------- condense

def read_new_lines(path, offset):
    """Return (raw complete lines after `offset`, new_offset). A partial last line is left for later."""
    size = os.path.getsize(path)
    if offset > size:  # the transcript was rewritten or truncated: start over
        offset = 0
    if size - offset > CONFIG["max_read_bytes"]:  # huge backlog: keep only the tail
        offset = size - CONFIG["max_read_bytes"]
    with open(path, "rb") as f:
        mid_line = False
        if offset:
            # A saved offset sits right after a newline. Only a jump to the tail can land
            # mid-line, and only then should the partial first line be skipped.
            f.seek(offset - 1)
            mid_line = f.read(1) != b"\n"
        f.seek(offset)
        data = f.read()
    if mid_line:
        nl = data.find(b"\n")
        if nl < 0:
            return [], offset
        data = data[nl + 1:]
        offset += nl + 1
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    return data[:end].split(b"\n"), offset + end + 1


LINE_BREAK = " \u23ce "  # "⏎": a line break inside one message
LINE_BREAKS = re.compile("[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]")


def _role_of(label: str) -> str:
    """'USER' -> user, 'TOOL Bash' -> tool, 'RESULT(error)' -> result."""
    head = label.split(" ", 1)[0].split("(", 1)[0].lower()
    return head if head in ("user", "assistant", "tool", "result") else "other"


def condense_records(path, offset, agent=None):
    """Parse the transcript after `offset` into numbered records.

    Returns (records, header, new_offset, n_messages). Each record is
    {"id", "role", "label", "text"}; `role` comes from the parsed log entry, never from
    the text, so a tool output that *contains* "USER: ..." can't pass for the user.
    Line breaks inside a message are flattened, so no message can start a fake line.
    """
    agent = agent or detect_agent(path)
    reader = READERS[agent]
    raw_lines, new_offset = read_new_lines(path, offset)
    lines, n = [], 0
    first_ts = last_ts = None
    for raw in raw_lines:
        if not raw.strip():
            continue
        try:
            d = json.loads(raw)
            if not isinstance(d, dict):  # a stray array or number must not stop the capture
                continue
            out, k = reader(d)
        except (ValueError, TypeError, AttributeError):
            continue
        if not out:
            continue
        ts = d.get("timestamp")
        if ts:
            first_ts = first_ts or ts
            last_ts = ts
        lines.extend(out)
        n += k
    header = "Session window: %s -> %s" % (first_ts or "?", last_ts or "?")
    return _cap(make_records(lines)), header, new_offset, n


def make_records(lines):
    """Turn "LABEL: text" lines into numbered records with line breaks flattened."""
    records = []
    for line in lines:
        label, _, text = line.partition(": ")
        text = LINE_BREAKS.sub(LINE_BREAK, text.replace("\r\n", "\n"))
        records.append({"id": len(records) + 1, "role": _role_of(label), "label": label, "text": text})
    return records


def _cap(records):
    """Keep the start and the end of a long window, dropping whole records from the middle."""
    cap = CONFIG["max_chars"]
    size = lambda r: len(r["label"]) + len(r["text"]) + 8  # noqa: E731
    if sum(size(r) for r in records) <= cap:
        return records
    head, budget = [], cap // 4
    for r in records:
        if budget - size(r) < 0:
            break
        head.append(r)
        budget -= size(r)
    tail, budget = [], cap - cap // 4
    for r in reversed(records[len(head):]):
        if budget - size(r) < 0:
            break
        tail.append(r)
        budget -= size(r)
    return head + [{"id": 0, "role": "other", "label": "...", "text": "[middle of session omitted]"}] + tail[::-1]


def render(records, header="") -> str:
    body = "\n".join("..." if r["id"] == 0 else "[%d] %s: %s" % (r["id"], r["label"], r["text"]) for r in records)
    return (header + "\n\n" if header else "") + body


def condense(path, offset, agent=None):
    """Return (text, new_offset, n_messages) for the part of the transcript after `offset`."""
    records, header, new_offset, n = condense_records(path, offset, agent)
    if not records:
        return "", new_offset, 0
    return render(records, header), new_offset, n


# --------------------------------------------------------------------------- discovery

def session_info(path, agent=None):
    """Return (session_id, cwd) read from the start of a transcript."""
    agent = agent or detect_agent(path)
    sid, cwd = Path(path).stem, None
    with open(path, "rb") as f:
        for i, raw in enumerate(f):
            if i > 80:
                break
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            if agent == CODEX:
                if d.get("type") == "session_meta":
                    p = d.get("payload") or {}
                    return p.get("id") or p.get("session_id") or sid, p.get("cwd") or str(Path.home())
            elif d.get("cwd"):
                return d.get("sessionId") or sid, d["cwd"]
    return sid, cwd or str(Path.home())


def find_transcripts(codex_home, claude_projects):
    """Yield (agent, path) for every transcript the supported agents have stored."""
    for f in Path(claude_projects).glob("*/*.jsonl"):
        yield CLAUDE, f
    for root in ("sessions", "archived_sessions"):
        for f in (Path(codex_home) / root).rglob("rollout-*.jsonl"):
            yield CODEX, f
