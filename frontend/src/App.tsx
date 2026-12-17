import { useState } from 'react'
import { ActionDialog } from './components/ActionDialog.tsx'
import { ProposalDialog } from './components/ProposalDialog.tsx'
import { PendingTrades } from './components/PendingTrades.tsx'
import { HoldingsDashboard } from './components/HoldingsDashboard.tsx'
import { ActivityTable, BankSelector, FeeEstimatePanel, SettlementProgress, TradeCard, bankName } from './components/Dashboard.tsx'
import { Icon } from './components/Icon.tsx'
import type { Trade, TradeAction } from './types.ts'
import { useDashboard } from './useDashboard.ts'

const navigation = [
  { id: 'overview', label: 'Overview', icon: 'overview' },
  { id: 'holdings', label: 'Holdings', icon: 'overview' },
  { id: 'pending-trades', label: 'Pending trades', icon: 'trade' },
  { id: 'trade', label: 'Trade proposal', icon: 'trade' },
  { id: 'activity', label: 'Trade activity', icon: 'activity' },
  { id: 'fees', label: 'Fee estimate', icon: 'fees' },
] as const

export default function App() {
  const dashboard = useDashboard()
  const { bank, data, busy, loading, loadError } = dashboard
  const [activeSection, setActiveSection] = useState<string>('overview')
  const [decision, setDecision] = useState<{ action: TradeAction; trade: Trade } | null>(null)
  const [proposalOpen, setProposalOpen] = useState(false)
  const unavailable = busy || loading || Boolean(loadError)

  function openDecision(action: TradeAction) {
    if (!unavailable && data?.trade) setDecision({ action, trade: structuredClone(data.trade) })
  }

  return (
    <>
      <a className="skip" href="#overview">Skip to dashboard</a>
      <div className="app">
        <aside className="sidebar">
          <a className="brand" href="#overview" aria-label="Canton settlement overview">
            <span className="brand-symbol" aria-hidden="true">C</span>
            <span><span className="brand-name">canton</span><span className="brand-caption">Settlement demo</span></span>
          </a>
          <p className="nav-caption eyebrow">Workspace</p>
          <nav className="nav-list" aria-label="Dashboard sections">
            {navigation.map(item => <a key={item.id} href={`#${item.id}`} className={activeSection === item.id ? 'active' : ''}
              aria-current={activeSection === item.id ? 'location' : undefined} onClick={() => setActiveSection(item.id)}>
              <Icon name={item.icon} />{item.label}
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
            <p className="breadcrumbs"><span>Workspace</span><span aria-hidden="true">/</span><span>Settlement overview</span></p>
            <span className="mobile-brand">canton / demo</span>
            <div className="topbar-right"><span className="topbar-label">Mock data</span><span className="avatar" aria-label={bankName(bank)}>{bank === 'BankA' ? 'A' : 'B'}</span></div>
          </header>
          <main className="content" id="overview" tabIndex={-1}>
            <div className="page-heading">
              <div><h1>Settlement overview</h1><p>A bond-for-cash exchange between two institutions.</p></div>
              <div className="heading-actions">
                <BankSelector bank={bank} disabled={busy} onChange={dashboard.selectBank} />
                {bank === 'BankA' && <button type="button" className="btn primary" disabled={unavailable || !data} onClick={() => setProposalOpen(true)}>New proposal</button>}
              </div>
            </div>
            <div className="preview-bar">
              <p className="preview-intro"><strong>Mock demo</strong><span>No live transactions. Reloading resets data.</span></p>
              <div className="preview-control">
                <label htmlFor="scenario">Load example</label>
                <select id="scenario" value={dashboard.scenario} disabled={busy} onChange={event => {
                  const next = dashboard.scenarios.find(item => item.id === event.target.value)
                  if (next) dashboard.selectScenario(next.id)
                }}>
                  {dashboard.scenarios.map(scenario => <option key={scenario.id} value={scenario.id}>{scenario.label}</option>)}
                </select>
                <button type="button" className="btn reset-button" disabled={busy || loading} onClick={dashboard.reset}>Reset</button>
              </div>
            </div>
            {loadError && <div className="error load-error" role="alert"><p>{loadError}</p><button type="button" className="btn" disabled={busy || loading} onClick={dashboard.refresh}>Retry refresh</button></div>}
            {dashboard.notice && <p className="success-notice" role="status">{dashboard.notice}</p>}
            <HoldingsDashboard bank={bank} holdings={data?.holdings ?? []} loading={loading} busy={busy} error={loadError} updatedAt={dashboard.updatedAt} onRefresh={dashboard.refresh} />
            <PendingTrades trades={data?.pendingTrades ?? []} bank={bank} selectedId={data?.trade?.tradeId ?? null} disabled={busy || loading} loading={loading} error={loadError} onSelect={dashboard.selectTrade} onRefresh={dashboard.refresh} />
            {data && <>
              <div className="dashboard-grid">
                <div className="main-column">
                  {data.trade ? <TradeCard data={data} busy={unavailable} onAction={openDecision} /> : <section className="panel panel-inner empty-trade" id="trade" aria-labelledby="trade-title">
                    <span className="eyebrow">Start a trade</span>
                    <h2 id="trade-title">{data.pendingTrades.length ? 'Select a proposal' : 'No proposal selected'}</h2>
                    <p>{data.pendingTrades.length ? 'Choose Review from the pending trades list above.' : bank === 'BankA' ? 'Offer your bonds to Bank B in exchange for simulated cash.' : 'Switch to Bank A to create a proposal. You can return here to review it.'}</p>
                    {bank === 'BankA' && <button type="button" className="btn primary" disabled={unavailable} onClick={() => setProposalOpen(true)}>New proposal</button>}
                  </section>}
                  <ActivityTable events={data.auditEvents} />
                </div>
                <div className="rail">
                  <SettlementProgress data={data} />
                  <FeeEstimatePanel estimate={data.feeEstimate} />
                </div>
              </div>
            </>}
            <footer className="footer"><span>NUS FinTech Society · Canton settlement demo</span><span>Mock data · Local session only</span></footer>
          </main>
        </div>
      </div>
      {decision && <ActionDialog key={`${decision.trade.tradeId}:${decision.action}`} action={decision.action} trade={decision.trade} bank={bank} busy={busy} onConfirm={dashboard.act} onClose={() => setDecision(null)} />}
      {proposalOpen && data && <ProposalDialog bank={bank} holdings={data.holdings} busy={busy} onConfirm={dashboard.propose} onClose={() => setProposalOpen(false)} />}
    </>
  )
}
