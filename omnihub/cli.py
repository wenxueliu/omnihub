"""Agent-facing CLI. JSON is the default output; ``--text`` is for humans."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Optional, Sequence

from omnihub import __version__
from omnihub.adapters.registry import build_adapters
from omnihub.core.chat_sessions import ChatSessions, validate_name
from omnihub.core.config import ConfigError, load_routing
from omnihub.core.context import Context
from omnihub.core.doctor import build_doctor_report
from omnihub.core.enrich import enrich_items
from omnihub.core.pipeline import run_action
from omnihub.core.plugins import inspect_roots
from omnihub.core.policy import ensure_public_url
from omnihub.core.ratelimit import RateLimits
from omnihub.core.registry import Registry, default_trusted_plugins, discover
from omnihub.core.result import BAD_INPUT, NOT_FOUND, OmniHubError, envelope
from omnihub.core.router import RoutingError, build_plan
from omnihub.core.skill import render_skill


def _trusted_plugins(args: argparse.Namespace) -> set[str]:
    trusted = set(default_trusted_plugins())
    trusted.update(getattr(args, "trust_plugin", None) or ())
    return trusted


def _discover(args: argparse.Namespace) -> Registry:
    plugin_dirs = [Path(entry) for entry in args.plugin_dir] if args.plugin_dir else None
    return discover(
        plugin_dirs=plugin_dirs,
        include_builtin=not args.no_builtin,
        trusted_plugins=_trusted_plugins(args),
    )


def _error_payload(
    code: str, message: str, *, hint: str = "", extra: Optional[dict] = None
) -> dict:
    payload = {
        "schema_version": 1,
        "ok": False,
        "error": {"code": code, "message": message, "hint": hint},
    }
    if extra:
        payload.update(extra)
    return payload


def _emit(payload: dict, *, text: bool, render_text) -> None:
    if text:
        render_text(payload)
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def _platforms_text(payload: dict) -> None:
    for platform in payload.get("platforms", []):
        actions = ",".join(platform["actions"])
        print(
            f"{platform['id']:<20} {platform['level']:<12} "
            f"{platform['priority']:>5}  {actions:<16} {platform['description']}"
        )
    for error in payload.get("errors", []):
        print(f"invalid: {error['path']}: {error['message']}", file=sys.stderr)


def _cmd_platforms(args: argparse.Namespace) -> int:
    registry = _discover(args)
    catalog = registry.catalog()
    errors = [
        {"path": str(error.path), "message": error.message}
        for error in registry.errors
    ]
    payload = {
        "schema_version": 1,
        "ok": not errors,
        "platforms": catalog,
        "errors": errors,
        "meta": {"count": len(catalog), "error_count": len(errors)},
        "error": None,
    }
    if errors:
        payload["error"] = {
            "code": BAD_INPUT,
            "message": f"{len(errors)} invalid platform manifest(s)",
            "hint": "Fix or remove the listed platform directories, then run the command again.",
        }
    _emit(payload, text=args.text, render_text=_platforms_text)
    return 0 if not errors else 2


def _doctor_text(payload: dict) -> None:
    for platform in payload.get("platforms", []):
        actions = ",".join(platform.get("actions") or [])
        print(f"{platform['id']:<20} {platform['status']:<9} {actions}")
        for tool in platform.get("tools") or []:
            label = "required" if tool.get("required") else "optional"
            print(f"  tool {tool['name']:<14} {label:<8} {tool.get('detail') or ''}")
        for adapter in platform.get("adapters") or []:
            if adapter.get("ok"):
                state = "ok"
            else:
                state = "missing" if adapter.get("required", True) else "optional"
            detail = adapter.get("detail") or ""
            print(f"  adapter {adapter['kind']:<11} {state:<8} {detail}")
        for secret in platform.get("secrets") or []:
            print(
                f"  secret {secret['name']:<12} "
                f"{'set' if secret.get('ok') else 'missing'}"
            )
        auth = platform.get("auth") or {}
        if auth.get("detail") and auth.get("detail") != "no login required":
            state = {True: "ok", False: "failed", None: "unknown"}[auth.get("ok")]
            print(f"  auth {'':<17} {state:<8} {auth.get('detail') or ''}")
        for cooldown in platform.get("cooldowns") or []:
            target = (
                cooldown.get("source")
                if cooldown.get("scope") == "source"
                else "platform"
            )
            print(
                f"  cooling {target:<14} {cooldown['retry_after_seconds']:.0f}s "
                f"left ({cooldown.get('code')})"
            )
    for error in payload.get("errors", []):
        print(f"invalid: {error['path']}: {error['message']}", file=sys.stderr)
    meta = payload.get("meta") or {}
    print(
        f"{meta.get('count', 0)} platform(s), {meta.get('error_count', 0)} error(s), "
        f"{meta.get('degraded_count', 0)} degraded",
        file=sys.stderr,
    )


def _cmd_doctor(args: argparse.Namespace) -> int:
    registry = _discover(args)
    try:
        context = Context()
    except OmniHubError as exc:
        _emit(
            _error_payload(exc.code, exc.message, hint=exc.hint or ""),
            text=args.text,
            render_text=lambda payload: print(payload["error"]["message"], file=sys.stderr),
        )
        return 1
    report = build_doctor_report(
        registry,
        ctx=context,
        adapters=build_adapters(context=context),
        rate_limits=RateLimits(),
    )
    _emit(report, text=args.text, render_text=_doctor_text)
    return 0 if report["ok"] else 1


def _plan_text(payload: dict) -> None:
    plan = payload.get("plan") or {}
    print(f"mode:      {plan.get('mode')}")
    print(f"platforms: {' -> '.join(plan.get('platforms') or [])}")
    print(f"reason:    {plan.get('reason')}")
    if plan.get("top") is not None:
        print(f"top:       {plan['top']}")
    for warning in plan.get("warnings") or []:
        print(f"warning:   {warning}", file=sys.stderr)
    for platform in payload.get("platforms") or []:
        print()
        print(
            f"{platform['id']} (priority {platform['priority']}, "
            f"{platform.get('origin') or 'unknown'})"
        )
        for action_name, action in (platform.get("actions") or {}).items():
            print(f"  {action_name}")
            for source in action.get("sources") or []:
                label = source.get("name") or source.get("tool") or source.get("call")
                bits = [f"adapter {source.get('adapter')}"]
                if source.get("when"):
                    bits.append(f"when {source['when']}")
                if source.get("disabled"):
                    bits.append("disabled")
                if source.get("parse"):
                    bits.append(f"parse {' -> '.join(source['parse'])}")
                print(f"    {source.get('priority'):>4}  {label:<20} {', '.join(bits)}")


def _cmd_explain(args: argparse.Namespace) -> int:
    try:
        routing = load_routing(path=args.routing)
    except ConfigError as exc:
        _emit(
            _error_payload(BAD_INPUT, str(exc)),
            text=args.text,
            render_text=lambda payload: print(payload["error"]["message"], file=sys.stderr),
        )
        return 2

    registry = _discover(args)
    if registry.errors:
        errors = [
            {"path": str(error.path), "message": error.message}
            for error in registry.errors
        ]
        payload = _error_payload(
            BAD_INPUT,
            f"{len(errors)} invalid platform manifest(s)",
            hint="Run `omnihub platforms` for details.",
            extra={"errors": errors},
        )
        _emit(
            payload,
            text=args.text,
            render_text=lambda value: _platforms_text(
                {"platforms": [], "errors": value.get("errors", [])}
            ),
        )
        return 2

    try:
        plan = build_plan(
            registry,
            routing,
            platform=args.platform,
            intent=args.intent,
            url=args.url,
            action=args.action,
            mode=args.mode,
        )
    except RoutingError as exc:
        _emit(
            _error_payload(BAD_INPUT, str(exc)),
            text=args.text,
            render_text=lambda payload: print(payload["error"]["message"], file=sys.stderr),
        )
        return 2

    catalog = {entry["id"]: entry for entry in registry.catalog()}
    selected = []
    for platform_id in plan.platform_ids:
        entry = catalog.get(platform_id)
        if entry is None:
            continue
        if args.action:
            entry = {
                **entry,
                "actions": {
                    name: value
                    for name, value in entry["actions"].items()
                    if name == args.action
                },
            }
        selected.append(entry)

    payload = {
        "schema_version": 1,
        "ok": True,
        "plan": plan.as_dict(),
        "platforms": selected,
        "error": None,
    }
    _emit(payload, text=args.text, render_text=_plan_text)
    return 0


def _plugins_text(payload: dict) -> None:
    for plugin in payload.get("plugins") or []:
        state = "ok" if plugin.get("ok") else "invalid"
        trust = "trusted" if plugin.get("trusted") else "untrusted"
        hook_names = plugin.get("hooks") or plugin.get("code_hooks") or []
        hooks = f" hooks={','.join(hook_names)}" if hook_names else ""
        print(f"{plugin.get('id') or '(unknown)':<20} {state:<8} {trust:<10}{hooks}")
        if plugin.get("path"):
            print(f"  {plugin['path']}")
        for error in plugin.get("errors") or []:
            print(f"  error: {error}", file=sys.stderr)
        for warning in plugin.get("warnings") or []:
            print(f"  warning: {warning}", file=sys.stderr)
    for error in payload.get("errors") or []:
        if isinstance(error, dict):
            print(f"invalid: {error.get('path')}: {error.get('message')}", file=sys.stderr)
    meta = payload.get("meta") or {}
    print(
        f"{meta.get('count', 0)} plugin(s), {meta.get('error_count', 0)} error(s), "
        f"{meta.get('warning_count', 0)} warning(s)",
        file=sys.stderr,
    )


def _cmd_plugin(args: argparse.Namespace) -> int:
    if args.plugin_command == "list":
        registry = _discover(args)
        plugins = [
            entry for entry in registry.catalog() if entry.get("origin") == "plugin"
        ]
        errors = [
            {"path": str(error.path), "message": error.message}
            for error in registry.errors
        ]
        payload = {
            "schema_version": 1,
            "ok": not errors,
            "command": "plugin list",
            "plugins": plugins,
            "errors": errors,
            "meta": {"count": len(plugins), "error_count": len(errors), "warning_count": 0},
            "error": None,
        }
        if errors:
            payload["error"] = {
                "code": BAD_INPUT,
                "message": f"{len(errors)} invalid platform manifest(s)",
                "hint": "Run `omnihub plugin validate` for details.",
            }
        _emit(payload, text=args.text, render_text=_plugins_text)
        return 0 if not errors else 2

    roots = args.paths or args.plugin_dir
    if not roots:
        from omnihub.core.registry import default_plugin_dirs

        roots = [str(directory) for directory in default_plugin_dirs()]
    reports = inspect_roots(roots, trusted_plugins=_trusted_plugins(args))
    plugins = [report.as_dict() for report in reports]
    errors = [
        {"path": plugin["path"], "message": message}
        for plugin in plugins
        for message in plugin["errors"]
    ]
    for path in args.paths or ():
        if not Path(path).expanduser().exists():
            errors.append({"path": str(path), "message": "path does not exist"})
    warnings = [warning for report in reports for warning in report.warnings]
    payload = {
        "schema_version": 1,
        "ok": not errors,
        "command": "plugin validate",
        "plugins": plugins,
        "errors": errors,
        "meta": {
            "count": len(plugins),
            "error_count": len(errors),
            "warning_count": len(warnings),
        },
        "error": None,
    }
    if errors:
        payload["error"] = {
            "code": BAD_INPUT,
            "message": f"{len(errors)} invalid plugin manifest(s)",
            "hint": "Fix the listed platform.yaml files and run the command again.",
        }
    _emit(payload, text=args.text, render_text=_plugins_text)
    return 0 if not errors else 2


def _cmd_skill(args: argparse.Namespace) -> int:
    registry = _discover(args)
    document = render_skill(registry)
    if args.output:
        try:
            Path(args.output).expanduser().write_text(document, encoding="utf-8")
        except OSError as exc:
            _emit(
                _error_payload(BAD_INPUT, f"cannot write {args.output}: {exc}"),
                text=True,
                render_text=lambda payload: print(
                    payload["error"]["message"], file=sys.stderr
                ),
            )
            return 2
    else:
        print(document)
    for error in registry.errors:
        print(f"invalid: {error.path}: {error.message}", file=sys.stderr)
    return 0 if not registry.errors else 2


def _check_skipped(payload: dict) -> bool:
    """True when every source was skipped by a local guard.

    An optional platform whose tool or adapter is absent is ``degraded`` in
    ``doctor``; a live check must not turn that into an upstream failure.
    """
    attempts = (payload.get("meta") or {}).get("attempts") or []
    return bool(attempts) and all(item.get("result") == "SKIP" for item in attempts)


def _check_cooldown(payload: dict) -> Optional[float]:
    """Return the pause length when a check never left the local ledger.

    A check whose attempts were all skipped was not run at all, so it is not
    an upstream regression. A 429 from the network still has a RUN attempt and
    stays a failure.
    """
    error = payload.get("error") or {}
    retry = error.get("retry_after_seconds")
    if retry is None:
        return None
    attempts = (payload.get("meta") or {}).get("attempts") or []
    if not attempts or any(item.get("result") != "SKIP" for item in attempts):
        return None
    return float(retry)


def _check_text(payload: dict) -> None:
    for check in payload.get("checks") or []:
        state = check.get("status") or ("ok" if check.get("ok") else "failed")
        retry = check.get("retry_after_seconds")
        suffix = f"  retry in {retry:.0f}s" if retry is not None else ""
        print(
            f"{check['platform']:<20} {check['action']:<7} {state:<8} "
            f"{check.get('backend') or '-':<14} {check.get('elapsed_ms', '-')}ms"
            f"{suffix}"
        )
        error = check.get("error") or {}
        if error and state == "failed":
            print(f"  {error.get('code')}: {error.get('message')}", file=sys.stderr)
    meta = payload.get("meta") or {}
    print(
        f"{meta.get('count', 0)} check(s), {meta.get('failed', 0)} failed, "
        f"{meta.get('cooling', 0)} cooling, "
        f"{meta.get('skipped', 0)} skipped",
        file=sys.stderr,
    )


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        routing = load_routing(path=args.routing)
    except ConfigError as exc:
        _emit(
            _error_payload(BAD_INPUT, str(exc)),
            text=args.text,
            render_text=lambda payload: print(payload["error"]["message"], file=sys.stderr),
        )
        return 2
    registry = _discover(args)
    if registry.errors:
        payload = _error_payload(
            BAD_INPUT,
            f"{len(registry.errors)} invalid platform manifest(s)",
            hint="Run `omnihub platforms` for details.",
        )
        _emit(payload, text=args.text, render_text=_check_text)
        return 2

    if args.platform:
        platforms = []
        for platform_id in args.platform:
            platform = registry.platforms.get(platform_id)
            if platform is None:
                _emit(
                    _error_payload(
                        BAD_INPUT,
                        f"unknown platform {platform_id!r}",
                        hint="Run `omnihub platforms` for the available ids.",
                    ),
                    text=args.text,
                    render_text=_check_text,
                )
                return 2
            platforms.append(platform)
    else:
        platforms = sorted(
            registry.platforms.values(), key=lambda item: (item.priority, item.id)
        )

    checks: list[dict] = []
    skipped = 0
    try:
        context = None if args.dry_run else Context(timeout=args.timeout)
    except OmniHubError as exc:
        _emit(
            _error_payload(exc.code, exc.message, hint=exc.hint or ""),
            text=args.text,
            render_text=_check_text,
        )
        return 1
    for platform in platforms:
        actions = [
            name
            for name in ("search", "read")
            if name in platform.check and (args.action is None or args.action == name)
        ]
        if not actions:
            skipped += 1
            continue
        for action_name in actions:
            params = dict(platform.check[action_name])
            if args.dry_run:
                checks.append(
                    {
                        "platform": platform.id,
                        "action": action_name,
                        "params": params,
                        "status": "planned",
                        "ok": None,
                    }
                )
                continue
            started = time.monotonic()
            payload = run_action(
                registry,
                routing,
                action=action_name,
                params=params,
                ctx=context,
                platform=platform.id,
            )
            error = payload.get("error") or {}
            cooling = _check_cooldown(payload)
            skipped_check = _check_skipped(payload)
            check = {
                "platform": platform.id,
                "action": action_name,
                "params": params,
                "status": (
                    "ok"
                    if payload.get("ok")
                    else (
                        "cooling"
                        if cooling is not None
                        else ("skipped" if skipped_check else "failed")
                    )
                ),
                "ok": True
                if payload.get("ok")
                else (None if cooling is not None or skipped_check else False),
                "backend": payload.get("backend"),
                "items": len(payload.get("items") or []),
                "elapsed_ms": int((time.monotonic() - started) * 1000),
                "error": error or None,
            }
            if cooling is not None:
                check["retry_after_seconds"] = cooling
            checks.append(check)

    failed = sum(1 for check in checks if check.get("ok") is False)
    skipped += sum(1 for check in checks if check.get("status") == "skipped")
    cooling_count = sum(1 for check in checks if check.get("status") == "cooling")
    ok = failed == 0
    result = {
        "schema_version": 1,
        "ok": ok,
        "command": "check",
        "checks": checks,
        "meta": {
            "count": len(checks),
            "failed": failed,
            "cooling": cooling_count,
            "skipped": skipped,
            "dry_run": bool(args.dry_run),
        },
        "error": None,
    }
    if not ok:
        result["error"] = {
            "code": "UPSTREAM_BROKEN",
            "message": f"{failed} live check(s) failed",
            "hint": "Re-run with --platform <id> to isolate a failing platform.",
        }
    _emit(result, text=args.text, render_text=_check_text)
    return 0 if ok else 1


def _cooldowns_text(payload: dict) -> None:
    for row in payload.get("cooldowns") or []:
        target = row.get("source") if row.get("scope") == "source" else "platform"
        print(
            f"{row['platform']:<20} {row.get('scope'):<8} {target:<14} "
            f"{row['retry_after_seconds']:>7.0f}s left {row.get('code')}"
        )
    meta = payload.get("meta") or {}
    if "cleared" in meta:
        print(f"cleared {meta['cleared']} entr(y/ies)", file=sys.stderr)
    print(f"{meta.get('count', 0)} active cooldown(s)", file=sys.stderr)


def _cmd_cooldowns(args: argparse.Namespace) -> int:
    limiter = RateLimits()
    platforms = list(args.platform or ())
    if platforms:
        registry = _discover(args)
        for platform_id in platforms:
            if platform_id not in registry.platforms:
                _emit(
                    _error_payload(
                        BAD_INPUT,
                        f"unknown platform {platform_id!r}",
                        hint="Run `omnihub platforms` for the available ids.",
                    ),
                    text=args.text,
                    render_text=_cooldowns_text,
                )
                return 2
    selected = set(platforms)
    cleared: Optional[int] = None
    if args.action == "reset":
        cleared = (
            sum(limiter.clear(platform_id) for platform_id in platforms)
            if platforms
            else limiter.clear()
        )
    rows = [
        row for row in limiter.active() if not selected or row["platform"] in selected
    ]
    meta: dict[str, Any] = {"count": len(rows), "platforms": sorted(selected)}
    if cleared is not None:
        meta["cleared"] = cleared
    payload = {
        "schema_version": 1,
        "ok": True,
        "command": f"cooldowns {args.action}",
        "cooldowns": rows,
        "meta": meta,
        "error": None,
    }
    _emit(payload, text=args.text, render_text=_cooldowns_text)
    return 0


def _result_text(payload: dict) -> None:
    if not payload.get("ok"):
        error = payload.get("error") or {}
        print(f"{error.get('code')}: {error.get('message')}", file=sys.stderr)
        if error.get("hint"):
            print(f"hint: {error['hint']}", file=sys.stderr)
        for attempt in (payload.get("meta") or {}).get("attempts") or []:
            detail = attempt.get("error") or attempt.get("result")
            print(
                f"  {attempt.get('platform')}/{attempt.get('backend')}: {detail}",
                file=sys.stderr,
            )
        for item in (payload.get("meta") or {}).get("errors") or []:
            if isinstance(item, dict):
                print(
                    f"  manifest {item.get('path')}: {item.get('message')}",
                    file=sys.stderr,
                )
        return
    items = payload.get("items") or []
    if not items:
        print("(no results)")
        return
    full_text = payload.get("action") in {"read", "transcribe", "download", "chat"}
    for item in items:
        print(item.get("title") or "(untitled)")
        if item.get("url"):
            print(f"  {item['url']}")
        if item.get("platform"):
            print(f"  from {item['platform']}/{item.get('source') or '-'}")
        text = item.get("text")
        if text:
            if full_text:
                print(text)
            else:
                print(" ".join(str(text).split())[:400])
        print()
    chat = (payload.get("meta") or {}).get("chat") or {}
    if chat.get("session"):
        print(
            f"session: {chat['session']} "
            f"(turn {chat.get('turns') or '?'}) -> {chat.get('conversation_url') or '-'}",
            file=sys.stderr,
        )
    if chat.get("session_error"):
        print(f"session warning: {chat['session_error']}", file=sys.stderr)
    meta = payload.get("meta") or {}
    if meta.get("enriched"):
        print(f"enriched {meta['enriched']} result(s)", file=sys.stderr)
    for entry in meta.get("enrich_errors") or []:
        print(
            f"  enrich {entry.get('url')}: {entry.get('code')} {entry.get('message')}",
            file=sys.stderr,
        )


def _action_error(
    action: str,
    code: str,
    message: str,
    *,
    hint: str = "",
    text: bool = False,
    meta: Optional[dict] = None,
    status: int = 2,
) -> int:
    payload = envelope(
        channel=None,
        action=action,
        error=OmniHubError(code, message, hint),
        meta=meta,
    )
    _emit(payload, text=text, render_text=_result_text)
    return status


def _prepare_action(
    args: argparse.Namespace, action: str
) -> tuple[Optional[Registry], Optional[dict], int]:
    try:
        routing = load_routing(path=args.routing)
    except ConfigError as exc:
        return None, None, _action_error(action, BAD_INPUT, str(exc), text=args.text)
    registry = _discover(args)
    if registry.errors:
        errors = [
            {"path": str(error.path), "message": error.message}
            for error in registry.errors
        ]
        payload = envelope(
            channel=None,
            action=action,
            error=OmniHubError(
                BAD_INPUT,
                f"{len(errors)} invalid platform manifest(s)",
                "Run `omnihub platforms` for details.",
            ),
            meta={"errors": errors},
        )
        _emit(payload, text=args.text, render_text=_result_text)
        return None, None, 2
    return registry, routing, 0


def _param_overrides(
    args: argparse.Namespace, action: str
) -> tuple[Optional[dict], Optional[int]]:
    """Parse repeatable ``--param NAME=VALUE`` platform-specific parameters."""
    overrides: dict[str, Any] = {}
    for entry in getattr(args, "param", None) or ():
        name, separator, value = str(entry).partition("=")
        name = name.strip()
        if not separator or not name:
            return None, _action_error(
                action,
                BAD_INPUT,
                f"--param expects NAME=VALUE, got {entry!r}",
                hint="See `omnihub explain --platform <id>` for the parameter names.",
                text=args.text,
            )
        overrides[name] = value
    return overrides, None


def _exit_code(payload: dict) -> int:
    if payload.get("ok"):
        return 0
    code = (payload.get("error") or {}).get("code")
    return 2 if code == BAD_INPUT else 1


def _make_context(args: argparse.Namespace) -> tuple[Optional[Context], Optional[int]]:
    try:
        return Context(timeout=args.timeout), None
    except OmniHubError as exc:
        return None, _action_error(
            getattr(args, "command", "search"),
            exc.code,
            exc.message,
            hint=exc.hint or "",
            text=args.text,
        )


def _cmd_search(args: argparse.Namespace) -> int:
    registry, routing, code = _prepare_action(args, "search")
    if registry is None or routing is None:
        return code
    context, error_code = _make_context(args)
    if context is None:
        return int(error_code)
    overrides, error = _param_overrides(args, "search")
    if error is not None:
        return error
    params = dict(overrides or {})
    params["query"] = args.query
    if args.limit is not None:
        params["limit"] = args.limit
    if getattr(args, "engine", None):
        params["engine"] = args.engine
    payload = run_action(
        registry,
        routing,
        action="search",
        params=params,
        ctx=context,
        platform=args.platform,
        intent=args.intent,
        mode=args.mode,
    )
    if args.enrich:
        payload = enrich_items(
            payload,
            limit=args.enrich,
            read_one=lambda target: run_action(
                registry,
                routing,
                action="read",
                params={"target": target},
                ctx=context,
                url=target,
                mode="first_success",
            ),
        )
    _emit(payload, text=args.text, render_text=_result_text)
    return _exit_code(payload)


def _cmd_read(args: argparse.Namespace) -> int:
    registry, routing, code = _prepare_action(args, "read")
    if registry is None or routing is None:
        return code
    context, error_code = _make_context(args)
    if context is None:
        return int(error_code)
    overrides, error = _param_overrides(args, "read")
    if error is not None:
        return error
    params = dict(overrides or {})
    params["target"] = args.target
    payload = run_action(
        registry,
        routing,
        action="read",
        params=params,
        ctx=context,
        platform=args.platform,
        url=args.target,
        mode=args.mode,
    )
    _emit(payload, text=args.text, render_text=_result_text)
    return _exit_code(payload)


def _cmd_download(args: argparse.Namespace) -> int:
    registry, routing, code = _prepare_action(args, "download")
    if registry is None or routing is None:
        return code
    context, error_code = _make_context(args)
    if context is None:
        return int(error_code)
    overrides, error = _param_overrides(args, "download")
    if error is not None:
        return error
    params = dict(overrides or {})
    params["target"] = args.target
    if args.format:
        params["format"] = args.format
    payload = run_action(
        registry,
        routing,
        action="download",
        params=params,
        ctx=context,
        platform=args.platform,
        url=args.target,
        mode=args.mode,
    )
    _emit(payload, text=args.text, render_text=_result_text)
    return _exit_code(payload)


def _cmd_transcribe(args: argparse.Namespace) -> int:
    registry, routing, code = _prepare_action(args, "transcribe")
    if registry is None or routing is None:
        return code
    context, error_code = _make_context(args)
    if context is None:
        return int(error_code)
    params = {"target": args.target}
    if args.provider:
        params["provider"] = args.provider
    if args.model:
        params["model"] = args.model
    if args.language is not None:
        params["language"] = args.language
    if args.polish:
        params["polish"] = True
    payload = run_action(
        registry,
        routing,
        action="transcribe",
        params=params,
        ctx=context,
        platform=args.platform,
        url=args.target,
        mode=args.mode,
    )
    _emit(payload, text=args.text, render_text=_result_text)
    return _exit_code(payload)


def _chat_sessions_text(payload: dict) -> None:
    rows = payload.get("sessions") or []
    if not rows:
        print("(no saved chat sessions)")
        return
    for row in rows:
        print(
            f"{row['name']:<24} {row['platform']:<10} "
            f"{row.get('turns', 0):>3}  {row.get('updated_at') or '-'}  {row['url']}"
        )


def _chat_session_text(payload: dict) -> None:
    name = payload.get("session")
    if payload.get("removed"):
        print(f"removed chat session {name!r}")
    else:
        print(f"chat session {name!r} not found", file=sys.stderr)


def _same_chat_url(left: Optional[str], right: Optional[str]) -> bool:
    if not left or not right:
        return False
    return str(left).strip().rstrip("/") == str(right).strip().rstrip("/")


def _cmd_chat(args: argparse.Namespace) -> int:
    action = "chat"
    sessions = ChatSessions()

    if args.list and args.forget:
        return _action_error(
            action, BAD_INPUT, "choose either --list or --forget", text=args.text
        )
    if (args.list or args.forget) and (args.prompt or args.prompt_file):
        return _action_error(
            action,
            BAD_INPUT,
            "--list/--forget cannot be combined with a prompt",
            text=args.text,
        )

    if args.list:
        rows = sessions.list()
        payload = {
            "schema_version": 1,
            "ok": True,
            "command": "chat list",
            "sessions": rows,
            "meta": {"count": len(rows)},
            "error": None,
        }
        _emit(payload, text=args.text, render_text=_chat_sessions_text)
        return 0

    if args.forget:
        try:
            name = validate_name(args.forget)
        except OmniHubError as exc:
            return _action_error(action, exc.code, exc.message, text=args.text)
        try:
            removed = sessions.delete(name)
        except OmniHubError as exc:
            return _action_error(action, exc.code, exc.message, text=args.text)
        if not removed:
            return _action_error(
                action,
                NOT_FOUND,
                f"chat session {name!r} does not exist",
                hint="Run `omnihub chat --list` to see saved sessions.",
                text=args.text,
                status=1,
            )
        payload = {
            "schema_version": 1,
            "ok": True,
            "command": "chat forget",
            "session": name,
            "removed": True,
            "meta": {},
            "error": None,
        }
        _emit(payload, text=args.text, render_text=_chat_session_text)
        return 0

    if args.prompt and args.prompt_file:
        return _action_error(
            action,
            BAD_INPUT,
            "pass a prompt or --prompt-file, not both",
            text=args.text,
        )
    if args.prompt_file:
        try:
            if args.prompt_file == "-":
                prompt = sys.stdin.read()
            else:
                prompt = Path(args.prompt_file).expanduser().read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return _action_error(
                action,
                BAD_INPUT,
                f"cannot read prompt file {args.prompt_file!r}: {exc}",
                text=args.text,
            )
    else:
        prompt = args.prompt or ""
    if not prompt.strip():
        return _action_error(
            action,
            BAD_INPUT,
            "chat requires a prompt positional argument or --prompt-file",
            text=args.text,
        )

    if args.new and args.conversation:
        return _action_error(
            action,
            BAD_INPUT,
            "--new starts a fresh conversation and cannot be combined with --conversation",
            text=args.text,
        )

    registry, routing, code = _prepare_action(args, action)
    if registry is None or routing is None:
        return code

    session_name: Optional[str] = None
    entry: Optional[dict] = None
    try:
        if args.session:
            session_name = validate_name(args.session)
            entry = sessions.get(session_name)
    except OmniHubError as exc:
        return _action_error(action, exc.code, exc.message, text=args.text)

    conversation_url: Optional[str] = None
    if args.conversation:
        try:
            conversation_url = ensure_public_url(args.conversation)
        except OmniHubError as exc:
            return _action_error(action, exc.code, exc.message, text=args.text)

    platform_id = args.platform
    if platform_id is None and entry:
        platform_id = entry.get("platform")
    if platform_id is None and conversation_url:
        matches = registry.for_url(conversation_url, action=action)
        if matches:
            platform_id = matches[0].id
    if platform_id is None:
        available = sorted(
            manifest.id
            for manifest in registry.platforms.values()
            if manifest.supports(action)
        )
        return _action_error(
            action,
            BAD_INPUT,
            "chat requires --platform or an existing --session",
            hint="chat platforms: " + (", ".join(available) or "<none>"),
            text=args.text,
        )

    manifest = registry.platforms.get(platform_id)
    if manifest is None:
        return _action_error(
            action,
            BAD_INPUT,
            f"unknown platform {platform_id!r}",
            hint="Run `omnihub platforms` for the available ids.",
            text=args.text,
        )
    if not manifest.supports(action):
        available = sorted(
            item.id for item in registry.platforms.values() if item.supports(action)
        )
        return _action_error(
            action,
            BAD_INPUT,
            f"platform {platform_id!r} does not support action 'chat'",
            hint="chat platforms: " + (", ".join(available) or "<none>"),
            text=args.text,
        )
    if entry and not args.new and entry.get("platform") != platform_id:
        return _action_error(
            action,
            BAD_INPUT,
            f"chat session {session_name!r} belongs to {entry.get('platform')!r}, "
            f"not {platform_id!r}",
            hint="Pass --new to replace it with a conversation on this platform.",
            text=args.text,
        )

    if conversation_url is None and entry and not args.new:
        conversation_url = entry.get("url")

    if conversation_url and manifest.domains:
        matching = {
            candidate.id
            for candidate in registry.for_url(conversation_url, action=action)
        }
        if platform_id not in matching:
            return _action_error(
                action,
                BAD_INPUT,
                f"conversation URL {conversation_url!r} is not a "
                f"{platform_id!r} conversation",
                hint="Use --platform with the platform that owns this URL.",
                text=args.text,
            )

    context, error_code = _make_context(args)
    if context is None:
        return int(error_code)
    overrides, error = _param_overrides(args, action)
    if error is not None:
        return error
    params = dict(overrides or {})
    params["prompt"] = prompt
    if conversation_url:
        params["url"] = conversation_url

    payload = run_action(
        registry,
        routing,
        action=action,
        params=params,
        ctx=context,
        platform=platform_id,
    )
    if not payload.get("ok"):
        _emit(payload, text=args.text, render_text=_result_text)
        return _exit_code(payload)

    items = payload.get("items") or []
    item = items[0] if items else {}
    answer_url = item.get("url")
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    chat_meta: dict[str, Any] = {
        "platform": platform_id,
        "session": session_name,
        "conversation_url": answer_url,
        "conversation_id": raw.get("conversation_id"),
        "turns": None,
        "session_error": None,
    }

    if session_name:
        default_spec = (
            manifest.actions[action].params.get("url")
            if action in manifest.actions
            else None
        )
        default_url = (
            default_spec.get("default") if isinstance(default_spec, dict) else None
        )
        if not answer_url:
            chat_meta["session_error"] = (
                "no conversation URL was returned; the session was not saved"
            )
        elif _same_chat_url(answer_url, str(default_url or "")):
            chat_meta["session_error"] = (
                "the site kept its new-chat URL; the session was not saved because "
                "it could not be continued reliably"
            )
        else:
            try:
                saved = sessions.put(
                    session_name,
                    platform=platform_id,
                    url=str(answer_url),
                    conversation_id=(
                        str(raw["conversation_id"])
                        if raw.get("conversation_id")
                        else None
                    ),
                    reset=bool(args.new),
                )
            except OmniHubError as exc:
                chat_meta["session_error"] = exc.message
            else:
                chat_meta["turns"] = saved.get("turns")
                chat_meta["conversation_url"] = saved.get("url")

    payload.setdefault("meta", {})["chat"] = chat_meta
    _emit(payload, text=args.text, render_text=_result_text)
    return _exit_code(payload)


def _add_action_args(
    parser: argparse.ArgumentParser, *, search: bool, platform_params: bool = False
) -> None:
    _add_discovery_args(parser)
    parser.add_argument("--platform", help="Force one platform id.")
    if search:
        parser.add_argument("--intent", help="Named intent from routing config.")
    parser.add_argument(
        "--mode",
        choices=("first_success", "aggregate"),
        help="Override the configured mode.",
    )
    parser.add_argument("--routing", metavar="FILE", help="Extra routing config layer.")
    parser.add_argument(
        "--timeout",
        type=float,
        metavar="SECONDS",
        help="Per-source timeout, capped by the shared policy.",
    )
    parser.add_argument(
        "--text", action="store_true", help="Human-readable output instead of JSON."
    )
    if platform_params:
        parser.add_argument(
            "--param",
            action="append",
            metavar="NAME=VALUE",
            help="Platform-specific parameter, repeatable (see "
            "`omnihub explain --platform <id>`).",
        )


def _add_discovery_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--plugin-dir",
        action="append",
        metavar="DIR",
        help="Plugin root to scan (repeatable). Defaults to $OMNIHUB_PLUGIN_PATH, "
        "~/.omnihub/plugins and the project plugin directory.",
    )
    parser.add_argument(
        "--no-builtin",
        action="store_true",
        help="Skip the platforms bundled with this package.",
    )
    parser.add_argument(
        "--trust-plugin",
        action="append",
        metavar="ID",
        help="Trust a plugin id so its Python hooks may run (repeatable). "
        "Equivalent to listing it in OMNIHUB_TRUSTED_PLUGINS.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="omnihub",
        description="Config-driven, platform-centric internet access for AI agents.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command")

    platforms = subparsers.add_parser(
        "platforms", help="List discovered platforms and their actions."
    )
    _add_discovery_args(platforms)
    platforms.add_argument(
        "--text", action="store_true", help="Human-readable table instead of JSON."
    )
    platforms.set_defaults(func=_cmd_platforms)

    doctor = subparsers.add_parser(
        "doctor", help="Check platform manifests, tools, adapters and login hints."
    )
    _add_discovery_args(doctor)
    doctor.add_argument(
        "--text", action="store_true", help="Human-readable report instead of JSON."
    )
    doctor.set_defaults(func=_cmd_doctor)

    check = subparsers.add_parser(
        "check", help="Run the small live checks declared in platform manifests."
    )
    _add_discovery_args(check)
    check.add_argument(
        "--platform",
        action="append",
        metavar="ID",
        help="Only check this platform (repeatable).",
    )
    check.add_argument(
        "--action",
        choices=("search", "read"),
        help="Only run this action.",
    )
    check.add_argument("--routing", metavar="FILE", help="Extra routing config layer.")
    check.add_argument(
        "--timeout", type=float, metavar="SECONDS", help="Context timeout for every check."
    )
    check.add_argument(
        "--dry-run",
        action="store_true",
        help="List the checks without touching the network.",
    )
    check.add_argument(
        "--text", action="store_true", help="Human-readable report instead of JSON."
    )
    check.set_defaults(func=_cmd_check)

    cooldowns = subparsers.add_parser(
        "cooldowns",
        help="List or clear the local rate-limit ledger.",
        description="Cooldowns pause a platform or source before any network "
        "call. `reset` clears them, for example after an upstream limit or "
        "outage was fixed.",
    )
    _add_discovery_args(cooldowns)
    cooldowns.add_argument(
        "action",
        nargs="?",
        choices=("list", "reset"),
        default="list",
        help="list active cooldowns (default) or reset them.",
    )
    cooldowns.add_argument(
        "--platform",
        action="append",
        metavar="ID",
        help="Only this platform (repeatable).",
    )
    cooldowns.add_argument(
        "--text", action="store_true", help="Human-readable output instead of JSON."
    )
    cooldowns.set_defaults(func=_cmd_cooldowns)

    explain = subparsers.add_parser(
        "explain", help="Show which platforms a request would use."
    )
    _add_discovery_args(explain)
    explain.add_argument("--platform", help="Force one platform id.")
    explain.add_argument("--intent", help="Named intent from routing config.")
    explain.add_argument("--url", help="Route by the URL's declared domains.")
    explain.add_argument("--action", help="Only consider platforms supporting this action.")
    explain.add_argument(
        "--mode",
        choices=("first_success", "aggregate"),
        help="Override the configured mode.",
    )
    explain.add_argument("--routing", metavar="FILE", help="Extra routing config layer.")
    explain.add_argument(
        "--text", action="store_true", help="Human-readable plan and source list."
    )
    explain.set_defaults(func=_cmd_explain)

    plugin = subparsers.add_parser(
        "plugin", help="List or validate third-party platform plugins."
    )
    plugin_sub = plugin.add_subparsers(dest="plugin_command")
    plugin_list = plugin_sub.add_parser(
        "list", help="List discovered plugins (origin: plugin)."
    )
    _add_discovery_args(plugin_list)
    plugin_list.add_argument(
        "--text", action="store_true", help="Human-readable table instead of JSON."
    )
    plugin_list.set_defaults(func=_cmd_plugin)

    plugin_validate = plugin_sub.add_parser(
        "validate", help="Validate plugin directories without running them."
    )
    plugin_validate.add_argument(
        "paths",
        nargs="*",
        metavar="PATH",
        help="Plugin directory or plugin root. Defaults to the standard plugin roots.",
    )
    _add_discovery_args(plugin_validate)
    plugin_validate.add_argument(
        "--text", action="store_true", help="Human-readable report instead of JSON."
    )
    plugin_validate.set_defaults(func=_cmd_plugin)

    skill = subparsers.add_parser(
        "skill", help="Render an agent-facing SKILL.md from the registry."
    )
    _add_discovery_args(skill)
    skill.add_argument(
        "--output", metavar="FILE", help="Write the document to FILE instead of stdout."
    )
    skill.set_defaults(func=_cmd_skill)

    search = subparsers.add_parser(
        "search", help="Search through the selected platform(s)."
    )
    search.add_argument("query", help="Search query.")
    search.add_argument(
        "--limit", type=int, help="Maximum results per platform (platform default otherwise)."
    )
    search.add_argument(
        "--enrich",
        type=int,
        metavar="N",
        help="Read the first N results that only have a short snippet; "
        "failures are reported in meta.enrich_errors.",
    )
    search.add_argument(
        "--engine",
        choices=("auto", "exa", "bing", "google"),
        help="Web search backend (web platform): auto tries exa, then bing, "
        "then google.",
    )
    _add_action_args(search, search=True, platform_params=True)
    search.set_defaults(func=_cmd_search)

    read = subparsers.add_parser(
        "read", help="Read a page or item through the selected platform(s)."
    )
    read.add_argument("target", help="Public URL or platform-specific identifier.")
    _add_action_args(read, search=False, platform_params=True)
    read.set_defaults(func=_cmd_read)

    download = subparsers.add_parser(
        "download",
        help="Download files (for example an arXiv PDF or LaTeX source).",
    )
    download.add_argument("target", help="Public URL or platform-specific identifier.")
    download.add_argument(
        "--format", help="Platform-specific format, e.g. pdf, src or both for arxiv."
    )
    _add_action_args(download, search=False, platform_params=True)
    download.set_defaults(func=_cmd_download)

    transcribe = subparsers.add_parser(
        "transcribe",
        help="Download an episode's audio and transcribe it to text.",
    )
    transcribe.add_argument("target", help="Episode URL or a direct public audio URL.")
    transcribe.add_argument(
        "--provider",
        choices=("auto", "groq", "openai"),
        help="Whisper-compatible API; auto uses the first configured key.",
    )
    transcribe.add_argument("--model", help="Override the provider's Whisper model.")
    transcribe.add_argument(
        "--language", help="Spoken language hint passed to Whisper (default: zh)."
    )
    transcribe.add_argument(
        "--polish",
        action="store_true",
        help="Ask Groq Llama to add Chinese punctuation and paragraphs.",
    )
    _add_action_args(transcribe, search=False)
    transcribe.set_defaults(func=_cmd_transcribe)

    chat = subparsers.add_parser(
        "chat",
        help="Send a prompt to ChatGPT/DeepSeek/Gemini and read the answer.",
        description="Each call starts a new conversation unless --session or "
        "--conversation continues an existing one. A session is a named "
        "conversation stored under ~/.omnihub/state; a conversation is the "
        "URL printed in the answer item.",
    )
    chat.add_argument(
        "prompt",
        nargs="?",
        help="Prompt text. Omit when using --prompt-file, --list or --forget.",
    )
    chat.add_argument(
        "--prompt-file",
        metavar="FILE",
        help="Read the prompt from FILE (UTF-8); use - for stdin.",
    )
    _add_discovery_args(chat)
    chat.add_argument("--platform", help="Chat platform id (for example chatgpt).")
    chat.add_argument(
        "--session",
        metavar="NAME",
        help="Named conversation: continue it, or create it on first use.",
    )
    chat.add_argument(
        "--new",
        action="store_true",
        help="Start a fresh conversation even when the session already exists.",
    )
    chat.add_argument(
        "--conversation",
        metavar="URL",
        help="Continue the conversation at this URL instead of a saved session.",
    )
    chat.add_argument(
        "--list",
        action="store_true",
        help="List saved chat sessions and exit.",
    )
    chat.add_argument(
        "--forget",
        metavar="NAME",
        help="Delete a saved chat session and exit.",
    )
    chat.add_argument("--routing", metavar="FILE", help="Extra routing config layer.")
    chat.add_argument(
        "--timeout",
        type=float,
        metavar="SECONDS",
        help="Per-source timeout, capped by the shared policy.",
    )
    chat.add_argument(
        "--param",
        action="append",
        metavar="NAME=VALUE",
        help="Platform-specific parameter, repeatable (stable_seconds, "
        "max_wait_seconds).",
    )
    chat.add_argument(
        "--text", action="store_true", help="Human-readable output instead of JSON."
    )
    chat.set_defaults(func=_cmd_chat)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
