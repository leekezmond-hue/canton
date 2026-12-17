import type { ActionFeedback, DecisionRequest, TradeAction } from '../types.ts'

/** Pins retries to one trade/action/body until the response is known. */
export function createDecisionRequest(tradeId: string, action: TradeAction, makeId: () => string = () => crypto.randomUUID()) {
  let current: DecisionRequest | null = null
  return {
    get(reason?: string): DecisionRequest {
      const nextReason = action === 'reject' ? reason?.trim() || undefined : undefined
      // An uncertain response must be resolved before changing its body.
      if (current) return { ...current }
      current = { tradeId, action, requestId: makeId(), ...(nextReason ? { reason: nextReason } : {}) }
      return { ...current }
    },
    finish(result: ActionFeedback) {
      if (!result.retrySameRequest) current = null
    },
  }
}
