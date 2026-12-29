/**
 * Turn one OmniHub envelope into a bounded, model-facing tool result.
 *
 * OmniHub's envelope carries `raw` (the upstream payload used for tracing) and
 * whatever prose the platform returned. Both are the wrong shape for a tool
 * result: `raw` is large and irrelevant to the model, and an unbounded `text`
 * spends the context window on one search. This module keeps the routing facts
 * — which platform answered, which sources were tried, why the others failed —
 * and trims the prose with an explicit marker.
 *
 * Everything here is pure so the trimming rules are unit-testable without a
 * subprocess.
 * @module dsh-omnihub/envelope
 */

/** Marker appended to text that was shortened for the model. */
export const TRUNCATION_MARKER = ' [… trimmed]'

/**
 * Shorten one string to a character budget.
 * @param text - candidate text, possibly null.
 * @param maxChars - character budget.
 * @returns the text, or its head plus {@link TRUNCATION_MARKER}, or null.
 */
export function clampText(text, maxChars) {
  if (typeof text !== 'string' || text.length === 0) return null
  if (maxChars <= 0) return null
  if (text.length <= maxChars) return text
  return text.slice(0, maxChars) + TRUNCATION_MARKER
}

/**
 * Project one OmniHub item without its `raw` payload.
 * @param item - one envelope item.
 * @param maxChars - character budget for its `text`.
 * @returns the bounded item.
 */
export function trimItem(item, maxChars) {
  const source = item !== null && typeof item === 'object' ? item : {}
  return {
    title: typeof source.title === 'string' ? source.title : null,
    url: typeof source.url === 'string' ? source.url : null,
    author: typeof source.author === 'string' ? source.author : null,
    published_at: typeof source.published_at === 'string' ? source.published_at : null,
    text: clampText(source.text, maxChars),
    platform: typeof source.platform === 'string' ? source.platform : null,
    source: typeof source.source === 'string' ? source.source : null,
  }
}

/**
 * Project one `meta.attempts` entry: the per-source routing outcome that
 * explains a degraded or empty answer.
 * @param attempt - one recorded attempt.
 * @returns the bounded attempt.
 */
export function trimAttempt(attempt) {
  const source = attempt !== null && typeof attempt === 'object' ? attempt : {}
  const trimmed = {
    platform: typeof source.platform === 'string' ? source.platform : null,
    backend: typeof source.backend === 'string' ? source.backend : null,
    result: typeof source.result === 'string' ? source.result : null,
  }
  if (typeof source.reason === 'string') trimmed.reason = source.reason
  if (typeof source.code === 'string') trimmed.code = source.code
  if (typeof source.error === 'string') trimmed.error = source.error
  return trimmed
}

/**
 * Human-readable note describing what the trim did, so the model knows the
 * text is partial rather than the page being short.
 * @param items - items after trimming.
 * @param maxChars - the budget that was applied.
 * @returns a note, or undefined when nothing was trimmed.
 */
export function truncationNote(items, maxChars) {
  const trimmed = items.filter((item) => typeof item.text === 'string' && item.text.endsWith(TRUNCATION_MARKER))
  if (trimmed.length === 0) return undefined
  return `${trimmed.length} item(s) had text cut at ${maxChars} characters; read the URL for the full page.`
}

/**
 * Build the model-facing result of `omnihub search`.
 * @param envelope - a successful OmniHub envelope.
 * @param options - trimming budgets.
 * @returns the declared tool output value.
 */
export function searchOutput(envelope, options) {
  const items = (envelope.items ?? []).map((item) => trimItem(item, options.maxTextChars))
  const meta = envelope.meta ?? {}
  const note = truncationNote(items, options.maxTextChars)
  const enrichErrors = (meta.enrich_errors ?? []).map(trimEnrichError)
  return {
    channel: typeof envelope.channel === 'string' ? envelope.channel : null,
    backend: typeof envelope.backend === 'string' ? envelope.backend : null,
    items,
    attempts: (meta.attempts ?? []).map(trimAttempt),
    warnings: Array.isArray(meta.warnings) ? meta.warnings.filter((w) => typeof w === 'string') : [],
    // `--enrich N` reads bodies after the search; a failed read is reported here,
    // not in `attempts`, so the model can tell "thin snippet" from "read failed".
    ...(enrichErrors.length === 0 ? {} : { enrich_errors: enrichErrors }),
    ...(note === undefined ? {} : { note }),
  }
}

/**
 * Project one failed enrichment read.
 * @param entry - one `meta.enrich_errors` record.
 * @returns the bounded record.
 */
function trimEnrichError(entry) {
  const source = entry !== null && typeof entry === 'object' ? entry : {}
  return {
    url: typeof source.url === 'string' ? source.url : null,
    code: typeof source.code === 'string' ? source.code : null,
    message: clampText(source.message, 300),
  }
}

/**
 * Build the model-facing result of `omnihub read`.
 * @param envelope - a successful OmniHub envelope.
 * @param options - trimming budgets.
 * @returns the declared tool output value.
 */
export function readOutput(envelope, options) {
  const items = (envelope.items ?? []).map((item) => trimItem(item, options.maxReadChars))
  const meta = envelope.meta ?? {}
  const note = truncationNote(items, options.maxReadChars)
  return {
    channel: typeof envelope.channel === 'string' ? envelope.channel : null,
    backend: typeof envelope.backend === 'string' ? envelope.backend : null,
    items,
    attempts: (meta.attempts ?? []).map(trimAttempt),
    warnings: Array.isArray(meta.warnings) ? meta.warnings.filter((w) => typeof w === 'string') : [],
    ...(note === undefined ? {} : { note }),
  }
}

/**
 * Build the model-facing result of `omnihub doctor`, keeping only the platforms
 * that need attention unless the caller asked for all of them.
 * @param envelope - a successful doctor envelope.
 * @param options - whether to keep healthy platforms.
 * @returns the declared tool output value.
 */
export function doctorOutput(envelope, options) {
  const platforms = (envelope.platforms ?? []).map((platform) => {
    const source = platform !== null && typeof platform === 'object' ? platform : {}
    return {
      id: typeof source.id === 'string' ? source.id : null,
      status: typeof source.status === 'string' ? source.status : null,
      actions: Array.isArray(source.actions) ? source.actions.filter((a) => typeof a === 'string') : [],
      cooldowns: (source.cooldowns ?? []).map(trimCooldown),
      detail: adapterDetail(source),
    }
  })
  // A platform can be healthy and still be cooling down: a cooldown never
  // changes `status`, so filtering on status alone would hide a rate limit the
  // caller is about to hit.
  const kept = options.all
    ? platforms
    : platforms.filter((platform) => platform.status !== 'ok' || platform.cooldowns.length > 0)
  return {
    platforms: kept,
    // Stated explicitly: an omitted healthy platform is not a missing platform.
    omitted: platforms.length - kept.length,
  }
}

/**
 * Project one rate-limit cooldown.
 * @param entry - one platform `cooldowns` record.
 * @returns the bounded record.
 */
function trimCooldown(entry) {
  const source = entry !== null && typeof entry === 'object' ? entry : {}
  const out = {
    source: typeof source.source === 'string' ? source.source : null,
  }
  if (typeof source.code === 'string') out.code = source.code
  if (typeof source.scope === 'string') out.scope = source.scope
  if (typeof source.retry_after_seconds === 'number') out.retry_after_seconds = Math.ceil(source.retry_after_seconds)
  return out
}
/**
 * Summarize the adapter and auth facts of one doctor platform entry.
 * @param platform - one doctor platform record.
 * @returns a short diagnostic string, or null when there is nothing to report.
 */
function adapterDetail(platform) {
  const parts = []
  for (const adapter of Array.isArray(platform.adapters) ? platform.adapters : []) {
    if (adapter !== null && typeof adapter === 'object' && adapter.ok !== true && typeof adapter.detail === 'string') {
      parts.push(adapter.detail)
    }
  }
  // Report the auth block only when a credential exists but is not working. A
  // platform that simply needs no login says so on every healthy row too, and
  // repeating that for 20 platforms buries the real cause.
  const auth = platform.auth
  if (
    auth !== null && typeof auth === 'object'
    && (auth.ok === false || auth.configured === true)
    && typeof auth.detail === 'string'
  ) {
    parts.push(auth.detail)
  }
  return parts.length === 0 ? null : parts.join('; ')
}

/**
 * Build the model-facing result of `omnihub platforms`.
 * @param envelope - a successful platforms envelope.
 * @returns the declared tool output value.
 */
export function platformsOutput(envelope) {
  return {
    platforms: (envelope.platforms ?? []).map((platform) => {
      const source = platform !== null && typeof platform === 'object' ? platform : {}
      return {
        id: typeof source.id === 'string' ? source.id : null,
        actions: Object.keys(source.actions ?? {}).sort(),
        priority: typeof source.priority === 'number' ? source.priority : null,
        level: typeof source.level === 'string' ? source.level : null,
        domains: Array.isArray(source.domains) ? source.domains.filter((d) => typeof d === 'string') : [],
        description: typeof source.description === 'string' ? source.description : null,
      }
    }),
  }
}
