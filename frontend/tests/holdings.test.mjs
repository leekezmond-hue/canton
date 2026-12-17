import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { summarizeHoldings } from '../src/lib/holdings.ts'
import { formatAmount } from '../src/lib/amounts.ts'
import { validateProposal } from '../src/lib/proposal.ts'
import { createMockApi } from '../src/mocks/api.ts'

const fixture = JSON.parse(await readFile(new URL('../src/mocks/data/settlement.json', import.meta.url), 'utf8'))
const apiFor = (scenario = 'ready') => createMockApi(fixture, scenario, { delayMs: 0, now: () => '2026-12-17T09:05:00Z' })
const holding = (contractId, amount, extra = {}) => ({ contractId, amount, instrument: 'MOCK-BOND', issuer: 'BondIssuer', owner: 'BankA', locked: false, ...extra })
const balance = (overview, instrument, issuer = instrument === 'MOCK-BOND' ? 'BondIssuer' : 'CashIssuer') => {
  const group = overview.groups.find(item => item.instrument === instrument && item.issuer === issuer)
  assert.ok(group, `Missing ${instrument} from ${issuer}`)
  return [group.total, group.available, group.reserved]
}
const overviewFor = async (api, bank) => summarizeHoldings((await api.load(bank)).holdings, bank)
const decide = (tradeId, action, bank = 'BankB') => ({ tradeId, action, bank, requestId: `${tradeId}-${action}` })

test('starting balances distinguish the two banks and include zero balances returned by the source', async () => {
  const api = apiFor()
  const seller = await overviewFor(api, 'BankA')
  const buyer = await overviewFor(api, 'BankB')
  assert.deepEqual(balance(seller, 'MOCK-BOND'), ['100', '100', '0'])
  assert.deepEqual(balance(seller, 'MOCK-CASH'), ['0', '0', '0'])
  assert.deepEqual(balance(buyer, 'MOCK-BOND'), ['0', '0', '0'])
  assert.deepEqual(balance(buyer, 'MOCK-CASH'), ['500', '500', '0'])
  assert.ok(seller.holdings.every(item => item.owner === 'BankA'))
  assert.ok(buyer.holdings.every(item => item.owner === 'BankB'))
})

test('aggregate only exact owners, never visible counterparties or party-name prefixes', () => {
  const input = [holding('own', '10'), holding('counterparty', '500', { owner: 'BankB' }),
    holding('full-id', '30', { owner: 'BankA::123' }), holding('similar-id', '80', { owner: 'BankA::1234' })]
  assert.deepEqual(balance(summarizeHoldings(input, 'BankA'), 'MOCK-BOND'), ['10', '10', '0'])
  const fullId = summarizeHoldings(input, 'BankA::123')
  assert.deepEqual(balance(fullId, 'MOCK-BOND'), ['30', '30', '0'])
  assert.deepEqual(fullId.holdings.map(item => item.contractId), ['full-id'])
})

test('different issuers and instruments are separate assets, not one pooled balance', () => {
  const view = summarizeHoldings([
    holding('bond-1', '60'), holding('bond-2', '40', { locked: true }),
    holding('other-issuer', '900', { issuer: 'OtherIssuer' }),
    holding('cash-same-issuer', '500', { instrument: 'MOCK-CASH' }),
  ], 'BankA')
  assert.equal(view.groups.length, 3)
  assert.deepEqual(balance(view, 'MOCK-BOND'), ['100', '60', '40'])
  assert.deepEqual(balance(view, 'MOCK-BOND', 'OtherIssuer'), ['900', '900', '0'])
  assert.deepEqual(balance(view, 'MOCK-CASH', 'BondIssuer'), ['500', '500', '0'])
  assert.equal(view.groups.find(item => item.instrument === 'MOCK-BOND' && item.issuer === 'BondIssuer').holdingCount, 2)
})

test('fractional totals retain ten decimal places without floating-point rounding', () => {
  const view = summarizeHoldings([holding('a', '0.1'), holding('b', '0.2000000000'),
    holding('c', '0.0000000001', { locked: true })], 'BankA')
  assert.deepEqual(balance(view, 'MOCK-BOND'), ['0.3000000001', '0.3', '0.0000000001'])
  assert.equal(formatAmount(view.groups[0].total), '0.3000000001')
})

test('a sum of valid holdings can exceed the single-holding Decimal limit', () => {
  const max = '999999999999999999.9999999999'
  const view = summarizeHoldings([holding('a', max), holding('b', max), holding('c', max, { locked: true })], 'BankA')
  assert.deepEqual(balance(view, 'MOCK-BOND'), ['2999999999999999999.9999999997', '1999999999999999999.9999999998', max])
  assert.equal(formatAmount(view.groups[0].total), '2,999,999,999,999,999,999.9999999997')
})

test('missing holdings are empty, while an actual zero holding retains its identity', () => {
  assert.deepEqual(summarizeHoldings([], 'BankA'), { groups: [], holdings: [] })
  assert.deepEqual(summarizeHoldings([holding('other-bank', '12', { owner: 'BankB' })], 'BankA'), { groups: [], holdings: [] })
  const view = summarizeHoldings([holding('zero', '0.000')], 'BankA')
  assert.deepEqual(balance(view, 'MOCK-BOND'), ['0', '0', '0'])
  assert.equal(view.holdings[0].contractId, 'zero')
  assert.equal(view.holdings[0].amount, '0')
})

test('invalid amounts and duplicate contract IDs fail instead of displaying misleading totals', () => {
  for (const value of ['-1', 'NaN', '1e3', '1.12345678901', '1000000000000000000']) {
    assert.throws(() => summarizeHoldings([holding('invalid', value)], 'BankA'))
  }
  assert.throws(() => summarizeHoldings([holding('duplicate', '60'), holding('duplicate', '40')], 'BankA'), /duplicate contract ID/)
  assert.throws(() => summarizeHoldings([holding('', '10')], 'BankA'), /missing/)
})

test('display sorting and normalization never mutate the source holdings', () => {
  const input = [holding('z', '40.000', { locked: true }), holding('a', '60.00')]
  const before = structuredClone(input)
  const view = summarizeHoldings(input, 'BankA')
  assert.deepEqual(view.holdings.map(item => item.contractId), ['a', 'z'])
  assert.deepEqual(view.holdings.map(item => item.amount), ['60', '40'])
  view.holdings[0].amount = '999'
  assert.deepEqual(input, before)
})

test('proposal creation reserves bonds; confirmation transfers the holdings of both banks', async () => {
  const api = apiFor()
  const read = await api.load('BankA')
  const validation = validateProposal({ buyer: 'BankB', bondHoldingId: 'mock-bond-a', cashAmount: '500' }, 'BankA', read.holdings)
  assert.equal(validation.ok, true)
  const proposed = await api.propose({ bank: 'BankA', requestId: 'holdings-form', request: validation.request })
  assert.equal(proposed.ok, true)
  assert.deepEqual(balance(await overviewFor(api, 'BankA'), 'MOCK-BOND'), ['100', '0', '100'])
  assert.deepEqual(balance(await overviewFor(api, 'BankB'), 'MOCK-CASH'), ['500', '500', '0'])
  const result = await api.act(decide(proposed.trade.tradeId, 'approve'))
  assert.equal(result.status, 'SETTLED')
  const seller = await overviewFor(api, 'BankA')
  const buyer = await overviewFor(api, 'BankB')
  assert.deepEqual(balance(seller, 'MOCK-BOND'), ['0', '0', '0'])
  assert.deepEqual(balance(seller, 'MOCK-CASH'), ['500', '500', '0'])
  assert.deepEqual(balance(buyer, 'MOCK-BOND'), ['100', '100', '0'])
  assert.deepEqual(balance(buyer, 'MOCK-CASH'), ['0', '0', '0'])
  assert.deepEqual(await overviewFor(api, 'BankA'), seller, 'refresh must retain the confirmed balances')
})

test('reject and withdraw release reserved bonds without moving cash', async () => {
  for (const [action, bank] of [['reject', 'BankB'], ['withdraw', 'BankA']]) {
    const api = apiFor('pending')
    const { trade } = await api.load(bank)
    assert.deepEqual(balance(await overviewFor(api, 'BankA'), 'MOCK-BOND'), ['100', '0', '100'])
    assert.equal((await api.act(decide(trade.tradeId, action, bank))).ok, true)
    assert.deepEqual(balance(await overviewFor(api, 'BankA'), 'MOCK-BOND'), ['100', '100', '0'])
    assert.deepEqual(balance(await overviewFor(api, 'BankA'), 'MOCK-CASH'), ['0', '0', '0'])
    assert.deepEqual(balance(await overviewFor(api, 'BankB'), 'MOCK-CASH'), ['500', '500', '0'])
  }
})

test('failed approval leaves totals, available amounts and reservations unchanged', async () => {
  const api = apiFor('insufficient')
  const seller = await overviewFor(api, 'BankA')
  const buyer = await overviewFor(api, 'BankB')
  const { trade } = await api.load('BankB')
  assert.deepEqual(balance(buyer, 'MOCK-CASH'), ['400', '400', '0'])
  assert.equal((await api.act(decide(trade.tradeId, 'approve'))).error.errorCode, 'E_INSUFFICIENT_FUNDS')
  assert.deepEqual(await overviewFor(api, 'BankA'), seller)
  assert.deepEqual(await overviewFor(api, 'BankB'), buyer)
  assert.deepEqual(balance(seller, 'MOCK-BOND'), ['100', '0', '100'])
})

test('multiple proposals aggregate correctly when one is rejected and the other settles', async () => {
  const api = apiFor('multiple')
  const [older, newer] = fixture.pendingExamples.map(example => example.tradeId)
  assert.deepEqual(balance(await overviewFor(api, 'BankA'), 'MOCK-BOND'), ['100', '0', '100'])
  assert.equal((await api.act(decide(newer, 'reject'))).ok, true)
  assert.deepEqual(balance(await overviewFor(api, 'BankA'), 'MOCK-BOND'), ['100', '40', '60'])
  assert.equal((await api.act(decide(older, 'approve'))).ok, true)
  const seller = await overviewFor(api, 'BankA')
  const buyer = await overviewFor(api, 'BankB')
  assert.deepEqual(balance(seller, 'MOCK-BOND'), ['40', '40', '0'])
  assert.deepEqual(balance(seller, 'MOCK-CASH'), ['300', '300', '0'])
  assert.deepEqual(balance(buyer, 'MOCK-BOND'), ['60', '60', '0'])
  assert.deepEqual(balance(buyer, 'MOCK-CASH'), ['200', '200', '0'])
  assert.deepEqual(await overviewFor(api, 'BankA'), seller, 'switching bank does not reset the session')
})
