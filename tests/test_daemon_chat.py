from __future__ import annotations

import json

import pytest

from omnihub.adapters.base import RawResult, ToolCall
from omnihub.adapters.daemon import DaemonAdapter
from omnihub.core.result import (
    BAD_INPUT,
    NEED_LOGIN,
    NEED_SETUP,
    RATE_LIMITED,
    TIMEOUT,
    OmniHubError,
)

CONVERSATION = "https://chat.deepseek.com/a/chat/s/new123"
NEW_CHAT = "https://chat.deepseek.com/"


class Clock:
    """A deterministic clock: sleeping advances it, nothing else does."""

    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


class FakeLoopback:
    timeout = 30

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def loopback_http(
        self,
        url,
        *,
        method="GET",
        headers=None,
        data=None,
        timeout=None,
        max_bytes=None,
    ):
        payload = json.loads(data) if data else None
        self.calls.append({"url": url, "method": method, "payload": payload})
        result = self.handler(url, payload)
        if isinstance(result, BaseException):
            raise result
        return result


def _ok(data):
    return RawResult(data={"ok": True, "data": data})


def _closed(count=1):
    return _ok({"success": True, "closed": count})


def _evaluate(value):
    # The daemon wraps evaluate results in {type, value}; strings are what the
    # page scripts return via JSON.stringify.
    if isinstance(value, str):
        return _ok({"type": "string", "value": value})
    return _ok({"type": "object", "value": value})


def _json(**fields):
    return json.dumps(fields, ensure_ascii=False)


def _adapter(handler, tmp_path, clock):
    return DaemonAdapter(
        context=FakeLoopback(handler),
        home=tmp_path,
        environ={},
        sleep=clock.sleep,
        clock=clock,
    )


def _call(args=None, *, trusted=True):
    return ToolCall(
        adapter="daemon",
        call="chat",
        args={
            "url": NEW_CHAT,
            "prompt": "hello\nworld",
            "editor": "textarea",
            "response": ".answer",
            "injection": "textarea",
            "stable_seconds": 0.001,
            "max_wait_seconds": 30,
            "wait_ms": 1000,
            "login_url": ["/sign_in"],
            "conversation_pattern": r"/a/chat/s/([0-9A-Za-z_-]+)",
            **dict(args or {}),
        },
        raw={"platform_id": "deepseek", "platform_trusted": trusted},
    )


def _handler(*, page_url=NEW_CHAT, poll_texts=("old", "new answer", "new answer")):
    state = {"polls": 0}

    def handler(url, payload):
        if url.endswith("/status"):
            return RawResult(data={"running": True, "extension_connected": True})
        assert isinstance(payload, dict), payload
        action = payload.get("action")
        if action == "close_session":
            return _closed()
        if action == "list_browser_tabs":
            return _ok({"tabs": []})
        if action == "navigate":
            return _ok({"success": True, "url": payload["args"]["url"], "tabId": 7})
        assert action == "evaluate", action
        code = payload["args"]["code"]
        if "omnihub-chat:page" in code:
            return _evaluate(_json(url=page_url, title="DeepSeek", ready="complete"))
        if code.startswith("!!document.querySelector"):
            return _evaluate("true")
        if "omnihub-chat:baseline" in code:
            return _evaluate(_json(url=page_url, title="DeepSeek", count=1, text="old"))
        if "omnihub-chat:inject" in code:
            return _evaluate(_json(success=True, method="native-setter", length=5))
        if "omnihub-chat:submit" in code:
            return _evaluate(_json(success=True, method="enter"))
        if "omnihub-chat:poll" in code:
            index = min(state["polls"], len(poll_texts) - 1)
            text = poll_texts[index]
            state["polls"] += 1
            return _evaluate(
                _json(
                    url=CONVERSATION,
                    title="DeepSeek",
                    count=1 if text == "old" else 2,
                    text=text,
                    busy=False,
                )
            )
        if "omnihub-chat:diagnose" in code:
            return _evaluate(_json(url=NEW_CHAT, title="DeepSeek", text=""))
        raise AssertionError(f"unexpected evaluate code: {code[:120]}")

    return handler


def test_chat_invokes_the_daemon_and_returns_the_new_answer(tmp_path):
    clock = Clock()
    adapter = _adapter(_handler(), tmp_path, clock)
    result = adapter.invoke(_call(), ctx=adapter._context)

    data = result.data
    assert data["url"] == CONVERSATION
    assert data["text"] == "new answer"
    assert data["conversation_id"] == "new123"
    assert data["initial_url"] == NEW_CHAT
    assert data["url_changed"] is True
    assert data["stable"] is True
    assert data["truncated"] is False
    assert result.meta["conversation_url"] == CONVERSATION
    assert result.meta["response_stable"] is True
    assert result.meta["tab_id"] == 7
    assert result.meta["session"].startswith("omnihub-deepseek-")

    actions = [call["payload"]["action"] for call in adapter._context.calls]
    assert actions[0] == "list_browser_tabs"
    assert "navigate" in actions
    assert actions[-1] == "close_session"
    assert actions.count("evaluate") >= 5


def test_chat_prompt_is_json_escaped_into_the_page_script(tmp_path):
    clock = Clock()
    prompt = 'line one\nline "two" ${secret:TOKEN}\nline three'
    adapter = _adapter(_handler(), tmp_path, clock)
    result = adapter.invoke(_call({"prompt": prompt}), ctx=adapter._context)
    assert result.data["text"] == "new answer"

    inject_code = next(
        call["payload"]["args"]["code"]
        for call in adapter._context.calls
        if isinstance((call.get("payload") or {}).get("args"), dict)
        and "omnihub-chat:inject" in call["payload"]["args"].get("code", "")
    )
    assert json.dumps(prompt, ensure_ascii=False) in inject_code


def test_chat_ignores_an_echo_of_the_prompt(tmp_path):
    clock = Clock()
    adapter = _adapter(
        _handler(poll_texts=("old", "hello world", "final answer", "final answer")),
        tmp_path,
        clock,
    )
    result = adapter.invoke(_call(), ctx=adapter._context)
    assert result.data["text"] == "final answer"


def test_chat_login_marker_fails_as_need_login_and_closes_the_tab(tmp_path):
    clock = Clock()
    adapter = _adapter(
        _handler(page_url="https://chat.deepseek.com/sign_in"), tmp_path, clock
    )
    with pytest.raises(OmniHubError) as excinfo:
        adapter.invoke(_call(), ctx=adapter._context)
    assert excinfo.value.code == NEED_LOGIN
    actions = [call["payload"]["action"] for call in adapter._context.calls]
    assert actions[-1] == "close_session"


def test_chat_untrusted_platform_is_refused(tmp_path):
    clock = Clock()
    adapter = _adapter(_handler(), tmp_path, clock)
    with pytest.raises(OmniHubError) as excinfo:
        adapter.invoke(_call(trusted=False), ctx=adapter._context)
    assert excinfo.value.code == NEED_SETUP
    actions = [call["payload"]["action"] for call in adapter._context.calls]
    assert actions == ["close_session"]


def test_chat_timeout_is_classified_from_the_page(tmp_path):
    clock = Clock()

    def handler(url, payload):
        if payload["action"] == "close_session":
            return _closed()
        if payload["action"] == "list_browser_tabs":
            return _ok({"tabs": []})
        if payload["action"] == "navigate":
            return _ok({"success": True, "url": payload["args"]["url"], "tabId": 7})
        code = payload["args"]["code"]
        if "omnihub-chat:page" in code:
            return _evaluate(_json(url=NEW_CHAT, title="DeepSeek", ready="complete"))
        if code.startswith("!!document.querySelector"):
            return _evaluate("true")
        if "omnihub-chat:baseline" in code:
            return _evaluate(_json(url=NEW_CHAT, count=1, text="old"))
        if "omnihub-chat:inject" in code:
            return _evaluate(_json(success=True, length=5))
        if "omnihub-chat:submit" in code:
            return _evaluate(_json(success=True, method="enter"))
        if "omnihub-chat:poll" in code:
            return _evaluate(_json(url=NEW_CHAT, count=1, text="old", busy=False))
        if "omnihub-chat:diagnose" in code:
            return _evaluate(
                _json(url=NEW_CHAT, text="Server is busy, please try again later")
            )
        raise AssertionError(code)

    adapter = _adapter(handler, tmp_path, clock)
    call = _call(
        {
            "max_wait_seconds": 3,
            "rate_limit_text": "server is busy",
            "conversation_pattern": r"/a/chat/s/([0-9A-Za-z_-]+)",
        }
    )
    with pytest.raises(OmniHubError) as excinfo:
        adapter.invoke(call, ctx=adapter._context)
    assert excinfo.value.code == RATE_LIMITED
    assert "server is busy" in excinfo.value.message.lower()


def test_chat_timeout_without_a_diagnosis_is_a_timeout(tmp_path):
    clock = Clock()
    adapter = _adapter(
        _handler(poll_texts=("old",)), tmp_path, clock
    )
    with pytest.raises(OmniHubError) as excinfo:
        adapter.invoke(
            _call({"max_wait_seconds": 3}), ctx=adapter._context
        )
    assert excinfo.value.code == TIMEOUT


def test_chat_rejects_bad_injection_and_missing_prompt(tmp_path):
    clock = Clock()
    adapter = _adapter(_handler(), tmp_path, clock)
    with pytest.raises(OmniHubError) as excinfo:
        adapter.invoke(
            _call({"injection": "teleport"}), ctx=adapter._context
        )
    assert excinfo.value.code == BAD_INPUT

    call = _call()
    call.args.pop("prompt")
    with pytest.raises(OmniHubError) as excinfo:
        adapter.invoke(call, ctx=adapter._context)
    assert excinfo.value.code == BAD_INPUT
