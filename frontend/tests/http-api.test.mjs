import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { createHttpApi } from '../src/api/http.ts'

const parties = { BankA: 'opaque-seller-17', BankB: 'opaque-buyer-92', BondIssuer: 'opaque-bond-issuer', CashIssuer: 'opaque-cash-issuer' }
const holding = (bank = 'BankA', extra = {}) => ({ contractId: `holding-${bank}`, instrument: bank === 'BankA' ? 'MOCK-BOND' : 'MOCK-CASH', issuer: bank === 'BankA' ? parties.BondIssuer : parties.CashIssuer, owner: parties[bank], amount: bank === 'BankA' ? '100.0000000000' : '500', locked: false, ...extra })
const trade = (extra = {}) => ({ tradeId: 'trade-1', seller: parties.BankA, buyer: parties.BankB, bondLeg: { instrument: 'MOCK-BOND', issuer: parties.BondIssuer, quantity: '100', amount: null }, cashLeg: { instrument: 'MOCK-CASH', issuer: parties.CashIssuer, amount: '500', quantity: null }, unitPrice: '5', status: 'PENDING_APPROVAL', proposalId: 'opaque-contract', createdAt: '2026-12-22T03:00:00Z', settledAt: null, ...extra })
const json = (value, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const identity = bank => ({ party: bank, partyId: parties[bank], parties })
const proposal = { bank: 'BankA', requestId: 'proposal-key', request: { tradeId: 'trade-1', buyer: 'BankB', bondHoldingId: 'holding-BankA', bondLeg: { instrument: 'MOCK-BOND', issuer: parties.BondIssuer, quantity: '100' }, cashLeg: { instrument: 'MOCK-CASH', issuer: 'CashIssuer', amount: '500' } } }
const action = { bank: 'BankB', tradeId: 'trade-1', action: 'approve', requestId: 'action-key' }
function fake(reads = {}) {
  const calls = []
  const fetchImpl = async (url, init) => {
    calls.push({ url, ...init })
    const path = new URL(url, 'http://local').pathname
    const bank = init.headers['X-Dev-Party']
    const handler = reads[path]
    if (handler) return typeof handler === 'function' ? handler(init) : json(handler)
    if (path === '/api/me') return json(identity(bank))
    if (path === '/api/trades') return json([trade()])
    if (path === '/api/holdings') return json([holding(bank)])
    throw new Error(`Unexpected path ${path}`)
  }
  return { api: createHttpApi({ fetchImpl }), calls, fetchImpl }
}

test('HTTP reads use canonical routes and header, keep exact IDs, and load holdings after statuses', async () => {
  const { api, calls } = fake()
  const data = await api.load('BankA')
  assert.deepEqual(calls.map(call => call.url), ['/api/me', '/api/trades', '/api/holdings'])
  assert.ok(calls.every(call => call.method === 'GET' && call.headers['X-Dev-Party'] === 'BankA' && call.cache === 'no-store'))
  assert.equal(data.holdings[0].owner, 'BankA')
  assert.equal(data.holdings[0].issuer, parties.BondIssuer)
  assert.equal(data.holdings[0].contractId, 'holding-BankA')
  assert.equal(data.partyIds.BankA, 'opaque-seller-17', 'no parsing or guessing of party names')
  assert.equal(data.trade.buyer, 'BankB')
  assert.equal(data.holdings[0].amount, '100')
  assert.equal(data.feeEstimate, null)
  assert.deepEqual(data.auditEvents, [])
})

test('closed statuses remain selectable and an absent selected trade never switches silently', async () => {
  const records = [trade(), trade({ tradeId: 'settled', status: 'SETTLED', settledAt: '2026-12-22T03:00:02Z' }), trade({ tradeId: 'rejected', status: 'REJECTED' }), trade({ tradeId: 'withdrawn', status: 'WITHDRAWN' })]
  const { api } = fake({ '/api/trades': records })
  for (const record of records) {
    const view = await api.load('BankB', undefined, record.tradeId)
    assert.equal(view.trade.status, record.status)
    assert.deepEqual(view.pendingTrades.map(item => item.tradeId), ['trade-1'])
  }
  assert.equal((await api.load('BankB', undefined, 'missing')).trade, null)
})

test('empty ledger response is an empty dashboard, never a sample balance or trade', async () => {
  const { api } = fake({ '/api/trades': [], '/api/holdings': [] })
  const view = await api.load('BankA')
  assert.deepEqual(view.holdings, [])
  assert.deepEqual(view.trades, [])
  assert.equal(view.trade, null)
})

test('unknown party IDs, mismatched bank identity, foreign holdings and duplicate IDs fail visibly', async () => {
  const variants = [
    { '/api/me': { ...identity('BankA'), party: 'BankB' } },
    { '/api/holdings': [holding('BankB')] },
    { '/api/holdings': [holding('BankA', { owner: `${parties.BankA}-impostor` })] },
    { '/api/holdings': [holding(), holding()] },
    { '/api/trades': [trade({ seller: 'BankA::not-the-mapped-party' })] },
    { '/api/trades': [trade(), trade()] },
  ]
  for (const reads of variants) await assert.rejects(fake(reads).api.load('BankA'), /could not be verified/)
})

test('response validation refuses number amounts, malformed times, invalid statuses and partial results', async () => {
  for (const amount of [100, '-1', '1e3', '1.00000000001']) await assert.rejects(fake({ '/api/holdings': [holding('BankA', { amount })] }).api.load('BankA'))
  for (const extra of [{ status: 'FAILED' }, { createdAt: 'invalid' }, { status: 'SETTLED', settledAt: null }, { bondLeg: { instrument: 'OTHER', issuer: 'x', quantity: '100' } }]) {
    await assert.rejects(fake({ '/api/trades': [trade(extra)] }).api.load('BankA'))
  }
})

test('proposal writes nested string-valued legs with a stable key and no seller identity', async () => {
  const { api, calls } = fake({ '/api/trades': () => json(trade()) })
  assert.equal((await api.propose(proposal)).ok, true)
  const write = calls.find(call => call.method === 'POST')
  assert.equal(write.url, '/api/trades')
  assert.equal(write.headers['Idempotency-Key'], proposal.requestId)
  assert.equal(write.headers['X-Dev-Party'], 'BankA')
  assert.deepEqual(JSON.parse(write.body), proposal.request)
  assert.equal('seller' in JSON.parse(write.body), false)
  assert.equal(typeof JSON.parse(write.body).cashLeg.amount, 'string')
})

test('approve/reject/withdraw requests use backend bodies, encode IDs and retain replay results', async () => {
  for (const name of ['approve', 'reject', 'withdraw']) {
    const id = 'trade ?#1'
    const path = `/api/trades/${encodeURIComponent(id)}/${name}`
    const expected = name === 'approve' ? 'SETTLED' : name === 'reject' ? 'REJECTED' : 'WITHDRAWN'
    const { api, calls } = fake({ [path]: () => json({ ok: true, tradeId: id, status: expected, replayed: true }) })
    const result = await api.act({ ...action, action: name, bank: name === 'withdraw' ? 'BankA' : 'BankB', tradeId: id, reason: '  Price too high  ' })
    assert.equal(result.ok, true)
    assert.equal(result.replayed, true)
    assert.deepEqual(JSON.parse(calls[0].body), name === 'approve' ? { cashHoldingId: null } : name === 'reject' ? { reason: 'Price too high' } : {})
    assert.equal(calls[0].headers['Idempotency-Key'], 'action-key')
  }
})

test('known refusals preserve backend codes; FastAPI validation details become readable messages', async () => {
  for (const code of ['E_WRONG_ASSET', 'E_ASSET_LOCKED', 'E_INSUFFICIENT_FUNDS', 'E_UNAUTHORIZED', 'E_DUPLICATE_REQUEST', 'E_TRADE_NOT_PENDING']) {
    const { api } = fake({ '/api/trades/trade-1/approve': () => json({ status: 'FAILED', errorCode: code, message: 'Refused by API' }, 422) })
    const result = await api.act(action)
    assert.equal(result.error.errorCode, code)
    assert.equal(result.retrySameRequest, undefined)
  }
  const { api } = fake({ '/api/trades': () => json({ detail: [{ loc: ['body', 'cashLeg', 'amount'], msg: 'Input should be a valid decimal' }] }, 422) })
  const result = await api.propose(proposal)
  assert.match(result.error.message, /body.cashLeg.amount.*valid decimal/)
  assert.equal(result.retrySameRequest, undefined)
})

test('an in-progress idempotency response is retryable, while a conflicting key is not', async () => {
  const inProgress = fake({ '/api/trades/trade-1/approve': () => json({ status: 'FAILED', errorCode: 'E_REQUEST_IN_PROGRESS', message: 'Still processing' }, 409) })
  assert.equal((await inProgress.api.act(action)).retrySameRequest, true)
  const conflict = fake({ '/api/trades/trade-1/approve': () => json({ status: 'FAILED', errorCode: 'E_DUPLICATE_REQUEST', message: 'Different request' }, 409) })
  assert.equal((await conflict.api.act(action)).retrySameRequest, undefined)
})

test('server errors, malformed success and lost POST responses have unknown outcomes; reads never fall back', async () => {
  const handlers = [() => json({ status: 'FAILED', errorCode: 'E_LEDGER_ERROR', message: 'Read after commit failed' }, 502), () => { throw new TypeError('Connection lost') }, () => json({ ok: true, tradeId: 'wrong', status: 'SETTLED' }), () => new Response('<html>proxy unavailable</html>', { status: 502 })]
  for (const handler of handlers) {
    const { api } = fake({ '/api/trades/trade-1/approve': handler })
    assert.equal((await api.act(action)).retrySameRequest, true)
  }
  await assert.rejects(fake({ '/api/trades': () => json({ detail: 'no server' }, 503) }).api.load('BankA'), /503/)
})

test('timeouts are bounded and cancellation reaches fetch', async () => {
  let signal
  const fetchImpl = async (_, init) => new Promise((resolve, reject) => {
    signal = init.signal
    if (signal.aborted) reject(new DOMException('Aborted', 'AbortError'))
    else signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true })
  })
  const api = createHttpApi({ fetchImpl, timeoutMs: 10 })
  assert.equal((await api.act(action)).retrySameRequest, true)
  assert.equal(signal.aborted, true)
  const abort = new AbortController()
  const read = api.load('BankA', abort.signal)
  abort.abort()
  await assert.rejects(read, { name: 'AbortError' })
})

test('withdraw uses the live API and a failed identity read prevents any proposal POST', async () => {
  const id = 'trade ?#1'
  const path = `/api/trades/${encodeURIComponent(id)}/withdraw`
  const { api, calls } = fake({ [path]: () => json({ ok: true, tradeId: id, status: 'WITHDRAWN', replayed: false }) })
  const result = await api.act({ ...action, action: 'withdraw', bank: 'BankA', tradeId: id })
  assert.equal(result.ok, true)
  assert.deepEqual(JSON.parse(calls[0].body), {})
  assert.equal(calls[0].headers['Idempotency-Key'], 'action-key')

  const failedIdentity = fake({ '/api/me': () => json({ status: 'FAILED', errorCode: 'E_UNAUTHORIZED', message: 'Disabled' }, 401) })
  assert.equal(failedIdentity.calls.length, 0)
  assert.equal((await failedIdentity.api.propose(proposal)).ok, false)
  assert.ok(failedIdentity.calls.every(call => call.method === 'GET'))
})

test('real HTTP transport reads a loopback server using the configurable API base', async t => {
  const requests = []
  const server = createServer((req, res) => {
    requests.push({ path: req.url, bank: req.headers['x-dev-party'] })
    const value = req.url === '/api/me' ? identity('BankB') : req.url === '/api/trades' ? [trade()] : [holding('BankB')]
    res.setHeader('Content-Type', 'application/json')
    res.end(JSON.stringify(value))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => new Promise(resolve => server.close(resolve)))
  const api = createHttpApi({ baseUrl: `http://127.0.0.1:${server.address().port}` })
  const view = await api.load('BankB')
  assert.equal(view.holdings[0].amount, '500')
  assert.deepEqual(requests.map(item => item.path), ['/api/me', '/api/trades', '/api/holdings'])
  assert.ok(requests.every(item => item.bank === 'BankB'))
})

test('bearer transport sends only the token and adopts the authenticated bank from /api/me', async () => {
  const calls = []
  const fetchImpl = async (url, init) => {
    calls.push({ url, ...init })
    const path = new URL(url, 'http://local').pathname
    if (path === '/api/me') return json(identity('BankB'))
    if (path === '/api/trades') return json([trade()])
    if (path === '/api/holdings') return json([holding('BankB')])
    throw new Error(`Unexpected path ${path}`)
  }
  const view = await createHttpApi({ token: 'opaque-bank-b-token', fetchImpl }).load('BankA')
  assert.equal(view.bank, 'BankB')
  assert.ok(calls.every(call => call.headers.Authorization === 'Bearer opaque-bank-b-token'))
  assert.ok(calls.every(call => call.headers['X-Dev-Party'] === undefined))
})

test('bearer 401 responses expose a credential error for the live-mode entry screen', async () => {
  let authError = null
  const api = createHttpApi({
    token: 'expired-token',
    onAuthError: message => { authError = message },
    fetchImpl: async () => json({ status: 'FAILED', errorCode: 'E_UNAUTHORIZED', message: 'The bearer token has expired.' }, 401),
  })
  await assert.rejects(api.load('BankA'), /expired/)
  assert.equal(authError, 'The bearer token has expired.')
})

test('a 401 with an empty, non-JSON or malformed body always ends the bank session', async () => {
  for (const body of [null, '<html>Sign in</html>', '{"detail":[null]}']) {
    const messages = []
    const api = createHttpApi({
      token: 'session', onAuthError: message => messages.push(message),
      fetchImpl: async () => new Response(body, { status: 401 }),
    })
    const result = await api.act(action)
    assert.equal(result.error.errorCode, 'E_UNAUTHORIZED')
    assert.equal(result.retrySameRequest, undefined)
    assert.equal(messages.length, 1)
    assert.match(messages[0], /sign in/i)
    assert.doesNotMatch(messages[0], /<html>/)
  }
})

test('a cancelled request receiving a late 401 cannot end another login', async () => {
  const cancellation = new AbortController()
  let authErrors = 0
  let reply
  const api = createHttpApi({
    token: 'previous-session', onAuthError: () => { authErrors++ },
    fetchImpl: () => new Promise(resolve => { reply = resolve }),
  })
  const loading = api.load('BankA', cancellation.signal)
  cancellation.abort()
  reply(json({ errorCode: 'E_UNAUTHORIZED', message: 'Token expired' }, 401))
  await assert.rejects(loading, { name: 'AbortError' })
  assert.equal(authErrors, 0)
})

test('a 403 denies a decision without invalidating the bearer session', async () => {
  let signedOut = false
  const api = createHttpApi({
    token: 'session', onAuthError: () => { signedOut = true },
    fetchImpl: async () => json({ errorCode: 'E_UNAUTHORIZED', message: 'Wrong party' }, 403),
  })
  const result = await api.act(action)
  assert.equal(result.error.errorCode, 'E_UNAUTHORIZED')
  assert.equal(result.retrySameRequest, undefined)
  assert.equal(signedOut, false)
})

test('a proposal cannot be submitted after the authenticated party changes', async () => {
  const { fetchImpl, calls } = fake({ '/api/me': identity('BankB') })
  const api = createHttpApi({ token: 'session', fetchImpl })
  const result = await api.propose(proposal)
  assert.equal(result.error.errorCode, 'E_UNAUTHORIZED')
  assert.equal(result.beforeSubmit, true)
  assert.equal(result.retrySameRequest, undefined)
  assert.deepEqual(calls.map(call => [call.method, call.url]), [['GET', '/api/me']])
})

test('credential expiry before a proposal preserves the authentication error and sends no write', async () => {
  const { fetchImpl, calls } = fake({ '/api/me': () => json({ errorCode: 'E_UNAUTHORIZED', message: 'Token expired' }, 401) })
  const messages = []
  const api = createHttpApi({ token: 'session', fetchImpl, onAuthError: message => messages.push(message) })
  const result = await api.propose(proposal)
  assert.equal(result.error.errorCode, 'E_UNAUTHORIZED')
  assert.deepEqual(messages, ['Token expired'])
  assert.equal(calls.some(call => call.method === 'POST'), false)
})
