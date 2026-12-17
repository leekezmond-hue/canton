import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { validateProposal } from '../src/lib/proposal.ts'
import { formatAmount, pricePerUnit } from '../src/lib/amounts.ts'
import { errorLabels } from '../src/lib/errors.ts'
import { applyAction, applyProposal, createScenario, dashboardFor } from '../src/mocks/model.ts'
import { createMockApi } from '../src/mocks/api.ts'

const fixture = JSON.parse(await readFile(new URL('../src/mocks/data/settlement.json', import.meta.url), 'utf8'))
const at = '2026-12-17T04:00:00Z'
const fields = { buyer: 'BankB', bondHoldingId: 'mock-bond-a', cashAmount: '500' }
const ready = () => createScenario(fixture, 'ready')
const command = (state = ready(), changes = {}) => {
  const validation = validateProposal(fields, 'BankA', state.holdings.BankA)
  assert.equal(validation.ok, true)
  return { bank: 'BankA', requestId: 'proposal-1', request: validation.request, ...changes }
}
const action = (tradeId, name = 'approve') => ({ bank: 'BankB', tradeId, action: name, requestId: 'decision-1' })
const balances = state => Object.values(state.holdings).flat().map(({ owner, instrument, amount }) => [owner, instrument, amount])

test('ready example has owned, unlocked holdings and no fabricated proposal or history', () => {
  const state = ready()
  assert.equal(fixture.defaultScenario, 'ready')
  assert.equal(fixture.defaultBank, 'BankA')
  assert.deepEqual(state.trades, [])
  assert.deepEqual(state.auditEvents, [])
  assert.deepEqual(state.bondReservations, {})
  for (const bank of ['BankA', 'BankB']) {
    assert.equal(dashboardFor(state, bank).trade, null)
    assert.ok(state.holdings[bank].every(holding => holding.owner === bank && !holding.locked))
  }
})

test('form builds nested string-valued legs and gets seller from the selected bank', () => {
  const result = validateProposal({ ...fields, cashAmount: ' 000500.2500 ' }, 'BankA', ready().holdings.BankA)
  assert.equal(result.ok, true)
  assert.deepEqual(result.request, {
    buyer: 'BankB', bondHoldingId: 'mock-bond-a',
    bondLeg: { instrument: 'MOCK-BOND', issuer: 'BondIssuer', quantity: '100' },
    cashLeg: { instrument: 'MOCK-CASH', issuer: 'CashIssuer', amount: '500.25' },
  })
  assert.equal('seller' in result.request, false)
  assert.equal('tradeId' in result.request, false)
})

test('form rejects nonpositive, malformed and overprecision payment without changing holdings', () => {
  const state = ready()
  const before = structuredClone(state)
  for (const cashAmount of ['', ' ', '0', '0.0000000000', '-1', '1e3', '1,000', 'NaN', 'Infinity', '.5', '1.', '1.12345678901', '1000000000000000000']) {
    const result = validateProposal({ ...fields, cashAmount }, 'BankA', state.holdings.BankA)
    assert.equal(result.ok, false, cashAmount)
    assert.ok(result.fields.cashAmount, cashAmount)
  }
  for (const cashAmount of ['0.0000000001', '999999999999999999.9999999999']) {
    assert.equal(validateProposal({ ...fields, cashAmount }, 'BankA', state.holdings.BankA).ok, true)
  }
  assert.deepEqual(state, before)
})

test('missing or foreign holdings and a reserved holding produce the two supported asset errors', () => {
  const state = ready()
  assert.equal(validateProposal({ ...fields, bondHoldingId: 'missing' }, 'BankA', state.holdings.BankA).error.errorCode, 'E_WRONG_ASSET')
  state.holdings.BankA[0].owner = 'BankB'
  assert.equal(validateProposal(fields, 'BankA', state.holdings.BankA).error.errorCode, 'E_WRONG_ASSET')
  assert.equal(dashboardFor(state, 'BankA').holdings.some(item => item.contractId === fields.bondHoldingId), false)
  state.holdings.BankA[0].owner = 'BankA'
  state.holdings.BankA[0].locked = true
  assert.equal(validateProposal(fields, 'BankA', state.holdings.BankA).error.errorCode, 'E_ASSET_LOCKED')
  assert.ok(errorLabels.E_WRONG_ASSET)
  assert.ok(errorLabels.E_ASSET_LOCKED)
})

test('a valid proposal reserves bonds without transferring them and is visible to the buyer', () => {
  const before = ready()
  const unchanged = structuredClone(before)
  const { state, result } = applyProposal(before, command(before), at)
  assert.equal(result.ok, true)
  assert.equal(result.trade.seller, 'BankA')
  assert.equal(result.trade.status, 'PENDING_APPROVAL')
  assert.equal(result.trade.unitPrice, '5')
  assert.equal(result.trade.createdAt, at)
  assert.equal(result.trade.settledAt, null)
  assert.equal(state.bondReservations[result.trade.tradeId], 'mock-bond-a')
  assert.equal(state.holdings.BankA[0].locked, true)
  assert.deepEqual(balances(state), balances(before))
  assert.deepEqual(dashboardFor(state, 'BankB').trade, result.trade)
  assert.equal(state.auditEvents.length, 1)
  assert.equal(state.auditEvents[0].action, 'PROPOSE')
  result.trade.status = 'REJECTED'
  assert.equal(state.trades[0].status, 'PENDING_APPROVAL')
  assert.deepEqual(before, unchanged)
})

test('newly created proposal settles through the existing buyer action with exact decimals', () => {
  const source = ready()
  source.holdings.BankA[0].amount = '0.1'
  source.holdings.BankB[1].amount = '0.3'
  const validation = validateProposal({ ...fields, cashAmount: '0.2' }, 'BankA', source.holdings.BankA)
  const created = applyProposal(source, command(source, { request: validation.request }), at)
  const settled = applyAction(created.state, action(created.result.trade.tradeId), at)
  assert.equal(settled.result.ok, true)
  assert.deepEqual(balances(settled.state).map(item => item[2]), ['0', '0.2', '0.1', '0.1'])
  assert.equal(settled.state.trades[0].status, 'SETTLED')
  assert.deepEqual(settled.state.bondReservations, {})
})

test('insufficient cash does not prevent proposing; failed approval preserves reservation and holdings', () => {
  const source = ready()
  source.holdings.BankB[1].amount = '400'
  const created = applyProposal(source, command(source), at)
  assert.equal(created.result.ok, true)
  const failed = applyAction(created.state, action(created.result.trade.tradeId), at)
  assert.equal(failed.result.error.errorCode, 'E_INSUFFICIENT_FUNDS')
  assert.deepEqual(failed.state.holdings, created.state.holdings)
  assert.deepEqual(failed.state.bondReservations, created.state.bondReservations)
  assert.equal(failed.state.trades[0].status, 'PENDING_APPROVAL')
  const rejected = applyAction(failed.state, action(created.result.trade.tradeId, 'reject'), at)
  assert.equal(rejected.result.ok, true)
  assert.equal(rejected.state.holdings.BankA[0].locked, false)
  assert.equal(rejected.state.holdings.BankB[1].amount, '400')
})

test('proposal validation refuses a self-trade, wrong holding, partial quantity or wrong issuer atomically', () => {
  const state = ready()
  const original = structuredClone(state)
  const cases = [
    ['E_UNAUTHORIZED', request => { request.buyer = 'BankA' }],
    ['E_WRONG_ASSET', request => { request.bondHoldingId = 'mock-cash-a' }],
    ['E_WRONG_ASSET', request => { request.bondLeg.quantity = '50' }],
    ['E_WRONG_ASSET', request => { request.bondLeg.issuer = 'OtherIssuer' }],
    ['E_WRONG_ASSET', request => { request.bondLeg.instrument = 'MOCK-CASH' }],
    ['E_WRONG_ASSET', request => { request.cashLeg.issuer = 'OtherIssuer' }],
  ]
  for (const [code, change] of cases) {
    const input = command(state)
    change(input.request)
    const outcome = applyProposal(state, input, at)
    assert.equal(outcome.result.ok, false)
    assert.equal(outcome.result.error.errorCode, code)
    assert.deepEqual(outcome.state, original)
  }
  assert.ok(validateProposal({ ...fields, buyer: 'BankA' }, 'BankA', state.holdings.BankA).fields.buyer)
})

test('a stale second proposal cannot reserve the same holding twice (current API E_WRONG_ASSET)', () => {
  const source = ready()
  const input = command(source)
  const first = applyProposal(source, input, at)
  const second = applyProposal(first.state, { ...input, requestId: 'proposal-2' }, at)
  assert.equal(second.result.error.errorCode, 'E_WRONG_ASSET')
  assert.deepEqual(second.state, first.state)
})

test('selected holding is reserved and settled; other holdings and completed proposal history survive', () => {
  const source = ready()
  source.holdings.BankA.push({ ...source.holdings.BankA[0], contractId: 'second-bond', amount: '10' })
  const request = validateProposal({ ...fields, bondHoldingId: 'second-bond', cashAmount: '50' }, 'BankA', source.holdings.BankA).request
  const first = applyProposal(source, command(source, { request }), at)
  assert.equal(first.state.holdings.BankA[0].locked, false)
  assert.equal(first.state.holdings.BankA[2].locked, true)
  const settled = applyAction(first.state, action(first.result.trade.tradeId), at)
  assert.equal(settled.state.holdings.BankA[0].amount, '100')
  assert.equal(settled.state.holdings.BankA[2].amount, '0')
  const next = applyProposal(settled.state, command(settled.state, { requestId: 'proposal-2' }), at)
  assert.equal(next.result.ok, true)
  assert.deepEqual(next.state.trades.map(trade => trade.status), ['SETTLED', 'PENDING_APPROVAL'])
  assert.equal(next.state.auditEvents.length, 3)
  assert.equal(dashboardFor(next.state, 'BankB').trade.tradeId, next.result.trade.tradeId)
})

test('proposal IDs cannot be reused for an existing trade even after rejection', () => {
  const source = ready()
  const input = command(source)
  input.request.tradeId = 'USER-TRADE-1'
  const first = applyProposal(source, input, at)
  const rejected = applyAction(first.state, action('USER-TRADE-1', 'reject'), at)
  const next = applyProposal(rejected.state, { ...input, requestId: 'proposal-2' }, at)
  assert.equal(next.result.error.errorCode, 'E_DUPLICATE_REQUEST')
  assert.deepEqual(next.state, rejected.state)
})

test('concurrent proposal retries create once; changed payload or action with same key conflicts', async () => {
  const api = createMockApi(fixture, 'ready', { delayMs: 0, now: () => at })
  const input = command()
  const [first, retry] = await Promise.all([api.propose(input), api.propose(input)])
  assert.equal(first.ok, true)
  assert.equal(first.replayed, false)
  assert.equal(retry.replayed, true)
  assert.equal(retry.trade.tradeId, first.trade.tradeId)
  const view = await api.load('BankA')
  assert.equal(view.auditEvents.length, 1)
  const changed = structuredClone(input)
  changed.request.cashLeg.amount = '600'
  assert.equal((await api.propose(changed)).error.errorCode, 'E_DUPLICATE_REQUEST')
  assert.equal((await api.act({ ...action(first.trade.tradeId, 'withdraw'), bank: 'BankA', requestId: input.requestId })).error.errorCode, 'E_DUPLICATE_REQUEST')
  assert.deepEqual(await api.load('BankA'), view)
  const approved = await api.act({ ...action(first.trade.tradeId), requestId: input.requestId })
  assert.equal(approved.ok, true, 'keys are scoped to the selected bank')
  assert.equal((await api.load('BankB')).trade.status, 'SETTLED')
})

test('aborted proposal leaves no trade, reservation or history and retry may succeed', async () => {
  const api = createMockApi(fixture, 'ready', { delayMs: 5 })
  const controller = new AbortController()
  const input = command()
  const pending = api.propose(input, controller.signal)
  controller.abort()
  await assert.rejects(pending, { name: 'AbortError' })
  const view = await api.load('BankA')
  assert.equal(view.trade, null)
  assert.equal(view.holdings[0].locked, false)
  assert.deepEqual(view.auditEvents, [])
  assert.equal((await api.propose(input)).ok, true)
})

test('price preview labels rounding and can display a price larger than a holding input', () => {
  assert.deepEqual(pricePerUnit('500', '100'), { amount: '5', approximate: false })
  assert.deepEqual(pricePerUnit('1', '3'), { amount: '0.3333333333', approximate: true })
  assert.deepEqual(pricePerUnit('2', '3'), { amount: '0.6666666667', approximate: true })
  const largest = pricePerUnit('999999999999999999.9999999999', '0.0000000001')
  assert.equal(largest.amount, '9999999999999999999999999999')
  assert.equal(formatAmount(largest.amount), '9,999,999,999,999,999,999,999,999,999')
})
