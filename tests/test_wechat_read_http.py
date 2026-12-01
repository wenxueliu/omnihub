from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from omnihub.adapters.base import Health, RawResult
from omnihub.core.config import DEFAULT_ROUTING
from omnihub.core.pipeline import run_action
from omnihub.core.registry import discover
from omnihub.core.result import NOT_FOUND, UPSTREAM_BROKEN, OmniHubError

PLATFORMS = Path(__file__).resolve().parents[1] / "omnihub" / "platforms"
TARGET = "https://mp.weixin.qq.com/s/example"
FIXTURE = (PLATFORMS / "wechat" / "fixtures" / "article.html").read_text(encoding="utf-8")


def _parser():
    path = PLATFORMS / "wechat" / "scripts" / "parse.py"
    spec = importlib.util.spec_from_file_location("test_wechat_parse", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _raw(html: str, *, url: str = TARGET) -> RawResult:
    return RawResult(text=html, meta={"url": url, "params": {"target": TARGET}})


class HttpStub:
    kind = "http"

    def __init__(self, responder):
        self.responder = responder
        self.calls = []

    def probe(self):
        return Health(ok=True)

    def invoke(self, call, *, ctx):
        self.calls.append(call)
        return self.responder(call)


class DaemonStub:
    kind = "daemon"

    def __init__(self, responder):
        self.responder = responder
        self.calls = []

    def probe(self):
        return Health(ok=True)

    def invoke(self, call, *, ctx):
        self.calls.append(call)
        return self.responder(call)


class FakeCtx:
    timeout = 30

    def secret(self, name):
        return None

    def http(self, url, *, headers=None, **kwargs):
        raise AssertionError(f"unexpected HTTP call: {url}")


def _registry():
    return discover(plugin_dirs=[], include_builtin=True)


def test_wechat_article_parser_reads_metadata_and_body():
    items = _parser().wechat_article(_raw(FIXTURE))
    assert len(items) == 1
    item = items[0]
    assert item["title"] == "测试文章标题"
    assert item["author"] == "测试公众号"
    assert item["published_at"] == "2026-11-24T03:03:02Z"
    assert "第一段" in item["text"]
    assert "**加粗**" in item["text"]
    assert "第二段 & 实体" in item["text"]
    assert "嵌套段落" in item["text"]
    assert "- 列表一" not in item["text"]  # li text survives, bullet rendering is not implied
    assert "列表一" in item["text"]
    assert item["raw"]["author_name"] == "作者甲"
    assert item["raw"]["images"] == ["https://mmbiz.qpic.cn/example/640"]
    assert "不应出现" not in item["text"]


def test_wechat_article_parser_falls_back_to_dom_metadata():
    html = (
        FIXTURE.replace("var msg_title = '测试文章标题';", "")
        .replace('var nickname = \'测试公众号\';', "")
        .replace('<div id="js_name">测试公众号</div>', "")
    )
    item = _parser().wechat_article(_raw(html))[0]
    assert item["title"] == "测试文章标题"
    assert item["author"] == "作者甲"


def test_wechat_article_parser_keeps_an_article_that_mentions_environment_errors():
    html = FIXTURE.replace(
        "第一段，含", "环境异常 与 完成验证后即可继续访问。第一段，含"
    )
    item = _parser().wechat_article(_raw(html))[0]
    assert "环境异常" in item["text"]


def test_wechat_article_parser_reports_a_verification_page_as_upstream_broken():
    html = "<html><body><p>环境异常，完成验证后即可继续访问。</p></body></html>"
    with pytest.raises(OmniHubError) as info:
        _parser().wechat_article(_raw(html))
    assert info.value.code == UPSTREAM_BROKEN
    assert "verification" in info.value.message


def test_wechat_article_parser_detects_the_captcha_redirect_url():
    html = "<html><body>please verify</body></html>"
    url = "https://mp.weixin.qq.com/mp/wappoc_appmsgcaptcha?poc_token=abc&target_url=x"
    with pytest.raises(OmniHubError) as info:
        _parser().wechat_article(_raw(html, url=url))
    assert info.value.code == UPSTREAM_BROKEN


def test_wechat_article_parser_reports_a_deleted_article_as_not_found():
    html = "<html><body>该内容已被发布者删除</body></html>"
    with pytest.raises(OmniHubError) as info:
        _parser().wechat_article(_raw(html))
    assert info.value.code == NOT_FOUND


def test_wechat_article_parser_reports_an_invalid_link_as_not_found():
    html = "<html><body><p>参数错误</p></body></html>"
    with pytest.raises(OmniHubError) as info:
        _parser().wechat_article(_raw(html))
    assert info.value.code == NOT_FOUND


def test_wechat_article_parser_rejects_a_page_without_a_body():
    with pytest.raises(OmniHubError) as info:
        _parser().wechat_article(_raw("<html><body><div>nothing here</div></body></html>"))
    assert info.value.code == UPSTREAM_BROKEN
    assert "js_content" in info.value.message


def test_wechat_read_prefers_direct_http_before_the_browser():
    http = HttpStub(lambda call: _raw(FIXTURE))
    daemon = DaemonStub(
        lambda call: (_ for _ in ()).throw(AssertionError("the daemon must not run"))
    )
    result = run_action(
        _registry(),
        DEFAULT_ROUTING,
        action="read",
        params={"target": TARGET},
        ctx=FakeCtx(),
        platform="wechat",
        adapters={"http": http, "daemon": daemon},
    )
    assert result["ok"] is True
    assert result["backend"] == "direct-http"
    assert result["items"][0]["title"] == "测试文章标题"
    assert http.calls[0].method == "GET"
    assert "Chrome/" in http.calls[0].headers["User-Agent"]
    assert daemon.calls == []


def test_wechat_read_falls_back_to_the_browser_when_direct_http_is_blocked():
    blocked = _raw("<html><body>环境异常，完成验证后即可继续访问</body></html>")
    http = HttpStub(lambda call: blocked)
    daemon = DaemonStub(
        lambda call: RawResult(
            data=[
                {
                    "title": "人工智能",
                    "url": TARGET,
                    "author": "Example 公众号",
                    "published_at": "2026-10-01",
                    "text": "正文",
                }
            ]
        )
    )
    result = run_action(
        _registry(),
        DEFAULT_ROUTING,
        action="read",
        params={"target": TARGET},
        ctx=FakeCtx(),
        platform="wechat",
        adapters={"http": http, "daemon": daemon},
    )
    assert result["ok"] is True
    assert result["backend"] == "kimi-browser"
    assert result["items"][0]["text"] == "正文"
    assert daemon.calls[0].args["url"] == TARGET
