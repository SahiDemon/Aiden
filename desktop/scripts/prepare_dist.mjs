import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const desktopDir = path.resolve(__dirname, '..')
const repoRoot = path.resolve(desktopDir, '..')
const dashboardBuild = path.join(repoRoot, 'dashboard', 'build')
const splashDir = path.join(desktopDir, 'splash')
const overlayDir = path.join(desktopDir, 'overlay')
const sharedDir = path.join(desktopDir, 'shared')
const distDir = path.join(desktopDir, 'dist')

if (!fs.existsSync(path.join(dashboardBuild, 'index.html'))) {
  console.error(`Dashboard build not found at ${dashboardBuild}. Run "npm run build" in dashboard/ first.`)
  process.exit(1)
}

fs.rmSync(distDir, { recursive: true, force: true })
fs.mkdirSync(distDir, { recursive: true })
fs.cpSync(dashboardBuild, distDir, { recursive: true })
fs.cpSync(splashDir, distDir, { recursive: true })
if (fs.existsSync(overlayDir)) {
  fs.cpSync(overlayDir, distDir, { recursive: true })
}

if (fs.existsSync(sharedDir)) {
  fs.cpSync(sharedDir, distDir, { recursive: true })
}

console.log(`Prepared desktop frontend bundle at ${distDir}`)
