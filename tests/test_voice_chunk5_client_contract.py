"""Chunk 5 browser voice caches and endpoint commands stay truthful."""

from pathlib import Path


_REPO = Path(__file__).resolve().parent.parent
_TTS_AI_JS = _REPO / "static" / "js" / "tts-ai.js"
_CLASSIC_VOICE_JS = _REPO / "static" / "js" / "voiceClassic.js"
_MARKET_JS = _REPO / "static" / "js" / "market.js"
_VOICE_CORE_JS = _REPO / "static" / "shared" / "voiceCore.js"
_HUD_VOICE_JS = _REPO / "static" / "sntnl" / "js" / "voice.js"
_VOICE_COMMANDS_JS = _REPO / "static" / "sntnl" / "js" / "voiceCommands.js"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_tts_client_cache_key_covers_synthesis_profile_and_strong_text_digest():
    src = _src(_TTS_AI_JS)

    assert "async getCacheKey(text)" in src
    assert "window.crypto.subtle.digest('SHA-256', textBytes)" in src
    assert "provider: this._provider" in src
    assert "model: this._model" in src
    assert "voice: this._voice" in src
    assert "speed: this.playbackSpeed" in src
    assert "const cacheKey = await this.getCacheKey(plainText);" in src


def test_tts_client_cache_is_bounded_lru_and_revokes_replaced_or_evicted_urls():
    src = _src(_TTS_AI_JS)

    assert "const MAX_TTS_CACHE_ENTRIES = 32;" in src
    assert "this.cache.delete(cacheKey);" in src
    assert "this.cache.set(cacheKey, audioUrl);" in src
    assert "while (this.cache.size > MAX_TTS_CACHE_ENTRIES)" in src
    assert "const oldestKey = this.cache.keys().next().value;" in src
    assert "URL.revokeObjectURL(replacedUrl);" in src
    assert "URL.revokeObjectURL(evictedUrl);" in src


def test_classic_tts_refresh_clears_stale_browser_mode_and_play_fails_closed():
    src = _src(_TTS_AI_JS)

    availability_block = src.split("async checkAvailability()", 1)[1].split(
        "extractPlainText(content)", 1
    )[0]
    assert "this.useBrowserTTS = false;" in availability_block
    assert "this.browserVoice = '';" in availability_block
    assert "if (stats.browser_mode === true)" in availability_block
    assert "if (stats.provider === 'browser')" not in availability_block

    play_block = src.split("async play(text)", 1)[1].split("_playBrowser(plainText)", 1)[0]
    assert play_block.index("if (!this.available) return;") < play_block.index(
        "if (this.useBrowserTTS)"
    )


def test_hud_tts_requires_server_readiness_instead_of_browser_mode():
    src = _src(_HUD_VOICE_JS)

    assert "state.ttsAvailable = stats.server_available === true;" in src
    assert "state.ttsAvailable = Boolean(stats.available);" not in src


def test_endpoint_backed_hud_commands_await_response_before_selecting_ack():
    src = _src(_VOICE_COMMANDS_JS)

    assert "export async function runMarketBrief()" in src
    assert "const response = await fetch(BRIEF_URL" in src
    assert "if (response.ok)" in src
    assert "return { ok: true, label: 'MARKET BRIEF', ack: 'market brief started' };" in src
    assert "return { ok: false, label: 'BRIEF RUNNING', ack: 'brief already running' };" in src
    assert "return { ok: false, label: 'BRIEF FAILED', ack: 'brief failed' };" in src
    assert "fetch(BRIEF_URL, { method: 'POST', credentials: 'same-origin' }).catch" not in src

    # Deep research is the only other endpoint-backed runner in this module;
    # it already follows the same response-gated result contract.
    assert "const response = await fetch(RESEARCH_URL" in src
    assert src.count("fetch(") == src.count("await fetch(") == 2
    assert "if (await runVoiceSearch(query))" in src
    assert "return { ok: false, label: 'SEARCH FAILED', ack: 'search failed' };" in src


def test_shared_core_waits_for_structured_command_result_before_speaking_ack():
    src = _src(_VOICE_CORE_JS)

    assert "const returnsResult = commandResult !== null && commandResult !== undefined;" in src
    assert "if (voiceCommand.capture || returnsResult)" in src
    assert "handleCommandRunResult(commandResult, voiceCommand);" in src
    assert "if (result?.ack)" in src
    assert "options.speak(result.ack);" in src
    assert "if (!voiceCommand.capture) return;" not in src
    assert "options.speak('command failed');" in src


def test_classic_market_command_propagates_the_awaited_endpoint_outcome():
    classic_src = _src(_CLASSIC_VOICE_JS)
    market_src = _src(_MARKET_JS)

    assert "const result = await runBriefing();" in classic_src
    assert "if (result?.ok)" in classic_src
    assert "ack: 'market brief started'" in classic_src
    assert "ack: 'brief already running'" in classic_src
    assert "ack: 'brief failed'" in classic_src
    assert "await postBriefRun();" in market_src
    assert "return { ok: true };" in market_src
    assert "return { ok: false, reason: 'already-running' };" in market_src
    assert "return { ok: false, reason: 'failed' };" in market_src
