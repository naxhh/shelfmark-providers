"""Download handler: ask the bridge to fetch the file, wait, hand the path to Shelfmark."""

import threading
from pathlib import Path
from typing import TYPE_CHECKING

from shelfmark.plugin_api import (
    DownloadHandler,
    HandoffResult,
    config,
    register_handler,
    setup_logger,
)

from .client import DEFAULT_DOWNLOAD_DIR, BridgeClient, BridgeError, build_client
from .source import ID_PREFIX, SOURCE_NAME

if TYPE_CHECKING:
    from collections.abc import Callable

    from shelfmark.plugin_api import DownloadTask

logger = setup_logger(__name__)

POLL_SECONDS = 2.0
# A bridge that restarts forgets its jobs (404); start over, but not forever.
_MAX_RESTARTS = 2

# A handler instance lives for one call, and cleanup arrives in another one: remember the
# bridge's job per task here so the file can be purged once Shelfmark has copied it.
_jobs: dict[str, str] = {}
_jobs_lock = threading.Lock()


def _parse_id(task_id: str) -> tuple[str, int]:
    prefix, _, rest = task_id.partition(":")
    chat, _, message = rest.rpartition(":")
    if prefix != ID_PREFIX or not chat or not message.isdigit():
        msg = f"Not a Telegram release id: {task_id}"
        raise ValueError(msg)
    return chat, int(message)


def _inside_download_dir(path: Path) -> Path | None:
    """The finished file, if it exists below the configured bridge download folder."""
    root = Path(
        str(config.get("TELEGRAM_DOWNLOAD_DIR", DEFAULT_DOWNLOAD_DIR) or DEFAULT_DOWNLOAD_DIR)
    )
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root.resolve())
    except OSError, ValueError:
        return None
    return resolved if resolved.is_file() else None


def _forget(client: BridgeClient, task_id: str) -> None:
    with _jobs_lock:
        job_id = _jobs.pop(task_id, None)
    if job_id is None:
        return
    try:
        client.delete_job(job_id)
    except BridgeError as exc:
        # The bridge's retention sweep removes it later.
        logger.warning("Telegram: could not delete bridge job %s: %s", job_id, exc)


@register_handler(SOURCE_NAME)
class TelegramHandler(DownloadHandler):
    def download(
        self,
        task: DownloadTask,
        cancel_flag: threading.Event,
        progress_callback: Callable[[float], None],
        status_callback: Callable[[str, str | None], None],
    ) -> str | HandoffResult | None:
        client = build_client()
        if client is None:
            status_callback("error", "The Telegram bridge URL is not configured")
            return None
        try:
            chat, message_id = _parse_id(task.task_id)
        except ValueError as exc:
            status_callback("error", str(exc))
            return None

        restarts = 0
        job_id: str | None = None
        try:
            status_callback("resolving", "Asking the Telegram bridge")
            job_id = self._start(client, task.task_id, chat, message_id)
            while True:
                if cancel_flag.is_set():
                    _forget(client, task.task_id)
                    status_callback("cancelled", "Cancelled")
                    return None
                try:
                    job = client.job(job_id)
                except BridgeError as exc:
                    if exc.code != "not_found" or restarts >= _MAX_RESTARTS:
                        raise
                    restarts += 1
                    status_callback("resolving", "The bridge restarted; asking again")
                    job_id = self._start(client, task.task_id, chat, message_id)
                    continue

                result = self._handle_state(job, client, task, status_callback, progress_callback)
                if result is not None:
                    return result or None
                self._sleep(cancel_flag)
        except BridgeError as exc:
            logger.warning("Telegram download of %s failed: %s", task.task_id, exc)
            _forget(client, task.task_id)
            status_callback("error", str(exc))
            return None

    @staticmethod
    def _start(client: BridgeClient, task_id: str, chat: str, message_id: int) -> str:
        job_id = str(client.start_download(chat, message_id)["id"])
        with _jobs_lock:
            _jobs[task_id] = job_id
        return job_id

    @staticmethod
    def _sleep(cancel_flag: threading.Event) -> None:
        cancel_flag.wait(POLL_SECONDS)

    @staticmethod
    def _handle_state(
        job: dict,
        client: BridgeClient,
        task: DownloadTask,
        status_callback: Callable[[str, str | None], None],
        progress_callback: Callable[[float], None],
    ) -> str | None:
        """None to keep polling, a path on success, "" after reporting a failure."""
        state = job.get("state")
        if state == "queued":
            status_callback("resolving", "Waiting in the bridge's queue")
        elif state == "flood_wait":
            wait = job.get("retry_after")
            status_callback("resolving", f"Telegram asked to wait{f' {wait} s' if wait else ''}")
        elif state == "downloading":
            status_callback("downloading", "")
            total = job.get("total") or 0
            if total:
                progress_callback(min(99.0, (job.get("bytes") or 0) * 100 / total))
        elif state == "done":
            path = _inside_download_dir(Path(str(job.get("path") or "")))
            if path is None:
                logger.warning(
                    "Telegram: bridge file %s is not readable below the download folder",
                    job.get("path"),
                )
                status_callback(
                    "error",
                    "Shelfmark cannot read the file the bridge saved. Mount the bridge's "
                    "download folder at the same path and set it in the Telegram settings.",
                )
                _forget(client, task.task_id)
                return ""
            progress_callback(100.0)
            return str(path)
        else:
            reason = job.get("error") or f"the bridge ended the download ({state})"
            status_callback("error", str(reason))
            _forget(client, task.task_id)
            return ""
        return None

    def post_process_cleanup(self, task: DownloadTask, *, success: bool) -> None:
        """Shelfmark copied the file (it never moves one outside its workspace): purge ours."""
        client = build_client()
        if client is not None:
            _forget(client, task.task_id)

    def cancel(self, task_id: str) -> bool:
        return False
