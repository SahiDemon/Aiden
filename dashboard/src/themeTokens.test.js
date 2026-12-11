import fs from 'fs'
import path from 'path'

// desktop/shared/theme.css is the source of truth for the colour tokens; index.css repeats them
// because the dashboard cannot import outside src/. This fails when the two drift apart.
const sharedPath = path.resolve(__dirname, '../../desktop/shared/theme.css')
const indexPath = path.resolve(__dirname, 'index.css')

function blocks(css) {
  const out = {}
  const re = /(:root[^{]*)\{([^}]*)\}/g
  let match
  while ((match = re.exec(css.replace(/\/\*[\s\S]*?\*\//g, '')))) {
    const selector = match[1].replace(/\s+/g, ' ').trim()
    const declarations = match[2].split(';').map(d => d.replace(/\s+/g, ' ').trim()).filter(d => d.startsWith('--'))
    out[selector] = (out[selector] || []).concat(declarations)
  }
  return out
}

const shared = blocks(fs.readFileSync(sharedPath, 'utf8'))
const dashboard = blocks(fs.readFileSync(indexPath, 'utf8'))

test('theme.css defines the Blue and Phoenix blocks, then the AMOLED surface last', () => {
  expect(Object.keys(shared)).toEqual([
    ':root, :root[data-theme="blue"]',
    ':root[data-theme="phoenix"]',
    ':root[data-surface="amoled"]',
  ])
})

test('the AMOLED surface never declares an accent, aura or status variable', () => {
  const forbidden = /^--(accent(?!-soft|-foreground)|aura|positive|danger|warning|on-accent|mark|primary|ring|destructive(?!-foreground))/
  const names = shared[':root[data-surface="amoled"]'].map(declaration => declaration.split(':')[0])
  expect(names.filter(name => forbidden.test(name))).toEqual([])
  for (const name of ['--app-bg', '--app-bg-rgb', '--nav-bg', '--panel-bg', '--capsule-top', '--emblem-tile-top', '--text-quiet', '--quiet-rgb']) {
    expect(names).toContain(name)
  }
  expect(shared[':root[data-surface="amoled"]']).toEqual(expect.arrayContaining(['--app-bg: #000000', '--nav-bg: #000000', '--panel-bg: #000000']))
})

test('the AMOLED block comes after both theme blocks in each stylesheet', () => {
  for (const file of [sharedPath, indexPath]) {
    const css = fs.readFileSync(file, 'utf8')
    const amoled = css.indexOf(':root[data-surface="amoled"]')
    expect(amoled).toBeGreaterThan(css.indexOf(':root[data-theme="phoenix"]'))
    expect(amoled).toBeGreaterThan(css.indexOf(':root[data-theme="blue"]'))
  }
})

test('Blue and Phoenix use the darker surfaces', () => {
  expect(shared[':root, :root[data-theme="blue"]']).toEqual(expect.arrayContaining(['--app-bg: #070b14', '--app-bg-rgb: 7, 11, 20', '--control-bg: #121c30', '--accent: #61a4ff']))
  expect(shared[':root[data-theme="phoenix"]']).toEqual(expect.arrayContaining(['--app-bg: #0d0807', '--app-bg-rgb: 13, 8, 7', '--control-bg: #1f1410', '--accent: #ff8a2a']))
})

test.each(Object.keys(shared))('index.css repeats every token of %s', (selector) => {
  expect(dashboard[selector]).toBeDefined()
  const missing = shared[selector].filter(declaration => !dashboard[selector].includes(declaration))
  expect(missing).toEqual([])
})

test('only Blue and Phoenix palettes exist in the dashboard', () => {
  const css = fs.readFileSync(indexPath, 'utf8')
  expect(css).not.toMatch(/data-theme="(studio|midnight|aiden-blue)"/)
})
