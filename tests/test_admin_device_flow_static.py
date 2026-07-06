"""Static regressions for Add Models provider device-flow UX."""

from pathlib import Path


_REPO = Path(__file__).resolve().parent.parent
_INDEX = (_REPO / "static" / "index.html").read_text(encoding="utf-8")
_ADMIN = (_REPO / "static" / "js" / "admin.js").read_text(encoding="utf-8")
_FLOW = (_REPO / "static" / "js" / "providerDeviceFlow.js").read_text(encoding="utf-8")


def _between(src: str, start: str, end: str) -> str:
    start_idx = src.index(start)
    end_idx = src.index(end, start_idx)
    return src[start_idx:end_idx]


def test_provider_login_options_are_grouped_device_auth_options():
    assert 'value="copilot" data-logo="github" data-auth-flow="copilot">GitHub Copilot' in _INDEX
    # OpenAI and Anthropic each expose an account-login twin next to their API-key
    # entry, labelled just by provider (method shown by icon via data-method).
    assert 'value="https://api.anthropic.com" data-logo="anthropic" data-method="key">Anthropic' in _INDEX
    assert 'value="anthropic-subscription" data-logo="anthropic" data-auth-flow="anthropic-subscription" data-method="login">Anthropic' in _INDEX
    assert 'value="https://api.openai.com/v1" data-logo="openai" data-method="key">OpenAI' in _INDEX
    assert 'value="chatgpt-subscription" data-logo="openai" data-auth-flow="chatgpt-subscription" data-method="login">OpenAI' in _INDEX
    assert 'id="adm-deviceAuthStatus"' in _INDEX


def test_anthropic_subscription_is_a_browserless_device_flow():
    assert "'anthropic-subscription':" in _FLOW
    assert "/api/anthropic-subscription/device/start" in _FLOW
    assert "/api/anthropic-subscription/device/poll" in _FLOW
    assert "browserless: true" in _FLOW
    # admin.js shows a connecting spinner (no user-code panel) for browserless flows.
    auth_block = _between(_ADMIN, "async function _startProviderDeviceAuth", "// Local \"Add\" button")
    assert "config.browserless" in auth_block
    assert "Connecting " in auth_block


def test_account_login_form_has_connect_call_to_action():
    # An account-login provider must present an explicit "Connect" action, not a
    # generic "Add" behind two readonly/disabled textboxes (which read as broken).
    form_block = _between(_ADMIN, "function _setApiFormForProvider()", "// Method icons")
    assert "addBtn.textContent = 'Connect'" in form_block
    assert "Click Connect" in form_block


def test_grouped_providers_render_method_icons():
    menu_block = _between(_ADMIN, "function _renderPickerMenu()", "function _syncPickerCurrent()")
    assert "o.dataset.method" in menu_block
    assert "adm-provider-method" in menu_block


def test_setup_slash_command_knows_anthropic_subscription():
    slash = (_REPO / "static" / "js" / "slashCommands.js").read_text(encoding="utf-8")
    # Listed as a connectable provider on the /setup surface…
    providers_block = _between(slash, "const SETUP_DEVICE_AUTH_PROVIDERS", "const SETUP_PROVIDER_HINT_NAMES")
    assert "'anthropic-subscription'" in providers_block
    # …dispatchable as a subcommand (otherwise: "Unknown subcommand")…
    assert "'anthropic-subscription': { help:" in slash
    # …and the browserless flow prints a connect message instead of a user code.
    flow_block = _between(slash, "async function _setupProviderDeviceFlow", "async function _cmdSetup")
    assert "config.browserless" in flow_block


def test_provider_selection_is_inert_and_add_button_starts_device_flow():
    change_block = _between(_ADMIN, "provider.addEventListener('change'", "urlInput.addEventListener('input'")
    add_block = _between(_ADMIN, "el('adm-epAddBtn').addEventListener('click'", "async function _startProviderDeviceAuth")

    assert "_startProviderDeviceAuth" not in change_block
    assert "_startProviderDeviceAuth(deviceAuthProvider" in add_block


def test_device_auth_selection_disables_and_dims_api_test_button():
    form_block = _between(_ADMIN, "function _setApiFormForProvider()", "function _renderPickerMenu()")

    assert "testBtn.disabled = true" in form_block
    assert "testBtn.style.opacity = '0.45'" in form_block
    assert "testBtn.style.cursor = 'not-allowed'" in form_block
    assert "testBtn.disabled = false" in form_block
    assert "testBtn.style.opacity = ''" in form_block
    assert "testBtn.style.cursor = ''" in form_block


def test_device_auth_keeps_manual_auth_button_without_auto_opening_tab():
    auth_block = _between(_ADMIN, "async function _startProviderDeviceAuth", "// Local \"Add\" button")

    assert "Authorize with OpenAI" in auth_block
    assert "Authorize on GitHub" in auth_block
    assert "adm-copilot-panel" in auth_block
    assert "adm-device-auth-copy" in auth_block
    assert "openWindow: () => {}" in auth_block
    assert "A new tab opened" not in auth_block


def test_loud_oauth_copy_and_removed_button_hooks_do_not_return():
    forbidden = [
        "Click Add to start",
        "uses account sign-in",
        "Uses ChatGPT/Codex OAuth, not an OpenAI API key.",
        "adm-chatgptStatus",
        "adm-chatgptConnectBtn",
        "adm-copilotConnectBtn",
        "adm-copilotStatus",
    ]
    for needle in forbidden:
        assert needle not in _INDEX
        assert needle not in _ADMIN
