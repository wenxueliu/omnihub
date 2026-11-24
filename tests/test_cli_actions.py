from __future__ import annotations

import json

from omnihub.cli import main
from omnihub.core.result import envelope, make_item


def _payload(capsys):
    captured = capsys.readouterr()
    return json.loads(captured.out), captured


def test_search_noop_json(capsys):
    assert main(["search", "hello", "--platform", "noop", "--limit", "2"]) == 0
    payload, _ = _payload(capsys)
    assert payload["ok"] is True
    assert payload["channel"] == "noop"
    assert payload["action"] == "search"
    assert len(payload["items"]) == 2
    assert "hello" in payload["items"][0]["title"]


def test_search_noop_text(capsys):
    assert main(["search", "hello", "--platform", "noop", "--limit", "1", "--text"]) == 0
    captured = capsys.readouterr()
    assert "noop result 1 for hello" in captured.out
    assert "https://example.com/noop/1" in captured.out


def test_read_noop_json(capsys):
    assert (
        main(["read", "https://example.com/a", "--platform", "noop"]) == 0
    )
    payload, _ = _payload(capsys)
    assert payload["ok"] is True
    assert payload["action"] == "read"
    assert payload["items"][0]["url"] == "https://example.com/a"


def test_read_noop_text_prints_full_content(capsys):
    assert main(["read", "https://example.com/a", "--platform", "noop", "--text"]) == 0
    captured = capsys.readouterr()
    assert "Deterministic offline content" in captured.out


def test_read_rejects_non_public_target(capsys):
    assert main(["read", "file:///etc/passwd"]) == 2
    payload, _ = _payload(capsys)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "BAD_INPUT"


def test_search_unknown_platform_is_bad_input(capsys):
    assert main(["search", "hello", "--platform", "nope"]) == 2
    payload, _ = _payload(capsys)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "BAD_INPUT"


def test_search_rejects_bad_timeout(capsys):
    assert main(["search", "hello", "--platform", "noop", "--timeout", "0.2"]) == 2
    payload, _ = _payload(capsys)
    assert payload["error"]["code"] == "BAD_INPUT"


def test_download_without_a_supporting_platform_is_bad_input(capsys):
    assert main(["download", "1706.03762", "--platform", "noop"]) == 2
    payload, _ = _payload(capsys)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "BAD_INPUT"
    assert "does not support action" in payload["error"]["message"]


def test_download_cli_forwards_format_and_platform_params(monkeypatch, capsys):
    captured = {}

    def fake_run_action(registry, routing, **kwargs):
        captured.update(kwargs)
        return envelope(
            channel="arxiv",
            action="download",
            backend="arxiv-api",
            items=[make_item(title="paper", url="https://arxiv.org/abs/1706.03762", text="saved")],
        )

    monkeypatch.setattr("omnihub.cli.run_action", fake_run_action)
    assert (
        main(
            [
                "download",
                "1706.03762",
                "--platform",
                "arxiv",
                "--format",
                "src",
                "--param",
                "output_dir=/tmp/out",
                "--param",
                "target=ignored",
            ]
        )
        == 0
    )
    assert captured["action"] == "download"
    assert captured["params"] == {
        "output_dir": "/tmp/out",
        "target": "1706.03762",
        "format": "src",
    }
    payload, _ = _payload(capsys)
    assert payload["ok"] is True


def test_param_requires_name_value(capsys):
    assert main(["search", "hello", "--platform", "noop", "--param", "broken"]) == 2
    payload, _ = _payload(capsys)
    assert payload["error"]["code"] == "BAD_INPUT"
    assert "NAME=VALUE" in payload["error"]["message"]
