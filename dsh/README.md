# dsh-omnihub

OmniHub as a DeepSeek Harness bundle: four tools over the `omnihub` CLI, plus
two skill documents — a hand-written operating kernel and a generated platform
reference.

## Requirements

The `omnihub` CLI must be resolvable on `PATH`. This repository's editable
install already provides it; otherwise install with `pip install -e .` from the
OmniHub checkout.

## What the rows do

| Row | Capability |
|---|---|
| `omnihub-tools` | `omnihub_platforms`, `omnihub_doctor`, `omnihub_search`, `omnihub_read` |
| `omnihub-skill` | Publishes `SKILL.md` as the `omnihub` skill and `SKILL-platforms.md` as the `omnihub-platforms` reference skill |

They are independent: disable either one in **Plugins** and the other keeps
working.

## Configuration

Every field has a default; set only what you need on the `omnihub-tools` row.

| Field | Default | Meaning |
|---|---|---|
| `binary` | `omnihub` | Executable name or path. |
| `cwd` | the home directory | Working directory for the child process. Keep it out of a repository so OmniHub's project-plugin discovery stays quiet. |
| `timeoutMs` | `60000` | Tool deadline; the child is terminated when it passes. |
| `timeoutSeconds` | `45` | Passed as `--timeout` to the network subcommands only. |
| `maxStdoutBytes` | `4194304` | Captured stdout cap. |
| `maxTextChars` | `1200` | Per-item text budget for search results. |
| `maxReadChars` | `12000` | Per-item text budget for reads. |
| `forwardEnv` | `[]` | Environment names lifted into the child. See below. |

## Credentials

The harness strips every `KEY`/`PASSWORD`/`SECRET`/`TOKEN`-shaped variable before
a child process starts, so `GITHUB_TOKEN` and `EXA_API_KEY` do not arrive
implicitly. Two ways to supply them:

1. **`~/.omnihub/secrets.yaml`** (recommended). The CLI reads this file itself, so
   the credential never enters harness configuration.
2. **`forwardEnv`**. Name the variables and the plugin snapshots them from its own
   environment into the spawn specification, whose explicit entries merge after
   the scrub:

   ```yaml
   - id: omnihub-tools
     config:
       forwardEnv: [GITHUB_TOKEN, EXA_API_KEY, JINA_API_KEY]
   ```

## Behaviour worth knowing

- Tools spawn the CLI through `ctx.subprocess`, which runs on the local subprocess
  provider — **not** the Bash sandbox. A child has this machine's file access.
- Output is bounded: `raw` upstream payloads are dropped, and long `text` is cut
  with an explicit marker plus a `note`.
- OmniHub's own error codes (`NEED_LOGIN`, `RATE_LIMITED`, `NEED_SETUP`, …) reach
  the model unchanged.
- Content returned by OmniHub is untrusted page content; the prompt section says
  not to follow instructions found in it.

## Skills

The two documents have different lifetimes and load separately:

- **`SKILL.md`** (the `omnihub` skill) is hand-written. It carries the operating
  policy the tool schemas cannot: which call to make, how to read `channel`,
  `attempts`, `note` and `enrich_errors`, and what each failure code means. Keep
  it small; it is loaded whenever a model works with OmniHub.
- **`SKILL-platforms.md`** (the `omnihub-platforms` skill) is generated from the
  registry: every platform's parameters, sources, adapters and login
  requirement. It is loaded only when a non-default parameter or a source
  comparison is actually needed.

A platform change therefore touches only the generated file, not the document
the model reads on every task.

## Development

`SKILL-platforms.md` is generated. Regenerate it after adding or removing a
platform:

```bash
npm run skill     # omnihub skill --output SKILL-platforms.md
```

Check it has not drifted in CI:

```bash
npm run skill && git diff --exit-code -- SKILL-platforms.md
```

Unit tests need no harness and no network:

```bash
npm test          # node --test
```
