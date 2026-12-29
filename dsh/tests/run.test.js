/**
 * Unit tests for the subprocess-facing half: envelope parsing and the
 * environment allowlist that lets a credential cross the subprocess service's
 * scrub only when the user named it.
 */

import assert from 'node:assert/strict'
import { afterEach, describe, it } from 'node:test'
import { forwardedEnv, parseEnvelope } from '../src/run.js'

/** Names this file sets, removed afterwards so the suite leaks nothing. */
const SET = ['DSH_OMNIHUB_TEST_TOKEN', 'DSH_OMNIHUB_TEST_EMPTY', 'DSH_OMNIHUB_TEST_KEY']

afterEach(() => {
  for (const name of SET) delete process.env[name]
})

describe('parseEnvelope', () => {
  it('accepts an envelope with items', () => {
    const value = parseEnvelope('{"schema_version":1,"ok":true,"items":[]}')
    assert.equal(value.ok, true)
  })

  it('accepts a doctor envelope, which has platforms instead of items', () => {
    const value = parseEnvelope('{"schema_version":1,"ok":true,"platforms":[]}')
    assert.equal(value.ok, true)
  })

  it('rejects empty stdout', () => {
    assert.equal(parseEnvelope('  \n '), undefined)
  })

  it('rejects non-JSON output such as an argparse usage error', () => {
    assert.equal(parseEnvelope('usage: omnihub [-h]\nomnihub: error: unrecognized arguments: --timeout 45'), undefined)
  })

  it('rejects a bare JSON scalar or array', () => {
    assert.equal(parseEnvelope('[]'), undefined)
    assert.equal(parseEnvelope('42'), undefined)
    assert.equal(parseEnvelope('null'), undefined)
  })

  it('rejects JSON that is not an envelope', () => {
    assert.equal(parseEnvelope('{"hello":"world"}'), undefined)
  })

  it('keeps a failing envelope so its error code survives', () => {
    const value = parseEnvelope('{"schema_version":1,"ok":false,"items":[],"error":{"code":"RATE_LIMITED"}}')
    assert.equal(value.ok, false)
    assert.equal(value.error.code, 'RATE_LIMITED')
  })
})

describe('forwardedEnv', () => {
  it('forwards only the names that are set and non-empty', () => {
    process.env.DSH_OMNIHUB_TEST_TOKEN = 'ghp_example'
    process.env.DSH_OMNIHUB_TEST_EMPTY = ''
    const env = forwardedEnv(['DSH_OMNIHUB_TEST_TOKEN', 'DSH_OMNIHUB_TEST_EMPTY', 'DSH_OMNIHUB_TEST_KEY'])
    assert.deepEqual(env, { DSH_OMNIHUB_TEST_TOKEN: 'ghp_example' })
  })

  it('forwards nothing by default', () => {
    process.env.DSH_OMNIHUB_TEST_TOKEN = 'ghp_example'
    assert.deepEqual(forwardedEnv([]), {})
  })

  it('never forwards an unlisted name', () => {
    process.env.DSH_OMNIHUB_TEST_TOKEN = 'ghp_example'
    assert.deepEqual(forwardedEnv(['SOME_OTHER_NAME']), {})
  })
})
