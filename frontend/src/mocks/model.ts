import { addAmounts, hasEnough, subtractAmounts } from '../lib/amounts.ts'
import type { ActionCommand, ActionResult, ApiError, AuditEvent, Bank, DashboardData, ErrorCode, Holding, MockFixture, MockState, ScenarioId } from '../types.ts'

function holding(state: MockState, bank: Bank, instrument: Holding['instrument']): Holding {
  const result = state.holdings[bank].find(item => item.instrument === instrument)
  if (!result) throw new Error(`Fixture is missing ${bank}'s ${instrument} holding.`)
  return result
}

function eventFor(state: MockState, command: ActionCommand, at: string, error?: ApiError): AuditEvent {
  const action = { approve: 'APPROVE', reject: 'REJECT', withdraw: 'WITHDRAW' } as const
  return {
    id: `mock-event-${state.auditEvents.length + 1}`,
    tradeId: command.tradeId,
    actor: command.bank,
    action: action[command.action],
    outcome: error?.errorCode ?? 'OK',
    at,
    detail: error ? { message: error.message } : command.action === 'reject' ? { reason: command.reason?.trim() || 'Trade terms not accepted' } : {},
  }
}

export function applyAction(source: MockState, command: ActionCommand, at: string): { state: MockState; result: ActionResult } {
  const draft = structuredClone(source)
  const trade = draft.trade
  const fail = (errorCode: ErrorCode, message: string) => {
    const error: ApiError = { status: 'FAILED', errorCode, message }
    draft.lastError = error
    draft.auditEvents.push(eventFor(draft, command, at, error))
    return { state: draft, result: { ok: false, error } as ActionResult }
  }

  if (command.tradeId !== trade.tradeId) return fail('E_TRADE_NOT_PENDING', 'This proposal is not available.')
  const permittedBank = command.action === 'withdraw' ? trade.seller : trade.buyer
  if (command.bank !== permittedBank) return fail('E_UNAUTHORIZED', 'The selected bank cannot perform this action.')
  if (trade.status !== 'PENDING_APPROVAL') return fail('E_TRADE_NOT_PENDING', 'This trade is already closed.')

  const sellerBond = holding(draft, trade.seller, 'MOCK-BOND')
  if (command.action === 'approve') {
    const buyerCash = holding(draft, trade.buyer, 'MOCK-CASH')
    if (!hasEnough(buyerCash.amount, trade.cashLeg.amount)) {
      return fail('E_INSUFFICIENT_FUNDS', `Bank B has ${buyerCash.amount} MOCK-CASH; this trade needs ${trade.cashLeg.amount}. No assets moved. The trade remains pending.`)
    }
    if (!hasEnough(sellerBond.amount, trade.bondLeg.quantity)) {
      return fail('E_LEDGER_ERROR', 'The sample seller does not have enough bonds. No assets moved.')
    }
    const buyerBond = holding(draft, trade.buyer, 'MOCK-BOND')
    const sellerCash = holding(draft, trade.seller, 'MOCK-CASH')
    // All four changes are calculated on a copy before the result becomes visible.
    sellerBond.amount = subtractAmounts(sellerBond.amount, trade.bondLeg.quantity)
    buyerBond.amount = addAmounts(buyerBond.amount, trade.bondLeg.quantity)
    buyerCash.amount = subtractAmounts(buyerCash.amount, trade.cashLeg.amount)
    sellerCash.amount = addAmounts(sellerCash.amount, trade.cashLeg.amount)
    sellerBond.locked = false
    trade.status = 'SETTLED'
    trade.settledAt = at
  } else {
    sellerBond.locked = false
    trade.status = command.action === 'reject' ? 'REJECTED' : 'WITHDRAWN'
  }
  draft.lastError = null
  draft.auditEvents.push(eventFor(draft, command, at))
  return { state: draft, result: { ok: true, tradeId: trade.tradeId, status: trade.status, replayed: false } }
}

export function createScenario(fixture: MockFixture, id: ScenarioId): MockState {
  const scenario = fixture.scenarios.find(item => item.id === id)
  if (!scenario) throw new Error(`Unknown demo scenario: ${id}`)
  const seed = structuredClone(fixture.seed)
  holding(seed, seed.trade.buyer, 'MOCK-CASH').amount = scenario.buyerStartingCash
  if (!scenario.initialAction) return seed
  return applyAction(seed, {
    bank: scenario.initialAction === 'withdraw' ? seed.trade.seller : seed.trade.buyer,
    tradeId: seed.trade.tradeId,
    action: scenario.initialAction,
    requestId: 'fixture-initial-action',
    reason: 'Trade terms not accepted',
  }, fixture.exampleActionTime).state
}

export function dashboardFor(state: MockState, bank: Bank): DashboardData {
  return structuredClone({
    bank,
    holdings: state.holdings[bank],
    trade: state.trade,
    auditEvents: state.auditEvents,
    feeEstimate: state.feeEstimate,
    lastError: state.lastError,
  })
}
