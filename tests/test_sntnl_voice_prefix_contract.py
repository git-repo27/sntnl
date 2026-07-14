"""Prefix-capture voice commands stay deterministic and voice-owned."""
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_VOICE_CORE_JS = _REPO / "static" / "shared" / "voiceCore.js"
_VOICE_JS = _REPO / "static" / "sntnl" / "js" / "voice.js"
_VOICE_COMMANDS_JS = _REPO / "static" / "sntnl" / "js" / "voiceCommands.js"
_BRAIN_SEARCH_JS = _REPO / "static" / "sntnl" / "js" / "brainSearch.js"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_prefix_command_table_is_exact_and_imports_brain_search_hook():
    src = _src(_VOICE_COMMANDS_JS)
    rows = re.findall(r"\{\s*prefix: '([^']+)', label: '([^']+)', run: ([a-zA-Z0-9_]+)\s*\}", src)
    assert rows == [
        ("deep research", "DEEP RESEARCH", "runDeepResearch"),
        ("search brain", "SEARCH BRAIN", "runBrainVoiceSearch"),
    ]
    assert "import { runVoiceSearch } from './brainSearch.js';" in src


def test_matcher_returns_unified_shape_with_exact_precedence_and_prefix_capture():
    src = _src(_VOICE_COMMANDS_JS)
    exact_loop = src.index("for (const command of COMMANDS)")
    exact_return = src.index("return { command: best, capture: null };")
    prefix_loop = src.index(
        "for (const command of [...PREFIX_COMMANDS].sort((a, b) => b.prefix.length - a.prefix.length))"
    )
    assert exact_loop < exact_return < prefix_loop

    assert "spoken.startsWith(command.prefix + ' ')" in src
    assert "const capture = spoken.slice(command.prefix.length + 1).trim();" in src
    assert "if (capture) return { command, capture };" in src
    assert "return null;" in src[prefix_loop:]


def test_execute_voice_command_passes_capture_and_returns_runner_result():
    src = _src(_VOICE_COMMANDS_JS)
    assert "export function executeVoiceCommand(match)" in src
    assert "if (!match?.command?.run) return null;" in src
    assert "return match.command.run(match.capture);" in src


def test_deep_research_posts_query_and_returns_voice_rendering_result_contract():
    src = _src(_VOICE_COMMANDS_JS)
    assert "const RESEARCH_URL = '/api/research/start';" in src
    assert "export async function runDeepResearch(topic)" in src
    assert "const query = String(topic || '').trim();" in src
    assert "fetch(RESEARCH_URL" in src
    assert "method: 'POST'" in src
    assert "credentials: 'same-origin'" in src
    assert "'Content-Type': 'application/json'" in src
    assert "body: JSON.stringify({ query })" in src
    assert "return { ok: true, label: 'DEEP RESEARCH', ack: 'research started' };" in src
    assert "return { ok: false, label: 'NO MODEL CONNECTED', ack: 'no model connected' };" in src


def test_brain_search_exports_voice_hook_and_command_runner_uses_it_immediately():
    brain_src = _src(_BRAIN_SEARCH_JS)
    assert "export function runVoiceSearch(query)" in brain_src
    assert "const clean = String(query || '').trim();" in brain_src
    assert "if (refs.input) refs.input.value = clean;" in brain_src
    assert "window.clearTimeout(debounceTimer);" in brain_src
    assert "debounceTimer = null;" in brain_src
    assert "return runSearch(clean);" in brain_src

    command_src = _src(_VOICE_COMMANDS_JS)
    assert "export async function runBrainVoiceSearch(capture)" in command_src
    assert "if (await runVoiceSearch(query))" in command_src
    assert "return { ok: true, label: 'SEARCH BRAIN', ack: 'searching' };" in command_src
    assert "return { ok: false, label: 'SEARCH FAILED', ack: 'search failed' };" in command_src


def test_voice_js_uses_match_shape_and_renders_prefix_capture_before_async_result():
    voice = _src(_VOICE_JS)
    core = _src(_VOICE_CORE_JS)
    assert "function showCommandResult(command, capture = null)" in voice
    assert "const suffix = capture ? ` · ${capture}` : '';" in voice
    assert "refs.resultText.textContent = `⌁ ${command.label}${suffix}`;" in voice

    command_idx = core.index("const voiceCommand = options.matchCommand(transcript);")
    intent_idx = core.index("setStatusWithLatency('HEARD', latencyMs, payload.engine);")
    command_block = core[command_idx:intent_idx]

    assert "const commandResult = options.runCommand(voiceCommand);" in command_block
    assert "options.onCommandResult(voiceCommand.command, voiceCommand.capture);" in command_block
    assert "options.speak(options.ackPhraseForCommand(voiceCommand.command));" in command_block
    assert "handleCommandRunResult(commandResult, voiceCommand);" in command_block
    assert "showCommandResult(voiceCommand);" not in command_block
    assert "ackPhraseForCommand(voiceCommand));" not in command_block

    show_idx = command_block.index("options.onCommandResult(voiceCommand.command, voiceCommand.capture);")
    async_idx = command_block.index("handleCommandRunResult(commandResult, voiceCommand);")
    assert show_idx < async_idx


def test_voice_js_failure_result_from_prefix_runner_updates_strip_and_ack():
    src = _src(_VOICE_CORE_JS)
    assert "function handleCommandRunResult(commandResult, voiceCommand)" in src
    result_idx = src.index("function handleCommandRunResult(commandResult, voiceCommand)")
    result_block = src[result_idx:src.index("async function handleTranscriptionPayload")]
    assert "if (!voiceCommand.capture) return;" not in result_block
    assert "if (result?.ok === false && result.label) {" in result_block
    assert "setStatus(result.label);" in result_block
    assert "options.onCommandResult({ label: result.label }, null);" in result_block
    assert "if (result?.ack)" in result_block
    assert "options.speak(result.ack);" in result_block
