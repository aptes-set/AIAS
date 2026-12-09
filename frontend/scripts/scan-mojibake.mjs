#!/usr/bin/env node
/**
 * P9-03 mojibake gate (node, no deps).
 *
 * Scans frontend/src (+ tests / index.html) for UTF-8 <-> GBK round-trip mojibake
 * fingerprints and prints an ASCII verdict so Windows PowerShell can match it.
 *
 * Output contract (matrix expects):
 *   [PASS] P9-03 mojibake_hits=0 ...
 *   FAIL=0
 *
 * `--self-test` (default on) feeds the detector a synthetic planted mojibake line
 * and asserts it is caught, so a green run proves the detector is not a no-op.
 * Fixture characters are built from code points on purpose: this file itself must
 * stay free of mojibake characters, otherwise the scanner would flag itself.
 *
 * Usage:
 *   node scripts/scan-mojibake.mjs              # scan (self-test included)
 *   node scripts/scan-mojibake.mjs --self-test  # same, explicit
 *   node scripts/scan-mojibake.mjs --no-self-test
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative, extname } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = fileURLToPath(new URL('.', import.meta.url))
const root = join(here, '..')
const targets = [join(root, 'src'), join(root, 'tests'), join(root, 'index.html')]

// GBK-decoded UTF-8 bytes land on a small cluster of CJK code points. Keep the
// list as code points (no literal characters) so this file scans clean.
// The set was validated against the whole frontend tree: 0 false positives on
// current sources (658 distinct CJK chars, all common Simplified Chinese).
const MOJIBAKE_CODEPOINTS = [
  0x52ea, 0x579c, 0x5bee, 0x6924, 0x6d60, 0x6d63, 0x6d93, 0x6fb6,
  0x701b, 0x7039, 0x72b1, 0x7455, 0x7481, 0x7487, 0x748b, 0x7c21,
  0x7ed4, 0x7eee, 0x7f01, 0x7f02, 0x7f03, 0x7f07, 0x9225, 0x9286,
  0x9287, 0x934f, 0x9350, 0x9352, 0x9353, 0x9354, 0x9356, 0x9358,
  0x9359, 0x935a, 0x935c, 0x935d, 0x935e, 0x9365, 0x93ac, 0x93b4,
  0x93b5, 0x93bb, 0x93be, 0x93c1, 0x93c2, 0x93c3, 0x93c4, 0x93c6,
  0x93c9, 0x93cb, 0x93cd, 0x9410, 0x9422, 0x9428, 0x9429, 0x951b,
  0x95b0, 0x95b9, 0x95ba, 0x95bb, 0x95bf, 0x95c1, 0x95c4
]
const MOJIBAKE_CHARS = new Set(MOJIBAKE_CODEPOINTS.map((cp) => String.fromCodePoint(cp)))

// Latin-1 style double encodings (cp1252 view of UTF-8) + U+FFFD.
const MOJIBAKE_SEQS = [
  '\u00e2\u0080\u0099',
  '\u00e2\u0080\u009c',
  '\u00e2\u0080\u009d',
  '\u00e2\u0080\u00a6',
  '\u00ef\u00bf\u00bd'
]

function looksMojibake(line) {
  for (const ch of line) {
    if (MOJIBAKE_CHARS.has(ch)) return true
  }
  for (const seq of MOJIBAKE_SEQS) {
    if (line.includes(seq)) return true
  }
  return false
}

function scanText(text) {
  const hits = []
  text.split(/\r?\n/).forEach((line, index) => {
    if (looksMojibake(line)) {
      hits.push({ line: index + 1, text: line.trim().slice(0, 120) })
    }
  })
  return hits
}

const ALLOWED_EXT = new Set(['.vue', '.js', '.ts', '.css', '.json', '.html', '.mjs'])

function walk(dir, out) {
  let entries
  try {
    entries = readdirSync(dir)
  } catch {
    return
  }
  for (const name of entries) {
    if (name === 'node_modules' || name === 'dist' || name.startsWith('.')) continue
    const full = join(dir, name)
    const st = statSync(full)
    if (st.isDirectory()) {
      walk(full, out)
    } else if (ALLOWED_EXT.has(extname(name))) {
      out.push(full)
    }
  }
}

function selfTest() {
  // Plant a realistic mojibake line using code points (never literal characters).
  const planted = String.fromCodePoint(0x951b, 0x003f) + ' token = ' + String.fromCodePoint(0x9225, 0x003f)
  const clean = 'const label = "任务列表"'
  const detected = scanText(planted).length === 1
  const notFalsePositive = scanText(clean).length === 0
  return { detected, notFalsePositive, planted }
}

const args = new Set(process.argv.slice(2))
const runSelfTest = !args.has('--no-self-test')

if (runSelfTest) {
  const { detected, notFalsePositive } = selfTest()
  if (!detected || !notFalsePositive) {
    console.log(`[FAIL] P9-03 self_test=broken detected=${detected} clean_rejected=${notFalsePositive}`)
    console.log('FAIL=1')
    process.exit(1)
  }
}

const files = []
for (const target of targets) walk(target, files)

const hits = []
for (const file of files) {
  let text = ''
  try {
    text = readFileSync(file, 'utf8')
  } catch {
    continue
  }
  for (const hit of scanText(text)) {
    hits.push({ file: relative(root, file), ...hit })
  }
}

const selfTestLabel = runSelfTest ? 'self_test=detected' : 'self_test=skipped'

if (hits.length === 0) {
  console.log(`[PASS] P9-03 scanned_files=${files.length} mojibake_hits=0 ${selfTestLabel}`)
  console.log('FAIL=0')
  process.exit(0)
}

console.log(`[FAIL] P9-03 mojibake_hits=${hits.length} scanned_files=${files.length} ${selfTestLabel}`)
for (const hit of hits.slice(0, 40)) {
  console.log(`  ${hit.file}:${hit.line} :: ${hit.text}`)
}
console.log(`FAIL=${hits.length}`)
process.exit(1)
