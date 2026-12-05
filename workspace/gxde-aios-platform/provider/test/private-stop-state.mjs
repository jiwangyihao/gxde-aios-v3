import { mkdtempSync, rmSync } from 'node:fs'
import { join } from 'node:path'

// Called only after the test has checked its private graphical environment.
export function isolateStopState(t) {
  const previous = process.env.XDG_STATE_HOME
  const state = mkdtempSync(join(process.env.HOME, 'stop-state-'))
  process.env.XDG_STATE_HOME = state
  t.after(() => {
    if (previous === undefined) delete process.env.XDG_STATE_HOME
    else process.env.XDG_STATE_HOME = previous
    rmSync(state, { recursive: true, force: true })
  })
}
