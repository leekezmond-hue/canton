import test from 'node:test'
import assert from 'node:assert/strict'
import { createAuthSession } from '../src/lib/auth-session.ts'

test('logout clears the in-memory token and invalidates the previous session', () => {
  const session = createAuthSession()
  const first = session.login('  bank-a-token  ')
  assert.equal(first.token, 'bank-a-token')
  assert.equal(session.isCurrent(first.version), true)

  const loggedOut = session.logout()
  assert.equal(loggedOut.token, null)
  assert.equal(session.current().token, null)
  assert.equal(session.isCurrent(first.version), false)

  const second = session.login('bank-b-token')
  assert.equal(second.token, 'bank-b-token')
  assert.equal(second.version > first.version, true)
  assert.equal(session.isCurrent(loggedOut.version), false)
})
