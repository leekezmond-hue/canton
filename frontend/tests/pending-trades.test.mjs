import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createMockApi } from '../src/mocks/api.ts'
import { applyAction, createScenario, dashboardFor } from '../src/mocks/model.ts'
import { pendingFor, canAct } from '../src/lib/trades.ts'
import { createDecisionRequest } from '../src/lib/decision.ts'
import { validateProposal } from '../src/lib/proposal.ts'

const fixture = JSON.parse(await readFile(new URL('../src/mocks/data/settlement.json', import.meta.url), 'utf8'))
const [older, newer] = fixture.pendingExamples.map(example => example.tradeId)
const now = () => '2026-12-17T09:05:00Z'
const apiFor = (scenario = 'multiple') => createMockApi(fixture, scenario, { delayMs: 0, now })
const action = (tradeId, name = 'approve', extra = {}) => ({ bank: 'BankB', tradeId, action: name, requestId: `${tradeId}-${name}`, ...extra })
const ids = view => view.pendingTrades.map(trade => trade.tradeId)

// The collection is read independently of the selected detail and its audit log.
test('pending collection includes only this bank’s open trades, newest first, without reordering state', () => {
  const state = createScenario(fixture, 'multiple')
  const other = { ...state.trades[0], tradeId: 'unrelated', seller: 'BankC', buyer: 'BankD' }
  const closed = { ...state.trades[0], tradeId: 'closed', status: 'SETTLED' }
  state.trades.push(other, closed)
  const before = structuredClone(state)
  for (const bank of ['BankA', 'BankB']) assert.deepEqual(pendingFor(state.trades, bank).map(trade => trade.tradeId), [newer, older])
  assert.deepEqual(state, before)
  const view = dashboardFor(state, 'BankA')
  view.pendingTrades[0].bondLeg.quantity = '999'
  assert.deepEqual(state, before, 'returned collection must not expose mutable model objects')
  assert.equal(dashboardFor(state, 'BankA', 'unrelated').trade, null)
})

test('two-proposal fixture reserves separate whole holdings totalling 100 bonds', () => {
  const state = createScenario(fixture, 'multiple')
  assert.equal(state.trades.length, 2)
  assert.equal(state.auditEvents.length, 2)
  assert.deepEqual(state.holdings.BankA.filter(item => item.instrument === 'MOCK-BOND').map(item => item.amount), ['60', '40'])
  for (const trade of state.trades) {
    const holding = state.holdings.BankA.find(item => item.contractId === state.bondReservations[trade.tradeId])
    assert.equal(holding.owner, trade.seller)
    assert.equal(holding.locked, true)
    assert.equal(holding.amount, trade.bondLeg.quantity)
  }
})

test('each row opens its own detail and audit events; refresh preserves that selection', async () => {
  const api = apiFor()
  for (const id of [older, newer, older]) {
    const view = await api.load('BankB', undefined, id)
    assert.equal(view.trade.tradeId, id)
    assert.deepEqual(ids(view), [newer, older])
    assert.equal(view.auditEvents.length, 1)
    assert.ok(view.auditEvents.every(event => event.tradeId === id))
    assert.deepEqual(await api.load('BankB', undefined, id), view)
  }
  const missing = await api.load('BankB', undefined, 'missing')
  assert.equal(missing.trade, null)
  assert.deepEqual(missing.auditEvents, [])
  assert.deepEqual(ids(missing), [newer, older])
})

test('approval removes only the selected trade; rejecting the next unlocks only its remaining bonds', async () => {
  const api = apiFor()
  const selected = await api.load('BankB', undefined, older)
  assert.equal((await api.act(action(selected.trade.tradeId))).status, 'SETTLED')
  const settled = await api.load('BankB', undefined, older)
  assert.equal(settled.trade.status, 'SETTLED')
  assert.deepEqual(ids(settled), [newer])
  assert.deepEqual(settled.holdings.map(item => item.amount), ['60', '200'])
  assert.equal((await api.load('BankB', undefined, newer)).trade.status, 'PENDING_APPROVAL')
  const reason = '  Price too high  '
  assert.equal((await api.act(action(newer, 'reject', { reason }))).status, 'REJECTED')
  const rejected = await api.load('BankA', undefined, newer)
  assert.deepEqual(ids(rejected), [])
  assert.equal(rejected.auditEvents.at(-1).detail.reason, 'Price too high')
  assert.deepEqual(rejected.holdings.filter(item => item.instrument === 'MOCK-BOND').map(item => [item.amount, item.locked]), [['0', false], ['40', false]])
  assert.equal(rejected.holdings.find(item => item.instrument === 'MOCK-CASH').amount, '300')
  assert.deepEqual(await api.load('BankA', undefined, newer), rejected, 'refresh must not reset mock state')
})

test('both proposals can settle sequentially without losing the first trade', async () => {
  const api = apiFor()
  assert.equal((await api.act(action(newer))).ok, true)
  assert.equal((await api.act(action(older))).ok, true)
  const view = await api.load('BankB', undefined, newer)
  assert.deepEqual(ids(view), [])
  assert.deepEqual(view.holdings.map(item => item.amount), ['100', '0'])
  assert.equal(view.trade.status, 'SETTLED')
  assert.equal((await api.load('BankB', undefined, older)).trade.status, 'SETTLED')
})

test('failed approval keeps both trades pending and does not leak its error into another trade', () => {
  const source = createScenario(fixture, 'multiple')
  source.holdings.BankB.find(item => item.instrument === 'MOCK-CASH').amount = '150'
  const { state, result } = applyAction(source, action(newer), now())
  assert.equal(result.error.errorCode, 'E_INSUFFICIENT_FUNDS')
  assert.deepEqual(state.holdings, source.holdings)
  assert.deepEqual(state.bondReservations, source.bondReservations)
  assert.deepEqual(ids(dashboardFor(state, 'BankB', newer)), [newer, older])
  assert.equal(dashboardFor(state, 'BankB', newer).lastError.errorCode, 'E_INSUFFICIENT_FUNDS')
  assert.equal(dashboardFor(state, 'BankB', older).lastError, null)
  assert.equal(dashboardFor(state, 'BankB', older).auditEvents.length, 1)
})

test('only the buyer may approve/reject a pending trade, and no closed trade exposes an action', () => {
  const trade = createScenario(fixture, 'pending').trades[0]
  for (const name of ['approve', 'reject']) {
    assert.equal(canAct(trade, 'BankA', name), false)
    assert.equal(canAct(trade, 'BankB', name), true)
  }
  assert.equal(canAct(trade, 'BankA', 'withdraw'), true)
  assert.equal(canAct(trade, 'BankB', 'withdraw'), false)
  for (const status of ['SETTLED', 'REJECTED', 'WITHDRAWN']) {
    for (const name of ['approve', 'reject', 'withdraw']) {
      for (const bank of ['BankA', 'BankB']) assert.equal(canAct({ ...trade, status }, bank, name), false)
    }
  }
})

test('forged seller approval is refused without changing the pending collection or holdings', async () => {
  const api = apiFor()
  const before = await api.load('BankA', undefined, older)
  for (const name of ['approve', 'reject']) {
    const result = await api.act(action(older, name, { bank: 'BankA' }))
    assert.equal(result.error.errorCode, 'E_UNAUTHORIZED')
  }
  const after = await api.load('BankA', undefined, older)
  assert.deepEqual(after.pendingTrades, before.pendingTrades)
  assert.deepEqual(after.holdings, before.holdings)
})

test('a second decision cannot overwrite a completed decision or transfer assets twice', async () => {
  const api = apiFor()
  const [approved, rejected] = await Promise.all([api.act(action(older)), api.act(action(older, 'reject'))])
  assert.equal(approved.status, 'SETTLED')
  assert.equal(rejected.error.errorCode, 'E_TRADE_NOT_PENDING')
  const view = await api.load('BankB', undefined, older)
  assert.deepEqual(ids(view), [newer])
  assert.equal(view.trade.status, 'SETTLED')
  assert.deepEqual(view.holdings.map(item => item.amount), ['60', '200'])
})

test('request session pins trade, action and trimmed reason through an uncertain response', () => {
  let counter = 0
  const session = createDecisionRequest(older, 'reject', () => `key-${++counter}`)
  const first = session.get('  Terms not accepted  ')
  assert.deepEqual(first, { tradeId: older, action: 'reject', reason: 'Terms not accepted', requestId: 'key-1' })
  const uncertain = { ok: false, retrySameRequest: true, error: { status: 'FAILED', errorCode: 'E_LEDGER_ERROR', message: 'Connection lost' } }
  session.finish(uncertain)
  assert.deepEqual(session.get('Edited during retry'), first)
  first.tradeId = newer
  assert.equal(session.get().tradeId, older, 'returned objects cannot redirect the retained request')
  session.finish({ ok: true, tradeId: older, status: 'REJECTED', replayed: true })
  assert.equal(session.get().requestId, 'key-2')
})

test('lost confirmation retries the same request and produces one decision/audit event', async () => {
  const api = apiFor()
  const session = createDecisionRequest(older, 'approve', () => 'stable-key')
  const input = { ...session.get('ignored for approval'), bank: 'BankB' }
  assert.equal('reason' in input, false)
  const [first, concurrent] = await Promise.all([api.act(input), api.act({ ...session.get(), bank: 'BankB' })])
  assert.equal(first.replayed, false)
  assert.equal(concurrent.replayed, true)
  session.finish({ ok: false, retrySameRequest: true, error: { status: 'FAILED', errorCode: 'E_LEDGER_ERROR', message: 'Response lost' } })
  const retry = await api.act({ ...session.get(), bank: 'BankB' })
  assert.equal(retry.replayed, true)
  const view = await api.load('BankB', undefined, older)
  assert.equal(view.auditEvents.filter(event => event.action === 'APPROVE').length, 1)
  assert.deepEqual(view.holdings.map(item => item.amount), ['60', '200'])
})

test('a known failed approval allows a new attempt with a fresh key', () => {
  let counter = 0
  const session = createDecisionRequest(older, 'approve', () => `attempt-${++counter}`)
  assert.equal(session.get().requestId, 'attempt-1')
  session.finish({ ok: false, error: { status: 'FAILED', errorCode: 'E_INSUFFICIENT_FUNDS', message: 'Not enough cash' } })
  assert.equal(session.get().requestId, 'attempt-2')
})

test('aborting a selected-trade read or decision leaves the pending session unchanged', async () => {
  const api = createMockApi(fixture, 'multiple', { delayMs: 5, now })
  const before = await api.load('BankB', undefined, older)
  const controller = new AbortController()
  const requests = [api.load('BankB', controller.signal, newer), api.act(action(older), controller.signal)]
  controller.abort()
  for (const request of requests) await assert.rejects(request, { name: 'AbortError' })
  assert.deepEqual(await api.load('BankB', undefined, older), before)
})

test('a task #25 proposal appears in the pending list and disappears after a buyer decision', async () => {
  const api = apiFor('ready')
  const seller = await api.load('BankA')
  const validation = validateProposal({ buyer: 'BankB', bondHoldingId: 'mock-bond-a', cashAmount: '500' }, 'BankA', seller.holdings)
  const created = await api.propose({ bank: 'BankA', requestId: 'from-form', request: validation.request })
  const view = await api.load('BankB')
  assert.deepEqual(ids(view), [created.trade.tradeId])
  assert.equal((await api.act(action(created.trade.tradeId, 'reject'))).ok, true)
  assert.deepEqual(ids(await api.load('BankB')), [])
  assert.equal((await api.load('BankA')).holdings[0].locked, false)
})

test('empty and terminal examples have no pending rows while their confirmed detail remains readable', () => {
  for (const id of ['ready', 'settled', 'rejected', 'withdrawn']) {
    const view = dashboardFor(createScenario(fixture, id), 'BankB')
    assert.deepEqual(ids(view), [])
    if (id === 'ready') assert.equal(view.trade, null)
    else assert.equal(view.trade.status.toLowerCase(), id)
  }
})
