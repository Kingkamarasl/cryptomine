import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

export default function globalSetup() {
  const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
  const backendDir = path.resolve(frontendDir, '..', 'backend')
  const python =
    process.env.BACKEND_PYTHON ??
    path.join(backendDir, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')

  // The dev database must match the current schema before the browser stack
  // starts; otherwise a newly added column turns list endpoints into 500s.
  execFileSync(python, ['manage.py', 'migrate', '--noinput'], {
    cwd: backendDir,
    stdio: 'inherit',
  })
  execFileSync(python, ['scripts/seed_e2e.py'], {
    cwd: backendDir,
    stdio: 'inherit',
  })
}
