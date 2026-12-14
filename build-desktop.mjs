#!/usr/bin/env node
/**
 * Build the standalone desktop plugin from the dashboard UI.
 *
 * Inlines dashboard/ui/{index.html,styles.css,dialog.js,builder.js,app.js} into one
 * self-contained document, embeds it in desktop-plugin/plugin.template.js, and writes:
 *
 *   desktop-plugin/plugin.js                 (checked-in source of the desktop plugin)
 *   $HERMES_HOME/desktop-plugins/flowforge/plugin.js   (only with --install)
 *
 * Run after changing dashboard/ui/:  node build-desktop.mjs
 */

import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const uiDir = join(here, 'dashboard', 'ui')

const read = async name => (await readFile(join(uiDir, name), 'utf8')).replace(/\r\n/g, '\n')

/** Strip ESM imports/exports so the modules concatenate into one plain script. */
function flatten(source) {
  return source
    .replace(/^\s*import[^;]*?from\s+'\.\/[^']+';?\s*$/gm, '')
    .replace(/^export\s*\{[^}]*\};?\s*$/gm, '')
    .replace(/^export\s+(class|function|async function|const|let|var)\s/gm, '$1 ')
}

const [html, css, dialog, builder, app] = await Promise.all([
  read('index.html'),
  read('styles.css'),
  read('dialog.js'),
  read('builder.js'),
  read('app.js')
])

const bundle = [dialog, builder, app]
  .map((source, index) => `/* ── ${['dialog.js', 'builder.js', 'app.js'][index]} ── */\n${flatten(source)}`)
  .join('\n')

const document = html
  .replace('<link rel="stylesheet" href="assets/styles.css">', () => `<style>\n${css}\n</style>`)
  .replace('<script type="module" src="assets/app.js"></script>',
    () => `<script>window.__FF_TOKEN__ = "__FF_TOKEN__"</script>\n<script>\n${bundle}\n</script>`)
  .replace('<head>', '<head>\n<meta name="color-scheme" content="dark">')

const template = await readFile(join(here, 'desktop-plugin', 'plugin.template.js'), 'utf8')
// A function replacer: a string replacement would eat `$$`/`$&` sequences inside the document.
const plugin = template.replace('"__FLOWFORGE_DOCUMENT__"', () => JSON.stringify(document))

const targets = [join(here, 'desktop-plugin', 'plugin.js')]
if (process.argv.includes('--install')) {
  const home = process.env.HERMES_HOME || (process.platform === 'win32' && process.env.LOCALAPPDATA
    ? join(process.env.LOCALAPPDATA, 'hermes') : join(homedir(), '.hermes'))
  targets.push(join(home, 'desktop-plugins', 'flowforge', 'plugin.js'))
}

for (const target of targets) {
  await mkdir(dirname(target), { recursive: true })
  await writeFile(target, plugin, 'utf8')
  console.log(`wrote ${target} (${(plugin.length / 1024).toFixed(0)} KiB, document ${(document.length / 1024).toFixed(0)} KiB)`)
}

// Exact single-file document the frame runs — tests serve this so they exercise the
// real artifact (inline modules), not the unbundled sources (external modules, which
// an opaque-origin sandboxed frame refuses to load).
const documentPath = join(here, 'desktop-plugin', 'document.html')
await writeFile(documentPath, document, 'utf8')
console.log(`wrote ${documentPath}`)
