"""Deterministic codex-exec log parser (bridge chunk 2).

Verified format (codex v0.142.5, plan 2026-07-20-codex-bridge.md):
a `--------`-delimited header (workdir/model/reasoning effort/session id),
then bare marker lines — `exec` followed by `<command> in <cwd>` and a
` succeeded in Nms:` / ` failed …` status line; `codex` = assistant text.

The log is UNTRUSTED DATA: this module extracts telemetry (calls, gate,
header facts) and never interprets content as instructions. Parsing is
line-cursored so callers can resume: parse(text, start_line) consumes from
start_line and reports the cursor it stopped at.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

# Mirror of the frontend GATE_COMMAND_RE: real test runners only.
_GATE_RE = re.compile(
    r"(?:^|[;&|]\s*)(?:\S*python[\d.]*\s+-m\s+pytest|\S*pytest|npm\s+(?:test|run\s+test\S*)|"
    r"cargo\s+test|go\s+test|make\s+test)\b"
)
_BASH_WRAP = re.compile(r'^/bin/(?:ba)?sh\s+-lc\s+(?P<q>["\'])(?P<cmd>.*)(?P=q)$', re.S)
_STATUS = re.compile(r"^\s(succeeded|failed|exited)\b")
_WRITE_HINT = re.compile(r"\bapply_patch\b|\bapplypatch\b")

_HEADER_KEYS = {
    "model": "model",
    "reasoning effort": "effort",
    "workdir": "workdir",
    "session id": "session_id",
}


def parse_codex_log(text: str, start_line: int = 0) -> Dict[str, Any]:
    """Parse from start_line; returns header facts, ordered calls, gate,
    exec-marker coverage, and the line cursor where parsing stopped."""
    lines = text.split("\n")
    header: Dict[str, str] = {}
    if start_line == 0:
        for line in lines[:40]:
            for key, out in _HEADER_KEYS.items():
                prefix = f"{key}: "
                if line.startswith(prefix):
                    header[out] = line[len(prefix):].strip()

    calls: List[Dict[str, Any]] = []
    exec_markers = 0
    parsed = 0
    i = max(0, start_line)
    total = len(lines)
    while i < total:
        if lines[i].strip() == "exec":
            exec_markers += 1
            j = i + 1
            while j < total and not lines[j].strip():
                j += 1
            if j >= total:
                break  # marker without body: leave cursor before it for resume
            body = lines[j].strip()
            # "<command> in <cwd>" — anchor on the LAST " in " occurrence so
            # commands containing the word survive.
            cut = body.rfind(" in ")
            command = body[:cut] if cut > 0 else body
            match = _BASH_WRAP.match(command)
            if match:
                command = match.group("cmd")
            ok = None
            k = j + 1
            if k < total:
                status = _STATUS.match(lines[k])
                if status:
                    ok = status.group(1) == "succeeded"
            call: Dict[str, Any] = {
                "t": "write_file" if _WRITE_HINT.search(command) else "bash",
                "n": command.strip()[:160],
                "ok": ok if ok is not None else True,
                "ts": None,
                "ln": i,  # exec-marker line — anchors local-fill windows
            }
            if ok is None:
                call["inf"] = True  # status line missing → outcome inferred
            else:
                parsed += 1
            calls.append(call)
            i = k + 1
            continue
        i += 1

    gate = None
    for call in calls:
        if call["t"] == "bash" and "inf" not in call and _GATE_RE.search(call["n"]):
            gate = {"cmd": call["n"], "ok": call["ok"]}

    return {
        "header": header,
        "calls": calls,
        "gate": gate,
        "cursor": total,
        "exec_markers": exec_markers,
        "coverage": (parsed / exec_markers) if exec_markers else 1.0,
    }
