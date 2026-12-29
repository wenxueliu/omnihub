/**
 * Publish OmniHub's runtime skills.
 *
 * Two documents, two lifetimes:
 *
 * - `SKILL.md` — the hand-written operating kernel: which call to make, how to
 *   read an envelope, and what each failure code means. Small, reviewed by
 *   hand, loaded whenever the model is about to work with OmniHub.
 * - `SKILL-platforms.md` — the generated per-platform reference (`omnihub
 *   skill`). Large and regenerated whenever a platform changes, so it is
 *   registered as a separate skill that is only loaded when a model actually
 *   needs a non-default parameter or wants to compare sources.
 *
 * The bodies are committed next to this file so activation reads local files
 * instead of starting Python on every Harness boot.
 * @module dsh-omnihub/skill
 */

import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import z from '@deepseek-ai/schemastery'

/** Cordis plugin name. */
export const name = 'omnihub-skill'
/** This row needs the skill registry only; it never spawns a process. */
export const inject = ['skills']

/** Configuration for the skill row. */
export const Config = z.object({
  /** Path to the hand-written kernel, relative to this package or absolute. */
  document: z.string().default('SKILL.md'),
  /** Name the kernel registers under; must be kebab-case. */
  skillName: z.string().default('omnihub'),
  /** Path to the generated platform reference, relative to the package or absolute. */
  reference: z.string().default('SKILL-platforms.md'),
  /** Name the reference registers under; must be kebab-case. */
  referenceName: z.string().default('omnihub-platforms'),
  /** Also list the skills in human-facing command catalogs, for people invoking them by hand. */
  userInvocable: z.boolean().default(false),
})

/**
 * Routing summary shown in the skill catalog. `whenToUse` is registered for other
 * consumers but is not rendered into the model-facing catalog, so the line that
 * actually decides whether the body loads has to carry the routing rule itself.
 */
const DESCRIPTION = [
  'Operating rules for OmniHub and its tools omnihub_search, omnihub_read, omnihub_platforms and omnihub_doctor:',
  'which call to make, how to read channel, attempts, note and enrich_errors, and what to do on NEED_LOGIN, RATE_LIMITED, PLATFORM_BLOCKED and other failures.',
  'Load it before a multi-site search, when a query spans platforms, or when a call failed.',
  'The tools alone cover ordinary searching and reading.',
].join(' ')

/** Extra routing guidance retained for consumers that render `whenToUse`. */
const WHEN_TO_USE = [
  'A search should cover several sites at once, or a first search came back thin and the source is still unidentified.',
  'A read failed with NEED_LOGIN, NEED_SETUP or RATE_LIMITED and the failure policy matters.',
  'The task needs content from a specific site or platform rather than the open web: a GitHub issue, a Reddit or Zhihu thread, a V2EX topic, a Bilibili video and its subtitles, a WeChat Official Account article, an arXiv paper, a Hacker News discussion, a Xiaohongshu note, a Xueqiu or LinkedIn page.',
].join(' ')

/**
 * Routing line for the generated reference. It is deliberately narrow: the
 * kernel covers normal use, so the full table should load only for a real
 * parameter or source question.
 */
const REFERENCE_DESCRIPTION = [
  'Generated full reference for OmniHub: every platform\'s parameters, source order, adapters and login requirement,',
  'covering GitHub, Reddit, YouTube, Bilibili, V2EX, Zhihu, WeChat, Xiaohongshu, Xueqiu, Xiaoyuzhou, LinkedIn, arXiv, Hacker News, DeepWiki, NotebookLM, RSS and the ChatGPT/DeepSeek/Gemini/GLM browser sessions.',
  'Load it only when you need a non-default platform parameter or want to compare sources; the omnihub skill covers normal use.',
].join(' ')

/** Routing guidance retained for consumers that render `whenToUse` on the reference. */
const REFERENCE_WHEN_TO_USE = [
  'A platform parameter that the tools\' own descriptions do not cover is needed (a date range, a category filter, a sort order).',
  'Two platforms could answer and the source order or adapter priority decides which to pin.',
  'The user asks explicitly how a platform is configured or what its sources are.',
].join(' ')

/**
 * Resolve a document path.
 * @param document - configured path, absolute or package-relative.
 * @returns an absolute path.
 */
export function documentPath(document) {
  return document.startsWith('/') ? document : join(dirname(fileURLToPath(import.meta.url)), '..', document)
}

/**
 * Read one committed document and fail loudly when it is missing or empty.
 * @param path - absolute path to the document.
 * @param hint - regeneration hint used in the error message.
 * @returns the document text.
 */
function readDocument(path, hint) {
  let content
  try {
    content = readFileSync(path, 'utf8')
  } catch (error) {
    throw new Error(`omnihub skill: cannot read ${path}: ${error.message}. ${hint}`)
  }
  if (content.trim().length === 0) throw new Error(`omnihub skill: ${path} is empty. ${hint}`)
  return content
}

/**
 * Register the kernel and the generated reference as two independent skills.
 * @param ctx - context carrying `ctx.skills`.
 * @param config - the row's validated config.
 */
export function apply(ctx, config) {
  const kernelPath = documentPath(config.document)
  const referencePath = documentPath(config.reference)
  // Read synchronously so a missing document fails activation and shows on the
  // row, instead of registering a skill with an empty body. `register` returns
  // the effect disposer for this context, so unloading the row removes it.
  const kernel = readDocument(kernelPath, 'It is hand-written; restore it from the repository.')
  const reference = readDocument(
    referencePath,
    'It is generated; run `npm run skill` in this package.',
  )

  ctx.skills.register({
    name: config.skillName,
    description: DESCRIPTION,
    whenToUse: WHEN_TO_USE,
    content: kernel,
    path: kernelPath,
    resourceBase: { kind: 'directory', path: dirname(kernelPath) },
    invocation: { modelInvocable: true, userInvocable: config.userInvocable },
  })

  ctx.skills.register({
    name: config.referenceName,
    description: REFERENCE_DESCRIPTION,
    whenToUse: REFERENCE_WHEN_TO_USE,
    content: reference,
    path: referencePath,
    resourceBase: { kind: 'directory', path: dirname(referencePath) },
    invocation: { modelInvocable: true, userInvocable: config.userInvocable },
  })
}
