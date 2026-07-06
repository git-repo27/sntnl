"""Deterministic SNTNL voice panel commands stay local and table-driven."""
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_HTML = _REPO / "static" / "sntnl" / "sntnl.html"
_VOICE_JS = _REPO / "static" / "sntnl" / "js" / "voice.js"
_VOICE_COMMANDS_JS = _REPO / "static" / "sntnl" / "js" / "voiceCommands.js"
_TERM_JS = _REPO / "static" / "sntnl" / "js" / "term.js"
_THEME_JS = _REPO / "static" / "sntnl" / "js" / "theme.js"

_VOCABULARY_V1 = [
    ("open code", "OPEN CODE", "openCode"),
    ("close code", "CLOSE CODE", "closeCode"),
    ("open terminal", "OPEN TERMINAL", "openTerminal"),
    ("close terminal", "CLOSE TERMINAL", "closeTerminal"),
    ("focused mode", "FOCUSED MODE", "focusedMode"),
    ("classic mode", "CLASSIC MODE", "classicMode"),
    ("theme cyan", "THEME CYAN", "themeCyan"),
    ("theme classic", "THEME CLASSIC", "themeClassic"),
]


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_voice_commands_exact_v1_vocabulary_table():
    src = _src(_VOICE_COMMANDS_JS)
    rows = re.findall(r"\{\s*phrase: '([^']+)', label: '([^']+)', run: ([a-zA-Z0-9_]+)\s*\}", src)
    assert rows == _VOCABULARY_V1


def test_voice_commands_target_real_panel_seams():
    src = _src(_VOICE_COMMANDS_JS)
    assert "document.getElementById('code-toggle')" in src
    assert "document.getElementById('code-close')" in src
    assert "document.getElementById('code-panel')" in src
    assert "window.sntnlTerminalDock.open()" in src
    assert "window.sntnlTerminalDock.close()" in src
    assert "window.sntnlTerminalDock?.isOpen?.()" in src
    assert "document.getElementById('mode-toggle')" in src
    assert "window.sntnlTheme.apply('cyan')" in src
    assert "window.sntnlTheme.apply('amber')" in src


def test_voice_commands_use_every_word_longest_phrase_match():
    src = _src(_VOICE_COMMANDS_JS)
    assert "function normalize(text)" in src
    assert ".replace(/[^a-z0-9 ]+/g, ' ')" in src
    assert "const words = command.phrase.split(' ');" in src
    assert "words.every((word) => spoken.includes(word))" in src
    assert "command.phrase.length > best.phrase.length" in src


def test_voice_js_consults_command_matcher_before_intent_match():
    src = _src(_VOICE_JS)
    assert "from './voiceCommands.js'" in src
    command_idx = src.index("const voiceCommand = matchVoiceCommand(transcript);")
    intent_idx = src.index("showResult(transcript, matchIntent(transcript));")
    assert command_idx < intent_idx
    command_block = src[command_idx:intent_idx]
    assert "executeVoiceCommand(voiceCommand);" in command_block
    assert "showCommandResult(voiceCommand);" in command_block
    assert re.search(r"if \(voiceCommand\) \{[\s\S]+return;[\s\S]+\}", command_block)


def test_voice_js_renders_transcription_latency_from_client_fetch_timing():
    src = _src(_VOICE_JS)
    assert "function setVoiceStatusWithLatency(status, latencyMs)" in src
    assert "`${status} · ${(latencyMs / 1000).toFixed(1)}s`" in src
    assert "const transcribeStartedAt = performance.now();" in src
    assert re.search(
        r"const response = await fetch\(TRANSCRIBE_URL,[\s\S]+?const latencyMs = performance\.now\(\) - transcribeStartedAt;",
        src,
    )
    assert "setVoiceStatusWithLatency('COMMAND', latencyMs);" in src
    assert "setVoiceStatusWithLatency('HEARD', latencyMs);" in src
    assert src.count("fetch(STATS_URL") == 1


def test_voice_command_module_does_not_call_chat_or_llm_paths():
    src = _src(_VOICE_COMMANDS_JS)
    assert "fetch(" not in src
    assert "/api/chat" not in src
    assert "/api/chat_stream" not in src
    assert "llm" not in src.lower()


def test_voice_commands_are_loaded_next_to_voice_script():
    html = _src(_HTML)
    command_script = '<script type="module" src="/static/sntnl/js/voiceCommands.js"></script>'
    voice_script = '<script type="module" src="/static/sntnl/js/voice.js"></script>'
    assert command_script in html
    assert html.index(command_script) < html.index(voice_script)


def test_terminal_and_theme_public_hooks_exist():
    term_src = _src(_TERM_JS)
    theme_src = _src(_THEME_JS)
    assert "window.sntnlTerminalDock" in term_src
    assert "open: () => setDockOpen(true)" in term_src
    assert "close: () => setDockOpen(false)" in term_src
    assert "isOpen: () => isDockOpen()" in term_src
    assert "window.sntnlTheme" in theme_src
    assert "apply: (theme) => {" in theme_src
