import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import fixtureJson from './mocks/data/settlement.json'
import { createMockApi } from './mocks/api.ts'
import { createHttpApi } from './api/http.ts'
import { createAuthSession } from './lib/auth-session.ts'
import { createDashboardController } from './lib/dashboard-controller.ts'
import type { Bank, MockFixture, ScenarioId } from './types.ts'

const fixture = fixtureJson as MockFixture
const mode = import.meta.env.VITE_DATA_MODE === 'mock' ? 'mock' : 'api'

export function useDashboard(paused = false) {
  const session = useRef(createAuthSession()).current
  const [credentialError, setCredentialError] = useState<string | null>(null)
  const makeHttpApi = (token: string | null, version = session.current().version) => createHttpApi({
    baseUrl: import.meta.env.VITE_API_BASE_URL || '',
    token,
    onAuthError: message => { if (session.isCurrent(version)) setCredentialError(message) },
  })
  const [source, setSource] = useState(() => ({ id: fixture.defaultScenario, bank: 'BankA' as Bank, token: session.current().token,
    api: mode === 'mock' ? createMockApi(fixture, fixture.defaultScenario) : makeHttpApi(null) }))
  const controller = useMemo(() => createDashboardController(source.api, source.bank), [source])
  const snapshot = useSyncExternalStore(controller.subscribe, controller.getSnapshot)

  useEffect(() => {
    if (mode === 'api' && !source.token) return
    void controller.start()
    return () => controller.stop()
  }, [controller, source.token])
  useEffect(() => {
    if (mode !== 'api' || paused) return
    const poll = () => { if (!document.hidden) void controller.refresh(true) }
    const timer = setInterval(poll, 5000)
    document.addEventListener('visibilitychange', poll)
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', poll) }
  }, [controller, paused])

  function selectScenario(id: ScenarioId) {
    if (mode === 'mock' && !snapshot.busy && !snapshot.pendingRequest) setSource({ id, bank: snapshot.bank, token: null, api: createMockApi(fixture, id) })
  }
  function setCredential(value: string) {
    const next = session.login(value)
    const token = next.token
    setCredentialError(null)
    setSource(previous => ({ ...previous, token, api: mode === 'mock' ? previous.api : makeHttpApi(token, next.version) }))
  }
  function logout() {
    if (mode === 'mock') return
    const next = session.logout()
    controller.logout()
    setCredentialError(null)
    setSource({ id: fixture.defaultScenario, bank: 'BankA', token: null, api: makeHttpApi(null, next.version) })
  }
  return { ...snapshot, mode, scenarios: fixture.scenarios, scenario: source.id,
    token: source.token, credentialError, setCredential, logout,
    selectBank: mode === 'mock' ? controller.selectBank : () => {}, selectTrade: controller.selectTrade, act: controller.act, propose: controller.propose,
    retryPending: controller.retryPending, refresh: () => controller.refresh(), selectScenario, reset: () => selectScenario(source.id) }
}
