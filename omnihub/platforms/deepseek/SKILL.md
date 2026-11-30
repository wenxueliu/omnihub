---
name: deepseek
description: Send one prompt to DeepSeek through the user's logged-in browser and read the answer; start a new conversation or continue an existing one by URL or named session. Use when the user asks to ask/consult DeepSeek, wants a second opinion from it, or wants a multi-turn discussion. 中文触发词：DeepSeek、深度求索、问一下 DeepSeek、找 DeepSeek 聊聊、DS 怎么看。
---

# deepseek

Sends a prompt to DeepSeek in the user's real browser and reads the latest
assistant answer. Every call is one turn; the conversation URL in the result
is the handle for the next turn.

This platform is transport, not orchestration: it does not compare models or
run a debate. Call it directly, or let the agent call `chatgpt` and `gemini`
as separate platforms when a task needs several opinions.

## When to use

- The user says 「问一下 DeepSeek」「让 DS 看看这个方案」.
- A second opinion is useful and the user is logged in to DeepSeek in the
  browser driven by kimi-webbridge.
- A multi-turn discussion is needed: reuse `--session` or `--conversation`.

Not suitable when the browser is logged out or the user does not want a
prompt sent to a third-party service.

## Commands

| Goal | Command |
|---|---|
| New conversation | `omnihub chat "prompt" --platform deepseek --text` |
| Continue the printed conversation URL | `omnihub chat "follow-up" --platform deepseek --conversation <url> --text` |
| Reuse/create a named session | `omnihub chat "prompt" --platform deepseek --session design-review --text` |
| Continue a named session | `omnihub chat "follow-up" --platform deepseek --session design-review --text` |
| Restart the named session | `omnihub chat "new topic" --platform deepseek --session design-review --new --text` |
| Long prompt from a file | `omnihub chat --platform deepseek --prompt-file prompt.md --text` |
| List saved sessions | `omnihub chat --list` |
| Delete a saved session | `omnihub chat --forget design-review` |

The answer item's `url` is the conversation URL. Keep it (or a `--session`
name) to continue the same thread later.

## Parameters

### `chat`
- `prompt` — `str`, required. Message to send (max 50,000 characters;
  DeepSeek's own composer may truncate much earlier, so keep prompts short).
- `url` — `str`, URL, default `https://chat.deepseek.com/`. A new-chat URL
  starts a conversation; a conversation URL continues it. Prefer `--session`
  or `--conversation` in the CLI instead of passing this by hand.
- `stable_seconds` — `float`, default `8`, range `1–60`. Treat the answer as
  finished after this long without new text.
- `max_wait_seconds` — `float`, default `180`, range `10–600`. Timeout for the
  first answer.

CLI-only options: `--session`, `--new`, `--conversation`, `--prompt-file`,
`--list`, `--forget`, `--param NAME=VALUE`.

## Session state

Named sessions live in `~/.omnihub/state/chat_sessions.json` (override with
`OMNIHUB_STATE_DIR`; mode `0600`). The file stores platform id, conversation
URL/id, turn count and timestamps — never prompts or answers.

If the site keeps its new-chat URL instead of assigning a conversation URL,
the turn succeeds but the session is not saved (`meta.chat.session_error`
explains why).

## Requirements

- Adapter: `daemon` (kimi-webbridge).
- Browser: a logged-in DeepSeek session. The user logs in themselves; this
  platform never asks for or automates credentials.
- This action sends a message (a write), unlike `search`/`read`.

## Source order

1. `kimi-browser` — `daemon`, priority `10`, call `chat`,
   `when: adapter:daemon`. There is no HTTP fallback because DeepSeek has no
   public read API for the user's conversations.

## Output

One JSON envelope (`ok`, `channel`, `action`, `backend`, `items`, `meta`,
`error`); `--text` prints the answer. The single item carries:

- `url` — the conversation URL to continue.
- `text` — the latest assistant answer (plain text).
- `raw.conversation_id` — platform conversation id when the URL exposes one.
- `raw.stable` / `raw.truncated` — whether streaming stopped before
  `max_wait_seconds`; a partial answer is returned with `truncated: true`.
- `meta.chat` — platform, session name, saved turns, conversation URL.

## Failure codes

| Code | Meaning / next step |
|---|---|
| `NEED_SETUP` | kimi-webbridge daemon/extension is unavailable; run `omnihub doctor --text`. |
| `NEED_LOGIN` | DeepSeek redirected to its login page; ask the user to sign in. |
| `PLATFORM_BLOCKED` | Verification/risk-control page; back off, do not loop. |
| `RATE_LIMITED` | "Server is busy" or a usage limit; respect `retry_after_seconds`. |
| `TIMEOUT` | No answer appeared in time; the message includes a page snippet. Retry once after checking the browser. |
| `BAD_INPUT` | Missing prompt, bad URL, invalid session name, or a non-chat platform. |
| `UPSTREAM_BROKEN` | The editor/answer DOM was not found; the page markup may have changed. |

## Bundled files

- `platform.yaml` — action, parameters, selectors and source contract.
