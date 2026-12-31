import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { historyFor, pendingFor } from '../src/lib/trades.ts'
import { createMockApi } from '../src/mocks/api.ts'

const fixture = JSON.parse(await readFile(new URL('../src/mocks/data/settlement.json', import.meta.url), 'utf8'))
const base = fixture.seed.trades[0]
const closed = [
  { ...base, tradeId: 'Leg-A', status: 'SETTLED', createdAt: '2026-12-10T10:01:00Z', settledAt: '2026-12-15T11:01:00Z' },
  { ...base, tradeId: 'Leg-B', status: 'REJECTED', createdAt: '2026-12-12T10:01:00Z' },
  { ...base, tradeId: 'Order-C', status: 'WITHDRAWN', createdAt: '2026-12-12T19:01:00+09:00' },
]
const ids = rows => rows.map(row => row.tradeId)

test('history contains only this bank’s closed trades, newest proposals first, without mutating its input', () => {
  const other = { ...closed[0], tradeId: 'other', seller: 'BankC', buyer: 'BankD' }
  const trades = [closed[2], other, base, closed[0], closed[1]]
  const original = structuredClone(trades)
  for (const bank of ['BankA', 'BankB']) {
    assert.deepEqual(ids(historyFor(trades, bank)), ['Leg-B', 'Order-C', 'Leg-A'])
    assert.deepEqual(ids(pendingFor(trades, bank)), [base.tradeId])
  }
  assert.deepEqual(trades, original)
  assert.deepEqual(historyFor([], 'BankA'), [])
})

test('history combines partial case-insensitive ID searches with exact outcome filters', () => {
  assert.deepEqual(ids(historyFor(closed, 'BankB', 'ALL', '  LeG-  ')), ['Leg-B', 'Leg-A'])
  assert.deepEqual(ids(historyFor(closed, 'BankA', 'REJECTED', 'leg')), ['Leg-B'])
  assert.deepEqual(ids(historyFor(closed, 'BankA', 'WITHDRAWN', 'leg')), [])
  assert.deepEqual(historyFor(closed, 'BankB', 'WITHDRAWN'), [closed[2]])
  assert.deepEqual(historyFor(closed, 'BankA', 'SETTLED'), [closed[0]])
  assert.equal(historyFor(closed, 'BankA', 'ALL', '   ').length, 3)
})

test('a failed approval stays pending until the trade actually closes', async () => {
  const api = createMockApi(fixture, 'insufficient', { delayMs: 0 })
  const before = await api.load('BankB')
  const tradeId = before.trade.tradeId
  const decision = { tradeId, bank: 'BankB', requestId: 'approve', action: 'approve' }
  const refusal = await api.act(decision)
  assert.equal(refusal.error.errorCode, 'E_INSUFFICIENT_FUNDS')
  const pending = await api.load('BankB')
  assert.deepEqual(pending.holdings, before.holdings)
  assert.deepEqual(historyFor(pending.trades, 'BankB'), [])
  assert.deepEqual(ids(pending.pendingTrades), [tradeId])
  await api.act({ ...decision, action: 'reject', requestId: 'reject' })
  for (const bank of ['BankA', 'BankB']) {
    const after = await api.load(bank)
    assert.equal(after.pendingTrades.length, 0)
    assert.deepEqual(ids(historyFor(after.trades, bank, 'REJECTED')), [tradeId])
    assert.equal(after.trade.settledAt, null)
  }
})
