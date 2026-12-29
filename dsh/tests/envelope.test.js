/**
 * Unit tests for the pure envelope projection: the rules that keep a tool result
 * small enough for the model without hiding which platform answered.
 */

import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  clampText,
  doctorOutput,
  platformsOutput,
  readOutput,
  searchOutput,
  TRUNCATION_MARKER,
  trimAttempt,
  trimItem,
} from '../src/envelope.js'

/** A search envelope shaped like the CLI's, with the fields that matter. */
function searchEnvelope(overrides = {}) {
  return {
    schema_version: 1,
    ok: true,
    channel: 'web',
    action: 'search',
    backend: 'exa',
    items: [
      {
        title: 'Example',
        url: 'https://example.com/a',
        author: null,
        published_at: '2026-11-22T23:36:59.000Z',
        text: 'A short snippet.',
        raw: { huge: 'upstream payload that must not reach the model' },
        platform: 'web',
        source: 'exa',
        priority: 10,
      },
    ],
    meta: {
      elapsed_ms: 120,
      attempts: [
        { platform: 'web', backend: 'exa', result: 'OK', elapsed_ms: 120 },
        { platform: 'github', backend: 'github-token', result: 'SKIP', reason: "secret 'GITHUB_TOKEN' is not configured" },
        { platform: 'github', backend: 'github-api', result: 'ERROR', code: 'RATE_LIMITED', error: 'HTTP 403: rate limit' },
      ],
      warnings: ['one warning'],
      mode: 'first_success',
    },
    error: null,
    ...overrides,
  }
}

describe('clampText', () => {
  it('keeps short text untouched', () => {
    assert.equal(clampText('hello', 100), 'hello')
  })

  it('marks shortened text so the model knows it is partial', () => {
    const value = clampText('x'.repeat(50), 10)
    assert.equal(value, 'x'.repeat(10) + TRUNCATION_MARKER)
    assert.ok(value.endsWith(TRUNCATION_MARKER))
  })

  it('returns null for absent or empty text', () => {
    assert.equal(clampText(null, 10), null)
    assert.equal(clampText('', 10), null)
    assert.equal(clampText(undefined, 10), null)
  })

  it('turns a zero budget into no text rather than a bare marker', () => {
    assert.equal(clampText('anything', 0), null)
  })
})

describe('trimItem', () => {
  it('drops the raw upstream payload', () => {
    const item = trimItem(searchEnvelope().items[0], 100)
    assert.equal('raw' in item, false)
    assert.equal('priority' in item, false)
  })

  it('keeps the routing facts', () => {
    const item = trimItem(searchEnvelope().items[0], 100)
    assert.equal(item.platform, 'web')
    assert.equal(item.source, 'exa')
    assert.equal(item.url, 'https://example.com/a')
  })

  it('tolerates a malformed item instead of throwing', () => {
    assert.deepEqual(trimItem(null, 100), {
      title: null, url: null, author: null, published_at: null, text: null, platform: null, source: null,
    })
  })
})

describe('trimAttempt', () => {
  it('keeps the reason a source was skipped', () => {
    const attempt = trimAttempt(searchEnvelope().meta.attempts[1])
    assert.equal(attempt.result, 'SKIP')
    assert.match(attempt.reason, /GITHUB_TOKEN/)
  })

  it('keeps the error code a source reported', () => {
    const attempt = trimAttempt(searchEnvelope().meta.attempts[2])
    assert.equal(attempt.code, 'RATE_LIMITED')
  })

  it('omits optional fields that are absent', () => {
    const attempt = trimAttempt(searchEnvelope().meta.attempts[0])
    assert.equal('reason' in attempt, false)
    assert.equal('code' in attempt, false)
  })
})

describe('searchOutput', () => {
  it('reports the answering platform and every attempt', () => {
    const value = searchOutput(searchEnvelope(), { maxTextChars: 100 })
    assert.equal(value.channel, 'web')
    assert.equal(value.backend, 'exa')
    assert.equal(value.items.length, 1)
    assert.equal(value.attempts.length, 3)
    assert.deepEqual(value.warnings, ['one warning'])
  })

  it('omits the note when nothing was trimmed', () => {
    assert.equal('note' in searchOutput(searchEnvelope(), { maxTextChars: 100 }), false)
  })

  it('adds a note when text was trimmed', () => {
    const envelope = searchEnvelope()
    envelope.items[0].text = 'y'.repeat(200)
    const value = searchOutput(envelope, { maxTextChars: 40 })
    assert.match(value.note, /cut at 40 characters/)
  })

  it('survives a missing meta and items', () => {
    const value = searchOutput({ schema_version: 1, ok: true }, { maxTextChars: 10 })
    assert.deepEqual(value, { channel: null, backend: null, items: [], attempts: [], warnings: [] })
  })

  it('reports failed enrich reads separately from skipped sources', () => {
    const envelope = searchEnvelope()
    envelope.meta.enrich_errors = [
      { url: 'https://github.com/a/b', code: 'RATE_LIMITED', message: 'HTTP 403: rate limit' },
    ]
    const value = searchOutput(envelope, { maxTextChars: 100 })
    assert.equal(value.enrich_errors.length, 1)
    assert.equal(value.enrich_errors[0].code, 'RATE_LIMITED')
    assert.equal(value.enrich_errors[0].url, 'https://github.com/a/b')
    // Attempts stay about sources tried, not bodies read.
    assert.equal(value.attempts.length, 3)
  })

  it('omits enrich_errors entirely when the run did not enrich', () => {
    assert.equal('enrich_errors' in searchOutput(searchEnvelope(), { maxTextChars: 100 }), false)
  })
})

describe('readOutput', () => {
  it('uses the read budget rather than the search budget', () => {
    const envelope = searchEnvelope()
    envelope.items[0].text = 'z'.repeat(300)
    const value = readOutput(envelope, { maxReadChars: 200 })
    assert.equal(value.items[0].text.length, 200 + TRUNCATION_MARKER.length)
  })
})

describe('doctorOutput', () => {
  /** A doctor envelope with one healthy and one degraded platform. */
  const envelope = {
    schema_version: 1,
    ok: true,
    platforms: [
      {
        id: 'github',
        status: 'ok',
        actions: ['read', 'search'],
        adapters: [{ kind: 'http', required: true, ok: true, detail: '' }],
        auth: { configured: false, ok: null, detail: 'no login required' },
      },
      {
        id: 'web',
        status: 'degraded',
        actions: ['read', 'search'],
        adapters: [{ kind: 'daemon', required: false, ok: false, detail: 'browser extension is not connected' }],
        auth: { configured: false, ok: null, detail: 'no login required' },
      },
    ],
    errors: [],
  }

  it('keeps only unhealthy platforms by default and says how many it hid', () => {
    const value = doctorOutput(envelope, { all: false })
    assert.deepEqual(value.platforms.map((p) => p.id), ['web'])
    assert.equal(value.omitted, 1)
  })

  it('returns every platform when asked', () => {
    const value = doctorOutput(envelope, { all: true })
    assert.equal(value.platforms.length, 2)
    assert.equal(value.omitted, 0)
  })

  it('explains the degradation from the failing adapter', () => {
    const value = doctorOutput(envelope, { all: true })
    const web = value.platforms.find((p) => p.id === 'web')
    assert.match(web.detail, /browser extension is not connected/)
    assert.equal(value.platforms.find((p) => p.id === 'github').detail, null)
  })

  it('does not repeat "no login required" for every platform', () => {
    const value = doctorOutput({
      schema_version: 1,
      ok: true,
      platforms: [{ id: 'v2ex', status: 'ok', actions: ['search'], adapters: [], auth: { configured: false, ok: null, detail: 'no login required' } }],
    }, { all: true })
    assert.equal(value.platforms[0].detail, null)
  })

  it('reports a credential hint when the credential exists but is not working', () => {
    const value = doctorOutput({
      schema_version: 1,
      ok: true,
      platforms: [{ id: 'notebooklm', status: 'degraded', actions: ['search'], adapters: [], auth: { configured: true, ok: null, detail: "session tool 'notebooklm' not found" } }],
    }, { all: true })
    assert.match(value.platforms[0].detail, /notebooklm/)
  })

  it('keeps a healthy but cooling platform, since a cooldown never changes status', () => {
    const value = doctorOutput({
      schema_version: 1,
      ok: true,
      platforms: [
        { id: 'github', status: 'ok', actions: ['search'], adapters: [], auth: { configured: false, ok: null, detail: 'no login required' }, cooldowns: [] },
        { id: 'web', status: 'ok', actions: ['search'], adapters: [], auth: { configured: false, ok: null, detail: 'no login required' }, cooldowns: [{ source: 'exa', retry_after_seconds: 98.4 }] },
      ],
    }, { all: false })
    assert.deepEqual(value.platforms.map((p) => p.id), ['web'])
    assert.equal(value.platforms[0].cooldowns[0].source, 'exa')
    assert.equal(value.platforms[0].cooldowns[0].retry_after_seconds, 99)
    assert.equal(value.omitted, 1)
  })

  it('carries the cooldown code and scope the CLI actually reports', () => {
    const value = doctorOutput({
      schema_version: 1,
      ok: true,
      platforms: [{
        id: 'github',
        status: 'ok',
        actions: ['search'],
        adapters: [],
        auth: { configured: false, ok: null, detail: 'no login required' },
        cooldowns: [{ scope: 'platform', platform: 'github', source: null, code: 'RATE_LIMITED', retry_after_seconds: 3.7 }],
      }],
    }, { all: false })
    const cooldown = value.platforms[0].cooldowns[0]
    assert.equal(cooldown.code, 'RATE_LIMITED')
    assert.equal(cooldown.scope, 'platform')
    assert.equal(cooldown.retry_after_seconds, 4)
  })

  it('renders an ok:false doctor report instead of discarding it', () => {
    // The CLI sets ok:false with error:null when some platform is unhealthy; the
    // report is the payload, so projection must still work on it.
    const value = doctorOutput({
      schema_version: 1,
      ok: false,
      error: null,
      platforms: [{ id: 'broken', status: 'error', actions: ['search'], adapters: [], auth: { configured: false, ok: null, detail: 'no login required' }, cooldowns: [] }],
      errors: [],
    }, { all: false })
    assert.deepEqual(value.platforms.map((p) => p.id), ['broken'])
    assert.equal(value.platforms[0].status, 'error')
  })
})

describe('platformsOutput', () => {
  it('lists actions and domains for choosing a platform id', () => {
    const value = platformsOutput({
      schema_version: 1,
      ok: true,
      platforms: [{
        id: 'github',
        description: 'GitHub reads.',
        priority: 100,
        level: 'default',
        domains: ['github.com'],
        actions: { search: {}, read: {} },
      }],
    })
    assert.deepEqual(value.platforms[0].actions, ['read', 'search'])
    assert.deepEqual(value.platforms[0].domains, ['github.com'])
  })
})
