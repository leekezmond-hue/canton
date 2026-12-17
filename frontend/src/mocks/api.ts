import type { ActionResult, DashboardApi, MockFixture, ProposalResult, ScenarioId } from '../types.ts'
import { applyAction, applyProposal, createScenario, dashboardFor } from './model.ts'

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

type SavedResponse =
  | { kind: 'action'; signature: string; result: ActionResult }
  | { kind: 'proposal'; signature: string; result: ProposalResult }
const duplicate = (): { ok: false; error: { status: 'FAILED'; errorCode: 'E_DUPLICATE_REQUEST'; message: string } } => ({
  ok: false, error: { status: 'FAILED', errorCode: 'E_DUPLICATE_REQUEST', message: 'This request ID was already used for a different action.' },
})

/** In-memory mock adapter. No fetch calls, tokens, database or ledger access. */
export function createMockApi(fixture: MockFixture, scenario: ScenarioId, options: { delayMs?: number; now?: () => string } = {}): DashboardApi {
  let state = createScenario(fixture, scenario)
  const delayMs = options.delayMs ?? 250
  const now = options.now ?? (() => new Date().toISOString())
  const responses = new Map<string, SavedResponse>()

  return {
    async load(bank, signal, tradeId) {
      await wait(delayMs, signal)
      return dashboardFor(state, bank, tradeId)
    },
    async act(command, signal) {
      await wait(delayMs, signal)
      const key = `${command.bank}:${command.requestId}`
      const signature = JSON.stringify([command.tradeId, command.action, command.reason ?? ''])
      const stored = responses.get(key)
      if (stored) {
        if (stored.kind !== 'action' || stored.signature !== signature) return duplicate()
        return stored.result.ok ? { ...structuredClone(stored.result), replayed: true } : structuredClone(stored.result)
      }
      const outcome = applyAction(state, command, now())
      state = outcome.state
      responses.set(key, { kind: 'action', signature, result: structuredClone(outcome.result) })
      return structuredClone(outcome.result)
    },
    async propose(command, signal) {
      await wait(delayMs, signal)
      const key = `${command.bank}:${command.requestId}`
      const { request } = command
      const signature = JSON.stringify([request.tradeId ?? null, request.buyer, request.bondHoldingId,
        request.bondLeg.instrument, request.bondLeg.issuer, request.bondLeg.quantity,
        request.cashLeg.instrument, request.cashLeg.issuer, request.cashLeg.amount])
      const stored = responses.get(key)
      if (stored) {
        if (stored.kind !== 'proposal' || stored.signature !== signature) return duplicate()
        return stored.result.ok ? { ...structuredClone(stored.result), replayed: true } : structuredClone(stored.result)
      }
      const outcome = applyProposal(state, command, now())
      state = outcome.state
      responses.set(key, { kind: 'proposal', signature, result: structuredClone(outcome.result) })
      return structuredClone(outcome.result)
    },
  }
}
