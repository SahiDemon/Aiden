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

test('theme.css defines the Blue and Phoenix blocks', () => {
  expect(Object.keys(shared)).toEqual([':root, :root[data-theme="blue"]', ':root[data-theme="phoenix"]'])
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
