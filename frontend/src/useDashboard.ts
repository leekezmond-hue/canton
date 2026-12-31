import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import fixtureJson from './mocks/data/settlement.json'
import { createMockApi } from './mocks/api.ts'
import { createHttpApi } from './api/http.ts'
import { createDashboardController } from './lib/dashboard-controller.ts'
import type { MockFixture, ScenarioId } from './types.ts'

const fixture = fixtureJson as MockFixture
export const mockMode = import.meta.env.VITE_DATA_MODE === 'mock'

// A new login mounts a new workspace. The controller and polling belong only
// to that workspace, including requests that were in flight when it closed.
export function useDashboard(token: string | null, onAuthError: (message: string) => void, paused: boolean) {
  const [source, setSource] = useState(() => ({
    id: fixture.defaultScenario, bank: fixture.defaultBank,
    api: mockMode ? createMockApi(fixture, fixture.defaultScenario) : createHttpApi({
      baseUrl: import.meta.env.VITE_API_BASE_URL || '', token, onAuthError,
    }),
  }))
  const controller = useMemo(() => createDashboardController(source.api, source.bank), [source])
  const snapshot = useSyncExternalStore(controller.subscribe, controller.getSnapshot)

  useEffect(() => {
    void controller.start()
    return () => controller.stop()
  }, [controller])

  useEffect(() => {
    if (mockMode || paused) return
    const poll = () => { if (!document.hidden) void controller.refresh(true) }
    const timer = setInterval(poll, 5000)
    document.addEventListener('visibilitychange', poll)
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', poll) }
  }, [controller, paused])

  function selectScenario(id: ScenarioId) {
    if (mockMode && !snapshot.busy && !snapshot.pendingRequest) {
      setSource({ id, bank: snapshot.bank, api: createMockApi(fixture, id) })
    }
  }

  return {
    ...snapshot, scenarios: fixture.scenarios, scenario: source.id,
    selectBank: controller.selectBank, selectTrade: controller.selectTrade,
    act: controller.act, propose: controller.propose, retryPending: controller.retryPending,
    dismissRetryError: controller.dismissRetryError,
    refresh: () => controller.refresh(), logout: controller.logout,
    selectScenario, reset: () => selectScenario(source.id),
  }
}
