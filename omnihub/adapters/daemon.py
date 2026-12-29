"""kimi-webbridge adapter: drive the user's real browser through a local daemon.

The daemon listens on the loopback interface and answers ``POST /command``
with ``{"ok": true, "data": ...}`` or ``{"ok": false, "error": ...}``. Its
address is discovered from the environment, ``~/.kimi-webbridge/daemon.addr``
or the daemon config; only loopback literals are accepted, so a manifest can
never point this adapter at a remote host.

A source names the daemon action in ``call``. ``snapshot`` and friends are
passed through as-is; ``read`` is a composite that navigates to the target and
pages through the ARIA snapshot until the character budget runs out. Cursors
expire after five minutes, so an expired cursor simply ends the read with
``truncated_reason: cursor_expired`` instead of failing the action.

``browse`` runs a manifest-supplied page script after navigation. ``chat`` is
the interactive composite: it types one prompt, submits it, waits for the last
assistant message to stop streaming, and returns the conversation URL so the
next call can continue the same thread. Both run page JavaScript, so both
require a built-in or explicitly trusted platform.

Tab lifecycle: every ``read``/``browse``/``chat`` invocation gets its own
session, so concurrent queries never share a tab, and the session is closed in
a ``finally`` block — the tab is removed whether the action succeeded or
failed. Cleanup is best effort: a close failure is swallowed so it cannot mask
the action's own result.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence
from urllib.parse import urlsplit

from omnihub.adapters.base import Health, RawResult, ToolCall
from omnihub.core.result import (
    BAD_INPUT,
    BUSY,
    NEED_LOGIN,
    NEED_SETUP,
    NOT_FOUND,
    PLATFORM_BLOCKED,
    RATE_LIMITED,
    TIMEOUT,
    UPSTREAM_BROKEN,
    OmniHubError,
)

DEFAULT_ADDRESS = "127.0.0.1:10086"
ADDRESS_ENV = "KIMI_WEBBRIDGE_ADDR"
DEFAULT_SESSION = "omnihub"

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_READ_CHUNK_MAX = 60000  # daemon-side ceiling per snapshot call
_DEFAULT_READ_CHARS = 20000
_MAX_READ_CHARS = 200_000
_DEFAULT_MAX_PAGES = 8
_MAX_PAGES = 20
_DEFAULT_WAIT_MS = 10_000
_MAX_WAIT_MS = 30_000
_POLL_SECONDS = 0.25
_MAX_CODE_CHARS = 100_000
_DEFAULT_LIMIT = 20
_MAX_LIMIT = 50
#: Fixed, public page used to give a CDP user-agent override a tab to attach
#: to before the real target loads. Never derived from user input.
_WARMUP_URL = "https://example.com/"

#: Interactive chat is transport, not orchestration: the adapter types one
#: prompt, submits it, waits for the answer to stop streaming, and reports the
#: conversation URL so a later call can continue it.
_CHAT_DEFAULT_WAIT_MS = 20_000
_CHAT_MAX_WAIT_MS = 60_000
_CHAT_DEFAULT_STABLE_SECONDS = 8.0
_CHAT_MAX_STABLE_SECONDS = 120.0
_CHAT_DEFAULT_MAX_WAIT_SECONDS = 180.0
_CHAT_MAX_WAIT_SECONDS = 600.0
_CHAT_POLL_SECONDS = 1.0
_CHAT_SETTLE_SECONDS = 0.5
_CHAT_PROMPT_MAX = 50_000
_CHAT_ANSWER_MAX = 200_000
_CHAT_SNIPPET_MAX = 4_000
_CHAT_INJECTIONS = frozenset({"paste", "textarea", "richtext"})

#: Actions that open/attach a browser tab and must clean up after themselves.
_TAB_ACTIONS = frozenset({"read", "browse", "chat"})
#: Closing a tab is maintenance, not part of the query; never inherit the
#: action's (possibly long) timeout.
_CLOSE_TIMEOUT = 5.0
#: Page.bringToFront is emulated by kimi-webbridge when it cannot steal focus;
#: it makes a background tab render so lazy/infinite feeds actually load.
_FOCUS_TIMEOUT = 5.0


def _load_script_code(path: Path) -> str:
    """Read a bundled page script once; never template or rewrite it."""
    try:
        code = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise OmniHubError(
            NEED_SETUP, f"cannot read bundled script {path}: {exc}"
        ) from None
    if not code.strip():
        raise OmniHubError(NEED_SETUP, f"bundled script is empty: {path}")
    if len(code) > _MAX_CODE_CHARS:
        raise OmniHubError(
            NEED_SETUP,
            f"bundled script exceeds {_MAX_CODE_CHARS} characters: {path}",
        )
    return code


class ExpiredCursor(OmniHubError):
    """A snapshot cursor expired mid-read; the caller stops paginating."""

    def __init__(self, message: str) -> None:
        super().__init__(UPSTREAM_BROKEN, message)


def normalize_address(value: Any) -> str:
    """Return ``http://<loopback>:<port>`` or raise ``ValueError``."""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("empty kimi-webbridge address")
    candidate = raw if "://" in raw else f"http://{raw}"
    try:
        parts = urlsplit(candidate)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError as exc:
        raise ValueError(f"invalid kimi-webbridge address {raw!r}: {exc}") from None
    if parts.scheme not in {"http", "https"}:
        raise ValueError(f"kimi-webbridge address must be http(s), not {parts.scheme!r}")
    if parts.username or parts.password:
        raise ValueError("kimi-webbridge address must not contain credentials")
    if parts.path not in {"", "/"} or parts.query or parts.fragment:
        raise ValueError("kimi-webbridge address must be a bare host:port")
    if host not in _LOOPBACK_HOSTS:
        raise ValueError(
            f"refusing non-loopback kimi-webbridge address {raw!r}; "
            "the daemon must stay on 127.0.0.1"
        )
    resolved = port if port is not None else 10086
    if not 1 <= resolved <= 65535:
        raise ValueError(f"invalid kimi-webbridge port in {raw!r}")
    shown = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{shown}:{resolved}"


def _read_text(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _read_config_addr(path: Path) -> Optional[str]:
    text = _read_text(path)
    if not text:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, Mapping):
        return None
    addr = payload.get("addr")
    return str(addr) if addr else None


def discover_address(
    *, home: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None
) -> str:
    """Resolve the daemon base URL from the env or the user's kimi directory.

    A stale or foreign value in a local file is ignored in favour of the
    default loopback address; an explicit environment override is strict.
    """
    env = os.environ if environ is None else environ
    override = (env.get(ADDRESS_ENV) or "").strip()
    if override:
        return normalize_address(override)

    base = Path(home).expanduser() if home is not None else Path.home()
    directory = base / ".kimi-webbridge"
    for path, loader in (
        (directory / "daemon.addr", _read_text),
        (directory / "config.json", _read_config_addr),
    ):
        value = loader(path)
        if not value:
            continue
        try:
            return normalize_address(value)
        except ValueError:
            continue
    return normalize_address(DEFAULT_ADDRESS)


def _daemon_error(error: Any, *, action: str) -> OmniHubError:
    """Translate the daemon's error envelope into a OmniHub code."""
    code = ""
    message = ""
    if isinstance(error, Mapping):
        code = str(error.get("code") or "").strip()
        message = str(error.get("message") or "").strip()
    elif error:
        message = str(error).strip()
    detail = message or code or "unknown error"
    label = f"kimi-webbridge {action}: {detail}"
    lowered = f"{code} {message}".lower()

    if "cursor" in lowered and any(
        token in lowered for token in ("expire", "unknown", "invalid", "missing")
    ):
        raise ExpiredCursor(label)
    if code == "extension_not_connected" or "extension_not_connected" in lowered:
        return OmniHubError(
            NEED_SETUP,
            "kimi-webbridge is running but the Kimi browser extension is not connected",
            "Open the Kimi browser extension and connect it to the local daemon, "
            "or keep the next source available.",
        )
    if any(token in lowered for token in ("not_running", "daemon_not", "no daemon")):
        return OmniHubError(NEED_SETUP, label)
    if "busy" in lowered or "queue" in lowered or "too many" in lowered:
        return OmniHubError(BUSY, label)
    if "timeout" in lowered or "timed out" in lowered:
        return OmniHubError(TIMEOUT, label)
    if "login" in lowered or "sign in" in lowered or "unauthorized" in lowered:
        return OmniHubError(NEED_LOGIN, label)
    if "not found" in lowered or code in {"no_tab", "tab_not_found"}:
        return OmniHubError(NOT_FOUND, label)
    if "invalid" in lowered and ("arg" in lowered or "param" in lowered or "request" in lowered):
        return OmniHubError(BAD_INPUT, label)
    return OmniHubError(UPSTREAM_BROKEN, label)


def _positive_int(value: Any, name: str, *, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise OmniHubError(BAD_INPUT, f"{name} must be an integer") from None
    if number < minimum or number > maximum:
        raise OmniHubError(BAD_INPUT, f"{name} must be between {minimum} and {maximum}")
    return number


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [str(item) for item in value if str(item).strip()]
    return [str(value)] if str(value).strip() else []


def _positive_float(
    value: Any, name: str, *, minimum: float, maximum: float
) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise OmniHubError(BAD_INPUT, f"{name} must be a number") from None
    if not math.isfinite(number) or number < minimum or number > maximum:
        raise OmniHubError(
            BAD_INPUT, f"{name} must be between {minimum:g} and {maximum:g}"
        )
    return number


def _chat_selector(value: Any, name: str) -> str:
    """Validate one CSS selector carried by a trusted manifest."""
    text = str(value or "").strip()
    if not text:
        raise OmniHubError(BAD_INPUT, f"chat requires a non-empty {name} selector")
    if "\x00" in text:
        raise OmniHubError(BAD_INPUT, f"{name} selector contains a NUL byte")
    return text


def _chat_selectors(value: Any, name: str) -> list[str]:
    """One selector or an ordered fallback list; order is honoured in JS."""
    if isinstance(value, (list, tuple)):
        selectors = [_chat_selector(item, name) for item in value]
        if not selectors:
            raise OmniHubError(BAD_INPUT, f"chat requires a non-empty {name} selector")
        return selectors
    return [_chat_selector(value, name)]


def _chat_patterns(value: Any, name: str) -> list[re.Pattern[str]]:
    """Compile optional diagnostic regexes from a manifest; fail at setup time."""
    patterns = []
    for source in _string_list(value):
        try:
            patterns.append(re.compile(source, re.IGNORECASE))
        except re.error as exc:
            raise OmniHubError(
                NEED_SETUP, f"invalid {name} regex in manifest ({source!r}): {exc}"
            ) from None
    return patterns


def _chat_match(patterns: Sequence[re.Pattern[str]], text: str) -> bool:
    return any(pattern.search(text or "") for pattern in patterns)


def _chat_page_code() -> str:
    return (
        "(() => {\n"
        "  return JSON.stringify({url: location.href, title: document.title || \"\", "
        "ready: document.readyState});\n"
        "})()\n"
        "// omnihub-chat:page"
    )


def _chat_baseline_code(response: str) -> str:
    selector = json.dumps(response, ensure_ascii=False)
    return f"""(() => {{
  const responses = document.querySelectorAll({selector});
  const last = responses.length ? responses[responses.length - 1] : null;
  return JSON.stringify({{
    url: location.href,
    title: document.title || "",
    count: responses.length,
    text: last ? (last.innerText || last.textContent || "") : ""
  }});
}})()
// omnihub-chat:baseline"""


def _chat_editor_lookup(selectors: Sequence[str]) -> str:
    """JavaScript that tries selectors in manifest order."""
    selectors_lit = json.dumps(list(selectors), ensure_ascii=False)
    return f"""(selectors => {{
  for (const selector of selectors) {{
    const found = document.querySelector(selector);
    if (found) return found;
  }}
  return null;
}})({selectors_lit})"""


def _chat_inject_code(
    editors: Sequence[str], prompt: str, injection: str
) -> str:
    editor_lit = _chat_editor_lookup(editors)
    prompt_lit = json.dumps(prompt, ensure_ascii=False)
    if injection == "textarea":
        body = f"""
  const descriptor = Object.getOwnPropertyDescriptor(
    window.HTMLTextAreaElement.prototype, "value"
  );
  if (!descriptor || !descriptor.set) {{
    return JSON.stringify({{success: false, error: "textarea value setter unavailable"}});
  }}
  descriptor.set.call(editor, {prompt_lit});
  editor.dispatchEvent(new Event("input", {{bubbles: true}}));
  editor.dispatchEvent(new Event("change", {{bubbles: true}}));
  const length = (editor.value || "").length;
  return JSON.stringify({{success: length > 0, method: "native-setter", length}});
"""
    elif injection == "richtext":
        body = f"""
  let method = "execCommand";
  let inserted = false;
  try {{
    document.execCommand("selectAll", false, null);
    document.execCommand("delete", false, null);
    inserted = document.execCommand("insertText", false, {prompt_lit});
  }} catch (error) {{
    inserted = false;
  }}
  // Select the inserted text again so the paste event replaces it instead of
  // appending a second copy. Some Gemini builds only update state on paste.
  try {{
    document.execCommand("selectAll", false, null);
    const transfer = new DataTransfer();
    transfer.setData("text/plain", {prompt_lit});
    editor.dispatchEvent(new ClipboardEvent("paste", {{
      clipboardData: transfer,
      bubbles: true,
      cancelable: true
    }}));
    if (!inserted) method = "paste";
  }} catch (error) {{
    if (!inserted) {{
      return JSON.stringify({{success: false, error: "paste failed: " + error}});
    }}
  }}
  const length = (editor.innerText || editor.value || "").trim().length;
  return JSON.stringify({{success: length > 0, method, length}});
"""
    else:  # paste (ChatGPT's ProseMirror editor)
        body = f"""
  let method = "execCommand";
  let inserted = false;
  try {{
    document.execCommand("selectAll", false, null);
    document.execCommand("delete", false, null);
    inserted = document.execCommand("insertText", false, {prompt_lit});
  }} catch (error) {{
    inserted = false;
  }}
  let length = (editor.innerText || editor.value || "").trim().length;
  if (!inserted || !length) {{
    try {{
      const transfer = new DataTransfer();
      transfer.setData("text/plain", {prompt_lit});
      editor.dispatchEvent(new ClipboardEvent("paste", {{
        clipboardData: transfer,
        bubbles: true,
        cancelable: true
      }}));
      method = "paste";
    }} catch (error) {{
      return JSON.stringify({{success: false, error: "paste failed: " + error}});
    }}
    length = (editor.innerText || editor.value || "").trim().length;
  }}
  return JSON.stringify({{success: length > 0, method, length}});
"""
    return (
        "(() => {\n"
        f"  const editor = {editor_lit};\n"
        '  if (!editor) return JSON.stringify({success: false, error: "editor not found"});\n'
        "  editor.focus();\n"
        f"{body}"
        "})()\n"
        "// omnihub-chat:inject"
    )


def _chat_submit_code(editors: Sequence[str], send: Optional[str]) -> str:
    editor_lit = _chat_editor_lookup(editors)
    lookup = (
        f"document.querySelector({json.dumps(send, ensure_ascii=False)})"
        if send
        else "null"
    )
    return f"""(() => {{
  const isVisible = element => {{
    if (!element) return false;
    const style = window.getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return style.display !== "none" && style.visibility !== "hidden"
      && rect.width > 0 && rect.height > 0;
  }};
  const editor = {editor_lit};
  if (!editor) return JSON.stringify({{success: false, error: "editor not found"}});
  const send = {lookup};
  if (send && isVisible(send)) {{
    const disabled = send.disabled === true || send.getAttribute("aria-disabled") === "true";
    if (!disabled) {{
      send.click();
      return JSON.stringify({{success: true, method: "button"}});
    }}
  }}
  editor.focus();
  const target = document.activeElement || editor;
  const options = {{key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true}};
  target.dispatchEvent(new KeyboardEvent("keydown", options));
  target.dispatchEvent(new KeyboardEvent("keypress", options));
  target.dispatchEvent(new KeyboardEvent("keyup", options));
  return JSON.stringify({{success: true, method: "enter"}});
}})()
// omnihub-chat:submit"""


def _chat_poll_code(response: str, busy: Optional[str], answer_max: int) -> str:
    selector = json.dumps(response, ensure_ascii=False)
    busy_lit = json.dumps(busy, ensure_ascii=False) if busy else "null"
    return f"""(() => {{
  const isVisible = element => {{
    if (!element) return false;
    const style = window.getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return style.display !== "none" && style.visibility !== "hidden"
      && rect.width > 0 && rect.height > 0;
  }};
  const responses = document.querySelectorAll({selector});
  const last = responses.length ? responses[responses.length - 1] : null;
  const text = last ? (last.innerText || last.textContent || "") : "";
  const busyElement = {busy_lit} ? document.querySelector({busy_lit}) : null;
  const busy = isVisible(busyElement);
  return JSON.stringify({{
    url: location.href,
    title: document.title || "",
    count: responses.length,
    text: text.slice(0, {answer_max}),
    busy
  }});
}})()
// omnihub-chat:poll"""


def _chat_diagnose_code() -> str:
    return f"""(() => {{
  const body = document.body ? (document.body.innerText || document.body.textContent || "") : "";
  return JSON.stringify({{
    url: location.href,
    title: document.title || "",
    text: body.slice(0, {_CHAT_SNIPPET_MAX})
  }});
}})()
// omnihub-chat:diagnose"""


def _evaluate_value(payload: Any) -> Any:
    """Unwrap the daemon's ``evaluate`` reply ``{type, value}``."""
    if isinstance(payload, Mapping) and "value" in payload:
        return payload.get("value")
    return payload


def _maybe_json(value: Any) -> Any:
    """Decode a JSON string returned by site JavaScript.

    JavaScript snippets cannot always hand a live object back through the
    extension, so manifests may return ``JSON.stringify(items)``. A plain
    string that is not JSON is kept as-is.
    """
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text or text[0] not in "[{":
        return value
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return value


def _limit_value(value: Any, limit: int) -> Any:
    if isinstance(value, list):
        return value[:limit]
    if isinstance(value, Mapping):
        for key in ("items", "results", "data"):
            entries = value.get(key)
            if isinstance(entries, list):
                copy = dict(value)
                copy[key] = entries[:limit]
                return copy
    return value


def _page_key(url: str) -> Optional[tuple[str, str]]:
    """Normalize a URL to ``(host-without-www, path)`` for tab matching."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return None
    return host, parts.path.rstrip("/") or "/"


class DaemonAdapter:
    kind = "daemon"

    def __init__(
        self,
        *,
        context: Any = None,
        home: Optional[Path | str] = None,
        environ: Optional[Mapping[str, str]] = None,
        sleep: Any = None,
        clock: Any = None,
    ) -> None:
        self._context = context
        self._home = home
        self._environ = environ
        # Injectable only for deterministic tests; production always uses the
        # real clock and sleep. Chat polling is the one place that waits long
        # enough to matter.
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic

    # -- address / health ------------------------------------------------
    @property
    def addr(self) -> str:
        try:
            return discover_address(home=self._home, environ=self._environ)
        except ValueError as exc:
            raise OmniHubError(NEED_SETUP, str(exc)) from None

    def _ctx(self, ctx: Any = None) -> Any:
        if ctx is not None:
            return ctx
        if self._context is not None:
            return self._context
        from omnihub.core.context import Context  # local import keeps adapters light

        return Context()

    def probe(self) -> Health:
        try:
            base = self.addr
            raw = self._ctx().loopback_http(f"{base}/status", timeout=2)
        except OmniHubError as exc:
            return Health(
                ok=False,
                detail=f"kimi-webbridge daemon is not reachable: {exc.message}",
            )
        except Exception as exc:  # a broken probe must not break doctor
            return Health(ok=False, detail=str(exc)[:300])
        data = raw.data if isinstance(raw.data, Mapping) else {}
        version = data.get("version")
        if data.get("extension_connected") is False:
            return Health(
                ok=False,
                version=version,
                logged_in=False,
                detail="kimi-webbridge daemon is running but the browser extension is not connected",
            )
        return Health(
            ok=True,
            version=version,
            logged_in=True,
            detail=f"kimi-webbridge {version or '(unknown version)'} is running",
        )

    # -- invocation ------------------------------------------------------
    def invoke(self, call: ToolCall, *, ctx: Any) -> RawResult:
        action = str(call.call or "").strip()
        if not action:
            raise OmniHubError(BAD_INPUT, "daemon source requires a call (e.g. snapshot, read)")
        base = self.addr
        platform_id = call.raw.get("platform_id") or DEFAULT_SESSION
        session = call.session or f"omnihub-{platform_id}"
        tab_action = action in _TAB_ACTIONS
        if tab_action and call.session is None:
            # One query = one session = one tab group. A per-invocation suffix
            # keeps concurrent reads (e.g. `search --enrich`) from closing
            # each other's tabs.
            session = f"{session}-{uuid.uuid4().hex[:8]}"
        args = dict(call.args or {})
        extra_meta: dict[str, Any] = {}
        cleanup = tab_action and (
            action != "browse" or bool(call.raw.get("platform_trusted"))
        )
        try:
            if action == "read":
                data = self._read(
                    base,
                    session,
                    args,
                    call,
                    ctx,
                    timeout=call.timeout,
                    max_bytes=call.max_bytes,
                )
            elif action == "browse":
                if not call.raw.get("platform_trusted"):
                    raise OmniHubError(
                        NEED_SETUP,
                        "daemon browse runs JavaScript in the user's browser and requires "
                        "a built-in or explicitly trusted platform",
                    )
                data, extra_meta = self._browse(
                    base,
                    session,
                    args,
                    call,
                    ctx,
                    timeout=call.timeout,
                    max_bytes=call.max_bytes,
                )
            elif action == "chat":
                if not call.raw.get("platform_trusted"):
                    raise OmniHubError(
                        NEED_SETUP,
                        "daemon chat types into the user's browser session and requires "
                        "a built-in or explicitly trusted platform",
                    )
                data, extra_meta = self._chat(
                    base,
                    session,
                    args,
                    call,
                    ctx,
                    timeout=call.timeout,
                    max_bytes=call.max_bytes,
                )
            else:
                data = self._command(
                    base,
                    action,
                    args,
                    session,
                    ctx,
                    timeout=call.timeout,
                    max_bytes=call.max_bytes,
                )
        finally:
            if cleanup:
                self._close_session(base, session, ctx)
        return RawResult(
            ok=True,
            data=data,
            content_type="application/json",
            meta={"daemon_action": action, "session": session, **extra_meta},
        )

    def _command(
        self,
        base: str,
        action: str,
        args: Mapping[str, Any],
        session: str,
        ctx: Any,
        *,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> Any:
        body = json.dumps(
            {"action": action, "args": dict(args), "session": session},
            ensure_ascii=False,
        ).encode("utf-8")
        raw = self._ctx(ctx).loopback_http(
            f"{base}/command",
            method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            data=body,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        payload = raw.data if isinstance(raw.data, Mapping) else None
        if payload is None:
            raise OmniHubError(UPSTREAM_BROKEN, "kimi-webbridge returned a non-JSON response")
        if payload.get("ok") is not True:
            raise _daemon_error(payload.get("error"), action=action)
        return payload.get("data")

    def _close_session(self, base: str, session: str, ctx: Any) -> None:
        """Close every tab this query opened; never raises.

        Cleanup runs for failures too, so the finally block must not replace
        the action's own error with a cleanup error.
        """
        try:
            self._command(
                base,
                "close_session",
                {},
                session,
                ctx,
                timeout=_CLOSE_TIMEOUT,
            )
        except Exception:
            return

    def _read(
        self,
        base: str,
        session: str,
        args: dict[str, Any],
        call: ToolCall,
        ctx: Any,
        *,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> dict:
        target = args.pop("url", None) or call.url or (call.params or {}).get("target")
        if not target:
            raise OmniHubError(
                BAD_INPUT, "daemon read requires a url (args.url or the action target)"
            )
        from omnihub.core.policy import ensure_public_url

        target = ensure_public_url(str(target))
        budget = _positive_int(
            args.pop("max_chars", _DEFAULT_READ_CHARS),
            "max_chars",
            minimum=1,
            maximum=_MAX_READ_CHARS,
        )
        max_pages = _positive_int(
            args.pop("max_pages", _DEFAULT_MAX_PAGES),
            "max_pages",
            minimum=1,
            maximum=_MAX_PAGES,
        )
        new_tab = _as_bool(args.pop("new_tab", True))
        group_title = args.pop("group_title", None)

        navigate_args: dict[str, Any] = {"url": target, "newTab": new_tab}
        if group_title:
            navigate_args["group_title"] = str(group_title)
        navigation = self._command(
            base,
            "navigate",
            navigate_args,
            session,
            ctx,
            timeout=timeout,
            max_bytes=max_bytes,
        )

        snapshot = self._snapshot(
            base,
            session,
            min(budget, _READ_CHUNK_MAX),
            None,
            ctx,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        chunks = [str(snapshot.get("tree_text") or "")]
        pages = 1
        truncated = bool(snapshot.get("truncated"))
        cursor = snapshot.get("next_cursor")
        reason = ""

        while truncated and cursor and pages < max_pages and sum(map(len, chunks)) < budget:
            remaining = budget - sum(map(len, chunks))
            chunk_size = max(1, min(_READ_CHUNK_MAX, remaining))
            try:
                snapshot = self._snapshot(
                    base,
                    session,
                    chunk_size,
                    str(cursor),
                    ctx,
                    timeout=timeout,
                    max_bytes=max_bytes,
                )
            except ExpiredCursor:
                reason = "cursor_expired"
                break
            chunks.append(str(snapshot.get("tree_text") or ""))
            pages += 1
            truncated = bool(snapshot.get("truncated"))
            cursor = snapshot.get("next_cursor")

        raw_total = sum(map(len, chunks))
        text = "".join(chunks)[:budget]
        truncated = bool(truncated or cursor or raw_total > budget)
        if truncated and not reason:
            reason = "max_chars" if raw_total >= budget else "max_pages"

        page_url = snapshot.get("url")
        if not page_url and isinstance(navigation, Mapping):
            page_url = navigation.get("url")
        return {
            "url": page_url or target,
            "title": snapshot.get("title"),
            "text": text,
            "truncated": truncated,
            "truncated_reason": reason or None,
            "pages": pages,
            "tab_id": navigation.get("tabId") if isinstance(navigation, Mapping) else None,
        }

    def _browse(
        self,
        base: str,
        session: str,
        args: dict[str, Any],
        call: ToolCall,
        ctx: Any,
        *,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> tuple[Any, dict[str, Any]]:
        """Navigate, optionally wait for a selector, then run site JavaScript.

        ``browse`` exists because a site search is not one daemon action: the
        page has to load (often client-rendered) before a snippet of
        site-specific JavaScript can turn it into items. The JavaScript runs
        inside the user's page, so it only executes for trusted platforms and
        never receives query text through string interpolation.
        """
        target = args.pop("url", None) or call.url or (call.params or {}).get("target")
        if not target:
            raise OmniHubError(
                BAD_INPUT, "daemon browse requires a url (args.url or the action target)"
            )
        from omnihub.core.policy import ensure_public_url

        target = ensure_public_url(str(target))
        declared_code = args.pop("code", None)
        if call.script:
            if declared_code is not None:
                raise OmniHubError(
                    BAD_INPUT,
                    "daemon browse cannot declare both script and args.code",
                )
            script_path = Path(call.script)
            if script_path.suffix != ".js":
                raise OmniHubError(
                    NEED_SETUP,
                    f"daemon browse script must be a .js file: {script_path.name}",
                )
            code = _load_script_code(script_path)
        else:
            code = declared_code
            if not isinstance(code, str) or not code.strip():
                raise OmniHubError(
                    BAD_INPUT, "daemon browse requires a non-empty code argument"
                )
            if len(code) > _MAX_CODE_CHARS:
                raise OmniHubError(
                    BAD_INPUT,
                    f"daemon browse code exceeds {_MAX_CODE_CHARS} characters",
                )
        wait_for = args.pop("wait_for", None)
        if wait_for is not None and not str(wait_for).strip():
            wait_for = None
        wait_ms = _positive_int(
            args.pop("wait_ms", _DEFAULT_WAIT_MS),
            "wait_ms",
            minimum=0,
            maximum=_MAX_WAIT_MS,
        )
        limit = _positive_int(
            args.pop("limit", _DEFAULT_LIMIT),
            "limit",
            minimum=1,
            maximum=_MAX_LIMIT,
        )
        new_tab = _as_bool(args.pop("new_tab", False))
        bring_to_front = _as_bool(args.pop("bring_to_front", False))
        group_title = args.pop("group_title", None)
        login_markers = _string_list(args.pop("login_url", None))
        user_agent = args.pop("user_agent", None)
        if user_agent is not None and not (
            isinstance(user_agent, Mapping)
            and user_agent
            and all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in user_agent.items()
            )
        ):
            raise OmniHubError(
                BAD_INPUT, "user_agent must be a non-empty object of string values"
            )

        ua_override_failed = False
        target_new_tab = new_tab
        if user_agent is not None:
            # Some sites only serve their content to a different user agent
            # (WeChat's article pages are the motivating case). CDP can only
            # override an existing tab, so open a lightweight tab first, apply
            # the override, then load the target in it. A daemon without CDP
            # support keeps the normal navigation path instead of failing.
            if new_tab or not self._session_has_tab(
                base, session, ctx, timeout=timeout, max_bytes=max_bytes
            ):
                warm_args: dict[str, Any] = {"url": _WARMUP_URL, "newTab": True}
                if group_title:
                    warm_args["group_title"] = str(group_title)
                try:
                    self._command(
                        base,
                        "navigate",
                        warm_args,
                        session,
                        ctx,
                        timeout=timeout,
                        max_bytes=max_bytes,
                    )
                except OmniHubError:
                    pass
            try:
                self._command(
                    base,
                    "cdp",
                    {
                        "method": "Emulation.setUserAgentOverride",
                        "params": dict(user_agent),
                    },
                    session,
                    ctx,
                    timeout=timeout,
                    max_bytes=max_bytes,
                )
                target_new_tab = False
            except OmniHubError:
                ua_override_failed = True

        navigation, nav_timed_out, nav_recovered = self._navigate_and_recover(
            base,
            session,
            target,
            group_title,
            ctx,
            new_tab=target_new_tab,
            timeout=timeout,
            max_bytes=max_bytes,
        )

        page_info = self._command(
            base,
            "evaluate",
            {"code": "JSON.stringify({url: location.href, title: document.title})"},
            session,
            ctx,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        info = _maybe_json(_evaluate_value(page_info))
        if isinstance(info, Mapping):
            page_url = str(info.get("url") or target)
            page_title = str(info.get("title") or "")
        else:
            page_url = (
                str(navigation.get("url") or target)
                if isinstance(navigation, Mapping) and navigation.get("url")
                else target
            )
            page_title = ""
        for marker in login_markers:
            if marker in page_url:
                raise OmniHubError(
                    NEED_LOGIN,
                    f"kimi-webbridge browse landed on a login page ({marker}); "
                    "log in to this site in the connected browser",
                )

        if bring_to_front:
            # Background tabs are throttled/not painted, so pages that load
            # content on scroll (X's home feed) would only yield the first
            # viewport. The daemon emulates focus instead of stealing the
            # user's focus; a daemon without CDP simply keeps the old path.
            try:
                self._command(
                    base,
                    "cdp",
                    {"method": "Page.bringToFront", "params": {}},
                    session,
                    ctx,
                    timeout=_FOCUS_TIMEOUT,
                    max_bytes=max_bytes,
                )
            except OmniHubError:
                pass

        waited_out = False
        if wait_for:
            waited_out = not self._wait_for_selector(
                base,
                session,
                str(wait_for),
                wait_ms,
                ctx,
                timeout=timeout,
                max_bytes=max_bytes,
            )

        payload = self._command(
            base,
            "evaluate",
            {"code": code},
            session,
            ctx,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        value = _evaluate_value(payload)
        value = _maybe_json(value)
        if isinstance(value, Mapping):
            message = str(value.get("message") or value.get("reason") or "").strip()
            if value.get("login"):
                raise OmniHubError(
                    NEED_LOGIN,
                    f"kimi-webbridge browse needs a logged-in session"
                    + (f": {message}" if message else ""),
                )
            if value.get("blocked"):
                raise OmniHubError(
                    PLATFORM_BLOCKED,
                    "the site returned a captcha or risk-control page"
                    + (f": {message}" if message else ""),
                )
            if value.get("not_found"):
                raise OmniHubError(
                    NOT_FOUND, message or "the site returned no matching page"
                )
        value = _limit_value(value, limit)
        meta = {
            "page_url": page_url,
            "page_title": page_title,
            "tab_id": navigation.get("tabId") if isinstance(navigation, Mapping) else None,
            "wait_timed_out": waited_out,
            "nav_timed_out": nav_timed_out,
            "nav_recovered": nav_recovered,
            "ua_override_failed": ua_override_failed,
        }
        return value, meta

    def _chat(
        self,
        base: str,
        session: str,
        args: dict[str, Any],
        call: ToolCall,
        ctx: Any,
        *,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Type one prompt into a chat site, submit it, and read the answer.

        The daemon has no multi-step action, so this composite owns the whole
        interaction: navigate, wait for the editor, capture a response
        baseline, inject, submit, poll until streaming stops, then capture the
        conversation URL. ``url`` is a new-chat URL on the first call and a
        conversation URL when continuing; the returned URL is what a caller
        should persist for the next turn.
        """
        target = args.pop("url", None) or call.url or (call.params or {}).get("target")
        if not target:
            raise OmniHubError(
                BAD_INPUT, "daemon chat requires a url (args.url or the action target)"
            )
        from omnihub.core.policy import ensure_public_url

        target = ensure_public_url(str(target))

        prompt = args.pop("prompt", None)
        if prompt is None:
            prompt = (call.params or {}).get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise OmniHubError(BAD_INPUT, "daemon chat requires a non-empty prompt")
        if "\x00" in prompt:
            raise OmniHubError(BAD_INPUT, "daemon chat prompt contains a NUL byte")
        if len(prompt) > _CHAT_PROMPT_MAX:
            raise OmniHubError(
                BAD_INPUT,
                f"daemon chat prompt exceeds {_CHAT_PROMPT_MAX} characters",
            )

        editor_selectors = _chat_selectors(args.pop("editor", None), "editor")
        response = _chat_selector(args.pop("response", None), "response")
        injection = str(args.pop("injection", "paste") or "paste").strip().lower()
        if injection not in _CHAT_INJECTIONS:
            allowed = ", ".join(sorted(_CHAT_INJECTIONS))
            raise OmniHubError(
                BAD_INPUT, f"injection must be one of {allowed}, not {injection!r}"
            )
        send = args.pop("send", None)
        send = _chat_selector(send, "send") if send else None
        busy = args.pop("busy", None)
        busy = _chat_selector(busy, "busy") if busy else None
        wait_ms = _positive_int(
            args.pop("wait_ms", _CHAT_DEFAULT_WAIT_MS),
            "wait_ms",
            minimum=1,
            maximum=_CHAT_MAX_WAIT_MS,
        )
        stable_seconds = _positive_float(
            args.pop("stable_seconds", _CHAT_DEFAULT_STABLE_SECONDS),
            "stable_seconds",
            minimum=0.0,
            maximum=_CHAT_MAX_STABLE_SECONDS,
        )
        max_wait = _positive_float(
            args.pop("max_wait_seconds", _CHAT_DEFAULT_MAX_WAIT_SECONDS),
            "max_wait_seconds",
            minimum=1.0,
            maximum=_CHAT_MAX_WAIT_SECONDS,
        )
        new_tab = _as_bool(args.pop("new_tab", True))
        group_title = args.pop("group_title", None)
        login_markers = _string_list(args.pop("login_url", None))
        login_text = _chat_patterns(args.pop("login_text", None), "login_text")
        blocked_text = _chat_patterns(args.pop("blocked_text", None), "blocked_text")
        rate_text = _chat_patterns(
            args.pop("rate_limit_text", None), "rate_limit_text"
        )

        conversation_pattern: Optional[re.Pattern[str]] = None
        pattern_source = args.pop("conversation_pattern", None)
        if pattern_source:
            try:
                conversation_pattern = re.compile(str(pattern_source))
            except re.error as exc:
                raise OmniHubError(
                    NEED_SETUP,
                    f"invalid conversation_pattern in manifest: {exc}",
                ) from None

        def diagnose(reason: str) -> OmniHubError:
            """Turn a stalled page into the most specific error we can prove."""
            page: Mapping[str, Any] = {}
            try:
                page = self._chat_evaluate(
                    base,
                    session,
                    _chat_diagnose_code(),
                    ctx,
                    timeout=timeout,
                    max_bytes=max_bytes,
                )
            except OmniHubError:
                page = {}
            url = str(page.get("url") or "")
            snippet = " ".join(str(page.get("text") or "").split())[:400]
            if any(marker in url for marker in login_markers) or _chat_match(
                login_text, snippet
            ):
                detail = f"{reason}; the site redirected to a login page"
                return OmniHubError(NEED_LOGIN, detail)
            if _chat_match(blocked_text, snippet):
                return OmniHubError(
                    PLATFORM_BLOCKED,
                    f"{reason}; the site returned a verification or risk-control page"
                    + (f": {snippet}" if snippet else ""),
                )
            if _chat_match(rate_text, snippet):
                return OmniHubError(
                    RATE_LIMITED,
                    f"{reason}; the site reports a rate or usage limit"
                    + (f": {snippet}" if snippet else ""),
                )
            detail = reason + (f": {snippet}" if snippet else "")
            return OmniHubError(TIMEOUT, detail)

        navigation, nav_timed_out, nav_recovered = self._navigate_and_recover(
            base,
            session,
            target,
            group_title,
            ctx,
            new_tab=new_tab,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        page = self._chat_evaluate(
            base,
            session,
            _chat_page_code(),
            ctx,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        page_url = str(
            page.get("url")
            or (navigation.get("url") if isinstance(navigation, Mapping) else "")
            or target
        )
        for marker in login_markers:
            if marker in page_url:
                raise OmniHubError(
                    NEED_LOGIN,
                    f"chat landed on a login page ({marker}); log in to this site "
                    "in the connected browser",
                )

        if not self._wait_for_selector(
            base,
            session,
            ", ".join(editor_selectors),
            wait_ms,
            ctx,
            timeout=timeout,
            max_bytes=max_bytes,
        ):
            raise diagnose(
                f"chat editor did not appear within {wait_ms / 1000:g}s"
            )

        baseline = self._chat_evaluate(
            base,
            session,
            _chat_baseline_code(response),
            ctx,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        try:
            baseline_count = int(baseline.get("count") or 0)
        except (TypeError, ValueError):
            baseline_count = 0
        baseline_text = str(baseline.get("text") or "")

        injected = self._chat_evaluate(
            base,
            session,
            _chat_inject_code(editor_selectors, prompt, injection),
            ctx,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        if not injected.get("success"):
            detail = str(injected.get("error") or "unknown error")
            raise OmniHubError(
                UPSTREAM_BROKEN, f"chat could not fill the editor: {detail}"
            )
        # React/ProseMirror state needs a tick before the submit key or button
        # sees a non-empty editor.
        self._sleep(_CHAT_SETTLE_SECONDS)

        submitted = self._chat_evaluate(
            base,
            session,
            _chat_submit_code(editor_selectors, send),
            ctx,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        if not submitted.get("success"):
            detail = str(submitted.get("error") or "unknown error")
            raise OmniHubError(UPSTREAM_BROKEN, f"chat could not submit: {detail}")

        poll_code = _chat_poll_code(response, busy, _CHAT_ANSWER_MAX)
        # Some sites render the user's own message with the same selector as an
        # assistant message (DeepSeek's generic fallbacks are the motivating
        # case). Ignore an exact echo of the prompt so a slow first token is
        # not mistaken for the answer.
        prompt_echo = " ".join(prompt.split())
        started = self._clock()
        deadline = started + max_wait
        appeared = False
        stable = False
        last_text = ""
        last_change = started
        response_count = baseline_count
        final: Mapping[str, Any] = baseline

        while self._clock() < deadline:
            poll = self._chat_evaluate(
                base,
                session,
                poll_code,
                ctx,
                timeout=timeout,
                max_bytes=max_bytes,
            )
            final = poll
            url = str(poll.get("url") or "")
            for marker in login_markers:
                if marker in url:
                    raise OmniHubError(
                        NEED_LOGIN,
                        f"chat was redirected to a login page ({marker}); log in "
                        "to this site in the connected browser",
                    )
            try:
                response_count = int(poll.get("count") or 0)
            except (TypeError, ValueError):
                response_count = 0
            text = str(poll.get("text") or "")
            busy_now = bool(poll.get("busy"))
            candidate = bool(text.strip()) and " ".join(text.split()) != prompt_echo
            changed = candidate and text != baseline_text
            if not appeared and (
                (response_count > baseline_count and candidate)
                or (response_count == baseline_count and changed)
            ):
                appeared = True
                last_change = self._clock()
            if appeared:
                if text != last_text or busy_now:
                    last_text = text
                    last_change = self._clock()
                elif self._clock() - last_change >= stable_seconds:
                    stable = True
                    break
            self._sleep(_CHAT_POLL_SECONDS)

        if not appeared or not last_text.strip():
            raise diagnose(
                f"chat answer did not appear within {max_wait:g}s"
            )

        answer = last_text.strip()
        answer_truncated = len(answer) > _CHAT_ANSWER_MAX
        if answer_truncated:
            answer = answer[:_CHAT_ANSWER_MAX]

        final_url = str(final.get("url") or page_url or target)
        if conversation_pattern is not None and not conversation_pattern.search(
            final_url
        ):
            # Some clients only rewrite the URL once streaming starts or ends.
            settle_deadline = self._clock() + 5.0
            while self._clock() < settle_deadline:
                self._sleep(_CHAT_POLL_SECONDS)
                try:
                    poll = self._chat_evaluate(
                        base,
                        session,
                        poll_code,
                        ctx,
                        timeout=timeout,
                        max_bytes=max_bytes,
                    )
                except OmniHubError:
                    break
                candidate = str(poll.get("url") or "")
                if candidate:
                    final_url = candidate
                if conversation_pattern.search(final_url):
                    break

        conversation_id: Optional[str] = None
        if conversation_pattern is not None:
            match = conversation_pattern.search(final_url)
            if match is not None and match.groups():
                conversation_id = match.group(1)

        elapsed_ms = int((self._clock() - started) * 1000)
        data = {
            "url": final_url,
            "title": str(final.get("title") or page.get("title") or ""),
            "text": answer,
            "conversation_id": conversation_id,
            "message_count": response_count,
            "stable": stable,
            "truncated": (not stable) or answer_truncated,
            "truncated_reason": (
                None
                if stable and not answer_truncated
                else ("max_chars" if answer_truncated else "max_wait")
            ),
            "elapsed_ms": elapsed_ms,
            "initial_url": target,
            "url_changed": final_url != target,
        }
        meta = {
            "conversation_url": final_url,
            "response_stable": stable,
            "wait_timed_out": not stable,
            "tab_id": (
                navigation.get("tabId") if isinstance(navigation, Mapping) else None
            ),
            "nav_timed_out": nav_timed_out,
            "nav_recovered": nav_recovered,
        }
        return data, meta

    def _chat_evaluate(
        self,
        base: str,
        session: str,
        code: str,
        ctx: Any,
        *,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> Mapping[str, Any]:
        payload = self._command(
            base,
            "evaluate",
            {"code": code},
            session,
            ctx,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        value = _maybe_json(_evaluate_value(payload))
        if not isinstance(value, Mapping):
            raise OmniHubError(
                UPSTREAM_BROKEN, "chat page script returned no object"
            )
        return value

    def _navigate_and_recover(
        self,
        base: str,
        session: str,
        target: str,
        group_title: Any,
        ctx: Any,
        *,
        new_tab: bool,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> tuple[Any, bool, bool]:
        """Navigate, recovering the tab when the page's load event times out.

        Client-rendered sites often keep a connection open and never fire the
        load event. The page can still be usable, so the caller gets the
        recovered tab instead of a hard failure.
        """
        navigate_args: dict[str, Any] = {"url": target, "newTab": new_tab}
        if group_title:
            navigate_args["group_title"] = str(group_title)
        # Some daemon builds do not report a tab's group title, so ownership
        # cannot be proven from ``groupTitle`` alone. Snapshot the tabs that
        # existed before we navigated; a tab that appears afterwards and
        # matches the target is the one this call opened.
        known_tab_ids = self._tab_ids(
            base, session, ctx, timeout=timeout, max_bytes=max_bytes
        )
        try:
            navigation = self._command(
                base,
                "navigate",
                navigate_args,
                session,
                ctx,
                timeout=timeout,
                max_bytes=max_bytes,
            )
            return navigation, False, False
        except OmniHubError as exc:
            if exc.code != TIMEOUT:
                raise

        recovered = self._recover_tab(
            base,
            session,
            target,
            group_title,
            ctx,
            known_tab_ids=known_tab_ids,
            timeout=timeout,
            max_bytes=max_bytes,
        )
        if recovered is None:
            raise OmniHubError(
                TIMEOUT,
                "kimi-webbridge navigation timed out and did not produce a usable tab",
            ) from None
        return recovered, True, True

    def _session_has_tab(
        self,
        base: str,
        session: str,
        ctx: Any,
        *,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> bool:
        """Whether the session already owns a tab we can attach CDP to."""
        try:
            data = self._command(
                base,
                "list_tabs",
                {},
                session,
                ctx,
                timeout=timeout,
                max_bytes=max_bytes,
            )
        except OmniHubError:
            return False
        tabs = data.get("tabs") if isinstance(data, Mapping) else None
        return isinstance(tabs, list) and bool(tabs)

    def _tab_ids(
        self,
        base: str,
        session: str,
        ctx: Any,
        *,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> Optional[frozenset[int]]:
        """Best-effort snapshot of the browser's current tab ids."""
        try:
            data = self._command(
                base,
                "list_browser_tabs",
                {},
                session,
                ctx,
                timeout=timeout,
                max_bytes=max_bytes,
            )
        except OmniHubError:
            return None
        tabs = data.get("tabs") if isinstance(data, Mapping) else None
        if not isinstance(tabs, list):
            return None
        ids = set()
        for tab in tabs:
            if isinstance(tab, Mapping) and tab.get("tabId") is not None:
                try:
                    ids.add(int(tab["tabId"]))
                except (TypeError, ValueError):
                    continue
        return frozenset(ids)

    def _recover_tab(
        self,
        base: str,
        session: str,
        target: str,
        group_title: Any,
        ctx: Any,
        *,
        known_tab_ids: Optional[frozenset[int]] = None,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> Optional[Mapping[str, Any]]:
        """Attach the tab a timed-out navigation left behind, if identifiable."""
        # Reusing a session tab (newTab=false) leaves that tab current even when
        # navigate reports a load timeout, so no attach is needed.
        try:
            current = self._command(
                base,
                "list_tabs",
                {},
                session,
                ctx,
                timeout=timeout,
                max_bytes=max_bytes,
            )
        except OmniHubError:
            current = None
        session_tabs = current.get("tabs") if isinstance(current, Mapping) else None
        if isinstance(session_tabs, list):
            owned = [
                tab
                for tab in session_tabs
                if isinstance(tab, Mapping) and tab.get("tabId") is not None
            ]
            if owned:
                tagged_now = [
                    tab
                    for tab in owned
                    if group_title and tab.get("groupTitle") == str(group_title)
                ]
                return max(
                    tagged_now or owned, key=lambda tab: int(tab.get("tabId") or 0)
                )

        try:
            data = self._command(
                base,
                "list_browser_tabs",
                {},
                session,
                ctx,
                timeout=timeout,
                max_bytes=max_bytes,
            )
        except OmniHubError:
            return None
        tabs = data.get("tabs") if isinstance(data, Mapping) else None
        if not isinstance(tabs, list):
            return None
        candidates = [
            tab
            for tab in tabs
            if isinstance(tab, Mapping) and tab.get("tabId") is not None
        ]
        wanted = _page_key(target)
        wanted_host = wanted[0] if wanted else None
        tagged = [
            tab
            for tab in candidates
            if group_title and tab.get("groupTitle") == str(group_title)
        ]
        # Only tabs inside one of our own groups are eligible. A timed-out
        # navigation must never hand us a tab the user opened, because cleanup
        # closes the session when the action finishes.
        same_page_owned = [
            tab
            for tab in candidates
            if _page_key(str(tab.get("url") or "")) == wanted
            and str(tab.get("groupTitle") or "").startswith("omnihub:")
        ]
        # Pages redirect (search_result -> explore), and a reused tab keeps the
        # group title of the earlier navigation. Stay inside our own groups
        # before considering any tab on the same host.
        same_host_owned = [
            tab
            for tab in candidates
            if wanted_host
            and (_page_key(str(tab.get("url") or "")) or ("", ""))[0] == wanted_host
            and str(tab.get("groupTitle") or "").startswith("omnihub:")
        ]
        # Tabs that did not exist before this navigation started. This is the
        # ownership signal available when the daemon omits group titles; a
        # user tab with the same URL was in the snapshot and is excluded.
        newer = []
        if known_tab_ids is not None:
            for tab in candidates:
                try:
                    tab_id = int(tab["tabId"])
                except (TypeError, ValueError):
                    continue
                if tab_id not in known_tab_ids:
                    newer.append(tab)
        matched_new = [
            tab for tab in newer if _page_key(str(tab.get("url") or "")) == wanted
        ]
        if not matched_new and wanted_host:
            matched_new = [
                tab
                for tab in newer
                if (_page_key(str(tab.get("url") or "")) or ("", ""))[0] == wanted_host
            ]
        pool = tagged or same_page_owned or same_host_owned or matched_new
        if not pool:
            return None
        chosen = max(pool, key=lambda tab: int(tab.get("tabId") or 0))
        try:
            attached = self._command(
                base,
                "attach_tab",
                {"tabId": chosen["tabId"]},
                session,
                ctx,
                timeout=timeout,
                max_bytes=max_bytes,
            )
        except OmniHubError:
            return None
        return attached if isinstance(attached, Mapping) else chosen

    def _wait_for_selector(
        self,
        base: str,
        session: str,
        selector: str,
        wait_ms: int,
        ctx: Any,
        *,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> bool:
        """Poll until ``selector`` exists, bounded by ``wait_ms``."""
        deadline = self._clock() + (wait_ms / 1000)
        expression = f"!!document.querySelector({json.dumps(selector)})"
        while True:
            payload = self._command(
                base,
                "evaluate",
                {"code": expression},
                session,
                ctx,
                timeout=timeout,
                max_bytes=max_bytes,
            )
            if bool(_evaluate_value(payload)):
                return True
            remaining = deadline - self._clock()
            if remaining <= 0:
                return False
            self._sleep(min(_POLL_SECONDS, remaining))

    def _snapshot(
        self,
        base: str,
        session: str,
        max_chars: int,
        cursor: Optional[str],
        ctx: Any,
        *,
        timeout: Optional[float] = None,
        max_bytes: Optional[int] = None,
    ) -> Mapping[str, Any]:
        args: dict[str, Any] = {"format": "aria", "max_chars": max_chars}
        if cursor:
            args["cursor"] = cursor
        data = self._command(
            base, "snapshot", args, session, ctx, timeout=timeout, max_bytes=max_bytes
        )
        if not isinstance(data, Mapping):
            raise OmniHubError(UPSTREAM_BROKEN, "kimi-webbridge snapshot returned no data")
        return data
