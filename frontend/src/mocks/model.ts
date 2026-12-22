import { addAmounts, equalAmounts, hasEnough, isPositiveAmount, normalizeAmount, pricePerUnit, subtractAmounts } from '../lib/amounts.ts'
import { validateProposal } from '../lib/proposal.ts'
import { isTradeParty, pendingFor } from '../lib/trades.ts'
import type { ActionCommand, ActionResult, ApiError, AuditEvent, Bank, DashboardData, ErrorCode, Holding, MockFixture, MockState, ProposalCommand, ProposalResult, ScenarioId, Trade } from '../types.ts'

function owned(state: MockState, bank: Bank, instrument: Holding['instrument']): Holding[] {
  return state.holdings[bank].filter(item => item.owner === bank && item.instrument === instrument)
}

function receive(state: MockState, bank: Bank, instrument: Holding['instrument'], issuer: string, value: string, tradeId: string) {
  const holding = owned(state, bank, instrument).find(item => item.issuer === issuer && !item.locked)
  if (holding) holding.amount = addAmounts(holding.amount, value)
  else state.holdings[bank].push({ contractId: `mock-${tradeId}-${bank}-${instrument}`, instrument, issuer, owner: bank, amount: value, locked: false })
}

function eventFor(state: MockState, command: ActionCommand, at: string, error?: ApiError): AuditEvent {
  const action = { approve: 'APPROVE', reject: 'REJECT', withdraw: 'WITHDRAW' } as const
  return {
    id: `mock-event-${state.auditEvents.length + 1}`, tradeId: command.tradeId, actor: command.bank,
    action: action[command.action], outcome: error?.errorCode ?? 'OK', at,
    detail: error ? { message: error.message } : command.action === 'reject' ? { reason: command.reason?.trim() || 'Trade terms not accepted' } : {},
  }
}

export function applyAction(source: MockState, command: ActionCommand, at: string): { state: MockState; result: ActionResult } {
  const draft = structuredClone(source)
  const trade = draft.trades.find(item => item.tradeId === command.tradeId)
  const fail = (errorCode: ErrorCode, message: string) => {
    const error: ApiError = { status: 'FAILED', errorCode, message }
    draft.lastError = error
    draft.lastErrorTradeId = command.tradeId
    draft.auditEvents.push(eventFor(draft, command, at, error))
    return { state: draft, result: { ok: false, error } as ActionResult }
  }

  if (!trade) return fail('E_TRADE_NOT_PENDING', 'This proposal is not available.')
  const permittedBank = command.action === 'withdraw' ? trade.seller : trade.buyer
  if (command.bank !== permittedBank) return fail('E_UNAUTHORIZED', 'The selected bank cannot perform this action.')
  if (trade.status !== 'PENDING_APPROVAL') return fail('E_TRADE_NOT_PENDING', 'This trade is already closed.')

  const sellerBond = owned(draft, trade.seller, 'MOCK-BOND').find(item => item.contractId === draft.bondReservations[trade.tradeId])
  if (!sellerBond || sellerBond.issuer !== trade.bondLeg.issuer) return fail('E_WRONG_ASSET', 'The reserved bond holding is unavailable or belongs to a different issuer.')
  if (!sellerBond.locked) return fail('E_WRONG_ASSET', 'The bond holding is no longer reserved for this proposal.')

  if (command.action === 'approve') {
    const buyerCash = owned(draft, trade.buyer, 'MOCK-CASH').find(item => item.issuer === trade.cashLeg.issuer && !item.locked && hasEnough(item.amount, trade.cashLeg.amount))
    if (!buyerCash) return fail('E_INSUFFICIENT_FUNDS', `The buyer needs one cash holding with at least ${trade.cashLeg.amount} MOCK-CASH. No assets moved. The trade remains pending.`)
    if (!hasEnough(sellerBond.amount, trade.bondLeg.quantity)) return fail('E_LEDGER_ERROR', 'The sample seller does not have enough bonds. No assets moved.')
    // Calculate both legs on a copy; the adapter publishes the result together.
    sellerBond.amount = subtractAmounts(sellerBond.amount, trade.bondLeg.quantity)
    buyerCash.amount = subtractAmounts(buyerCash.amount, trade.cashLeg.amount)
    receive(draft, trade.buyer, 'MOCK-BOND', trade.bondLeg.issuer, trade.bondLeg.quantity, trade.tradeId)
    receive(draft, trade.seller, 'MOCK-CASH', trade.cashLeg.issuer, trade.cashLeg.amount, trade.tradeId)
    trade.status = 'SETTLED'
    trade.settledAt = at
  } else {
    trade.status = command.action === 'reject' ? 'REJECTED' : 'WITHDRAWN'
  }
  sellerBond.locked = false
  delete draft.bondReservations[trade.tradeId]
  draft.lastError = null
  draft.lastErrorTradeId = null
  draft.auditEvents.push(eventFor(draft, command, at))
  return { state: draft, result: { ok: true, tradeId: trade.tradeId, status: trade.status, replayed: false } }
}

export function applyProposal(source: MockState, command: ProposalCommand, at: string): { state: MockState; result: ProposalResult } {
  const { request, bank } = command
  // A refused proposal must not change the displayed trade, history or balances.
  const fail = (errorCode: ErrorCode, message: string): { state: MockState; result: ProposalResult } => ({
    state: source, result: { ok: false, error: { status: 'FAILED', errorCode, message } },
  })
  if ((request.buyer !== 'BankA' && request.buyer !== 'BankB') || request.buyer === bank) return fail('E_UNAUTHORIZED', 'Seller and buyer must be different banks.')
  const validation = validateProposal({ buyer: request.buyer, bondHoldingId: request.bondHoldingId, cashAmount: request.cashLeg.amount }, bank, source.holdings[bank])
  if (!validation.ok) {
    // main's API skips locked holdings and returns E_WRONG_ASSET; the form can
    // explain a locked selection more specifically as E_ASSET_LOCKED beforehand.
    return fail('E_WRONG_ASSET', validation.error?.message ?? 'Enter valid proposal terms.')
  }
  const bond = source.holdings[bank].find(item => item.contractId === request.bondHoldingId && item.owner === bank)
  if (!bond || request.bondLeg.instrument !== 'MOCK-BOND' || request.cashLeg.instrument !== 'MOCK-CASH' ||
      request.bondLeg.issuer !== bond.issuer || !isPositiveAmount(request.bondLeg.quantity) || !equalAmounts(request.bondLeg.quantity, bond.amount)) {
    return fail('E_WRONG_ASSET', 'The proposal must use the full quantity and issuer of the selected bond holding.')
  }
  if (request.cashLeg.issuer !== 'CashIssuer') return fail('E_WRONG_ASSET', 'Choose CashIssuer for this mock demo.')
  const tradeId = request.tradeId?.trim() || `MOCK-${command.requestId}`
  if (source.trades.some(item => item.tradeId === tradeId)) return fail('E_DUPLICATE_REQUEST', 'That trade ID is already in use. Create a new proposal with a new ID.')

  const draft = structuredClone(source)
  const quantity = normalizeAmount(request.bondLeg.quantity)
  const cashAmount = normalizeAmount(request.cashLeg.amount)
  const trade: Trade = {
    tradeId, seller: bank, buyer: request.buyer,
    bondLeg: { ...request.bondLeg, quantity }, cashLeg: { ...request.cashLeg, amount: cashAmount },
    unitPrice: pricePerUnit(cashAmount, quantity).amount,
    status: 'PENDING_APPROVAL', proposalId: `mock-proposal-${command.requestId}`, createdAt: at, settledAt: null,
  }
  draft.holdings[bank].find(item => item.contractId === bond.contractId && item.owner === bank)!.locked = true
  draft.bondReservations[tradeId] = bond.contractId
  draft.trades.push(trade)
  draft.selectedTradeId = tradeId
  draft.lastError = null
  draft.lastErrorTradeId = null
  draft.auditEvents.push({ id: `mock-event-${draft.auditEvents.length + 1}`, tradeId, actor: bank, action: 'PROPOSE', outcome: 'OK', at, detail: {} })
  return { state: draft, result: { ok: true, trade: structuredClone(trade), replayed: false } }
}

export function createScenario(fixture: MockFixture, id: ScenarioId): MockState {
  const scenario = fixture.scenarios.find(item => item.id === id)
  if (!scenario) throw new Error(`Unknown demo scenario: ${id}`)
  const seed = structuredClone(fixture.seed)
  const trade = seed.trades[0]
  if (!trade) throw new Error('The example fixture needs a seed trade.')
  const cash = owned(seed, trade.buyer, 'MOCK-CASH')[0]
  if (!cash) throw new Error('The example fixture needs a buyer cash holding.')
  cash.amount = scenario.buyerStartingCash
  if (id === 'ready' || id === 'multiple') {
    seed.trades = []
    seed.selectedTradeId = null
    seed.bondReservations = {}
    seed.auditEvents = []
    seed.lastError = null
    seed.lastErrorTradeId = null
    for (const holding of seed.holdings[trade.seller]) holding.locked = false
    if (id === 'ready') return seed
    // Separate sample: two existing whole holdings, totalling the same 100 bonds.
    seed.holdings[trade.seller] = seed.holdings[trade.seller].filter(holding => holding.instrument !== 'MOCK-BOND')
    for (const example of fixture.pendingExamples) {
      seed.holdings[trade.seller].push({ contractId: example.bondHoldingId, instrument: 'MOCK-BOND', issuer: trade.bondLeg.issuer, owner: trade.seller, amount: example.quantity, locked: false })
    }
    return fixture.pendingExamples.reduce((state, example) => {
      const outcome = applyProposal(state, {
        bank: trade.seller, requestId: `fixture-${example.tradeId}`,
        request: { tradeId: example.tradeId, buyer: trade.buyer, bondHoldingId: example.bondHoldingId,
          bondLeg: { ...trade.bondLeg, quantity: example.quantity }, cashLeg: { ...trade.cashLeg, amount: example.cashAmount } },
      }, example.createdAt)
      if (!outcome.result.ok) throw new Error(`Invalid pending-trades fixture: ${outcome.result.error.message}`)
      return outcome.state
    }, seed)
  }
  if (!scenario.initialAction) return seed
  return applyAction(seed, {
    bank: scenario.initialAction === 'withdraw' ? trade.seller : trade.buyer,
    tradeId: trade.tradeId, action: scenario.initialAction, requestId: 'fixture-initial-action', reason: 'Trade terms not accepted',
  }, fixture.exampleActionTime).state
}

export function dashboardFor(state: MockState, bank: Bank, tradeId: string | null = state.selectedTradeId): DashboardData {
  const trade = state.trades.find(item => item.tradeId === tradeId && isTradeParty(item, bank)) ?? null
  return structuredClone({
    bank, holdings: state.holdings[bank].filter(item => item.owner === bank), trade,
    trades: state.trades.filter(item => isTradeParty(item, bank)),
    pendingTrades: pendingFor(state.trades, bank),
    auditEvents: state.auditEvents.filter(item => item.tradeId === trade?.tradeId),
    feeEstimate: state.feeEstimate, lastError: state.lastErrorTradeId === trade?.tradeId ? state.lastError : null,
  })
}
