import { useEffect, useRef, useState } from 'react'
import fixtureJson from './mocks/data/settlement.json'
import { createMockApi } from './mocks/api.ts'
import type { Bank, DashboardData, MockFixture, ScenarioId, TradeAction } from './types.ts'

const fixture = fixtureJson as MockFixture
const isCancelled = (error: unknown) => error instanceof DOMException && error.name === 'AbortError'

export function useDashboard() {
  const [bank, setBank] = useState<Bank>(fixture.defaultBank)
  const [source, setSource] = useState(() => ({ id: fixture.defaultScenario, api: createMockApi(fixture, fixture.defaultScenario) }))
  const [data, setData] = useState<DashboardData | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const acting = useRef(false)
  const operation = useRef<AbortController | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    setData(null)
    setLoading(true)
    setLoadError(null)
    source.api.load(bank, controller.signal)
      .then(result => { if (!controller.signal.aborted) setData(result) })
      .catch((error: unknown) => { if (!isCancelled(error)) setLoadError('The mock data could not be loaded. Try resetting the sample.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [source, bank])

  useEffect(() => () => operation.current?.abort(), [])

  function selectBank(next: Bank) {
    if (!acting.current && next !== bank) {
      setData(null)
      setLoading(true)
      setBank(next)
    }
  }
  function selectScenario(id: ScenarioId) {
    if (!acting.current) {
      setData(null)
      setLoading(true)
      setSource({ id, api: createMockApi(fixture, id) })
    }
  }

  async function act(action: TradeAction, reason?: string) {
    if (!data || loading || acting.current) return
    acting.current = true
    setBusy(true)
    setLoadError(null)
    const controller = new AbortController()
    operation.current = controller
    try {
      const outcome = await source.api.act({ bank, tradeId: data.trade.tradeId, action, reason, requestId: crypto.randomUUID() }, controller.signal)
      const result = await source.api.load(bank, controller.signal)
      if (!controller.signal.aborted) setData(outcome.ok ? result : { ...result, lastError: outcome.error })
    } catch (error: unknown) {
      if (!isCancelled(error)) setLoadError('The mock action could not finish. Reset the sample to try again.')
    } finally {
      acting.current = false
      if (!controller.signal.aborted) setBusy(false)
      operation.current = null
    }
  }

  return { bank, data, loading, busy, loadError, scenario: source.id, scenarios: fixture.scenarios, selectBank, selectScenario, reset: () => selectScenario(source.id), act }
}
