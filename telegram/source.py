"""Release source: search Telegram chats through telegram-bridge."""

from typing import TYPE_CHECKING, Any, ClassVar

from shelfmark.plugin_api import (
    ColumnAlign,
    ColumnColorHint,
    ColumnRenderType,
    ColumnSchema,
    LeadingCellConfig,
    LeadingCellType,
    Release,
    ReleaseColumnConfig,
    ReleaseProtocol,
    ReleaseSource,
    SourceActionButton,
    SourceUnavailableError,
    config,
    get_supported_formats_for,
    register_source,
    setup_logger,
)

from .client import BridgeError, build_client

if TYPE_CHECKING:
    from shelfmark.plugin_api import BookMetadata, ReleaseSearchPlan

logger = setup_logger(__name__)

SOURCE_NAME = "telegram"
ID_PREFIX = "telegram"

_MAX_TITLES = 10
_MAX_AUTHORS = 5
_WIDER_BY = 20


def _int_setting(key: str, default: int, *, minimum: int, maximum: int) -> int:
    value = config.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return default
    try:
        number = int(float(value))
    except ValueError:
        return default
    return max(minimum, min(maximum, number))


def _unique(values: list[str], limit: int) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for raw in values:
        cleaned = " ".join(str(raw or "").split())
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            unique.append(cleaned)
    return unique[:limit]


def _human_size(size: int | None) -> str | None:
    if not size or size < 0:
        return None
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return None


def _configured_chats() -> list[str]:
    raw = config.get("TELEGRAM_CHATS", [])
    if isinstance(raw, str):
        raw = raw.split(",")
    return _unique([str(chat) for chat in raw] if isinstance(raw, list) else [], 20)


def build_search_payload(
    book: BookMetadata,
    plan: ReleaseSearchPlan,
    *,
    chats: list[str],
    content_type: str,
    expand_search: bool,
) -> dict[str, Any]:
    """The bridge's ``/search`` body for one book.

    What the user typed goes alone as ``queries``. Otherwise the bridge gets every title
    candidate (main title and translations) and the author, and does the matching itself.
    """
    min_match = _int_setting("TELEGRAM_MIN_MATCH", 60, minimum=0, maximum=100)
    if expand_search:
        min_match = max(0, min_match - _WIDER_BY)
    payload: dict[str, Any] = {
        "chats": chats,
        "extensions": [fmt.lower() for fmt in get_supported_formats_for(content_type)],
        "limit": _int_setting("TELEGRAM_MAX_RESULTS", 50, minimum=1, maximum=200),
        "min_score": min_match / 100,
    }
    if plan.manual_query:
        payload["queries"] = [plan.manual_query]
        return payload

    titles = [variant.title for variant in plan.title_variants]
    titles += list((book.titles_by_language or {}).values())
    titles.append(book.title)
    authors = [variant.author for variant in plan.title_variants] + [plan.author]
    payload["titles"] = _unique(titles, _MAX_TITLES)
    payload["authors"] = _unique(authors, _MAX_AUTHORS)
    return payload


def _indexing_message(indexing: list[dict[str, Any]]) -> str:
    chats = ", ".join(
        f"{state.get('chat_title') or state.get('chat_id')} ({state.get('documents') or 0} files so far)"
        for state in indexing
    )
    return f"The bridge is still indexing {chats}. Try again in a minute."


def build_release(result: dict[str, Any], content_type: str) -> Release:
    chat_id = result["chat_id"]
    message_id = result["message_id"]
    size = result.get("size")
    return Release(
        source=SOURCE_NAME,
        source_id=f"{ID_PREFIX}:{chat_id}:{message_id}",
        # The file name exactly as posted: the display split is a guess.
        title=str(result.get("file_name") or result.get("title") or message_id),
        format=result.get("ext") or None,
        size=_human_size(size),
        size_bytes=size,
        protocol=ReleaseProtocol.HTTP,
        indexer=result.get("chat_title"),
        content_type=content_type,
        extra={
            "author": result.get("author"),
            "chat_id": chat_id,
            "message_id": message_id,
            "score": result.get("score"),
            "copies": result.get("copies", 1),
            "date": result.get("date"),
        },
    )


@register_source(SOURCE_NAME)
class TelegramSource(ReleaseSource):
    name = SOURCE_NAME
    display_name = "Telegram"
    supported_content_types: ClassVar[list[str]] = ["ebook", "audiobook"]

    def is_available(self) -> bool:
        # No network here: this runs for every listing of the sources.
        return bool(config.get("TELEGRAM_ENABLED", False)) and build_client() is not None

    def get_column_config(self) -> ReleaseColumnConfig:
        return ReleaseColumnConfig(
            columns=[
                ColumnSchema(
                    key="indexer",
                    label="Chat",
                    render_type=ColumnRenderType.TEXT,
                    align=ColumnAlign.LEFT,
                    width="minmax(90px, 1fr)",
                    hide_mobile=True,
                    sortable=True,
                ),
                ColumnSchema(
                    key="format",
                    label="Format",
                    render_type=ColumnRenderType.BADGE,
                    align=ColumnAlign.CENTER,
                    width="70px",
                    color_hint=ColumnColorHint(type="map", value="format"),
                    uppercase=True,
                    sortable=True,
                ),
                ColumnSchema(
                    key="size",
                    label="Size",
                    render_type=ColumnRenderType.SIZE,
                    align=ColumnAlign.CENTER,
                    width="80px",
                    sortable=True,
                    sort_key="size_bytes",
                ),
            ],
            grid_template="minmax(0,2fr) minmax(90px,1fr) 70px 80px",
            leading_cell=LeadingCellConfig(type=LeadingCellType.NONE),
            supported_filters=["format"],
            action_button=SourceActionButton(label="Search wider"),
        )

    def search(
        self,
        book: BookMetadata,
        plan: ReleaseSearchPlan,
        *,
        expand_search: bool = False,
        content_type: str = "ebook",
    ) -> list[Release]:
        client = build_client()
        if client is None:
            return []
        try:
            chats = _configured_chats() or [str(chat["id"]) for chat in client.chats()]
            if not chats:
                logger.warning("Telegram: the account sees no chats to search")
                return []
            payload = build_search_payload(
                book, plan, chats=chats, content_type=content_type, expand_search=expand_search
            )
            if not payload.get("queries") and not payload.get("titles"):
                return []
            response = client.search(payload)
        except BridgeError as exc:
            wait = f" Try again in {exc.retry_after} s." if exc.retry_after else ""
            raise SourceUnavailableError(f"Telegram: {exc}.{wait}") from exc

        for warning in response.get("warnings") or []:
            logger.warning("Telegram: %s: %s", warning.get("chat"), warning.get("warning"))
        results = response.get("results") or []
        indexing = [state for state in response.get("index") or [] if state.get("phase") != "ready"]
        if indexing and not results:
            # The bridge reads a chat's history in the background the first time it is named.
            # "Nothing found" would be wrong, and would be cached as the answer.
            raise SourceUnavailableError(_indexing_message(indexing))
        if indexing:
            logger.warning("Telegram: results may be incomplete, %s", _indexing_message(indexing))
        return [build_release(item, content_type) for item in results]
