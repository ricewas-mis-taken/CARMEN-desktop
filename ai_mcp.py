"""Lets Claude (and any other assistant that speaks MCP) read your Carmen data and advise you.

The assistant starts this itself and talks to it over stdin/stdout: nothing listens on the network and
Carmen need not be running. Every tool only reads (see ai_data.py). Standard library only, so it needs
nothing installed beyond Python."""
import json
import sys

import ai_data

PROTOCOL = "2025-06-18"

_DAYS = {"type": "object", "properties": {"days": {"type": "integer", "description": "How many days back"}}}
_NONE = {"type": "object", "properties": {}}
TOOLS = {
    "get_focus_sessions": (ai_data.sessions, _DAYS, "Focus sessions: time worked, violations, early stops."),
    "get_recurring_tasks": (ai_data.tasks, _DAYS, "Recurring tasks, their goals and minutes worked per day."),
    "get_todo_board": (ai_data.board, _NONE, "Open to-dos by importance, recently finished ones, quick notes."),
    "get_reviews": (ai_data.reviews, _DAYS, "Spaced-repetition problems, which are due, recent attempts."),
    "get_screen_time": (ai_data.screen_time, _DAYS, "Minutes per app and website per day on each computer."),
    "get_day_plans": (ai_data.plans, _DAYS, "Daily plans and what got done."),
    "get_score": (ai_data.score, _DAYS, "The 0-1000 score and what changed it."),
    "get_calendar": (ai_data.calendar, _NONE, "Calendar events from last week onwards."),
}


def handle(request):
    """The reply to one JSON-RPC message, or None for a notification."""
    if "id" not in request:
        return None
    method, params = request.get("method"), request.get("params")
    params = params if isinstance(params, dict) else {}
    reply = {"jsonrpc": "2.0", "id": request["id"]}
    if method == "initialize":
        reply["result"] = {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                           "capabilities": {"tools": {}},
                           "serverInfo": {"name": "carmen-focus", "version": "1.0.0"},
                           "instructions": "Read-only data from the user's focus app. " + ai_data.ADVICE_PROMPT}
    elif method == "ping":
        reply["result"] = {}
    elif method == "tools/list":
        reply["result"] = {"tools": [
            {"name": name, "description": text, "inputSchema": schema, "annotations": {"readOnlyHint": True}}
            for name, (_fn, schema, text) in TOOLS.items()]}
    elif method == "tools/call" and params.get("name") in TOOLS:
        fn, schema, _text = TOOLS[params["name"]]
        arguments = params.get("arguments")
        try:
            kwargs = {}
            if schema is _DAYS and isinstance(arguments, dict):
                try:
                    kwargs = {"days": int(arguments["days"])}
                except (KeyError, TypeError, ValueError, OverflowError):
                    pass                   # no usable number: use the usual range
            text, failed = json.dumps(fn(**kwargs), ensure_ascii=False), False
        except Exception as exc:          # one broken file must not end the connection
            text, failed = f"Could not read that: {type(exc).__name__}", True
        reply["result"] = {"content": [{"type": "text", "text": text}], "isError": failed}
    else:
        reply["error"] = {"code": -32601, "message": f"Unknown method or tool: {method}"}
    return reply


def main(source=None, sink=None):
    source, sink = source or sys.stdin.buffer, sink or sys.stdout.buffer
    for line in source:
        try:
            request = json.loads(line.decode("utf-8"))
            reply = handle(request) if isinstance(request, dict) else None
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Not JSON"}}
        if reply is not None:
            sink.write((json.dumps(reply) + "\n").encode("utf-8"))
            sink.flush()


if __name__ == "__main__":
    main()
