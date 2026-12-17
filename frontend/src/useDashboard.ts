import { useEffect, useRef, useState } from 'react'
import fixtureJson from './mocks/data/settlement.json'
import { canAct } from './lib/trades.ts'
import { createMockApi } from './mocks/api.ts'
import type { ActionFeedback, Bank, DashboardData, DecisionRequest, MockFixture, ProposalRequest, ProposalResult, ScenarioId } from './types.ts'

const fixture = fixtureJson as MockFixture
const isCancelled = (error: unknown) => error instanceof DOMException && error.name === 'AbortError'

export function useDashboard() {
  const [bank, setBank] = useState<Bank>(fixture.defaultBank)
  const [source, setSource] = useState(() => ({ id: fixture.defaultScenario, api: createMockApi(fixture, fixture.defaultScenario) }))
  const [data, setData] = useState<DashboardData | null>(null)
  const [updatedAt, setUpdatedAt] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [revision, setRevision] = useState(0)
  const selectedTradeId = useRef<string | undefined>(undefined)
  const focusTrade = useRef(false)
  const acting = useRef(false)
  const readOperation = useRef<AbortController | null>(null)
  const operation = useRef<AbortController | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    readOperation.current = controller
    setData(null)
    setUpdatedAt(null)
    setLoading(true)
    setLoadError(null)
    source.api.load(bank, controller.signal, selectedTradeId.current)
      .then(result => {
        if (controller.signal.aborted) return
        setData(result)
        setUpdatedAt(new Date().toISOString())
        if (result.trade) selectedTradeId.current = result.trade.tradeId
        if (focusTrade.current) {
          focusTrade.current = false
          requestAnimationFrame(() => document.getElementById('trade-status')?.focus())
        }
      })
      .catch((error: unknown) => { if (!controller.signal.aborted && !isCancelled(error)) setLoadError('The dashboard could not be loaded. Retry to refresh this session.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [source, bank, revision])

  useEffect(() => () => operation.current?.abort(), [])

  function selectBank(next: Bank) {
    if (!acting.current && next !== bank) {
      readOperation.current?.abort()
      setData(null)
      setUpdatedAt(null)
      setLoading(true)
      setNotice(null)
      setBank(next)
    }
  }
  function selectScenario(id: ScenarioId) {
    if (!acting.current) {
      readOperation.current?.abort()
      selectedTradeId.current = undefined
      setData(null)
      setUpdatedAt(null)
      setLoading(true)
      setNotice(null)
      setSource({ id, api: createMockApi(fixture, id) })
    }
  }
  function refresh() {
    if (acting.current || loading) return
    readOperation.current?.abort()
    setData(null)
    setUpdatedAt(null)
    setLoading(true)
    setRevision(value => value + 1)
  }
  function selectTrade(tradeId: string) {
    if (acting.current || loading || !data?.pendingTrades.some(trade => trade.tradeId === tradeId)) return
    if (data.trade?.tradeId === tradeId) {
      document.getElementById('trade-status')?.focus()
      return
    }
    selectedTradeId.current = tradeId
    focusTrade.current = true
    setNotice(null)
    refresh()
  }

  async function act(command: DecisionRequest): Promise<ActionFeedback | null> {
    if (loading || acting.current) return null
    if (!data?.trade || data.trade.tradeId !== command.tradeId) return { ok: false, error: { status: 'FAILED', errorCode: 'E_TRADE_NOT_PENDING', message: 'Reopen the selected trade before making a decision.' } }
    if (!canAct(data.trade, bank, command.action)) return { ok: false, error: { status: 'FAILED', errorCode: data.trade.status === 'PENDING_APPROVAL' ? 'E_UNAUTHORIZED' : 'E_TRADE_NOT_PENDING', message: 'This action is not available to the selected bank for this trade.' } }
    acting.current = true
    setBusy(true)
    setLoadError(null)
    setNotice(null)
    const controller = new AbortController()
    operation.current = controller
    try {
      const outcome = await source.api.act({ ...command, bank }, controller.signal)
      selectedTradeId.current = command.tradeId
      try {
        const result = await source.api.load(bank, controller.signal, command.tradeId)
        if (!controller.signal.aborted) {
          setData(outcome.ok ? result : { ...result, lastError: outcome.error })
          setUpdatedAt(new Date().toISOString())
        }
      } catch (error: unknown) {
        if (!isCancelled(error)) {
          setData(null)
          setUpdatedAt(null)
          setLoadError(outcome.ok ? 'The decision was confirmed, but the updated dashboard could not be loaded. Refresh to view it.' : 'The decision was refused. Refresh to load the current trade and holdings.')
        }
      }
      if (!controller.signal.aborted && outcome.ok) {
        const resultLabel = { SETTLED: 'settled', REJECTED: 'rejected', WITHDRAWN: 'withdrawn', PENDING_APPROVAL: 'pending' }[outcome.status]
        setNotice(`${command.tradeId} ${resultLabel}.`)
      }
      return controller.signal.aborted ? null : outcome
    } catch (error: unknown) {
      if (isCancelled(error)) return null
      setUpdatedAt(null)
      setLoadError('The decision outcome could not be confirmed. Retry in the dialog, or refresh before making another decision.')
      return { ok: false, retrySameRequest: true, error: { status: 'FAILED', errorCode: 'E_LEDGER_ERROR', message: 'The outcome is unknown. Retry to check the same request; it will not submit a second decision.' } }
    } finally {
      acting.current = false
      if (!controller.signal.aborted) setBusy(false)
      operation.current = null
    }
  }

  async function propose(request: ProposalRequest, requestId: string): Promise<ProposalResult | null> {
    if (!data || loading || acting.current) return null
    acting.current = true
    setBusy(true)
    setLoadError(null)
    const controller = new AbortController()
    operation.current = controller
    try {
      const outcome = await source.api.propose({ bank, request, requestId }, controller.signal)
      if (outcome.ok) {
        selectedTradeId.current = outcome.trade.tradeId
        const result = await source.api.load(bank, controller.signal, outcome.trade.tradeId)
        if (!controller.signal.aborted) {
          setData(result)
          setUpdatedAt(new Date().toISOString())
          setNotice('Proposal created. Switch to Bank B to review it.')
        }
      }
      return outcome
    } catch (error: unknown) {
      if (isCancelled(error)) return null
      setUpdatedAt(null)
      setLoadError('The proposal outcome could not be confirmed. Refresh to load the current trades and holdings.')
      return { ok: false, error: { status: 'FAILED', errorCode: 'E_LEDGER_ERROR', message: 'The mock proposal could not finish. Your form is preserved; try again.' } }
    } finally {
      acting.current = false
      if (!controller.signal.aborted) setBusy(false)
      operation.current = null
    }
  }

  return { bank, data, updatedAt, loading, busy, loadError, notice, scenario: source.id, scenarios: fixture.scenarios, selectBank, selectScenario, selectTrade, refresh, reset: () => selectScenario(source.id), act, propose }
}
