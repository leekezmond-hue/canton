import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import fixtureJson from './mocks/data/settlement.json'
import { createMockApi } from './mocks/api.ts'
import { createHttpApi } from './api/http.ts'
import { createDashboardController } from './lib/dashboard-controller.ts'
import type { Bank, MockFixture, ScenarioId } from './types.ts'

const fixture = fixtureJson as MockFixture
const mode = import.meta.env.VITE_DATA_MODE === 'mock' ? 'mock' : 'api'

export function useDashboard(paused = false) {
  const [source, setSource] = useState(() => ({ id: fixture.defaultScenario, bank: 'BankA' as Bank,
    api: mode === 'mock' ? createMockApi(fixture, fixture.defaultScenario) : createHttpApi({ baseUrl: import.meta.env.VITE_API_BASE_URL || '' }) }))
  const controller = useMemo(() => createDashboardController(source.api, source.bank), [source])
  const snapshot = useSyncExternalStore(controller.subscribe, controller.getSnapshot)

  useEffect(() => { void controller.start(); return () => controller.stop() }, [controller])
  useEffect(() => {
    if (mode !== 'api' || paused) return
    const poll = () => { if (!document.hidden) void controller.refresh(true) }
    const timer = setInterval(poll, 5000)
    document.addEventListener('visibilitychange', poll)
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', poll) }
  }, [controller, paused])

  function selectScenario(id: ScenarioId) {
    if (mode === 'mock' && !snapshot.busy && !snapshot.pendingRequest) setSource({ id, bank: snapshot.bank, api: createMockApi(fixture, id) })
  }
  return { ...snapshot, mode, scenarios: fixture.scenarios, scenario: source.id,
    selectBank: controller.selectBank, selectTrade: controller.selectTrade, act: controller.act, propose: controller.propose,
    retryPending: controller.retryPending, refresh: () => controller.refresh(), selectScenario, reset: () => selectScenario(source.id) }
}
