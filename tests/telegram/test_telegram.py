"""The Telegram provider, loaded through Shelfmark's provider loader, against a fake bridge."""

import json
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from shelfmark import release_sources
from shelfmark.core import settings_registry
from shelfmark.core.config import config
from shelfmark.core.models import DownloadTask
from shelfmark.core.search_plan import ReleaseSearchPlan, ReleaseSearchVariant
from shelfmark.metadata_providers import BookMetadata
from shelfmark.providers import ProviderState, get_statuses, load_providers
from shelfmark.release_sources import SourceUnavailableError

PROVIDER = Path(__file__).resolve().parents[2] / "telegram"
PKG = "shelfmark_providers.telegram"

RESULT = {
    "chat_id": -1001,
    "chat_title": "Libros",
    "message_id": 55,
    "file_name": "Dune - Frank Herbert.epub",
    "ext": "epub",
    "size": 1_572_864,
    "title": "Dune",
    "author": "Frank Herbert",
    "score": 0.97,
    "copies": 2,
    "date": "2024-05-01T10:00:00Z",
}


class FakeBridge:
    """A scripted telegram-bridge on a real local port."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, Any]] = []
        self.routes: dict[tuple[str, str], list[tuple[int, dict[str, Any]]]] = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                path = self.path.split("?")[0]
                outer.requests.append((self.command, path, body))
                key = (self.command, "/download/*" if path.startswith("/download/") else path)
                script = outer.routes.get(key)
                if not script:
                    status, payload = 404, {"error": "not_found", "message": "no such route"}
                else:
                    status, payload = script.pop(0) if len(script) > 1 else script[0]
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_DELETE = _serve  # noqa: N815

            def log_message(self, *_args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def on(self, method: str, path: str, *responses: tuple[int, dict[str, Any]]) -> None:
        self.routes[(method, path)] = list(responses)

    def calls(self, method: str, path: str) -> list[Any]:
        return [body for m, p, body in self.requests if (m, p) == (method, path)]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def bridge():
    fake = FakeBridge()
    yield fake
    fake.close()


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, bridge: FakeBridge, tmp_path: Path) -> dict[str, Any]:
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    values: dict[str, Any] = {
        "TELEGRAM_ENABLED": True,
        "TELEGRAM_BRIDGE_URL": bridge.url,
        "TELEGRAM_CHATS": ["Libros"],
        "TELEGRAM_DOWNLOAD_DIR": str(downloads),
    }
    real_get = config.get
    monkeypatch.setattr(
        config, "get", lambda key, default=None: values.get(key, real_get(key, default))
    )
    return values


@pytest.fixture
def loaded(settings: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """The provider loaded through the provider loader, like in a container."""
    providers = tmp_path / "providers"
    shutil.copytree(PROVIDER, providers / "telegram")
    (providers / ".state.json").write_text(json.dumps({"enabled": ["telegram"]}))
    load_providers(providers)
    handler_module = sys.modules[f"{PKG}.handler"]
    source_module = sys.modules[f"{PKG}.source"]
    monkeypatch.setattr(handler_module, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(source_module, "get_supported_formats_for", lambda _ct: ["EPUB", "pdf"])
    return source_module, handler_module


def _plan(*, manual: str | None = None, title: str = "Dune", author: str = "Frank Herbert"):
    return ReleaseSearchPlan(
        languages=None,
        isbn_candidates=[],
        author=author,
        title_variants=[ReleaseSearchVariant(title=title, author=author)],
        grouped_title_variants=[],
        manual_query=manual,
    )


def _book() -> BookMetadata:
    return BookMetadata(
        provider="x",
        provider_id="1",
        title="Dune",
        search_title="Dune",
        titles_by_language={"es": "Dune (ES)"},
    )


def _search(expand: bool = False, plan: ReleaseSearchPlan | None = None):
    return release_sources.get_source("telegram").search(
        _book(), plan or _plan(), expand_search=expand, content_type="ebook"
    )


def _task(job: str = "telegram:-1001:55") -> DownloadTask:
    return DownloadTask(task_id=job, source="telegram", title="Dune", format="epub")


def _download(cancel: threading.Event | None = None, task: DownloadTask | None = None):
    status, progress = MagicMock(), MagicMock()
    result = release_sources.get_handler("telegram").download(
        task or _task(), cancel or threading.Event(), progress, status
    )
    return result, status, progress


# --- loading and settings ---------------------------------------------------------------


def test_loads_as_a_provider_with_its_settings_tab(loaded) -> None:
    status = {s.id: s for s in get_statuses()}["telegram"]
    assert status.state is ProviderState.LOADED, status.error
    assert status.release_sources == ["telegram"]
    tab = settings_registry.get_settings_tab("telegram_config")
    assert tab is not None
    keys = {f.key for f in tab.fields}
    assert {
        "TELEGRAM_ENABLED",
        "TELEGRAM_BRIDGE_URL",
        "TELEGRAM_CHATS",
        "TELEGRAM_DOWNLOAD_DIR",
    } <= keys
    assert tab.order == 49


def test_availability_needs_the_flag_and_a_url(loaded, settings: dict[str, Any]) -> None:
    source = release_sources.get_source("telegram")
    assert source.is_available()
    settings["TELEGRAM_ENABLED"] = False
    assert not source.is_available()
    settings.update(TELEGRAM_ENABLED=True, TELEGRAM_BRIDGE_URL="telegram-bridge:8080")
    assert not source.is_available()


def test_the_settings_form_url_is_tested_and_no_secret_is_involved(
    loaded, bridge: FakeBridge
) -> None:
    bridge.on(
        "GET",
        "/health",
        (200, {"ok": True, "status": "ok", "account": "Lector", "version": "0.1.0"}),
    )
    bridge.on("GET", "/chats", (200, {"chats": [{"id": -1001}, {"id": -1002}]}))
    tab = settings_registry.get_settings_tab("telegram_config")
    assert tab is not None
    assert not [f for f in tab.fields if f.get_field_type() == "PasswordField"]

    result = settings_registry.execute_action(
        "telegram_config", "test_telegram", {"TELEGRAM_BRIDGE_URL": bridge.url}
    )

    assert result["success"], result
    assert "Lector" in result["message"]
    assert "2 chats" in result["message"]


def test_the_test_button_reports_the_index(loaded, bridge: FakeBridge) -> None:
    bridge.on("GET", "/health", (200, {"ok": True, "status": "ok", "version": "0.2"}))
    bridge.on("GET", "/chats", (200, {"chats": [{"id": -1001}]}))
    bridge.on(
        "GET",
        "/index",
        (
            200,
            {
                "chats": [
                    {"documents": 7000, "phase": "ready"},
                    {"documents": 40, "phase": "backfilling"},
                ]
            },
        ),
    )

    result = settings_registry.execute_action(
        "telegram_config", "test_telegram", {"TELEGRAM_BRIDGE_URL": bridge.url}
    )

    assert result["success"], result
    assert "7040 files indexed in 2 chats, 1 still indexing" in result["message"]


def test_the_test_button_still_works_against_a_bridge_without_an_index(
    loaded, bridge: FakeBridge
) -> None:
    bridge.on("GET", "/health", (200, {"ok": True, "status": "ok", "version": "0.1"}))
    bridge.on("GET", "/chats", (200, {"chats": []}))

    result = settings_registry.execute_action(
        "telegram_config", "test_telegram", {"TELEGRAM_BRIDGE_URL": bridge.url}
    )

    assert result["success"], result


def test_the_test_button_reports_a_session_problem(loaded, bridge: FakeBridge) -> None:
    bridge.on(
        "GET", "/health", (200, {"ok": False, "status": "session_invalid", "detail": "revoked"})
    )

    result = settings_registry.execute_action(
        "telegram_config", "test_telegram", {"TELEGRAM_BRIDGE_URL": bridge.url}
    )

    assert not result["success"]
    assert "revoked" in result["message"]


# --- search ------------------------------------------------------------------------------


def test_search_sends_titles_authors_and_formats_and_maps_results(
    loaded, bridge: FakeBridge
) -> None:
    bridge.on(
        "POST", "/search", (200, {"results": [RESULT], "total": 1, "index": [], "warnings": []})
    )

    releases = _search()

    (payload,) = bridge.calls("POST", "/search")
    assert payload["chats"] == ["Libros"]
    assert payload["titles"] == ["Dune", "Dune (ES)"]
    assert payload["authors"] == ["Frank Herbert"]
    assert payload["extensions"] == ["epub", "pdf"]
    assert payload["min_score"] == 0.6
    assert "queries" not in payload
    (release,) = releases
    assert release.source == "telegram"
    assert release.source_id == "telegram:-1001:55"
    assert release.title == "Dune - Frank Herbert.epub"
    assert (release.format, release.size, release.size_bytes) == ("epub", "1.5 MB", 1_572_864)
    assert release.indexer == "Libros"
    assert release.extra["copies"] == 2
    assert release.extra["author"] == "Frank Herbert"


def test_a_chat_still_being_indexed_is_not_reported_as_nothing_found(
    loaded, bridge: FakeBridge
) -> None:
    indexing = {"chat_id": -1001, "chat_title": "Libros", "documents": 120, "phase": "backfilling"}
    bridge.on(
        "POST",
        "/search",
        (
            200,
            {
                "results": [],
                "total": 0,
                "index": [indexing],
                "warnings": [{"chat": "Libros", "warning": "still being indexed"}],
            },
        ),
    )

    with pytest.raises(SourceUnavailableError, match=r"still indexing Libros \(120 files so far\)"):
        _search()


def test_partial_results_from_a_chat_still_being_indexed_are_returned(
    loaded, bridge: FakeBridge
) -> None:
    indexing = {"chat_id": -1001, "chat_title": "Libros", "documents": 120, "phase": "backfilling"}
    bridge.on(
        "POST",
        "/search",
        (200, {"results": [RESULT], "total": 1, "index": [indexing], "warnings": []}),
    )

    assert [r.source_id for r in _search()] == ["telegram:-1001:55"]


def test_a_typed_query_is_sent_alone(loaded, bridge: FakeBridge) -> None:
    bridge.on("POST", "/search", (200, {"results": [], "total": 0, "index": [], "warnings": []}))

    assert _search(plan=_plan(manual="dune herbert")) == []

    (payload,) = bridge.calls("POST", "/search")
    assert payload["queries"] == ["dune herbert"]
    assert "titles" not in payload


def test_search_wider_lowers_the_minimum_match(loaded, bridge: FakeBridge) -> None:
    bridge.on("POST", "/search", (200, {"results": [], "total": 0, "index": [], "warnings": []}))

    _search(expand=True)

    assert bridge.calls("POST", "/search")[0]["min_score"] == pytest.approx(0.4)


def test_no_chats_configured_searches_every_chat_the_account_has(
    loaded, bridge: FakeBridge, settings: dict[str, Any]
) -> None:
    settings["TELEGRAM_CHATS"] = []
    bridge.on("GET", "/chats", (200, {"chats": [{"id": -1001}, {"id": -1002}]}))
    bridge.on("POST", "/search", (200, {"results": [], "total": 0, "index": [], "warnings": []}))

    _search()

    assert bridge.calls("POST", "/search")[0]["chats"] == ["-1001", "-1002"]


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (
            429,
            {"error": "flood_wait", "message": "slow down", "retry_after": 30},
            "Try again in 30 s",
        ),
        (
            503,
            {"error": "session_invalid", "message": "session was revoked"},
            "session was revoked",
        ),
        (404, {"error": "not_found", "message": "no chat matches 'Libros'"}, "no chat matches"),
    ],
)
def test_bridge_errors_become_a_message_for_the_user(
    loaded, bridge: FakeBridge, status: int, body: dict[str, Any], expected: str
) -> None:
    bridge.on("POST", "/search", (status, body))

    with pytest.raises(SourceUnavailableError, match=expected):
        _search()


def test_an_unreachable_bridge_is_a_source_error(loaded, settings: dict[str, Any]) -> None:
    settings["TELEGRAM_BRIDGE_URL"] = "http://127.0.0.1:1"

    with pytest.raises(SourceUnavailableError, match="Cannot reach the Telegram bridge"):
        _search()


# --- download ----------------------------------------------------------------------------


def _finished_file(settings: dict[str, Any], name: str = "book.epub") -> Path:
    path = Path(settings["TELEGRAM_DOWNLOAD_DIR"]) / "job1" / name
    path.parent.mkdir()
    path.write_text("epub bytes")
    return path


def test_download_waits_for_the_job_and_returns_the_shared_path(
    loaded, bridge: FakeBridge, settings: dict[str, Any]
) -> None:
    path = _finished_file(settings)
    bridge.on("POST", "/download", (202, {"id": "job1", "state": "queued"}))
    bridge.on(
        "GET",
        "/download/*",
        (200, {"id": "job1", "state": "queued"}),
        (200, {"id": "job1", "state": "downloading", "bytes": 50, "total": 200}),
        (200, {"id": "job1", "state": "done", "path": str(path)}),
    )

    result, status, progress = _download()

    assert result == str(path.resolve())
    assert bridge.calls("POST", "/download") == [{"chat": "-1001", "message_id": 55}]
    states = [call.args[0] for call in status.call_args_list]
    assert states[0] == "resolving"
    assert "downloading" in states
    assert [call.args[0] for call in progress.call_args_list] == [25.0, 100.0]
    # Nothing is purged before Shelfmark has copied the file.
    assert bridge.calls("DELETE", "/download/job1") == []


def test_the_bridge_copy_is_purged_after_shelfmark_imported_the_file(
    loaded, bridge: FakeBridge, settings: dict[str, Any]
) -> None:
    path = _finished_file(settings)
    bridge.on("POST", "/download", (202, {"id": "job1", "state": "queued"}))
    bridge.on("GET", "/download/*", (200, {"id": "job1", "state": "done", "path": str(path)}))
    bridge.on("DELETE", "/download/*", (200, {"id": "job1", "state": "purged"}))
    task = _task()
    assert _download(task=task)[0]

    release_sources.get_handler("telegram").post_process_cleanup(task, success=True)
    release_sources.get_handler("telegram").post_process_cleanup(task, success=True)

    assert len(bridge.calls("DELETE", "/download/job1")) == 1


def test_a_cancelled_download_is_deleted_in_the_bridge(loaded, bridge: FakeBridge) -> None:
    bridge.on("POST", "/download", (202, {"id": "job1", "state": "queued"}))
    bridge.on(
        "GET", "/download/*", (200, {"id": "job1", "state": "downloading", "bytes": 1, "total": 9})
    )
    bridge.on("DELETE", "/download/*", (200, {"id": "job1", "state": "cancelled"}))
    cancel = threading.Event()
    cancel.set()

    result, status, _progress = _download(cancel=cancel)

    assert result is None
    assert status.call_args_list[-1].args == ("cancelled", "Cancelled")
    assert len(bridge.calls("DELETE", "/download/job1")) == 1


def test_a_failed_job_reports_the_bridge_error_and_is_removed(loaded, bridge: FakeBridge) -> None:
    bridge.on("POST", "/download", (202, {"id": "job1", "state": "queued"}))
    bridge.on(
        "GET",
        "/download/*",
        (200, {"id": "job1", "state": "error", "error": "message has no document"}),
    )
    bridge.on("DELETE", "/download/*", (200, {"id": "job1", "state": "purged"}))

    result, status, _progress = _download()

    assert result is None
    assert status.call_args_list[-1].args == ("error", "message has no document")
    assert len(bridge.calls("DELETE", "/download/job1")) == 1


def test_a_bridge_that_forgot_the_job_is_asked_again(
    loaded, bridge: FakeBridge, settings: dict[str, Any]
) -> None:
    path = _finished_file(settings)
    bridge.on("POST", "/download", (202, {"id": "job1", "state": "queued"}))
    bridge.on(
        "GET",
        "/download/*",
        (404, {"error": "not_found", "message": "unknown download"}),
        (200, {"id": "job1", "state": "done", "path": str(path)}),
    )

    result, _status, _progress = _download()

    assert result == str(path.resolve())
    assert len(bridge.calls("POST", "/download")) == 2


def test_a_file_outside_the_download_folder_is_refused(
    loaded, bridge: FakeBridge, settings: dict[str, Any], tmp_path: Path
) -> None:
    secret = tmp_path / "users.db"
    secret.write_text("not a book")
    bridge.on("POST", "/download", (202, {"id": "job1", "state": "queued"}))
    bridge.on("GET", "/download/*", (200, {"id": "job1", "state": "done", "path": str(secret)}))
    bridge.on("DELETE", "/download/*", (200, {"id": "job1", "state": "purged"}))

    result, status, _progress = _download()

    assert result is None
    assert "Mount the bridge's download folder" in status.call_args_list[-1].args[1]


def test_a_symlink_out_of_the_download_folder_is_refused(
    loaded, bridge: FakeBridge, settings: dict[str, Any], tmp_path: Path
) -> None:
    target = tmp_path / "elsewhere.epub"
    target.write_text("x")
    link = Path(settings["TELEGRAM_DOWNLOAD_DIR"]) / "link.epub"
    link.symlink_to(target)
    bridge.on("POST", "/download", (202, {"id": "job1", "state": "queued"}))
    bridge.on("GET", "/download/*", (200, {"id": "job1", "state": "done", "path": str(link)}))
    bridge.on("DELETE", "/download/*", (200, {"id": "job1", "state": "purged"}))

    result, _status, _progress = _download()

    assert result is None


def test_a_file_the_container_cannot_see_is_explained(
    loaded, bridge: FakeBridge, settings: dict[str, Any]
) -> None:
    missing = Path(settings["TELEGRAM_DOWNLOAD_DIR"]) / "job1" / "gone.epub"
    bridge.on("POST", "/download", (202, {"id": "job1", "state": "queued"}))
    bridge.on("GET", "/download/*", (200, {"id": "job1", "state": "done", "path": str(missing)}))
    bridge.on("DELETE", "/download/*", (200, {"id": "job1", "state": "purged"}))

    result, status, _progress = _download()

    assert result is None
    assert status.call_args_list[-1].args[0] == "error"


def test_a_malformed_release_id_is_an_error_not_a_crash(loaded) -> None:
    result, status, _progress = _download(task=_task("telegram:oops"))

    assert result is None
    assert status.call_args_list[-1].args[0] == "error"
