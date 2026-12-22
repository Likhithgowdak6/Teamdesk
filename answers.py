"""Answers people can tap in WhatsApp instead of typing a command."""
import json
import re

MESSAGE_LIMIT, ANSWER_LIMIT, MAX_ANSWERS = 1024, 100, 10


class Message(str):
    """A message whose text says what to type. `ask` is shown instead when its answers can be tapped."""
    ask, short, options = "", "", ()


def option(label, command, **check):
    """One answer, which runs `command`. `check` records what it was about, so an old answer can't act on something newer."""
    return {"label": " ".join(label.split())[:ANSWER_LIMIT], "command": command} | check


def tappable(ask, options, text=None, short="Choose an answer"):
    """`text` replaces `ask` where tapping isn't possible. `short` heads the answers when `ask` is too long to."""
    message = Message(ask if text is None else text)
    unique = list({choice["label"]: choice for choice in reversed(options)}.values())[::-1][:MAX_ANSWERS]
    if unique:
        message.ask, message.short, message.options = ask.strip(), short, unique
    return message


def shown(message):
    """What the recipient reads above the answers."""
    return getattr(message, "ask", "") or str(message)


def encode(message):
    if not getattr(message, "options", ()):
        return None
    return json.dumps({"ask": message.ask, "short": message.short, "options": message.options}, ensure_ascii=False)


def labels(choices):
    return [choice["label"] for choice in json.loads(choices)["options"]] if choices else []


def buttons(question, choices):
    """The message and its reply buttons, and whether the full message has to go first because it's too long to have any."""
    data = json.loads(choices)
    replies = [{"id": f"teamdesk:{question}:{number}", "text": name} for number, name in enumerate(labels(choices))]
    fits = len(data["ask"]) <= MESSAGE_LIMIT
    return data["ask"] if fits else data["short"], replies, not fits


def tapped(button):
    """Which question a tapped button belongs to and which answer it is, or None if it isn't one of ours."""
    match = re.fullmatch(r"teamdesk:([0-9]{1,18}):([0-9]{1,2})", str(button.get("id"))) if isinstance(button, dict) else None
    return (int(match[1]), int(match[2])) if match else None


def interactive(choices):
    """The same answers as Meta reply buttons, or as a list when there are more than three or a label is long."""
    data = json.loads(choices)
    names = labels(choices)
    if len(data["ask"]) > MESSAGE_LIMIT:
        return None
    if len(names) <= 3 and all(len(name) <= 20 for name in names):
        action = {"buttons": [{"type": "reply", "reply": {"id": str(number), "title": name}} for number, name in enumerate(names)]}
        return {"type": "button", "body": {"text": data["ask"]}, "action": action}
    rows = [{"id": str(number), "title": name if len(name) <= 24 else name[:23] + "…"} | ({"description": name[:72]} if len(name) > 24 else {})
            for number, name in enumerate(names[:10])]
    return {"type": "list", "body": {"text": data["ask"]}, "action": {"button": "Choose", "sections": [{"rows": rows}]}}
