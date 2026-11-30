from __future__ import annotations

import json
import stat

import pytest

from omnihub.adapters.base import Health, RawResult
from omnihub.cli import main
from omnihub.core.chat_sessions import ChatSessions, validate_name
from omnihub.core.config import DEFAULT_ROUTING
from omnihub.core.pipeline import run_action
from omnihub.core.registry import discover
from omnihub.core.result import BAD_INPUT, NOT_FOUND, UPSTREAM_BROKEN, envelope, make_item

CHAT_DEFAULTS = {
    "chatgpt": "https://chatgpt.com/",
    "deepseek": "https://chat.deepseek.com/",
    "gemini": "https://gemini.google.com/app",
    "glm": "https://chatglm.cn/miniapp/home?lang=zh",
}


def _payload(capsys):
    captured = capsys.readouterr()
    return json.loads(captured.out), captured


class DaemonStub:
    kind = "daemon"

    def __init__(self, data):
        self.data = data
        self.calls = []

    def probe(self):
        return Health(ok=True)

    def invoke(self, call, *, ctx):
        self.calls.append(call)
        return RawResult(data=self.data)


def _answer(url="https://chat.deepseek.com/a/chat/s/abc123", text="answer"):
    return {
        "url": url,
        "title": "DeepSeek",
        "text": text,
        "conversation_id": url.rsplit("/", 1)[-1],
        "message_count": 2,
        "stable": True,
        "truncated": False,
        "truncated_reason": None,
        "elapsed_ms": 42,
        "initial_url": "https://chat.deepseek.com/",
        "url_changed": True,
    }


def test_chat_platforms_are_separate_and_only_declare_chat():
    registry = discover(plugin_dirs=[], include_builtin=True)
    assert registry.errors == []
    for platform_id, default_url in CHAT_DEFAULTS.items():
        platform = registry.platforms[platform_id]
        assert platform.trusted is True
        assert platform.level == "optional"
        assert platform.supports("chat")
        assert "search" not in platform.actions
        assert "read" not in platform.actions
        assert platform.domains
        action = platform.actions["chat"]
        assert action.params["prompt"]["required"] is True
        assert action.params["url"]["default"] == default_url
        sources = action.enabled_sources()
        assert len(sources) == 1
        source = sources[0]
        assert source.adapter == "daemon"
        assert source.call == "chat"
        assert source.when == "adapter:daemon"
        assert source.parse == ("daemon_chat",)
        assert source.args["url"] == "${url}"
        assert source.args["prompt"] == "${prompt}"
        assert source.args["editor"]
        assert source.args["response"]
        assert source.args["injection"] in {"paste", "textarea", "richtext"}


def test_chat_pipeline_uses_the_new_chat_url_by_default():
    registry = discover(plugin_dirs=[], include_builtin=True)
    daemon = DaemonStub(_answer("https://chat.deepseek.com/a/chat/s/abc123"))

    result = run_action(
        registry,
        DEFAULT_ROUTING,
        action="chat",
        params={"prompt": "hello"},
        ctx=object(),
        platform="deepseek",
        adapters={"daemon": daemon},
    )

    assert result["ok"] is True
    assert result["channel"] == "deepseek"
    assert result["backend"] == "kimi-browser"
    item = result["items"][0]
    assert item["url"] == "https://chat.deepseek.com/a/chat/s/abc123"
    assert item["text"] == "answer"
    assert item["platform"] == "deepseek"
    assert item["raw"]["conversation_id"] == "abc123"
    call = daemon.calls[0]
    assert call.args["url"] == "https://chat.deepseek.com/"
    assert call.args["prompt"] == "hello"
    assert call.raw["platform_trusted"] is True


def test_glm_pipeline_uses_the_miniapp_home_and_chatglm_selectors():
    registry = discover(plugin_dirs=[], include_builtin=True)
    url = "https://chatglm.cn/chat/general/abc123?lang=zh"
    daemon = DaemonStub(
        {
            "url": url,
            "title": "AgentMore",
            "text": "glm answer",
            "conversation_id": "abc123",
            "message_count": 2,
            "stable": True,
            "truncated": False,
            "elapsed_ms": 20,
            "initial_url": CHAT_DEFAULTS["glm"],
            "url_changed": True,
        }
    )

    result = run_action(
        registry,
        DEFAULT_ROUTING,
        action="chat",
        params={"prompt": "你好"},
        ctx=object(),
        platform="glm",
        adapters={"daemon": daemon},
    )

    assert result["ok"] is True
    assert result["items"][0]["url"] == url
    assert result["items"][0]["text"] == "glm answer"
    call = daemon.calls[0]
    assert call.args["url"] == CHAT_DEFAULTS["glm"]
    assert call.args["editor"] == [".chat-textarea textarea", "textarea"]
    assert call.args["injection"] == "textarea"
    assert call.args["busy"] == "button.send-button--stop"
    assert "send-button--disabled" in call.args["send"]


def test_glm_conversation_pattern_covers_both_chat_routes():
    import re

    registry = discover(plugin_dirs=[], include_builtin=True)
    pattern = registry.platforms["glm"].actions["chat"].sources[0].args[
        "conversation_pattern"
    ]
    general = re.search(pattern, "https://chatglm.cn/chat/general/abc123?lang=zh")
    agent = re.search(pattern, "https://chatglm.cn/chat/claw456/def789?lang=zh")
    assert general and general.group(1) == "abc123"
    assert agent and agent.group(1) == "def789"


def test_chat_pipeline_continues_an_explicit_conversation_url():
    registry = discover(plugin_dirs=[], include_builtin=True)
    url = "https://chatgpt.com/c/68f00000-0000-0000-0000-000000000000"
    daemon = DaemonStub(_answer(url))

    result = run_action(
        registry,
        DEFAULT_ROUTING,
        action="chat",
        params={"prompt": "follow up", "url": url},
        ctx=object(),
        platform="chatgpt",
        adapters={"daemon": daemon},
    )

    assert result["ok"] is True
    assert daemon.calls[0].args["url"] == url
    assert result["items"][0]["url"] == url


def test_chat_pipeline_rejects_an_empty_answer():
    registry = discover(plugin_dirs=[], include_builtin=True)
    daemon = DaemonStub(_answer(text="   "))

    result = run_action(
        registry,
        DEFAULT_ROUTING,
        action="chat",
        params={"prompt": "hello"},
        ctx=object(),
        platform="gemini",
        adapters={"daemon": daemon},
    )

    assert result["ok"] is False
    assert result["error"]["code"] == UPSTREAM_BROKEN
    assert "empty" in result["error"]["message"]


def test_chat_pipeline_needs_a_prompt():
    registry = discover(plugin_dirs=[], include_builtin=True)
    result = run_action(
        registry,
        DEFAULT_ROUTING,
        action="chat",
        params={},
        ctx=object(),
        platform="chatgpt",
        adapters={"daemon": DaemonStub(_answer())},
    )
    assert result["ok"] is False
    assert result["error"]["code"] == BAD_INPUT
    assert "prompt" in result["error"]["message"]


def _fake_run_action(monkeypatch, *, answer_url, text="answer"):
    captured = {}

    def fake(registry, routing, **kwargs):
        captured.update(kwargs)
        return envelope(
            channel=kwargs["platform"],
            action="chat",
            backend="kimi-browser",
            items=[
                make_item(
                    title="Answer",
                    url=answer_url,
                    text=text,
                    raw={"conversation_id": answer_url.rsplit("/", 1)[-1]},
                )
            ],
            meta={"platform": kwargs["platform"]},
        )

    monkeypatch.setattr("omnihub.cli.run_action", fake)
    return captured


def test_chat_cli_starts_a_new_conversation_and_saves_the_session(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("OMNIHUB_STATE_DIR", str(tmp_path / "state"))
    url = "https://chat.deepseek.com/a/chat/s/abc123"
    captured = _fake_run_action(monkeypatch, answer_url=url)

    assert (
        main(
            [
                "chat",
                "hello",
                "--platform",
                "deepseek",
                "--session",
                "design-review",
            ]
        )
        == 0
    )
    payload, _ = _payload(capsys)
    assert payload["ok"] is True
    assert captured["action"] == "chat"
    assert captured["platform"] == "deepseek"
    assert captured["params"] == {"prompt": "hello"}
    assert payload["meta"]["chat"]["session"] == "design-review"
    assert payload["meta"]["chat"]["conversation_url"] == url
    stored = ChatSessions(tmp_path / "state" / "chat_sessions.json").get(
        "design-review"
    )
    assert stored["platform"] == "deepseek"
    assert stored["url"] == url
    assert stored["turns"] == 1


def test_chat_cli_reuses_a_named_session_without_platform(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OMNIHUB_STATE_DIR", str(tmp_path / "state"))
    sessions = ChatSessions()
    sessions.put(
        "design-review",
        platform="deepseek",
        url="https://chat.deepseek.com/a/chat/s/old123",
    )
    captured = _fake_run_action(
        monkeypatch,
        answer_url="https://chat.deepseek.com/a/chat/s/old123",
    )

    assert main(["chat", "follow up", "--session", "design-review"]) == 0
    payload, _ = _payload(capsys)
    assert captured["platform"] == "deepseek"
    assert captured["params"]["url"] == "https://chat.deepseek.com/a/chat/s/old123"
    assert payload["meta"]["chat"]["turns"] == 2
    assert ChatSessions().get("design-review")["turns"] == 2


def test_chat_cli_new_restarts_a_session(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OMNIHUB_STATE_DIR", str(tmp_path / "state"))
    sessions = ChatSessions()
    sessions.put(
        "design-review",
        platform="deepseek",
        url="https://chat.deepseek.com/a/chat/s/old123",
    )
    captured = _fake_run_action(
        monkeypatch,
        answer_url="https://chat.deepseek.com/a/chat/s/new456",
    )

    assert (
        main(
            [
                "chat",
                "fresh topic",
                "--platform",
                "deepseek",
                "--session",
                "design-review",
                "--new",
            ]
        )
        == 0
    )
    assert "url" not in captured["params"]
    stored = ChatSessions().get("design-review")
    assert stored["url"] == "https://chat.deepseek.com/a/chat/s/new456"
    assert stored["turns"] == 1


def test_chat_cli_accepts_an_explicit_conversation_url(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OMNIHUB_STATE_DIR", str(tmp_path / "state"))
    url = "https://chat.deepseek.com/a/chat/s/xyz789"
    captured = _fake_run_action(monkeypatch, answer_url=url)

    assert main(["chat", "continue", "--conversation", url]) == 0
    assert captured["platform"] == "deepseek"
    assert captured["params"]["url"] == url


def test_chat_cli_rejects_a_conversation_url_from_another_platform(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("OMNIHUB_STATE_DIR", str(tmp_path / "state"))
    assert (
        main(
            [
                "chat",
                "hello",
                "--platform",
                "chatgpt",
                "--conversation",
                "https://chat.deepseek.com/a/chat/s/abc123",
            ]
        )
        == 2
    )
    payload, _ = _payload(capsys)
    assert payload["error"]["code"] == BAD_INPUT
    assert "not a 'chatgpt' conversation" in payload["error"]["message"]


def test_chat_cli_refuses_a_new_chat_url_as_a_saved_session(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("OMNIHUB_STATE_DIR", str(tmp_path / "state"))
    captured = _fake_run_action(
        monkeypatch, answer_url="https://chatgpt.com/"
    )

    assert (
        main(
            [
                "chat",
                "hello",
                "--platform",
                "chatgpt",
                "--session",
                "no-url",
            ]
        )
        == 0
    )
    payload, _ = _payload(capsys)
    assert payload["meta"]["chat"]["session_error"]
    assert captured["params"] == {"prompt": "hello"}
    assert ChatSessions().get("no-url") is None


def test_chat_cli_prompt_file(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OMNIHUB_STATE_DIR", str(tmp_path / "state"))
    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("line one\nline two\n", encoding="utf-8")
    captured = _fake_run_action(
        monkeypatch, answer_url="https://chat.deepseek.com/a/chat/s/file1"
    )

    assert (
        main(
            [
                "chat",
                "--prompt-file",
                str(prompt_file),
                "--platform",
                "deepseek",
            ]
        )
        == 0
    )
    assert captured["params"]["prompt"] == "line one\nline two\n"


def test_chat_cli_list_and_forget(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OMNIHUB_STATE_DIR", str(tmp_path / "state"))
    sessions = ChatSessions()
    sessions.put(
        "one",
        platform="chatgpt",
        url="https://chatgpt.com/c/68f00000-0000-0000-0000-000000000000",
    )
    sessions.put(
        "two",
        platform="gemini",
        url="https://gemini.google.com/app/abcdef123456",
    )

    assert main(["chat", "--list"]) == 0
    payload, _ = _payload(capsys)
    assert {row["name"] for row in payload["sessions"]} == {"one", "two"}

    assert main(["chat", "--forget", "one"]) == 0
    payload, _ = _payload(capsys)
    assert payload["removed"] is True
    assert ChatSessions().get("one") is None

    assert main(["chat", "--forget", "one"]) == 1
    payload, _ = _payload(capsys)
    assert payload["error"]["code"] == NOT_FOUND


def test_chat_cli_rejects_bad_session_names_and_platforms(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("OMNIHUB_STATE_DIR", str(tmp_path / "state"))
    _fake_run_action(monkeypatch, answer_url="https://chat.deepseek.com/a/chat/s/x")

    assert main(["chat", "hello", "--platform", "deepseek", "--session", "../x"]) == 2
    payload, _ = _payload(capsys)
    assert payload["error"]["code"] == BAD_INPUT

    assert main(["chat", "hello", "--platform", "noop"]) == 2
    payload, _ = _payload(capsys)
    assert payload["error"]["code"] == BAD_INPUT
    assert "does not support" in payload["error"]["message"]

    assert main(["chat", "hello"]) == 2
    payload, _ = _payload(capsys)
    assert payload["error"]["code"] == BAD_INPUT
    assert "requires --platform" in payload["error"]["message"]


def test_chat_cli_text_prints_the_full_answer(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OMNIHUB_STATE_DIR", str(tmp_path / "state"))
    _fake_run_action(
        monkeypatch,
        answer_url="https://chat.deepseek.com/a/chat/s/text1",
        text="first line\nsecond line",
    )

    assert main(["chat", "hello", "--platform", "deepseek", "--text"]) == 0
    captured = capsys.readouterr()
    assert "first line\nsecond line" in captured.out
    assert captured.err == ""


def test_chat_session_store_is_private_and_rejects_bad_input(tmp_path):
    path = tmp_path / "state" / "chat_sessions.json"
    sessions = ChatSessions(path)
    sessions.put(
        "alpha",
        platform="chatgpt",
        url="https://chatgpt.com/c/68f00000-0000-0000-0000-000000000000",
        conversation_id="68f00000",
    )
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    entry = sessions.get("alpha")
    assert entry["conversation_id"] == "68f00000"
    assert entry["turns"] == 1

    sessions.put(
        "alpha",
        platform="chatgpt",
        url="https://chatgpt.com/c/68f00000-0000-0000-0000-000000000001",
    )
    assert sessions.get("alpha")["turns"] == 2
    assert sessions.delete("alpha") is True
    assert sessions.delete("alpha") is False

    with pytest.raises(Exception) as excinfo:
        validate_name("bad name")
    assert getattr(excinfo.value, "code", None) == BAD_INPUT


def test_chat_session_store_recovers_from_a_corrupt_file(tmp_path):
    path = tmp_path / "state" / "chat_sessions.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    sessions = ChatSessions(path)
    assert sessions.list() == []
    sessions.put(
        "recovered",
        platform="gemini",
        url="https://gemini.google.com/app/abcdef123456",
    )
    assert sessions.get("recovered")["platform"] == "gemini"
