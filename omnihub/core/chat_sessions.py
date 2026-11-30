"""Named chat conversations that survive between CLI invocations.

A chat turn is a write: the prompt is typed into a site the user is logged
into. This small ledger keeps the only durable handle such a turn produces —
the conversation URL — so a later call can continue the same thread:

    {"version": 1, "sessions": {
      "design-review": {
        "platform": "deepseek",
        "url": "https://chat.deepseek.com/a/chat/s/...",
        "conversation_id": "...",
        "turns": 3,
        "created_at": "2026-11-30T12:00:00Z",
        "updated_at": "2026-11-30T12:04:00Z"
      }
    }}

The file lives under ``$OMNIHUB_STATE_DIR`` (``~/.omnihub/state`` by default),
is written atomically with mode ``0600`` and only stores conversation handles,
never prompts or answers. Reads tolerate a corrupt file; a write that cannot
land raises ``NEED_SETUP`` instead of silently losing the session.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional

from omnihub.core.config import state_dir
from omnihub.core.result import BAD_INPUT, NEED_SETUP, OmniHubError

STATE_VERSION = 1
STATE_FILE = "chat_sessions.json"
LOCK_FILE = ".chat_sessions.lock"
MAX_SESSIONS = 1000

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_WRITE_LOCK = threading.Lock()


def validate_name(name: Any) -> str:
    """Return a safe session name or raise ``BAD_INPUT``."""
    text = str(name or "").strip()
    if not NAME_RE.match(text):
        raise OmniHubError(
            BAD_INPUT,
            "chat session name must match [A-Za-z0-9][A-Za-z0-9._-]{0,63}",
        )
    return text


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ChatSessions:
    """Read and update the named-conversation ledger for one chat call."""

    def __init__(
        self,
        path: Optional[Path | str] = None,
        *,
        clock: Optional[Callable[[], str]] = None,
    ) -> None:
        self.path = (
            Path(path).expanduser() if path is not None else state_dir() / STATE_FILE
        )
        self._now = clock or _now_iso

    # -- reads -----------------------------------------------------------
    def get(self, name: str) -> Optional[dict[str, Any]]:
        key = validate_name(name)
        return self._load()["sessions"].get(key)

    def list(self) -> list[dict[str, Any]]:
        rows = [
            {"name": name, **entry}
            for name, entry in self._load()["sessions"].items()
        ]
        rows.sort(key=lambda row: (row.get("updated_at") or "", row["name"]), reverse=True)
        return rows

    # -- writes ----------------------------------------------------------
    def put(
        self,
        name: str,
        *,
        platform: str,
        url: str,
        conversation_id: Optional[str] = None,
        reset: bool = False,
    ) -> dict[str, Any]:
        key = validate_name(name)
        platform_id = str(platform or "").strip()
        conversation_url = str(url or "").strip()
        if not platform_id:
            raise OmniHubError(BAD_INPUT, "chat session requires a platform")
        if not conversation_url.startswith(("http://", "https://")):
            raise OmniHubError(
                BAD_INPUT, "chat session requires an http(s) conversation URL"
            )
        now = self._now()

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            previous = state["sessions"].get(key) or {}
            if reset or not previous or previous.get("platform") != platform_id:
                created_at = now
                turns = 0
            else:
                created_at = str(previous.get("created_at") or now)
                try:
                    turns = int(previous.get("turns") or 0)
                except (TypeError, ValueError):
                    turns = 0
            entry = {
                "platform": platform_id,
                "url": conversation_url,
                "conversation_id": conversation_id or None,
                "turns": turns + 1,
                "created_at": created_at,
                "updated_at": now,
            }
            state["sessions"][key] = entry
            if len(state["sessions"]) > MAX_SESSIONS:
                oldest = sorted(
                    state["sessions"],
                    key=lambda item: (
                        state["sessions"][item].get("updated_at") or "",
                        item,
                    ),
                )
                for stale in oldest[: len(state["sessions"]) - MAX_SESSIONS]:
                    state["sessions"].pop(stale, None)
            return {"name": key, **entry}

        return self._mutate(mutate)

    def delete(self, name: str) -> bool:
        key = validate_name(name)

        def mutate(state: dict[str, Any]) -> bool:
            return state["sessions"].pop(key, None) is not None

        return bool(self._mutate(mutate))

    # -- state file ------------------------------------------------------
    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            with self.path.open(encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, Mapping):
            data = {}
        sessions = data.get("sessions")
        if not isinstance(sessions, Mapping):
            sessions = {}
        clean: dict[str, dict[str, Any]] = {}
        for raw_name, raw_entry in sessions.items():
            name = str(raw_name)
            if not NAME_RE.match(name) or not isinstance(raw_entry, Mapping):
                continue
            platform = str(raw_entry.get("platform") or "").strip()
            url = str(raw_entry.get("url") or "").strip()
            if not platform or not url.startswith(("http://", "https://")):
                continue
            try:
                turns = int(raw_entry.get("turns") or 0)
            except (TypeError, ValueError):
                turns = 0
            clean[name] = {
                "platform": platform,
                "url": url,
                "conversation_id": (
                    str(raw_entry["conversation_id"])
                    if raw_entry.get("conversation_id")
                    else None
                ),
                "turns": max(1, turns),
                "created_at": str(raw_entry.get("created_at") or ""),
                "updated_at": str(raw_entry.get("updated_at") or ""),
            }
        return {"sessions": clean}

    def _mutate(self, mutate: Callable[[dict[str, Any]], Any]) -> Any:
        if self.path.is_symlink():
            raise OmniHubError(
                NEED_SETUP, f"refusing to write chat sessions through a symlink: {self.path}"
            )
        directory = self.path.parent
        try:
            directory.mkdir(parents=True, exist_ok=True)
            os.chmod(directory, 0o700)
        except OSError as exc:
            raise OmniHubError(
                NEED_SETUP, f"cannot create chat session directory {directory}: {exc}"
            ) from None
        with _WRITE_LOCK:
            with self._exclusive(directory):
                state = self._load()
                result = mutate(state)
                self._save(directory, state)
                return result

    @contextmanager
    def _exclusive(self, directory: Path) -> Iterator[None]:
        """Best-effort cross-process lock; two chats cannot corrupt the file."""
        try:
            import fcntl
        except ImportError:  # pragma: no cover - non-POSIX
            yield
            return
        try:
            handle = (directory / LOCK_FILE).open("a+")
        except OSError:
            yield
            return
        try:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            except OSError:
                yield
                return
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()

    def _save(self, directory: Path, state: dict[str, Any]) -> None:
        payload = {"version": STATE_VERSION, **state}
        handle = None
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".chat-sessions-", dir=str(directory))
            handle = os.fdopen(fd, "w", encoding="utf-8")
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            handle = None
            os.chmod(tmp_path, 0o600)
            if self.path.is_symlink():
                raise OmniHubError(
                    NEED_SETUP,
                    f"refusing to write chat sessions through a symlink: {self.path}",
                )
            os.replace(tmp_path, self.path)
        except OmniHubError:
            raise
        except OSError as exc:
            raise OmniHubError(
                NEED_SETUP, f"cannot write chat session state {self.path}: {exc}"
            ) from None
        finally:
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
