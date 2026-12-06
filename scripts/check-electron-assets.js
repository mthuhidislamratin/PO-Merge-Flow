const fs = require('node:fs')
const path = require('node:path')

const projectRoot = path.resolve(__dirname, '..')
const requiredAssets = [
  {
    label: 'Windows FastAPI backend sidecar',
    path: 'electron/binaries/po-mergeflow-backend.exe',
  },
  {
    label: 'Windows application icon',
    path: 'electron/assets/icon.ico',
  },
]

const missingAssets = requiredAssets.filter(({ path: relativePath }) =>
  !fs.existsSync(path.join(projectRoot, relativePath)),
)

if (missingAssets.length > 0) {
  for (const asset of missingAssets) {
    console.error(`Missing ${asset.label}: ${asset.path}`)
  }
  process.exitCode = 1
} else {
  console.log('Electron packaging assets are present.')
}
