import { normalizeAmount, isPositiveAmount } from '../lib/amounts.ts'
import { errorLabels } from '../lib/errors.ts'
import { pendingFor } from '../lib/trades.ts'
import type { ApiError, Bank, DashboardApi, ErrorCode, Holding, PartyIds, Trade, TradeStatus } from '../types.ts'

type ObjectValue = Record<string, unknown>
const object = (value: unknown): ObjectValue => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Expected a JSON object.')
  return value as ObjectValue
}
const text = (value: unknown): string => {
  if (typeof value !== 'string' || !value.trim()) throw new Error('Expected a non-empty string.')
  return value
}
const bool = (value: unknown): boolean => {
  if (typeof value !== 'boolean') throw new Error('Expected a boolean.')
  return value
}
const list = (value: unknown): unknown[] => {
  if (!Array.isArray(value)) throw new Error('Expected a JSON array.')
  return value
}
const decimal = (value: unknown, positive = false): string => {
  const result = normalizeAmount(text(value))
  if (positive && !isPositiveAmount(result)) throw new Error('Expected a positive asset amount.')
  return result
}
const date = (value: unknown): string => {
  const result = text(value)
  if (!/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/.test(result) || !Number.isFinite(Date.parse(result))) throw new Error('Expected an ISO timestamp with a timezone.')
  return result
}
const status = (value: unknown): TradeStatus => {
  if (typeof value !== 'string' || !['PENDING_APPROVAL', 'SETTLED', 'REJECTED', 'WITHDRAWN'].includes(value)) throw new Error('Unexpected trade status.')
  return value as TradeStatus
}
const failure = (message: string): ApiError => ({ status: 'FAILED', errorCode: 'E_LEDGER_ERROR', message })
class HttpProblem extends Error {
  readonly detail: ApiError
  readonly uncertain: boolean
  constructor(detail: ApiError, uncertain = false) {
    super(detail.message)
    this.detail = detail
    this.uncertain = uncertain
  }
}

function errorBody(value: unknown, httpStatus: number): ApiError {
  if (value && typeof value === 'object') {
    const body = value as ObjectValue
    if (typeof body.errorCode === 'string' && Object.hasOwn(errorLabels, body.errorCode) && typeof body.message === 'string') {
      return { status: 'FAILED', errorCode: body.errorCode as ErrorCode, message: body.message }
    }
    if (Array.isArray(body.detail) && body.detail.length && body.detail.every(item => item && typeof item === 'object')) {
      const messages = body.detail.slice(0, 5).map(item => {
        const entry = item as ObjectValue
        const field = Array.isArray(entry.loc) ? entry.loc.filter(part => typeof part === 'string' || typeof part === 'number').join('.') : 'request'
        return `${field}: ${typeof entry.msg === 'string' ? entry.msg : 'invalid value'}`
      })
      return failure(`Request validation failed (HTTP ${httpStatus}). ${messages.join('; ')}`)
    }
  }
  return failure(`FastAPI returned HTTP ${httpStatus}. Check the backend and retry the read before submitting again.`)
}

/** No prefix parsing: the backend setup mapping is authoritative. */
function bankFor(id: unknown, parties: PartyIds): Bank {
  if (id === parties.BankA) return 'BankA'
  if (id === parties.BankB) return 'BankB'
  throw new Error('A returned party is not in the current demo mapping. Refresh after setup.')
}

function parseIdentity(value: unknown, expectedBank?: Bank): { bank: Bank; parties: PartyIds } {
  const body = object(value)
  const mapping = object(body.parties)
  const parties: PartyIds = { BankA: text(mapping.BankA), BankB: text(mapping.BankB), BondIssuer: text(mapping.BondIssuer), CashIssuer: text(mapping.CashIssuer) }
  const bank = bankFor(body.partyId, parties)
  if (body.party !== bank || (expectedBank && bank !== expectedBank) || new Set(Object.values(parties)).size !== 4) throw new Error('The backend identity does not match the authenticated bank.')
  return { bank, parties }
}

function parseHolding(value: unknown, bank: Bank, parties: PartyIds): Holding {
  const body = object(value)
  if (bankFor(body.owner, parties) !== bank) throw new Error('The holdings response contains another bank’s assets.')
  if (body.instrument !== 'MOCK-BOND' && body.instrument !== 'MOCK-CASH') throw new Error('Unexpected asset instrument.')
  return { contractId: text(body.contractId), instrument: body.instrument, issuer: text(body.issuer), owner: bank, amount: decimal(body.amount), locked: bool(body.locked) }
}

function parseTrade(value: unknown, parties: PartyIds, bank: Bank): Trade {
  const body = object(value), bond = object(body.bondLeg), cash = object(body.cashLeg)
  const seller = bankFor(body.seller, parties), buyer = bankFor(body.buyer, parties)
  if (seller === buyer || (seller !== bank && buyer !== bank)) throw new Error('This trade does not involve the selected bank.')
  if (bond.instrument !== 'MOCK-BOND' || cash.instrument !== 'MOCK-CASH') throw new Error('Unexpected trade instruments.')
  const tradeStatus = status(body.status)
  const settledAt = body.settledAt === null ? null : date(body.settledAt)
  if (tradeStatus === 'SETTLED' && !settledAt) throw new Error('A settled trade is missing its settlement timestamp.')
  // Unit price can have more than ten decimals. The UI derives its own rounded preview.
  const unitPrice = text(body.unitPrice)
  if (!/^\d+(?:\.\d+)?$/.test(unitPrice)) throw new Error('Invalid unit price.')
  return { tradeId: text(body.tradeId), seller, buyer,
    bondLeg: { instrument: 'MOCK-BOND', issuer: text(bond.issuer), quantity: decimal(bond.quantity, true) },
    cashLeg: { instrument: 'MOCK-CASH', issuer: text(cash.issuer), amount: decimal(cash.amount, true) },
    unitPrice, status: tradeStatus, proposalId: text(body.proposalId), createdAt: date(body.createdAt), settledAt }
}

function unique<T>(items: T[], key: (item: T) => string): T[] {
  if (new Set(items.map(key)).size !== items.length) throw new Error('The response contains duplicate identifiers.')
  return items
}

export function createHttpApi(options: { baseUrl?: string; fetchImpl?: typeof fetch; timeoutMs?: number; token?: string | null; onAuthError?: (message: string) => void } = {}): DashboardApi {
  const base = (options.baseUrl ?? '').replace(/\/$/, '')
  const fetcher = options.fetchImpl ?? fetch

  async function request(path: string, bank: Bank | undefined, signal?: AbortSignal, write?: { body: unknown; key: string }): Promise<unknown> {
    const controller = new AbortController()
    const abort = () => controller.abort(signal?.reason)
    if (signal?.aborted) abort()
    else signal?.addEventListener('abort', abort, { once: true })
    const timer = setTimeout(() => controller.abort(), options.timeoutMs ?? 15000)
    try {
      const response = await fetcher(`${base}/api${path}`, {
        method: write ? 'POST' : 'GET', signal: controller.signal, cache: 'no-store', credentials: 'omit', redirect: 'error',
        headers: { Accept: 'application/json', ...(options.token ? { Authorization: `Bearer ${options.token}` } : bank ? { 'X-Dev-Party': bank } : {}), ...(write ? { 'Content-Type': 'application/json', 'Idempotency-Key': write.key } : {}) },
        ...(write ? { body: JSON.stringify(write.body) } : {}),
      })
      let body: unknown
      try { body = await response.json() }
      catch {
        if (response.status !== 401) throw new HttpProblem(failure(`FastAPI returned an unreadable response (HTTP ${response.status}). Check the API URL and backend.`), Boolean(write))
      }
      // A proxy may return an empty 401. Never let an abandoned request sign
      // the user out of a new session, even when fetch ignores cancellation.
      if (signal?.aborted) throw new DOMException('Request cancelled', 'AbortError')
      if (response.status === 401) {
        const parsed = errorBody(body, 401)
        const detail: ApiError = { status: 'FAILED', errorCode: 'E_UNAUTHORIZED',
          message: parsed.errorCode === 'E_UNAUTHORIZED' ? parsed.message : 'Your session ended. Sign in again with a valid bank token.' }
        options.onAuthError?.(detail.message)
        throw new HttpProblem(detail)
      }
      if (!response.ok) {
        const detail = errorBody(body, response.status)
        const retryable = Boolean(write) && (response.status >= 500 || response.status === 408 || (response.status === 409 && detail.errorCode === 'E_REQUEST_IN_PROGRESS'))
        throw new HttpProblem(detail, retryable)
      }
      return body
    } catch (error) {
      if (signal?.aborted) throw new DOMException('Request cancelled', 'AbortError')
      if (error instanceof HttpProblem) throw error
      throw new HttpProblem(failure(controller.signal.aborted ? 'FastAPI did not respond in time. Refresh to check the current state.' : 'Could not reach FastAPI. Check the backend and API proxy, then refresh.'), Boolean(write))
    } finally {
      clearTimeout(timer)
      signal?.removeEventListener('abort', abort)
    }
  }

  const identity = async (bank: Bank | undefined, signal?: AbortSignal) => parseIdentity(await request('/me', bank, signal), options.token ? undefined : bank)
  const caughtWrite = (error: unknown) => {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    const problem = error instanceof HttpProblem ? error : new HttpProblem(failure('The server response could not be verified. Refresh to check the outcome before submitting again.'), true)
    return { ok: false as const, error: problem.detail, ...(problem.uncertain ? { retrySameRequest: true } : {}) }
  }

  return {
    async load(bank, signal, tradeId) {
      try {
        const authenticated = await identity(bank, signal)
        const actualBank = authenticated.bank
        const parties = authenticated.parties
        const trades = unique(list(await request('/trades', actualBank, signal)).map(item => parseTrade(item, parties, actualBank)), trade => trade.tradeId)
          .sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt) || a.tradeId.localeCompare(b.tradeId))
        // Read holdings AFTER trade status, so a confirmed settlement never uses a pre-status balance read.
        const holdings = unique(list(await request('/holdings', actualBank, signal)).map(item => parseHolding(item, actualBank, parties)), holding => holding.contractId)
        const trade = tradeId === undefined ? trades[0] ?? null : trades.find(item => item.tradeId === tradeId) ?? null
        return { bank: actualBank, partyIds: parties, holdings, trades, trade, pendingTrades: pendingFor(trades, actualBank), auditEvents: [], feeEstimate: null, lastError: null }
      } catch (error) {
        if (error instanceof HttpProblem || error instanceof DOMException) throw error
        throw new Error(`The API data could not be verified. ${error instanceof Error ? error.message : 'Refresh to try again.'}`)
      }
    },
    async act(command, signal) {
      try {
        const result = object(await request(`/trades/${encodeURIComponent(command.tradeId)}/${command.action}`, command.bank, signal,
          { key: command.requestId, body: command.action === 'approve' ? { cashHoldingId: null } : command.action === 'reject' ? { reason: command.reason?.trim() || null } : {} }))
        const expected = command.action === 'approve' ? 'SETTLED' : command.action === 'reject' ? 'REJECTED' : 'WITHDRAWN'
        if (result.ok !== true || result.tradeId !== command.tradeId || result.status !== expected) throw new Error('Unconfirmed action response.')
        return { ok: true, tradeId: command.tradeId, status: expected, replayed: bool(result.replayed) }
      } catch (error) { return caughtWrite(error) }
    },
    async propose(command, signal) {
      // Resolve identity before writing. IDs are never inferred from a string prefix.
      let parties: PartyIds
      try {
        const current = await identity(command.bank, signal)
        if (current.bank !== command.bank) {
          return { ok: false, beforeSubmit: true, error: { status: 'FAILED', errorCode: 'E_UNAUTHORIZED', message: 'Your bank changed. Refresh your holdings and open a new proposal.' } }
        }
        parties = current.parties
      }
      catch (error) {
        if (error instanceof DOMException && error.name === 'AbortError') throw error
        if (error instanceof HttpProblem) return { ok: false, beforeSubmit: true, error: error.detail }
        return { ok: false, beforeSubmit: true, error: failure(error instanceof Error ? error.message : 'Could not read the current bank identity.') }
      }
      try {
        const { request: input } = command
        const body = { ...(input.tradeId ? { tradeId: input.tradeId } : {}), buyer: input.buyer, bondHoldingId: input.bondHoldingId,
          bondLeg: { instrument: 'MOCK-BOND', issuer: input.bondLeg.issuer, quantity: normalizeAmount(input.bondLeg.quantity) },
          cashLeg: { instrument: 'MOCK-CASH', issuer: input.cashLeg.issuer, amount: normalizeAmount(input.cashLeg.amount) } }
        const result = object(await request('/trades', command.bank, signal, { key: command.requestId, body }))
        const trade = parseTrade(result, parties, command.bank)
        if (input.tradeId && trade.tradeId !== input.tradeId) throw new Error('Unexpected proposal ID.')
        return { ok: true, trade, replayed: result.replayed === undefined ? false : bool(result.replayed) }
      } catch (error) { return caughtWrite(error) }
    },
  }
}
