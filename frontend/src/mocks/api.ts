import type { ActionCommand, ActionResult, DashboardApi, MockFixture, ScenarioId } from '../types.ts'
import { applyAction, createScenario, dashboardFor } from './model.ts'

function wait(milliseconds: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) { reject(new DOMException('Request cancelled', 'AbortError')); return }
    const abort = () => {
      clearTimeout(timer)
      signal?.removeEventListener('abort', abort)
      reject(new DOMException('Request cancelled', 'AbortError'))
    }
    const timer = setTimeout(() => { signal?.removeEventListener('abort', abort); resolve() }, milliseconds)
    signal?.addEventListener('abort', abort, { once: true })
  })
}

/** In-memory mock adapter. No fetch calls, tokens, database or ledger access. */
export function createMockApi(fixture: MockFixture, scenario: ScenarioId, options: { delayMs?: number; now?: () => string } = {}): DashboardApi {
  let state = createScenario(fixture, scenario)
  const delayMs = options.delayMs ?? 250
  const now = options.now ?? (() => new Date().toISOString())
  const responses = new Map<string, { signature: string; result: ActionResult }>()

  return {
    async load(bank, signal) {
      await wait(delayMs, signal)
      return dashboardFor(state, bank)
    },
    async act(command: ActionCommand, signal) {
      await wait(delayMs, signal)
      const key = `${command.bank}:${command.requestId}`
      const signature = JSON.stringify([command.tradeId, command.action, command.reason ?? ''])
      const stored = responses.get(key)
      if (stored) {
        if (stored.signature !== signature) return { ok: false, error: { status: 'FAILED', errorCode: 'E_DUPLICATE_REQUEST', message: 'This request ID was already used for a different action.' } }
        return stored.result.ok ? { ...structuredClone(stored.result), replayed: true } : structuredClone(stored.result)
      }
      const outcome = applyAction(state, command, now())
      state = outcome.state
      responses.set(key, { signature, result: structuredClone(outcome.result) })
      return structuredClone(outcome.result)
    },
  }
}
