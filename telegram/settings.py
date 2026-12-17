"""Settings tab for the Telegram source."""

from typing import Any

from shelfmark.plugin_api import (
    ActionButton,
    CheckboxField,
    HeadingField,
    NumberField,
    SettingsField,
    TagListField,
    TextField,
    register_settings,
)

from .client import (
    DEFAULT_BRIDGE_URL,
    DEFAULT_DOWNLOAD_DIR,
    BridgeClient,
    BridgeError,
    build_client,
)


def _test_bridge(current_values: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ask the bridge for its health and the chats it can see.

    The bridge has no credentials, so there is no stored secret that this button could send
    to an address the user just edited. The form's URL is used when it has one.
    """
    values = current_values or {}
    from shelfmark.plugin_api import config

    url = str(
        values["TELEGRAM_BRIDGE_URL"]
        if "TELEGRAM_BRIDGE_URL" in values
        else config.get("TELEGRAM_BRIDGE_URL", "")
    )
    client = build_client(url)
    if client is None:
        return {"success": False, "message": "Bridge URL must start with http:// or https://"}
    try:
        health = client.health()
        if not health.get("ok"):
            detail = health.get("detail") or health.get("status") or "not ready"
            return {
                "success": False,
                "message": f"Bridge is up but Telegram is not usable: {detail}",
            }
        chats = client.chats()
    except BridgeError as exc:
        return {"success": False, "message": str(exc)}
    account = health.get("account")
    who = f" as {account}" if account else ""
    return {
        "success": True,
        "message": (
            f"Connected{who} (bridge {health.get('version', '?')}); "
            f"{len(chats)} chats visible{_index_summary(client)}"
        ),
    }


def _index_summary(client: BridgeClient) -> str:
    """What the bridge has indexed so far; empty for a bridge without ``GET /index``."""
    try:
        states = client.index()
    except BridgeError:
        return ""
    if not states:
        return ", nothing indexed yet (the first search of a chat starts it)"
    files = sum(int(state.get("documents") or 0) for state in states)
    pending = sum(1 for state in states if state.get("phase") != "ready")
    waiting = f", {pending} still indexing" if pending else ""
    return f"; {files} files indexed in {len(states)} chats{waiting}"


@register_settings("telegram_config", "Telegram", icon="download", order=49)
def telegram_settings() -> list[SettingsField]:
    enabled = {"field": "TELEGRAM_ENABLED", "value": True}
    return [
        HeadingField(
            key="telegram_heading",
            title="Telegram via telegram-bridge",
            description=(
                "Search the file names of ebooks and audiobooks in Telegram chats and download "
                "them, through a telegram-bridge service. The bridge's download folder must be "
                "visible to Shelfmark at the same path."
            ),
        ),
        CheckboxField(
            key="TELEGRAM_ENABLED",
            label="Enable the Telegram source",
            default=False,
        ),
        TextField(
            key="TELEGRAM_BRIDGE_URL",
            label="Bridge URL",
            description="Address of the bridge as seen from the Shelfmark container.",
            default=DEFAULT_BRIDGE_URL,
            placeholder=DEFAULT_BRIDGE_URL,
            required=True,
            show_when=enabled,
        ),
        TagListField(
            key="TELEGRAM_CHATS",
            label="Chats to search",
            description=(
                "Numeric id, @username or title of each chat (a unique part of the title is "
                "enough). Leave empty to search every group and channel the account belongs to."
            ),
            placeholder="Type a chat and press Enter",
            normalize_urls=False,
            show_when=enabled,
        ),
        TextField(
            key="TELEGRAM_DOWNLOAD_DIR",
            label="Bridge download folder",
            description=(
                "The bridge's TG_DOWNLOAD_DIR, mounted into Shelfmark at the same path. Files "
                "reported outside this folder are refused."
            ),
            default=DEFAULT_DOWNLOAD_DIR,
            placeholder=DEFAULT_DOWNLOAD_DIR,
            show_when=enabled,
        ),
        NumberField(
            key="TELEGRAM_MAX_RESULTS",
            label="Max results",
            description="Most results to ask the bridge for per search (1-200).",
            default=50,
            min_value=1,
            max_value=200,
            show_when=enabled,
        ),
        NumberField(
            key="TELEGRAM_MIN_MATCH",
            label="Minimum match (%)",
            description=(
                "Hide files whose name matches the title and author less than this. "
                "A wider search (Search wider) lowers it by 20 points."
            ),
            default=60,
            min_value=0,
            max_value=100,
            show_when=enabled,
        ),
        ActionButton(
            key="test_telegram",
            label="Test bridge",
            description="Check the bridge, its Telegram session and the chats it can see.",
            style="primary",
            callback=_test_bridge,
            show_when=enabled,
        ),
    ]
