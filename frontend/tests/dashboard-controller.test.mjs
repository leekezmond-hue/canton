import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createDashboardController } from '../src/lib/dashboard-controller.ts'
import { createMockApi } from '../src/mocks/api.ts'
import { summarizeHoldings } from '../src/lib/holdings.ts'

const fixture = JSON.parse(await readFile(new URL('../src/mocks/data/settlement.json', import.meta.url), 'utf8'))
const apiFor = (scenario = 'ready') => createMockApi(fixture, scenario, { delayMs: 0, now: () => '2026-12-22T04:00:00Z' })
const proposal = { buyer: 'BankB', bondHoldingId: 'mock-bond-a', bondLeg: { instrument: 'MOCK-BOND', issuer: 'BondIssuer', quantity: '100' }, cashLeg: { instrument: 'MOCK-CASH', issuer: 'CashIssuer', amount: '500' } }
const defer = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no }); return { promise, resolve, reject } }
const uncertain = { ok: false, retrySameRequest: true, error: { status: 'FAILED', errorCode: 'E_LEDGER_ERROR', message: 'Connection lost after send' } }
const amounts = (controller, asset) => {
  const view = controller.getSnapshot().data
  const group = summarizeHoldings(view.holdings, view.bank).groups.find(item => item.instrument === asset)
  return group ? [group.total, group.available, group.reserved] : null
}
async function idle(controller) {
  if (!controller.getSnapshot().loading && !controller.getSnapshot().refreshing && !controller.getSnapshot().busy) return
  await new Promise(resolve => {
    const unsubscribe = controller.subscribe(() => {
      const state = controller.getSnapshot()
      if (!state.loading && !state.refreshing && !state.busy) { unsubscribe(); resolve() }
    })
  })
}

test('proposal, buyer approval and seller refresh use authoritative snapshots with both new holdings', async t => {
  const api = apiFor()
  const seller = createDashboardController(api)
  const buyer = createDashboardController(api, 'BankB')
  t.after(() => { seller.stop(); buyer.stop() })
  await seller.start()
  await buyer.start()
  const result = await seller.propose(proposal, 'new-proposal')
  assert.equal(result.trade.tradeId, 'trade-new-proposal')
  assert.deepEqual(amounts(seller, 'MOCK-BOND'), ['100', '0', '100'])
  await buyer.refresh(true)
  const approved = await buyer.act({ tradeId: result.trade.tradeId, action: 'approve', requestId: 'approve' })
  assert.equal(approved.status, 'SETTLED')
  assert.equal(buyer.getSnapshot().data.trade.status, 'SETTLED')
  assert.deepEqual(amounts(buyer, 'MOCK-BOND'), ['100', '100', '0'])
  await seller.refresh(true)
  assert.equal(seller.getSnapshot().data.trade.status, 'SETTLED')
  assert.deepEqual(amounts(seller, 'MOCK-CASH'), ['500', '500', '0'])
})

test('rejection refreshes pending list and releases seller bonds', async t => {
  const api = apiFor('pending'), buyer = createDashboardController(api, 'BankB')
  t.after(() => buyer.stop())
  await buyer.start()
  const id = buyer.getSnapshot().data.trade.tradeId
  await buyer.act({ tradeId: id, action: 'reject', requestId: 'reject', reason: 'Price' })
  assert.equal(buyer.getSnapshot().data.trade.status, 'REJECTED')
  assert.deepEqual(buyer.getSnapshot().data.pendingTrades, [])
  buyer.selectBank('BankA'); await idle(buyer)
  assert.deepEqual(amounts(buyer, 'MOCK-BOND'), ['100', '100', '0'])
})

test('F2 keeps pending status, holdings and the visible error through background refresh', async t => {
  const controller = createDashboardController(apiFor('insufficient'), 'BankB')
  t.after(() => controller.stop())
  await controller.start()
  const before = structuredClone(controller.getSnapshot().data.holdings)
  const id = controller.getSnapshot().data.trade.tradeId
  const result = await controller.act({ tradeId: id, action: 'approve', requestId: 'f2' })
  assert.equal(result.error.errorCode, 'E_INSUFFICIENT_FUNDS')
  await controller.refresh(true)
  assert.deepEqual(controller.getSnapshot().data.holdings, before)
  assert.equal(controller.getSnapshot().data.trade.status, 'PENDING_APPROVAL')
  assert.equal(controller.getSnapshot().data.lastError.errorCode, 'E_INSUFFICIENT_FUNDS')
})

test('old bank reads cannot replace a new bank, even when transport ignores abort', async t => {
  const first = defer(), second = defer(), signals = []
  const backing = apiFor()
  const a = await backing.load('BankA'), b = await backing.load('BankB')
  const controller = createDashboardController({ ...backing, load(bank, signal) { signals.push(signal); return bank === 'BankA' ? first.promise : second.promise } })
  t.after(() => controller.stop())
  const started = controller.start()
  controller.selectBank('BankB')
  assert.equal(signals[0].aborted, true)
  assert.equal(controller.getSnapshot().data, null)
  second.resolve(b); await idle(controller)
  first.resolve(a); await started
  assert.equal(controller.getSnapshot().bank, 'BankB')
  assert.equal(controller.getSnapshot().data.bank, 'BankB')
})

test('a confirmed write followed by a failed read keeps confirmation, hides stale balances and only retries GET', async t => {
  const backing = apiFor('pending')
  let failRead = false, posts = 0
  const api = { ...backing, async act(...args) { posts++; const result = await backing.act(...args); failRead = true; return result }, load(...args) { if (failRead) return Promise.reject(new Error('Read disconnected')); return backing.load(...args) } }
  const controller = createDashboardController(api, 'BankB')
  t.after(() => controller.stop())
  await controller.start()
  const id = controller.getSnapshot().data.trade.tradeId
  assert.equal((await controller.act({ tradeId: id, action: 'approve', requestId: 'one-post' })).ok, true)
  assert.equal(controller.getSnapshot().data, null)
  assert.match(controller.getSnapshot().notice, /settled confirmed/)
  assert.match(controller.getSnapshot().loadError, /request was confirmed/)
  failRead = false
  await controller.refresh()
  assert.equal(posts, 1)
  assert.equal(controller.getSnapshot().data.trade.status, 'SETTLED')
})

test('unknown action retries retain exact key/body; switching bank and competing writes are blocked', async t => {
  const backing = apiFor('pending'), commands = []
  const api = { ...backing, async act(command, signal) { commands.push(structuredClone(command)); if (commands.length === 1) return uncertain; return backing.act(command, signal) } }
  const controller = createDashboardController(api, 'BankB')
  t.after(() => controller.stop())
  await controller.start()
  const id = controller.getSnapshot().data.trade.tradeId
  await controller.act({ tradeId: id, action: 'reject', requestId: 'retain-key', reason: 'Terms' })
  assert.equal(controller.getSnapshot().data, null)
  controller.selectBank('BankA')
  assert.equal(controller.getSnapshot().bank, 'BankB')
  assert.equal(await controller.act({ tradeId: id, action: 'approve', requestId: 'new-key' }), null)
  await controller.retryPending()
  assert.deepEqual(commands[1], commands[0])
  assert.equal(controller.getSnapshot().pendingRequest, false)
  assert.equal(controller.getSnapshot().data.trade.status, 'REJECTED')
})

test('a refresh resolves a lost action response without reposting', async t => {
  const backing = apiFor('pending')
  let posts = 0
  const api = { ...backing, async act(...args) { posts++; await backing.act(...args); return uncertain } }
  const controller = createDashboardController(api, 'BankB')
  t.after(() => controller.stop())
  await controller.start()
  await controller.act({ tradeId: controller.getSnapshot().data.trade.tradeId, action: 'approve', requestId: 'lost' })
  assert.equal(controller.getSnapshot().pendingRequest, true)
  await controller.refresh()
  assert.equal(controller.getSnapshot().pendingRequest, false)
  assert.equal(controller.getSnapshot().data.trade.status, 'SETTLED')
  assert.equal(posts, 1)
})

test('unknown proposal keeps a stable trade ID and cannot be replaced by changed terms', async t => {
  const backing = apiFor(), commands = []
  const api = { ...backing, async propose(command, signal) { commands.push(structuredClone(command)); if (commands.length === 1) return uncertain; return backing.propose(command, signal) } }
  const controller = createDashboardController(api)
  t.after(() => controller.stop())
  await controller.start()
  await controller.propose(proposal, 'stable-proposal')
  assert.equal(await controller.propose({ ...proposal, cashLeg: { ...proposal.cashLeg, amount: '1' } }, 'other'), null)
  await controller.retryPending()
  assert.deepEqual(commands[1], commands[0])
  assert.equal(commands[0].request.tradeId, 'trade-stable-proposal')
  assert.equal(controller.getSnapshot().data.trade.tradeId, 'trade-stable-proposal')
  assert.deepEqual(amounts(controller, 'MOCK-BOND'), ['100', '0', '100'])
})

test('read reconciliation finds a committed proposal whose POST response was lost', async t => {
  const backing = apiFor()
  let posts = 0
  const controller = createDashboardController({ ...backing, async propose(...args) { posts++; await backing.propose(...args); return uncertain } })
  t.after(() => controller.stop())
  await controller.start()
  await controller.propose(proposal, 'lost-proposal')
  await controller.refresh()
  assert.equal(posts, 1)
  assert.equal(controller.getSnapshot().data.trade.tradeId, 'trade-lost-proposal')
  assert.equal(controller.getSnapshot().pendingRequest, false)
})

test('overlapping polls are skipped, failures hide stale data, and stopping cancels outstanding reads', async () => {
  const backing = apiFor()
  const pending = defer()
  let calls = 0, delayedSignal
  const controller = createDashboardController({ ...backing, load(...args) { calls++; if (calls === 1) return backing.load(...args); delayedSignal = args[1]; return pending.promise } })
  await controller.start()
  const refresh = controller.refresh(true)
  await controller.refresh(true)
  assert.equal(calls, 2)
  assert.equal(controller.getSnapshot().refreshing, true)
  assert.notEqual(controller.getSnapshot().data, null)
  pending.reject(new Error('Backend offline')); await refresh
  assert.equal(controller.getSnapshot().data, null)
  assert.equal(controller.getSnapshot().updatedAt, null)
  assert.match(controller.getSnapshot().loadError, /Backend offline/)
  controller.stop()
  assert.equal(await controller.act({ tradeId: 'x', action: 'approve', requestId: 'x' }), null)
  const later = defer()
  const second = createDashboardController({ ...backing, load: (_, signal) => { delayedSignal = signal; return later.promise } })
  const started = second.start()
  second.stop()
  assert.equal(delayedSignal.aborted, true)
  later.resolve(await backing.load('BankA')); await started
  assert.equal(second.getSnapshot().data, null)
})

test('a stale read after confirmed settlement cannot display settled status with unconfirmed balances', async t => {
  const backing = apiFor('pending')
  const stale = await backing.load('BankB')
  let wrote = false
  const controller = createDashboardController({ ...backing, async act(...args) { const result = await backing.act(...args); wrote = true; return result }, load: (...args) => wrote ? Promise.resolve(stale) : backing.load(...args) }, 'BankB')
  t.after(() => controller.stop())
  await controller.start()
  await controller.act({ tradeId: stale.trade.tradeId, action: 'approve', requestId: 'confirmed' })
  assert.equal(controller.getSnapshot().data, null)
  assert.match(controller.getSnapshot().loadError, /confirmed result is not available/)
})

test('retrying an unknown outcome never presents missing balances as an empty portfolio', async t => {
  const backing = apiFor('pending'), delayed = defer()
  let attempts = 0
  const controller = createDashboardController({ ...backing, async act(...args) { attempts++; if (attempts === 1) return uncertain; await delayed.promise; return backing.act(...args) } }, 'BankB')
  t.after(() => controller.stop())
  await controller.start()
  await controller.act({ tradeId: controller.getSnapshot().data.trade.tradeId, action: 'approve', requestId: 'retry' })
  const retry = controller.retryPending()
  assert.equal(controller.getSnapshot().busy, true)
  assert.equal(controller.getSnapshot().data, null)
  assert.match(controller.getSnapshot().loadError, /outcome is unknown/)
  delayed.resolve(); await retry
  assert.equal(controller.getSnapshot().data.trade.status, 'SETTLED')
})

test('logout clears cached dashboard data and prevents a stale read from restoring it', async () => {
  const backing = apiFor()
  const pending = defer()
  const controller = createDashboardController({ ...backing, load: () => pending.promise })
  const started = controller.start()
  controller.logout()
  pending.resolve(await backing.load('BankA'))
  await started
  assert.equal(controller.getSnapshot().data, null)
  assert.equal(controller.getSnapshot().pendingRequest, false)
  assert.equal(controller.getSnapshot().loadError, null)
})

test('logout clears an uncertain pending action and ignores its late response', async () => {
  const backing = apiFor('pending')
  const pending = defer()
  const controller = createDashboardController({ ...backing, async act() { return pending.promise } }, 'BankB')
  await controller.start()
  const id = controller.getSnapshot().data.trade.tradeId
  const action = controller.act({ tradeId: id, action: 'approve', requestId: 'logout-action' })
  controller.logout()
  pending.resolve({ ok: true, tradeId: id, status: 'SETTLED', replayed: false })
  await action
  assert.equal(controller.getSnapshot().data, null)
  assert.equal(controller.getSnapshot().pendingRequest, false)
  assert.equal(controller.getSnapshot().busy, false)
})

test('a failed first load waits for retry before showing the authenticated bank', async t => {
  const read = defer()
  let attempts = 0
  const controller = createDashboardController({
    load: async () => {
      attempts++
      if (attempts === 1) throw new Error('Server unavailable')
      return read.promise
    },
  })
  t.after(() => controller.stop())
  await controller.start()
  assert.equal(controller.getSnapshot().hasLoaded, false)
  assert.equal(controller.getSnapshot().data, null)
  assert.match(controller.getSnapshot().loadError, /unavailable/)
  await controller.refresh(true)
  assert.equal(attempts, 1, 'no automatic login attempts')
  const retry = controller.refresh()
  assert.equal(controller.getSnapshot().loading, true)
  assert.equal(controller.getSnapshot().loadError, null)
  read.resolve(await apiFor().load('BankB'))
  await retry
  const state = controller.getSnapshot()
  assert.equal(state.hasLoaded, true)
  assert.equal(state.loading, false)
  assert.equal(state.bank, 'BankB')
  assert.equal(state.data.holdings.every(item => item.owner === 'BankB'), true)
  controller.logout()
  assert.equal(controller.getSnapshot().hasLoaded, false)
})

test('manual refresh keeps the confirmed view only until the result is known', async t => {
  const api = apiFor('pending')
  const second = defer()
  let reads = 0
  const controller = createDashboardController({
    ...api,
    load: (...args) => ++reads === 2 ? second.promise : api.load(...args),
  }, 'BankB')
  t.after(() => controller.stop())
  await controller.start()
  const before = controller.getSnapshot()
  const refreshing = controller.refresh()
  assert.equal(controller.getSnapshot().refreshing, true)
  assert.equal(controller.getSnapshot().loading, false)
  assert.equal(controller.getSnapshot().data, before.data)
  assert.equal(controller.getSnapshot().updatedAt, before.updatedAt)
  assert.equal(await controller.act({ tradeId: before.data.trade.tradeId, action: 'approve', requestId: 'busy' }), null)
  await controller.refresh(true)
  assert.equal(reads, 2, 'poll cannot replace an active refresh')
  second.reject(new Error('Offline'))
  await refreshing
  const failed = controller.getSnapshot()
  assert.equal(failed.refreshing, false)
  assert.equal(failed.hasLoaded, true)
  assert.match(failed.loadError, /Offline/)
  assert.equal(failed.data, null)
  assert.equal(failed.updatedAt, null)
  await controller.refresh()
  assert.deepEqual(controller.getSnapshot().data.holdings, before.data.holdings)
  assert.equal(controller.getSnapshot().data.trade.status, 'PENDING_APPROVAL')
})

test('viewing a different closed trade clears the previous confirmation and allows no further decision', async t => {
  const api = apiFor('multiple')
  const controller = createDashboardController(api, 'BankB')
  t.after(() => controller.stop())
  await controller.start()
  const [first, second] = controller.getSnapshot().data.pendingTrades
  await controller.selectTrade(first.tradeId)
  await controller.act({ tradeId: first.tradeId, action: 'reject', requestId: 'reject-first' })
  await controller.selectTrade(second.tradeId)
  await controller.act({ tradeId: second.tradeId, action: 'approve', requestId: 'approve-second' })
  assert.match(controller.getSnapshot().notice, /settled/)
  await controller.selectTrade(first.tradeId)
  assert.equal(controller.getSnapshot().data.trade.status, 'REJECTED')
  assert.equal(controller.getSnapshot().notice, null)
  const blocked = await controller.act({ tradeId: first.tradeId, action: 'approve', requestId: 'closed' })
  assert.equal(blocked.error.errorCode, 'E_TRADE_NOT_PENDING')
})

test('a failed identity check during an uncertain retry preserves the original proposal and key', async t => {
  const backing = apiFor()
  const commands = []
  const controller = createDashboardController({
    ...backing,
    async propose(command, signal) {
      commands.push(structuredClone(command))
      if (commands.length === 1) return uncertain
      if (commands.length === 2) return { ok: false, beforeSubmit: true, error: uncertain.error }
      return backing.propose(command, signal)
    },
  })
  t.after(() => controller.stop())
  await controller.start()
  await controller.propose(proposal, 'stable')
  const retry = await controller.retryPending()
  assert.equal(retry.retrySameRequest, true)
  assert.equal(controller.getSnapshot().pendingRequest, true)
  assert.equal(await controller.propose(proposal, 'different'), null)
  await controller.retryPending()
  assert.deepEqual(commands, [commands[0], commands[0], commands[0]])
  assert.equal(controller.getSnapshot().pendingRequest, false)
  assert.equal(controller.getSnapshot().data.trade.tradeId, 'trade-stable')
})

test('a refused retry from the dashboard is visible after the proposal form closes', async t => {
  let first = true
  const refusal = { ok: false, error: { status: 'FAILED', errorCode: 'E_WRONG_ASSET', message: 'No matching holding' } }
  const controller = createDashboardController({
    ...apiFor(),
    async propose() {
      if (!first) return refusal
      first = false
      return uncertain
    },
  })
  t.after(() => controller.stop())
  await controller.start()
  await controller.propose(proposal, 'lost')
  await controller.retryPending()
  assert.deepEqual(controller.getSnapshot().retryError, refusal.error)
  assert.equal(controller.getSnapshot().pendingRequest, false)
  assert.equal(controller.getSnapshot().notice, null)
  controller.dismissRetryError()
  assert.equal(controller.getSnapshot().retryError, null)
})
