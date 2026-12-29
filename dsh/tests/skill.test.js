/**
 * Guard the split between the hand-written skill kernel and the generated
 * per-platform reference. Both files ship in the package, and a mistake here
 * (regenerating the full registry into `SKILL.md`) costs every session that
 * loads the skill, so the sizes and the routing pointer are asserted.
 */

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, it } from 'node:test'

/** Package root: this file lives in `tests/`. */
const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const kernel = readFileSync(join(root, 'SKILL.md'), 'utf8')
const reference = readFileSync(join(root, 'SKILL-platforms.md'), 'utf8')

describe('skill documents', () => {
  it('keeps the kernel hand-written and small', () => {
    assert.ok(
      kernel.length < 8 * 1024,
      `SKILL.md is ${kernel.length} bytes; keep policy there and platform detail in SKILL-platforms.md`,
    )
  })

  it('keeps generated per-platform detail out of the kernel', () => {
    assert.equal(kernel.includes('Sources (tried in priority order)'), false)
    assert.ok(reference.includes('Sources (tried in priority order)'))
  })

  it('points the kernel at the generated reference skill', () => {
    assert.match(kernel, /companion\s+skill\s+`omnihub-platforms`/)
  })

  it('registers the reference as its own skill document', () => {
    assert.match(reference, /^# OmniHub\b/)
    assert.ok(reference.length > kernel.length * 3)
  })
})
