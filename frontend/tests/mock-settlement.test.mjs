import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { addAmounts, subtractAmounts, hasEnough, formatAmount } from '../src/lib/amounts.ts'
import { createScenario, applyAction, dashboardFor } from '../src/mocks/model.ts'
import { createMockApi } from '../src/mocks/api.ts'

const fixture = JSON.parse(await readFile(new URL('../src/mocks/data/settlement.json', import.meta.url), 'utf8'))
const at = '2026-12-14T01:00:00Z'
const command = (action, bank = 'BankB', extra = {}) => ({
  action, bank, tradeId: fixture.seed.trades[0].tradeId, requestId: 'test-request', ...extra,
})
const balance = (state, bank, instrument) => state.holdings[bank].find(item => item.instrument === instrument).amount
const reserved = state => state.holdings.BankA.find(item => item.instrument === 'MOCK-BOND').locked
const snapshot = state => [
  balance(state, 'BankA', 'MOCK-BOND'), balance(state, 'BankA', 'MOCK-CASH'),
  balance(state, 'BankB', 'MOCK-BOND'), balance(state, 'BankB', 'MOCK-CASH'),
]

test('JSON examples match the agreed balances, reservations and trade states', async t => {
  const cases = [
    ['pending', 'PENDING_APPROVAL', ['100', '0', '0', '500'], true],
    ['settled', 'SETTLED', ['0', '500', '100', '0'], false],
    ['rejected', 'REJECTED', ['100', '0', '0', '500'], false],
    ['insufficient', 'PENDING_APPROVAL', ['100', '0', '0', '400'], true],
    ['withdrawn', 'WITHDRAWN', ['100', '0', '0', '500'], false],
  ]
  for (const [id, status, balances, locked] of cases) {
    await t.test(id, () => {
      const state = createScenario(fixture, id)
      assert.equal(state.trades[0].status, status)
      assert.deepEqual(snapshot(state), balances)
      assert.equal(reserved(state), locked)
      assert.equal(state.lastError?.errorCode ?? null, id === 'insufficient' ? 'E_INSUFFICIENT_FUNDS' : null)
    })
  }
})

test('approval exchanges both assets and leaves the original state untouched', () => {
  const before = createScenario(fixture, 'pending')
  const unchanged = structuredClone(before)
  const { state, result } = applyAction(before, command('approve'), at)
  assert.equal(result.ok, true)
  assert.equal(state.trades[0].status, 'SETTLED')
  assert.equal(state.trades[0].settledAt, at)
  assert.deepEqual(snapshot(state), ['0', '500', '100', '0'])
  assert.equal(reserved(state), false)
  assert.equal(state.auditEvents.at(-1).outcome, 'OK')
  assert.deepEqual(before, unchanged)
})

test('insufficient funds records a failed attempt, without closing the trade or moving assets', () => {
  const before = createScenario(fixture, 'pending')
  before.holdings.BankB.find(item => item.instrument === 'MOCK-CASH').amount = '400'
  const { state, result } = applyAction(before, command('approve'), at)
  assert.equal(result.ok, false)
  assert.equal(result.error.status, 'FAILED')
  assert.equal(result.error.errorCode, 'E_INSUFFICIENT_FUNDS')
  assert.equal(state.trades[0].status, 'PENDING_APPROVAL')
  assert.equal(state.trades[0].settledAt, null)
  assert.deepEqual(state.holdings, before.holdings)
  assert.equal(reserved(state), true)
  assert.equal(state.auditEvents.at(-1).outcome, 'E_INSUFFICIENT_FUNDS')
})

test('rejecting or withdrawing after a failed attempt unlocks bonds and preserves 400 cash', async t => {
  for (const action of ['reject', 'withdraw']) {
    await t.test(action, () => {
      const before = createScenario(fixture, 'insufficient')
      const { state, result } = applyAction(before, command(action, action === 'withdraw' ? 'BankA' : 'BankB', { reason: '  Price too high  ' }), at)
      assert.equal(result.ok, true)
      assert.equal(state.trades[0].status, action === 'reject' ? 'REJECTED' : 'WITHDRAWN')
      assert.deepEqual(snapshot(state), ['100', '0', '0', '400'])
      assert.equal(reserved(state), false)
      assert.equal(state.lastError, null)
      assert.equal(state.auditEvents.at(-2).outcome, 'E_INSUFFICIENT_FUNDS')
      if (action === 'reject') assert.equal(state.auditEvents.at(-1).detail.reason, 'Price too high')
    })
  }
})

test('the mock adapter rejects the wrong bank for each action', () => {
  for (const [action, bank] of [['approve', 'BankA'], ['reject', 'BankA'], ['withdraw', 'BankB']]) {
    const before = createScenario(fixture, 'pending')
    const { state, result } = applyAction(before, command(action, bank), at)
    assert.equal(result.ok, false)
    assert.equal(result.error.errorCode, 'E_UNAUTHORIZED')
    assert.deepEqual(state.holdings, before.holdings)
    assert.deepEqual(state.trades[0], before.trades[0])
  }
})

test('closed trades cannot be settled, rejected or withdrawn a second time', () => {
  for (const id of ['settled', 'rejected', 'withdrawn']) {
    for (const action of ['approve', 'reject', 'withdraw']) {
      const before = createScenario(fixture, id)
      const { state, result } = applyAction(before, command(action, action === 'withdraw' ? 'BankA' : 'BankB'), at)
      assert.equal(result.ok, false)
      assert.equal(result.error.errorCode, 'E_TRADE_NOT_PENDING')
      assert.deepEqual(state.holdings, before.holdings)
      assert.deepEqual(state.trades[0], before.trades[0])
    }
  }
})

test('each bank view returns only its own holdings, with no mutable state references', () => {
  const state = createScenario(fixture, 'pending')
  for (const bank of ['BankA', 'BankB']) {
    const view = dashboardFor(state, bank)
    assert.equal(view.bank, bank)
    assert.deepEqual(view.holdings, state.holdings[bank])
    assert.equal(Array.isArray(view.holdings), true)
    view.holdings[0].amount = '999'
    view.trade.status = 'SETTLED'
    view.auditEvents.length = 0
    assert.equal(state.trades[0].status, 'PENDING_APPROVAL')
    assert.equal(state.auditEvents.length, 2)
    assert.notEqual(state.holdings[bank][0].amount, '999')
  }
})

test('decimal balances stay exact, including fractional settlement amounts', () => {
  assert.equal(addAmounts('0.1', '0.2'), '0.3')
  assert.equal(subtractAmounts('0.3', '0.2'), '0.1')
  assert.equal(hasEnough('0.0000000001', '0.0000000002'), false)
  assert.equal(formatAmount('123456.7800000000'), '123,456.78')
  assert.throws(() => subtractAmounts('0.1', '0.2'))
  assert.throws(() => addAmounts('1e3', '1'))
  const source = createScenario(fixture, 'pending')
  source.trades[0].bondLeg.quantity = '0.1'
  source.trades[0].cashLeg.amount = '0.2'
  source.holdings.BankA[0].amount = '0.1'
  source.holdings.BankB[1].amount = '0.3'
  const { state } = applyAction(source, command('approve'), at)
  assert.deepEqual(snapshot(state), ['0', '0.2', '0.1', '0.1'])
})

test('missing seller funds cannot cause a partial exchange', () => {
  const source = createScenario(fixture, 'pending')
  source.holdings.BankA[0].amount = '99'
  const { state, result } = applyAction(source, command('approve'), at)
  assert.equal(result.ok, false)
  assert.equal(result.error.errorCode, 'E_LEDGER_ERROR')
  assert.deepEqual(state.holdings, source.holdings)
  assert.equal(state.trades[0].status, 'PENDING_APPROVAL')
})

test('concurrent retries with one request ID settle once and replay the original result', async () => {
  const api = createMockApi(fixture, 'pending', { delayMs: 0, now: () => at })
  const [first, second] = await Promise.all([api.act(command('approve')), api.act(command('approve'))])
  assert.equal(first.ok, true)
  assert.equal(second.ok, true)
  assert.equal(first.replayed, false)
  assert.equal(second.replayed, true)
  const view = await api.load('BankB')
  assert.equal(view.trade.status, 'SETTLED')
  assert.deepEqual(view.holdings.map(item => item.amount), ['100', '0'])
  assert.equal(view.auditEvents.filter(item => item.action === 'APPROVE').length, 1)
  const conflict = await api.act(command('reject'))
  assert.equal(conflict.ok, false)
  assert.equal(conflict.error.errorCode, 'E_DUPLICATE_REQUEST')
  assert.deepEqual(await api.load('BankB'), view)
})

test('replaying a failed request does not add duplicate audit entries', async () => {
  const api = createMockApi(fixture, 'insufficient', { delayMs: 0, now: () => at })
  const first = await api.act(command('approve'))
  const view = await api.load('BankB')
  assert.equal(first.ok, false)
  assert.deepEqual(await api.act(command('approve')), first)
  assert.deepEqual(await api.load('BankB'), view)
})

test('aborting a mock request before execution prevents the action and cancels reads', async () => {
  const api = createMockApi(fixture, 'pending', { delayMs: 5 })
  const controller = new AbortController()
  const action = api.act(command('approve'), controller.signal)
  controller.abort()
  await assert.rejects(action, { name: 'AbortError' })
  await assert.rejects(api.load('BankA', controller.signal), { name: 'AbortError' })
  const view = await api.load('BankB')
  assert.equal(view.trade.status, 'PENDING_APPROVAL')
  assert.equal(view.auditEvents.length, 2)
  assert.deepEqual(view.holdings.map(item => item.amount), ['0', '500'])
})

test('new mock sessions reset state without mutating the shared JSON fixture', async () => {
  const original = structuredClone(fixture)
  const first = createMockApi(fixture, 'pending', { delayMs: 0 })
  await first.act(command('approve'))
  const next = createMockApi(fixture, 'pending', { delayMs: 0 })
  assert.equal((await next.load('BankB')).trade.status, 'PENDING_APPROVAL')
  assert.deepEqual(fixture, original)
})
