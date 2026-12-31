import { useState } from 'react'
import { ActionDialog } from './components/ActionDialog.tsx'
import { CredentialEntry } from './components/CredentialEntry.tsx'
import { Loading, TradeError } from './components/Feedback.tsx'
import { ProposalDialog } from './components/ProposalDialog.tsx'
import { PendingTrades } from './components/PendingTrades.tsx'
import { SettlementHistory } from './components/SettlementHistory.tsx'
import { HoldingsDashboard } from './components/HoldingsDashboard.tsx'
import { ActivityTable, BankSelector, FeeEstimatePanel, SettlementProgress, TradeCard, bankName } from './components/Dashboard.tsx'
import { Icon, Mark } from './components/Icon.tsx'
import { createAuthSession } from './lib/auth-session.ts'
import { signInError } from './lib/errors.ts'
import type { Bank, Holding, Trade, TradeAction } from './types.ts'
import { mockMode, useDashboard } from './useDashboard.ts'

const navigation = [
  { id: 'overview', label: 'Overview', icon: 'overview' },
  { id: 'holdings', label: 'Holdings', icon: 'holdings' },
  { id: 'pending-trades', label: 'Pending trades', icon: 'pending' },
  { id: 'trade', label: 'Trade details', icon: 'trade' },
  { id: 'history', label: 'Settlement history', icon: 'history' },
  { id: 'activity', label: 'Trade activity', icon: 'activity' },
  { id: 'fees', label: 'Fee estimate', icon: 'fees' },
] as const

export default function App() {
  const [session] = useState(() => createAuthSession())
  const [identity, setIdentity] = useState(session.current)
  const [error, setError] = useState<string | null>(null)

  if (!mockMode && !identity.token) {
    return <CredentialEntry error={error} onSubmit={value => {
      setError(null)
      setIdentity(session.login(value))
    }} />
  }

  // The key scopes all UI state (including modal snapshots) to one login.
  return <Workspace key={identity.version} token={identity.token} endSession={message => {
    if (!session.isCurrent(identity.version)) return
    setError(message ? signInError(message) : null)
    setIdentity(session.logout())
  }} />
}

function Workspace({ token, endSession }: { token: string | null; endSession: (message?: string) => void }) {
  const [activeSection, setActiveSection] = useState('overview')
  const [decision, setDecision] = useState<{ action: TradeAction; trade: Trade } | null>(null)
  const [proposal, setProposal] = useState<{ bank: Bank; holdings: Holding[] } | null>(null)
  const dashboard = useDashboard(token, endSession, Boolean(decision || proposal))
  const { bank, data, busy, loading, loadError, refreshing, pendingRequest } = dashboard
  const waiting = busy || loading || refreshing
  const unavailable = waiting || pendingRequest || Boolean(loadError)
  function logout() {
    dashboard.logout()
    endSession()
  }

  // No placeholder bank identity while the first authenticated read is pending.
  if (!mockMode && !dashboard.hasLoaded) {
    return <CredentialEntry error={loadError} onRetry={dashboard.refresh} onCancel={logout} />
  }

  function openProposal() {
    if (!unavailable && data && bank === 'BankA') setProposal({ bank, holdings: structuredClone(data.holdings) })
  }
  async function reviewTrade(id: string) {
    if (unavailable) return
    await dashboard.selectTrade(id)
    requestAnimationFrame(() => {
      const status = document.getElementById('trade-status')
      if (status) {
        status.focus({ preventScroll: true })
        document.getElementById('trade')?.scrollIntoView({ block: 'nearest' })
        setActiveSection('trade')
      } else document.getElementById('read-error')?.focus()
    })
  }
  function openDecision(action: TradeAction) {
    if (!unavailable && data?.trade) setDecision({ action, trade: structuredClone(data.trade) })
  }

  const links = navigation.filter(item => {
    if (item.id === 'trade') return Boolean(data?.trade)
    if (item.id === 'fees') return mockMode && data?.feeEstimate
    if (item.id === 'activity') return mockMode && data?.trade
    if (item.id === 'history') return Boolean(data)
    return true
  })
  const active = links.some(item => item.id === activeSection) ? activeSection : 'overview'

  return (
    <>
      <a className="skip" href="#overview">Skip to dashboard</a>
      <div className="app">
        <aside className="sidebar">
          <a className="brand" href="#overview" onClick={() => setActiveSection('overview')} aria-label="Canton settlement overview">
            <Mark /><span><span className="brand-name">canton</span><span className="brand-caption">Settlement demo</span></span>
          </a>
          <p className="nav-caption eyebrow">Workspace</p>
          <nav className="nav-list" aria-label="Dashboard sections">
            {links.map(item => <a key={item.id} href={`#${item.id}`} className={active === item.id ? 'active' : ''}
              aria-current={active === item.id ? 'location' : undefined} onClick={() => setActiveSection(item.id)}>
              <Icon name={item.icon} />{item.label}
              {item.id === 'pending-trades' && Boolean(data?.pendingTrades.length) && <span className="nav-count">{data?.pendingTrades.length}</span>}
            </a>)}
          </nav>
          <div className="sidebar-bottom">
            <p className="small">NUS FinTech Society</p><p className="project-caption">Canton team project</p>
            <div className="sidebar-rule" />
            <p className="small"><span className="demo-dot" />Simulated assets only</p>
          </div>
        </aside>
        <div className="workspace">
          <header className="topbar">
            <span className="mobile-brand"><Mark />canton</span>
            <div className="topbar-label">{mockMode ? 'Mock data' : 'Local Canton'} <span>· Simulated assets</span></div>
            <div className="topbar-right">
              <div className="bank-profile">
                <span className="avatar"><Icon name="bank" /></span>
                <span>{bankName(bank)} <small>{bank === 'BankA' ? 'Seller' : 'Buyer'}</small></span>
              </div>
              {!mockMode && <button type="button" className="btn" onClick={logout}>Log out</button>}
            </div>
          </header>
          <main className="content" id="overview" tabIndex={-1}>
            <div className="page-heading">
              <div><h1>Settlement overview</h1><p>Delivery versus payment · Simulated bonds and cash</p></div>
              <div className="heading-actions">
                {mockMode && <BankSelector bank={bank} disabled={busy || pendingRequest} onChange={dashboard.selectBank} />}
                {bank === 'BankA' && <button type="button" className="btn primary" disabled={unavailable || !data} onClick={openProposal}>
                  <Icon name="plus" />New proposal
                </button>}
              </div>
            </div>
            {mockMode && <div className="preview-bar">
              <p className="preview-intro"><strong>Mock demo</strong><span>Reloading resets this example.</span></p>
              <div className="preview-control">
                <label htmlFor="scenario">Load example</label>
                <select id="scenario" value={dashboard.scenario} disabled={busy || pendingRequest} onChange={event => {
                  const next = dashboard.scenarios.find(item => item.id === event.target.value)
                  if (next) dashboard.selectScenario(next.id)
                }}>
                  {dashboard.scenarios.map(scenario => <option key={scenario.id} value={scenario.id}>{scenario.label}</option>)}
                </select>
                <button type="button" className="btn reset-button" disabled={busy || loading || pendingRequest} onClick={dashboard.reset}>Reset</button>
              </div>
            </div>}
            {dashboard.notice && <p className="success-notice" role="status">{dashboard.notice}</p>}
            {dashboard.retryError && <div className="retry-feedback">
              <TradeError error={dashboard.retryError} />
              <button type="button" className="btn" onClick={dashboard.dismissRetryError}>Dismiss</button>
            </div>}
            {(pendingRequest || loadError) && <div id="read-error" tabIndex={-1} className={`load-error ${pendingRequest ? 'waiting-notice' : 'error'}`} role="alert">
              <div>
                <strong>{pendingRequest ? 'Awaiting confirmation' : 'Dashboard unavailable'}</strong>
                <p>{pendingRequest ? 'Check the latest status, or retry the original request with the same ID.' : loadError}</p>
              </div>
              <div className="actions">
                <button type="button" className="btn" disabled={waiting} onClick={dashboard.refresh}>
                  {refreshing || loading ? <Loading label="Refreshing…" /> : pendingRequest ? 'Check status' : 'Retry refresh'}
                </button>
                {pendingRequest && <button className="btn" type="button" disabled={waiting} onClick={() => { void dashboard.retryPending() }}>
                  {busy ? <Loading label="Retrying…" /> : 'Retry previous request'}
                </button>}
              </div>
            </div>}
            <HoldingsDashboard bank={bank} holdings={data?.holdings ?? []} loading={loading} busy={busy}
              refreshing={refreshing} partyIds={data?.partyIds} error={loadError} updatedAt={dashboard.updatedAt}
              onRefresh={dashboard.refresh} mock={mockMode} />
            <PendingTrades trades={data?.pendingTrades ?? []} bank={bank} selectedId={data?.trade?.tradeId ?? null}
              disabled={unavailable} loading={loading} error={loadError} onSelect={reviewTrade} mock={mockMode} />
            {data && <>
              {data.trade && <div className="dashboard-grid">
                <TradeCard data={data} busy={unavailable} onAction={openDecision} />
                <SettlementProgress data={data} />
              </div>}
              <SettlementHistory key={bank} trades={data.trades ?? []} bank={bank} selectedId={data.trade?.tradeId}
                disabled={unavailable} onSelect={reviewTrade} />
              {mockMode && <div className="dashboard-grid mock-details">
                {data.trade && <ActivityTable events={data.auditEvents} />}
                {data.feeEstimate && <FeeEstimatePanel estimate={data.feeEstimate} />}
              </div>}
            </>}
            <footer className="footer"><span>NUS FinTech Society · Canton settlement demo</span><span>{mockMode ? 'Mock data · Local session only' : 'FastAPI · Simulated assets on the local ledger'}</span></footer>
          </main>
        </div>
      </div>
      {decision && <ActionDialog key={`${decision.trade.tradeId}:${decision.action}`} mock={mockMode} action={decision.action}
        trade={decision.trade} bank={bank} busy={busy} needsRefresh={Boolean(loadError) && !pendingRequest}
        onConfirm={dashboard.act} onClose={() => setDecision(null)} />}
      {proposal && <ProposalDialog mock={mockMode} bank={proposal.bank} holdings={proposal.holdings} bondIssuerId={data?.partyIds?.BondIssuer}
        busy={busy} needsRefresh={Boolean(loadError) && !pendingRequest} onConfirm={dashboard.propose} onClose={() => setProposal(null)} />}
    </>
  )
}
