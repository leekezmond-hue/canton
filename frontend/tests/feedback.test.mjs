import test from 'node:test'
import assert from 'node:assert/strict'
import { signInError, tradeError } from '../src/lib/errors.ts'

const refusal = errorCode => ({ status: 'FAILED', errorCode, message: 'Internal detail' })

test('insufficient funds explains the one-holding rule, exact payment and pending status', () => {
  const help = tradeError(refusal('E_INSUFFICIENT_FUNDS'), false, '12345678912345678.0000000001')
  assert.match(help.next, /one cash holding/i)
  assert.match(help.next, /12,345,678,912,345,678\.0000000001 MOCK-CASH/)
  assert.match(help.next, /pending/i)
})

test('a lost response and an in-progress request both direct the user to a safe retry', () => {
  for (const code of ['E_LEDGER_ERROR', 'E_REQUEST_IN_PROGRESS']) {
    const help = tradeError(refusal(code), true)
    assert.match(help.next, /same request/i)
    assert.doesNotMatch(help.title, /failed|settled/i)
  }
  assert.match(tradeError(refusal('E_ASSET_LOCKED')).next, /available holding/i)
  assert.match(tradeError(refusal('E_TRADE_NOT_PENDING')).next, /history/i)
})

test('invalid and expired credentials have distinct instructions without echoing sensitive details', () => {
  assert.match(signInError('The bearer token has expired.'), /fresh bank token/i)
  assert.match(signInError('The bearer token is invalid.'), /only the token value/i)
  assert.doesNotMatch(signInError('opaque-sensitive-value'), /opaque-sensitive-value/)
})
