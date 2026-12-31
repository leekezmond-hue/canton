import { canAct } from './trades.ts'
import type { ActionCommand, ActionFeedback, ApiError, Bank, DashboardApi, DashboardData, DecisionRequest, ProposalCommand, ProposalFeedback, ProposalRequest, TradeStatus } from '../types.ts'

export interface DashboardSnapshot {
  bank: Bank
  hasLoaded: boolean
  data: DashboardData | null
  loading: boolean
  refreshing: boolean
  busy: boolean
  pendingRequest: boolean
  updatedAt: string | null
  loadError: string | null
  notice: string | null
  retryError: ApiError | null
}
type Write = { kind: 'action'; command: ActionCommand } | { kind: 'proposal'; command: ProposalCommand }
const message = (error: unknown) => error instanceof Error ? error.message : 'The dashboard could not be loaded.'
const failed = (text: string): ActionFeedback => ({ ok: false, error: { status: 'FAILED', errorCode: 'E_LEDGER_ERROR', message: text } })

/** Coordinates reads and writes independently of React, so stale reads and retries are testable. */
export function createDashboardController(api: DashboardApi, initialBank: Bank = 'BankA', now = () => new Date().toISOString()) {
  let state: DashboardSnapshot = { bank: initialBank, hasLoaded: false, data: null, loading: true, refreshing: false, busy: false, pendingRequest: false, updatedAt: null, loadError: null, notice: null, retryError: null }
  const listeners = new Set<() => void>()
  let selectedId: string | undefined
  let read: AbortController | null = null
  let write: AbortController | null = null
  let pending: Write | null = null
  let lastError: { tradeId: string; error: ApiError } | null = null
  let active = false
  const publish = (next: Partial<DashboardSnapshot>) => {
    state = { ...state, ...next }
    for (const listener of listeners) listener()
  }
  const abandonRead = () => { read?.abort(); read = null }
  const publishData = (data: DashboardData) => {
    if (data.trade) selectedId = data.trade.tradeId
    const rememberedError = data.trade?.status === 'PENDING_APPROVAL' && lastError?.tradeId === data.trade.tradeId ? lastError.error : data.lastError
    // A read can resolve a lost POST response without submitting another command.
    if (pending) {
      const id = pending.kind === 'action' ? pending.command.tradeId : pending.command.request.tradeId
      const found = (data.trades ?? [...data.pendingTrades, ...(data.trade ? [data.trade] : [])]).find(trade => trade.tradeId === id)
      if (found && (pending.kind === 'proposal' || found.status !== 'PENDING_APPROVAL')) {
        pending = null
        publish({ pendingRequest: false, notice: `${found.tradeId}: ${found.status.toLowerCase().replaceAll('_', ' ')} confirmed by refresh.` })
      }
    }
    publish({ bank: data.bank, hasLoaded: true, data: { ...data, lastError: rememberedError }, updatedAt: now(), loadError: null, loading: false, refreshing: false })
  }

  async function refresh(background = false) {
    if (!active || state.busy || (background && (read || state.loading || !state.hasLoaded))) return
    abandonRead()
    const controller = new AbortController()
    read = controller
    const bank = state.bank
    // Keep the confirmed view mounted during refresh, including history filters.
    // A failed read still removes the entire snapshot, including old balances.
    if (state.data || (background && state.loadError)) publish({ refreshing: true })
    else publish({ loading: true, refreshing: false, data: null, updatedAt: null, loadError: null })
    try {
      const result = await api.load(bank, controller.signal, selectedId)
      if (active && read === controller && !controller.signal.aborted) publishData(result)
    } catch (error) {
      if (active && read === controller && !controller.signal.aborted) publish({ data: null, updatedAt: null, loadError: message(error), loading: false, refreshing: false })
    } finally { if (read === controller) read = null }
  }

  async function runWrite<T extends ActionFeedback | ProposalFeedback>(intent: Write, execute: (signal: AbortSignal) => Promise<T>): Promise<T | null> {
    if (!active || state.busy) return null
    if (pending && JSON.stringify(pending) !== JSON.stringify(intent)) return null
    abandonRead()
    const controller = new AbortController()
    write = controller
    publish({ busy: true, refreshing: false, loadError: state.data ? null : state.loadError, notice: null, retryError: null })
    try {
      let outcome: T
      try { outcome = await execute(controller.signal) }
      catch (error) {
        if (controller.signal.aborted) return null
        outcome = { ...failed(message(error)), retrySameRequest: true } as T
      }
      if (!active || controller.signal.aborted) return null
      if (outcome.retrySameRequest) {
        pending = structuredClone(intent)
        selectedId = intent.kind === 'action' ? intent.command.tradeId : intent.command.request.tradeId
        publish({ pendingRequest: true, data: null, updatedAt: null, loadError: 'The request outcome is unknown. Refresh to check it, or retry the same request.' })
        return outcome
      }
      pending = null
      publish({ pendingRequest: false })
      const id = intent.kind === 'action' ? intent.command.tradeId : outcome.ok && 'trade' in outcome ? outcome.trade.tradeId : selectedId
      selectedId = id
      if (!outcome.ok && intent.kind === 'action') lastError = { tradeId: intent.command.tradeId, error: outcome.error }
      else if (outcome.ok) lastError = null
      if (outcome.ok) {
        const label = 'trade' in outcome ? 'proposal created' : outcome.status.toLowerCase().replaceAll('_', ' ')
        publish({ notice: `${id}: ${label} confirmed.` })
      }
      // Read after both success and a known refusal; never change balances locally.
      try {
        const result = await api.load(state.bank, controller.signal, id)
        if (!active || controller.signal.aborted) return null
        if (outcome.ok) {
          const expected: TradeStatus | null = 'trade' in outcome ? null : outcome.status
          if (!result.trade || (expected && result.trade.status !== expected)) throw new Error('The confirmed result is not available in the latest read yet.')
        }
        publishData(result)
      } catch (error) {
        if (!controller.signal.aborted) publish({ data: null, updatedAt: null, loading: false, refreshing: false,
          loadError: `${outcome.ok ? 'The request was confirmed, but the dashboard could not be refreshed.' : 'The request was refused and current balances could not be refreshed.'} ${message(error)} Refreshing will not repeat the request.` })
      }
      return outcome
    } finally {
      if (write === controller) {
        write = null
        if (active) publish({ busy: false })
      }
    }
  }

  async function act(request: DecisionRequest): Promise<ActionFeedback | null> {
    const intent: Write = { kind: 'action', command: { ...request, bank: state.bank } }
    const retry = pending && JSON.stringify(pending) === JSON.stringify(intent)
    if (!retry) {
      if (state.loading || state.refreshing || state.loadError || pending) return null
      if (!state.data?.trade || state.data.trade.tradeId !== request.tradeId || !canAct(state.data.trade, state.bank, request.action)) {
        return { ok: false, error: { status: 'FAILED', errorCode: 'E_TRADE_NOT_PENDING', message: 'Refresh and review the current trade before making a decision.' } }
      }
    }
    return runWrite(intent, signal => api.act(intent.command, signal))
  }

  async function propose(request: ProposalRequest, requestId: string): Promise<ProposalFeedback | null> {
    const command: ProposalCommand = { bank: state.bank, requestId, request: { ...request, tradeId: request.tradeId || `trade-${requestId}` } }
    const intent: Write = { kind: 'proposal', command }
    const retry = pending && JSON.stringify(pending) === JSON.stringify(intent)
    if (!retry && (state.loading || state.refreshing || state.loadError || !state.data || pending)) return null
    return runWrite(intent, async signal => {
      const result = await api.propose(command, signal)
      // Losing connectivity before a retry reaches POST cannot resolve the original write.
      if (retry && !result.ok && result.beforeSubmit) return { ...result, retrySameRequest: true }
      return result
    })
  }

  return {
    getSnapshot: () => state,
    subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener) } },
    start() { active = true; return refresh() },
    stop() { active = false; abandonRead(); write?.abort(); write = null },
    logout() {
      active = false
      abandonRead()
      write?.abort()
      write = null
      pending = null
      selectedId = undefined
      lastError = null
      publish({ hasLoaded: false, data: null, loading: false, refreshing: false, busy: false, pendingRequest: false,
        updatedAt: null, loadError: null, notice: null, retryError: null })
    },
    refresh,
    selectBank(bank: Bank) {
      if (state.busy || pending || bank === state.bank) return
      abandonRead()
      lastError = null
      publish({ bank, data: null, updatedAt: null, loading: true, refreshing: false, loadError: null, notice: null, retryError: null })
      void refresh()
    },
    selectTrade(id: string) {
      if (state.busy || state.loading || state.refreshing || state.loadError || pending || !(state.data?.trades ?? state.data?.pendingTrades)?.some(trade => trade.tradeId === id)) return
      if (id !== selectedId) lastError = null
      selectedId = id
      publish({ notice: null, retryError: null })
      return refresh()
    },
    act, propose,
    async retryPending() {
      if (!pending) return null
      const result = await (pending.kind === 'action' ? act(pending.command) : propose(pending.command.request, pending.command.requestId))
      // This retry was initiated from the banner, after the original dialog closed.
      if (active && result && !result.ok && !result.retrySameRequest && !state.data?.lastError) publish({ retryError: result.error })
      return result
    },
    dismissRetryError() { publish({ retryError: null }) },
  }
}
