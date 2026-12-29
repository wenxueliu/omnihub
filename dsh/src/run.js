/**
 * Run one `omnihub` CLI invocation and hand back its unified JSON envelope.
 *
 * The CLI is spawned as an argv array through `ctx.subprocess` — never through a
 * shell — which matches OmniHub's own "no `shell=True`" rule and keeps user
 * text out of any quoting layer. Ambient credential-shaped variables are
 * scrubbed by the subprocess service before this child starts, so anything the
 * CLI needs on its environment arrives through the configured `forwardEnv`
 * allowlist, which is layered after that scrub.
 * @module dsh-omnihub/run
 */

import { homedir } from 'node:os'

/** Exit code OmniHub uses for rejected arguments (`BAD_INPUT`). */
const EXIT_BAD_INPUT = 2

/** Bounded stderr kept for diagnostics when the CLI emits something unusable. */
const STDERR_MAX_BYTES = 32 * 1024

/**
 * A failure the model should read: it carries the CLI's own error code so
 * `NEED_LOGIN` and `RATE_LIMITED` survive instead of collapsing into "command
 * failed".
 */
export class OmnihubError extends Error {
  /**
   * @param message - model-facing message from the envelope or stderr.
   * @param code - OmniHub error code, when one was reported.
   * @param hint - optional operator hint from the envelope.
   */
  constructor(message, code, hint) {
    super(message)
    this.name = 'OmnihubError'
    this.code = code
    this.hint = hint
  }
}

/**
 * Resolve the child environment: the few names the user explicitly allowed to
 * cross the subprocess service's credential scrub.
 * @param names - environment names to forward.
 * @returns entries for `SubprocessSpawnSpec.env`, omitting unset names.
 */
export function forwardedEnv(names) {
  const env = {}
  for (const name of names) {
    const value = process.env[name]
    if (typeof value === 'string' && value.length > 0) env[name] = value
  }
  return env
}

/** Subcommands that accept `--timeout`; the local-only ones reject it. */
const TIMEOUT_SUBCOMMANDS = new Set(['search', 'read', 'download', 'transcribe', 'chat', 'check'])

/**
 * Build the argv for one subcommand.
 * @param config - resolved plugin config.
 * @param args - subcommand words; `undefined` entries are dropped.
 * @returns the argv tail after the executable.
 */
function buildArgv(config, args) {
  const argv = []
  for (const arg of args) {
    if (arg !== undefined && arg !== null && arg !== '') argv.push(String(arg))
  }
  // `--timeout` is a per-source network timeout, so only the commands that reach
  // a source accept it; `platforms` and `doctor` reject unknown flags outright.
  if (TIMEOUT_SUBCOMMANDS.has(argv[0]) && config.timeoutSeconds !== undefined) {
    argv.push('--timeout', String(config.timeoutSeconds))
  }
  return argv
}

/**
 * Execute one `omnihub` subcommand.
 * @param ctx - context carrying `ctx.subprocess`.
 * @param config - resolved plugin config.
 * @param args - subcommand words.
 * @param exec - tool execution context supplying the caller's abort signal.
 * @returns the parsed JSON envelope; `ok` may be false.
 * @throws {OmnihubError} for unusable output, a non-zero exit without an envelope, or a timeout.
 */
export async function runOmnihub(ctx, config, args, exec) {
  const executable = await ctx.subprocess.resolveExecutable(config.binary, undefined, exec.signal)

  const deadline = AbortSignal.timeout(config.timeoutMs)
  const signal = AbortSignal.any([exec.signal, deadline])

  const handle = ctx.subprocess.spawn({
    argv: [executable, ...buildArgv(config, args)],
    cwd: config.cwd,
    stdio: {
      stdin: 'ignore',
      stdout: { maxBytes: config.maxStdoutBytes },
      stderr: { maxBytes: STDERR_MAX_BYTES },
    },
    graceMs: 2000,
    signal,
    env: forwardedEnv(config.forwardEnv),
  })

  let outcome
  try {
    outcome = await handle.done
  } catch (error) {
    // A caller abort or our own deadline can also surface here; classify those
    // first so the model never reads "cannot start omnihub" for a slow call.
    if (exec.signal.aborted) exec.signal.throwIfAborted()
    if (deadline.aborted) throw timeoutError(config, args)
    throw new OmnihubError(`cannot start ${config.binary}: ${error?.message ?? String(error)}`, 'SPAWN_FAILED')
  }

  const stdout = handle.collected.stdout?.readFrom(0).text ?? ''
  const stderr = handle.collected.stderr?.readFrom(0).text ?? ''

  // Caller cancellation is the framework's outcome to report, so surface its own
  // abort reason instead of a tool error the model would try to reason about.
  if (exec.signal.aborted) exec.signal.throwIfAborted()

  if (deadline.aborted) throw timeoutError(config, args)

  const envelope = parseEnvelope(stdout)
  if (envelope === undefined) {
    const detail = stderr.trim() || stdout.trim()
    throw new OmnihubError(
      `${config.binary} ${args[0] ?? ''} exited ${outcome.exitCode} without a JSON envelope`
        + (detail ? `: ${detail.slice(0, 800)}` : ''),
      'BAD_OUTPUT',
    )
  }
  // `doctor` reports `ok: false` with `error: null` when some platform is
  // unhealthy — that report is the tool's whole purpose, so keep it.
  if (envelope.ok !== true && envelope.error !== null && envelope.error !== undefined) {
    const error = envelope.error
    throw new OmnihubError(
      error.message ?? `${config.binary} ${args[0] ?? ''} failed`,
      error.code ?? (outcome.exitCode === EXIT_BAD_INPUT ? 'BAD_INPUT' : 'FAILED'),
      error.hint,
    )
  }
  return envelope
}

/**
 * Build the deadline failure shared by both abort paths.
 * @param config - resolved plugin config.
 * @param args - subcommand words.
 * @returns the error to throw.
 */
function timeoutError(config, args) {
  return new OmnihubError(
    `${config.binary} ${args[0] ?? ''} exceeded ${Math.round(config.timeoutMs / 1000)}s and was terminated`,
    'TIMEOUT',
  )
}

/**
 * Parse the CLI's stdout as its unified envelope.
 * @param text - captured stdout.
 * @returns the envelope, or undefined when the text is not one.
 */
export function parseEnvelope(text) {
  const trimmed = text.trim()
  if (trimmed.length === 0) return undefined
  let value
  try {
    value = JSON.parse(trimmed)
  } catch {
    return undefined
  }
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return undefined
  if (!('schema_version' in value) || !('items' in value || 'platforms' in value)) return undefined
  return value
}

/**
 * Default working directory for the CLI: the user's home, so OmniHub's
 * project-plugin discovery never picks up an unrelated repository.
 * @returns the home directory.
 */
export function defaultCwd() {
  return homedir()
}
