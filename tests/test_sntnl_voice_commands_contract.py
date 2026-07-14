"""Deterministic SNTNL voice panel commands stay local and table-driven."""
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_HTML = _REPO / "static" / "sntnl" / "sntnl.html"
_INDEX_HTML = _REPO / "static" / "index.html"
_VOICE_CORE_JS = _REPO / "static" / "shared" / "voiceCore.js"
_VOICE_JS = _REPO / "static" / "sntnl" / "js" / "voice.js"
_VOICE_CLASSIC_JS = _REPO / "static" / "js" / "voiceClassic.js"
_VOICE_COMMANDS_JS = _REPO / "static" / "sntnl" / "js" / "voiceCommands.js"
_TERM_JS = _REPO / "static" / "sntnl" / "js" / "term.js"
_THEME_JS = _REPO / "static" / "sntnl" / "js" / "theme.js"

_VOCABULARY_V1 = [
    ("open code", "OPEN CODE", "openCode"),
    ("close code", "CLOSE CODE", "closeCode"),
    ("open terminal", "OPEN TERMINAL", "openTerminal"),
    ("close terminal", "CLOSE TERMINAL", "closeTerminal"),
    ("focused mode", "FOCUSED MODE", "focusedMode"),
    # "classic mode" removed (chunk-1 sweep P2): #mode-toggle's aria-label
    # never contains "classic" on the HUD page, so the entry could never
    # act — it only echoed a false success strip.
    ("theme cyan", "THEME CYAN", "themeCyan"),
    ("theme classic", "THEME CLASSIC", "themeClassic"),
    ("market brief", "MARKET BRIEF", "runMarketBrief"),
]


def test_market_brief_command_posts_to_brief_route_only():
    src = _src(_VOICE_COMMANDS_JS)
    assert "const BRIEF_URL = '/api/sntnl/brief/run';" in src
    assert "fetch(BRIEF_URL" in src
    assert "credentials: 'same-origin'" in src
    assert "/api/chat" not in src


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
    core_src = _src(_VOICE_CORE_JS)
    voice_src = _src(_VOICE_JS)
    assert "from './voiceCommands.js'" in voice_src
    assert "matchCommand: matchVoiceCommand" in voice_src
    assert "runCommand: executeVoiceCommand" in voice_src
    command_idx = core_src.index("const voiceCommand = options.matchCommand(transcript);")
    intent_idx = core_src.index("const intentMatch = options.matchIntent(transcript);")
    assert command_idx < intent_idx
    command_block = core_src[command_idx:intent_idx]
    assert "options.runCommand(voiceCommand);" in command_block
    assert "options.onCommandResult(voiceCommand.command, voiceCommand.capture);" in command_block
    assert re.search(r"if \(voiceCommand\) \{[\s\S]+return;[\s\S]+\}", command_block)


def test_voice_js_dictation_triggers_are_exact_and_require_remainder():
    src = _src(_VOICE_CORE_JS)
    assert "const DICTATION_TRIGGERS = ['note', 'capture', 'remember'];" in src
    assert "const NOTE_TITLE_MAX_CHARS = 60;" in src
    assert "function parseDictatedNote(transcript)" in src
    assert "const raw = String(transcript || '').trim();" in src
    assert "const [trigger, ...words] = spoken.split(' ');" in src
    assert "if (!DICTATION_TRIGGERS.includes(trigger) || words.length === 0) return null;" in src
    assert "return { content: remainder, title: titleFromDictation(remainder) };" in src


def test_voice_js_checks_dictation_before_panel_commands_and_intents():
    src = _src(_VOICE_CORE_JS)
    dictation_idx = src.index("const dictatedNote = parseDictatedNote(transcript);")
    command_idx = src.index("const voiceCommand = options.matchCommand(transcript);")
    intent_idx = src.index("const intentMatch = options.matchIntent(transcript);")
    assert dictation_idx < command_idx < intent_idx
    dictation_block = src[dictation_idx:command_idx]
    assert "const captured = await captureDictatedNote(dictatedNote);" in dictation_block
    assert "setStatusWithLatency('CAPTURED', performance.now() - transcribeStartedAt, payload.engine);" in dictation_block
    assert "options.onDictationResult();" in dictation_block
    assert "setStatus('CAPTURE FAILED');" in dictation_block
    assert re.search(r"if \(dictatedNote\) \{[\s\S]+return;[\s\S]+\}", dictation_block)


def test_voice_js_posts_dictated_notes_to_existing_notes_api_with_auth_cookie():
    src = _src(_VOICE_CORE_JS)
    assert "const NOTE_CAPTURE_URL = '/api/notes';" in src
    assert "function captureDictatedNote(dictatedNote)" in src
    assert "fetch(NOTE_CAPTURE_URL" in src
    assert "method: 'POST'" in src
    assert "credentials: 'same-origin'" in src
    assert "'Content-Type': 'application/json'" in src
    assert "title: dictatedNote.title" in src
    assert "content: dictatedNote.content" in src
    assert "source: 'voice'" in src
    assert src.count("fetch(NOTE_CAPTURE_URL") == 1


def test_voice_js_dictation_result_rendering_stays_text_content_only():
    src = _src(_VOICE_JS)
    assert "function showDictationResult()" in src
    assert "refs.resultText.textContent = '✎ CAPTURED';" in src
    assert "refs.resultAction.textContent = '';" in src
    assert ".innerHTML" not in src


def test_voice_js_drives_the_core_orb_through_the_full_voice_lifecycle():
    # Feature 5 (dynamic orbital UI): the orb must reflect every voice phase —
    # listening while recording (pre-existing), thinking while the server
    # transcribes, and an executing pulse when a command fires or a dictation
    # lands. Mirrors the wire.js triggerCoreCompletion() pulse pattern.
    src = _src(_VOICE_JS)
    assert "import { pulse, setCoreState } from './core.js';" in src
    assert "onPhase: setHudPhase" in src
    assert "setCoreState('thinking');" in src
    assert "function flashCoreExecuting()" in src
    flash_idx = src.index("function flashCoreExecuting()")
    flash_block = src[flash_idx:flash_idx + 400]
    assert "pulse();" in flash_block
    assert "setCoreState('executing');" in flash_block
    # both action paths flash the orb through core hooks
    assert "onExecute: flashCoreExecuting" in src
    assert "onDictationDelivered: flashCoreExecuting" in src


def test_voice_js_fetches_and_plays_short_tts_acks_after_command_and_dictation():
    src = _src(_VOICE_JS)
    assert "const TTS_STATS_URL = '/api/tts/stats';" in src
    assert "const TTS_SYNTH_URL = '/api/tts/synthesize';" in src
    assert "function ackPhraseForCommand(command)" in src
    assert "async function ensureTtsAvailable()" in src
    assert "async function speakAck(phrase)" in src
    assert "fetch(TTS_STATS_URL" in src
    assert "fetch(TTS_SYNTH_URL" in src
    assert "method: 'POST'" in src
    assert "credentials: 'same-origin'" in src
    assert "'Content-Type': 'application/json'" in src
    assert "body: JSON.stringify({ text: phrase })" in src
    assert "new Audio(audioUrl)" in src
    assert "audio.play().catch(() => {" in src

    core_src = _src(_VOICE_CORE_JS)
    dictation_block = core_src[core_src.index("const dictatedNote = parseDictatedNote"):core_src.index("const voiceCommand")]
    assert "options.speak('captured');" in dictation_block

    command_block = core_src[core_src.index("const voiceCommand = options.matchCommand"):]
    assert "options.speak(options.ackPhraseForCommand(voiceCommand.command));" in command_block


def test_voice_js_renders_transcription_latency_from_client_fetch_timing():
    src = _src(_VOICE_CORE_JS)
    assert "function setStatusWithLatency(status, latencyMs, engine)" in src
    assert "const engineLabel = engine ? ` · ${engine}` : '';" in src
    assert "`${status} · ${(latencyMs / 1000).toFixed(1)}s${engineLabel}`" in src
    assert "const transcribeStartedAt = performance.now();" in src
    assert re.search(
        r"const response = await fetch\(TRANSCRIBE_URL,[\s\S]+?const latencyMs = performance\.now\(\) - transcribeStartedAt;",
        src,
    )
    assert "setStatusWithLatency('CAPTURED', performance.now() - transcribeStartedAt, payload.engine);" in src
    assert "setStatusWithLatency('COMMAND', latencyMs, payload.engine);" in src
    assert "setStatusWithLatency('HEARD', latencyMs, payload.engine);" in src
    assert src.count("fetch(STATS_URL") == 1


def test_voice_js_adds_vad_backed_tap_to_talk_without_moving_transcribe_url():
    src = _src(_VOICE_CORE_JS)
    assert "const TRANSCRIBE_URL = '/api/stt/transcribe';" in src
    assert "const VAD_PROBE_URL = '/api/stt/vad-probe';" in src
    assert "const TAP_TOGGLE_MAX_MS =" in src
    assert "const VAD_CHUNK_MS =" in src
    assert "const TAP_SILENT_PROBES_TO_STOP =" in src
    assert "function activateTapMode()" in src
    assert "function queueVadProbe(blob)" in src
    assert "fetch(VAD_PROBE_URL" in src
    assert "credentials: 'same-origin'" in src
    assert "form.append('file', blob, 'vad-chunk.webm');" in src
    assert "state.tapSilentProbes >= TAP_SILENT_PROBES_TO_STOP" in src


def test_voice_js_quick_space_toggles_tap_mode_but_hold_release_still_stops_recording():
    src = _src(_VOICE_CORE_JS)
    assert "state.spacePressedAt = performance.now();" in src
    assert "const pressMs = performance.now() - state.spacePressedAt;" in src
    assert "if (pressMs <= TAP_TOGGLE_MAX_MS)" in src
    assert "activateTapMode();" in src
    assert "state.pendingTapMode = true;" in src
    assert re.search(r"state\.spaceHeld = true;\s+startRecording\(\);", src)
    tap_branch = src.index("if (pressMs <= TAP_TOGGLE_MAX_MS)")
    hold_stop_matches = list(re.finditer(
        r"if \(state\.recorder\) \{\s+event\.preventDefault\(\);\s+stopRecording\(false\);\s+\}",
        src,
    ))
    assert hold_stop_matches
    hold_stop_branch = hold_stop_matches[-1].start()
    assert tap_branch < hold_stop_branch


def test_voice_js_tap_mode_has_distinct_status_and_unavailable_countdown_fallback():
    src = _src(_VOICE_CORE_JS)
    assert "const TAP_FALLBACK_MAX_MS =" in src
    assert "function activateTapFallback()" in src
    assert "function updateTapFallbackCountdown()" in src
    assert "setVoiceStatus('LISTENING · auto');" in src
    assert "setVoiceStatus(`LISTENING · auto ${remainingSeconds}s`);" in src
    assert re.search(r"if \(!response\.ok\) \{\s+activateTapFallback\(\);\s+return;\s+\}", src)
    assert ".innerHTML" not in src


def test_voice_js_streaming_uses_same_origin_stt_websocket_literal():
    src = _src(_VOICE_CORE_JS)
    assert "new WebSocket('/api/stt/stream')" in src
    assert "state.streamingAvailable = state.available && Boolean(stats.streaming);" in src
    assert "state.streamSocket.send(event.data);" in src
    assert "new WebSocket(" not in _src(_VOICE_JS)


def test_voice_js_streaming_partials_render_as_text_content():
    core_src = _src(_VOICE_CORE_JS)
    voice_src = _src(_VOICE_JS)
    assert "function showStreamingPartial(partialText)" in voice_src
    partial_idx = core_src.index("if (payload.type === 'partial')")
    final_idx = core_src.index("if (payload.type === 'final')")
    partial_block = core_src[partial_idx:final_idx]
    assert "options.onPartial(payload.text);" in partial_block
    assert "refs.resultText.textContent = `“${partial}”`;" in voice_src
    assert ".innerHTML" not in voice_src


def test_voice_js_streaming_sends_end_message_on_stop_and_skips_post_for_final():
    src = _src(_VOICE_CORE_JS)
    assert "state.streamSocket.send(JSON.stringify({ type: 'end' }));" in src
    stream_idx = src.index("const streamPayload = await Promise.race([")
    fetch_idx = src.index("const response = await fetch(TRANSCRIBE_URL")
    stream_block = src[stream_idx:fetch_idx]
    assert "await handleTranscriptionPayload(streamPayload, transcribeStartedAt, latencyMs);" in stream_block
    assert "return;" in stream_block
    assert "engine: '4070'" in src


def test_voice_js_streaming_falls_back_to_buffered_post_before_final():
    src = _src(_VOICE_CORE_JS)
    assert "function markStreamFailed(reason)" in src
    assert "markStreamFailed(`socket closed (code ${event.code}) before final`)" in src
    stream_idx = src.index("const streamPayload = await Promise.race([")
    fetch_idx = src.index("const response = await fetch(TRANSCRIBE_URL")
    stream_block = src[stream_idx:fetch_idx]
    assert "if (streamPayload) {" in stream_block
    assert "form.append('file', blob, 'voice.webm');" in stream_block


def test_voice_js_streaming_final_await_has_watchdog_timeout():
    # A black-holed tunnel emits neither final nor close; the await must not
    # hang the utterance — timeout resolves null and the buffered POST runs.
    src = _src(_VOICE_CORE_JS)
    assert "const STREAM_FINAL_TIMEOUT_MS = 4000;" in src
    stream_idx = src.index("const streamPayload = await Promise.race([")
    fetch_idx = src.index("const response = await fetch(TRANSCRIBE_URL")
    stream_block = src[stream_idx:fetch_idx]
    assert "streamFinalPromise," in stream_block
    assert "window.setTimeout(() => resolve(null), STREAM_FINAL_TIMEOUT_MS)" in stream_block
    assert "if (!streamPayload) markStreamFailed('final watchdog expired');" in stream_block


def test_voice_js_stream_connect_watchdog_fails_fast():
    # A filtering proxy/tunnel hop can complete the server-side upgrade while
    # never delivering the 101 to the browser — the socket then sits in
    # CONNECTING forever. The connect watchdog must fail the stream early so
    # the buffered POST fallback fires fast instead of eating the 4s final
    # watchdog on every utterance.
    src = _src(_VOICE_CORE_JS)
    assert "const STREAM_CONNECT_TIMEOUT_MS = 1500;" in src
    assert "state.streamConnectTimer = window.setTimeout(() => {" in src
    assert "socket.readyState === WebSocket.CONNECTING" in src
    assert "function clearStreamConnectTimer()" in src
    # the timer must be disarmed once the socket opens
    open_idx = src.index("socket.addEventListener('open'")
    open_block = src[open_idx:src.index("socket.addEventListener('message'")]
    assert "clearStreamConnectTimer();" in open_block


def test_dictation_targets_any_focused_editable_with_safe_precedence():
    # Ctrl+hotkey dictates into whatever editable has focus (chat boxes,
    # panel inputs, contenteditables). xterm and CodeMirror must keep their
    # dedicated seams — raw insertion corrupts their internal state — so
    # their checks come BEFORE the generic field resolution.
    voice_src = _src(_VOICE_JS)
    core_src = _src(_VOICE_CORE_JS)
    resolve_idx = voice_src.index("function resolveHudDictationTarget(target)")
    resolve_block = voice_src[resolve_idx:voice_src.index("function onRecordingStart")]
    term_idx = resolve_block.index(".term-xterm")
    cm_idx = resolve_block.index(".CodeMirror")
    field_idx = resolve_block.index("resolveDictationField(target)")
    assert term_idx < cm_idx < field_idx
    # password fields are never dictation targets
    assert 'input[type="password"]' not in core_src
    assert "input:not([type])" in core_src
    # inserted text must fire an input event so listeners react
    insert_idx = core_src.index("function insertIntoEditable")
    insert_block = core_src[insert_idx:core_src.index("function deliverDictation")]
    assert "el.setRangeText(text, start, end, 'end');" in insert_block
    assert "new Event('input', { bubbles: true })" in insert_block


def test_hardcoded_say_commands_skip_the_converse_path():
    # "tell me about yourself" answers from a canned line: no model call, no
    # THINKING state — the reply is shown and spoken straight off the match.
    commands_src = _src(_VOICE_COMMANDS_JS)
    assert "export const SELF_INTRO" in commands_src
    assert "{ phrase: 'tell me about yourself', label: 'INTRODUCTION', say: SELF_INTRO }" in commands_src
    assert "{ phrase: 'introduce yourself', label: 'INTRODUCTION', say: SELF_INTRO }" in commands_src

    voice_src = _src(_VOICE_CORE_JS)
    say_idx = voice_src.index("voiceCommand.command.say")
    converse_idx = voice_src.index("converse(transcript);")
    assert say_idx < converse_idx
    say_block = voice_src[say_idx:voice_src.index("if (voiceCommand) {", say_idx)]
    assert "options.onConverseReply(voiceCommand.command.say);" in say_block
    assert "options.speak(voiceCommand.command.say);" in say_block
    assert "converse(" not in say_block


def test_voice_command_module_does_not_call_chat_or_llm_paths():
    # Amended with the "market brief" command (feature 2): commands stay off
    # every chat/LLM path, but deterministic loopback POSTs for the brief and
    # research routes are sanctioned. Any other fetch target must fail here.
    src = _src(_VOICE_COMMANDS_JS)
    assert src.count("fetch(") == 2
    assert src.count("fetch(BRIEF_URL") == 1
    assert src.count("fetch(RESEARCH_URL") == 1
    assert "const RESEARCH_URL = '/api/research/start';" in src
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


def test_voice_js_converses_with_local_brain_on_unmatched_speech():
    """Voice conversation (operator 2026-07-07, local-first): speech that is
    not a dictation, command, or deck intent goes to /api/sntnl/converse and
    the reply is spoken through the TTS ack path."""
    src = _src(_VOICE_CORE_JS)
    assert "const CONVERSE_URL = '/api/sntnl/converse';" in src
    assert "async function converse(text)" in src
    # precedence: dictation → commands → deck intents → converse
    intent_idx = src.index("const intentMatch = options.matchIntent(transcript);")
    converse_idx = src.index("converse(transcript);")
    assert intent_idx < converse_idx
    assert "fetch(CONVERSE_URL" in src
    assert "options.speak(reply);" in src
    assert "'NO LOCAL MODEL'" in src
    assert "options.onConverseReply(reply);" in src
    assert ".innerHTML" not in _src(_VOICE_JS)


def test_voice_core_exports_shared_page_agnostic_api():
    src = _src(_VOICE_CORE_JS)
    assert "export function createVoiceCore" in src
    assert "export function applyVoicePrefsToCore" in src
    assert "export function resolveDictationField" in src
    assert "export function insertIntoEditable" in src
    assert "export function deliverDictation" in src
    assert "export function normalize" in src
    assert "export function formatVoiceHotkey" in src


def test_voice_js_imports_core_and_leaves_recorder_lifecycle_shared():
    src = _src(_VOICE_JS)
    assert "from '../../shared/voiceCore.js'" in src
    assert "createVoiceCore({" in src
    assert "new MediaRecorder(" not in src
    assert "STREAM_CONNECT_TIMEOUT_MS" not in src
    assert "STREAM_FINAL_TIMEOUT_MS" not in src


def test_classic_voice_markup_and_module_are_wired():
    html = _src(_INDEX_HTML)
    classic_script = '<script type="module" src="/static/js/voiceClassic.js"></script>'
    assert 'id="classic-voice-pill"' in html
    assert 'id="classic-voice-status"' in html
    assert 'id="classic-voice-mic"' in html
    assert 'id="classic-voice-toast"' in html
    assert 'id="classic-voice-transcript"' in html
    assert 'id="classic-voice-reply"' in html
    assert classic_script in html
    assert html.index(classic_script) < html.index('<script type="module" src="/static/app.js')


def test_classic_voice_has_hold_dictate_and_escape_wiring_through_core():
    src = _src(_VOICE_CLASSIC_JS)
    assert "createVoiceCore({" in src
    assert "holdSpaceLabel" in src
    assert "dictateSpaceLabel" in src
    assert "Ctrl+Space" in src
    assert "resolveClassicDictationTarget" in src
    assert "document.getElementById('message')" in src
    assert "event.code === 'Escape'" not in src


def test_classic_voice_command_table_is_deterministic_and_off_chat_paths():
    src = _src(_VOICE_CLASSIC_JS)
    assert "{ phrase: 'open market', label: 'OPEN MARKET', run: openMarketCommand }" in src
    assert "{ phrase: 'market brief', label: 'MARKET BRIEF', run: runMarketBriefCommand }" in src
    assert "{ phrase: 'open cookbook', label: 'OPEN COOKBOOK', run: openCookbookCommand }" in src
    assert "{ phrase: 'open features', label: 'OPEN FEATURES', run: openFeaturesCommand }" in src
    assert "{ phrase: 'tell me about yourself', label: 'INTRODUCTION', say: SELF_INTRO }" in src
    assert "{ prefix: 'search brain', label: 'SEARCH BRAIN', run: runBrainVoiceSearch }" in src
    assert "{ prefix: 'deep research', label: 'DEEP RESEARCH', run: runDeepResearch }" in src
    assert "const BRAIN_SEARCH_URL = '/api/sntnl/brain/search';" in src
    assert "const RESEARCH_URL = '/api/research/start';" in src
    assert "/api/chat" not in src
    assert "/api/chat_stream" not in src
    assert "llm" not in src.lower()


def test_classic_voice_transcripts_and_replies_are_text_content_only():
    src = _src(_VOICE_CLASSIC_JS)
    assert "refs.transcript.textContent" in src
    assert "refs.reply.textContent" in src
    assert ".innerHTML" not in src
