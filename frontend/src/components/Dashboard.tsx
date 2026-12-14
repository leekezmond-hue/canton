import { formatAmount } from '../lib/amounts.ts'
import type { AuditEvent, Bank, DashboardData, FeeEstimate, Holding, TradeAction, TradeStatus } from '../types.ts'
import { Icon } from './Icon.tsx'

export const bankName = (bank: Bank) => bank === 'BankA' ? 'Bank A' : 'Bank B'
const statusLabels: Record<TradeStatus, string> = {
  PENDING_APPROVAL: 'Pending approval', SETTLED: 'Settled', REJECTED: 'Rejected', WITHDRAWN: 'Withdrawn',
}
const statusClasses: Record<TradeStatus, string> = {
  PENDING_APPROVAL: 'pending', SETTLED: 'settled', REJECTED: 'rejected', WITHDRAWN: 'withdrawn',
}

export function BankSelector({ bank, disabled, onChange }: { bank: Bank; disabled: boolean; onChange: (bank: Bank) => void }) {
  return (
    <div className="bank-picker">
      <span className="picker-label" id="bank-picker-label">Demo perspective</span>
      <div className="segments" role="group" aria-labelledby="bank-picker-label">
        {(['BankA', 'BankB'] as const).map(item => (
          <button key={item} type="button" aria-pressed={bank === item} disabled={disabled} onClick={() => onChange(item)}>
            {bankName(item)} <span>{item === 'BankA' ? 'Seller' : 'Buyer'}</span>
          </button>
        ))}
      </div>
    </div>
  )
}

export function HoldingsCards({ bank, holdings }: { bank: Bank; holdings: Holding[] }) {
  return (
    <section aria-labelledby="holdings-title">
      <div className="section-label">
        <h2 id="holdings-title">Your holdings · {bankName(bank)}</h2>
        <p>Simulated assets</p>
      </div>
      <div className="holdings">
        {holdings.map(holding => (
          <article className="holding-card" key={holding.contractId}>
            <div>
              <h3 className="asset-heading">
                <span aria-hidden="true" className={`asset-symbol ${holding.instrument === 'MOCK-CASH' ? 'cash' : ''}`}>
                  {holding.instrument === 'MOCK-CASH' ? '$' : 'B'}
                </span>
                {holding.instrument}
              </h3>
              <p className="holding-value number">{formatAmount(holding.amount)}</p>
              <div className="holding-bottom">
                <span>{holding.locked ? '0' : formatAmount(holding.amount)} available</span>
                {holding.locked && <span className="reserved">{formatAmount(holding.amount)} reserved</span>}
              </div>
            </div>
            <p className="issuer">Issued by<span>{holding.issuer}</span></p>
          </article>
        ))}
      </div>
    </section>
  )
}

export function TradeCard({ data, busy, onAction }: { data: DashboardData; busy: boolean; onAction: (action: TradeAction) => void }) {
  const { trade, bank, lastError } = data
  const pending = trade.status === 'PENDING_APPROVAL'
  const buyer = bank === trade.buyer
  return (
    <section className="panel" id="trade" aria-labelledby="trade-title" aria-busy={busy}>
      <div className="panel-inner">
        <div className="panel-heading">
          <div><h2 id="trade-title">Trade proposal</h2><p className="mono">{trade.tradeId}</p></div>
          <span id="trade-status" tabIndex={-1} role="status" className={`badge ${statusClasses[trade.status]}`}>{statusLabels[trade.status]}</span>
        </div>
        <div className="exchange">
          <div className="party">
            <div className="party-top"><span className="party-role">Seller</span>{!buyer && <span className="you">YOU</span>}</div>
            <p className="party-name">{bankName(trade.seller)}</p>
            <p className="leg number">{formatAmount(trade.bondLeg.quantity)}<span className="instrument">{trade.bondLeg.instrument}</span></p>
          </div>
          <span className="exchange-symbol"><Icon name="trade" /></span>
          <div className="party">
            <div className="party-top"><span className="party-role">Buyer</span>{buyer && <span className="you">YOU</span>}</div>
            <p className="party-name">{bankName(trade.buyer)}</p>
            <p className="leg number">{formatAmount(trade.cashLeg.amount)}<span className="instrument">{trade.cashLeg.instrument}</span></p>
          </div>
        </div>
        <dl className="trade-facts">
          <div><dt>Price per bond</dt><dd>{formatAmount(trade.unitPrice)} MOCK-CASH</dd></div>
          <div><dt>Settlement method</dt><dd>Delivery versus payment</dd></div>
        </dl>
        <p className="atomic-note"><Icon name="shield" />Both assets move together, or neither moves.</p>
        {lastError && (
          <div className="error" role="alert">
            <strong>Action failed · {trade.status === 'PENDING_APPROVAL' ? 'trade still pending' : statusLabels[trade.status].toLowerCase()}</strong>
            <p>{lastError.message}</p><span className="error-code mono">{lastError.errorCode}</span>
          </div>
        )}
      </div>
      <div className="action-footer">
        {pending ? <>
          <p className="action-hint">{buyer ? 'Review the terms before making a decision.' : 'Waiting for Bank B. You can withdraw this proposal.'}</p>
          <div className="actions">
            {buyer ? <>
              <button type="button" className="btn danger" disabled={busy} onClick={() => onAction('reject')}>Reject</button>
              <button type="button" className="btn primary" disabled={busy} onClick={() => onAction('approve')}>Approve trade</button>
            </> : <button type="button" className="btn" disabled={busy} onClick={() => onAction('withdraw')}>Withdraw proposal</button>}
          </div>
        </> : <p className="terminal-note"><Icon name="shield" />
          {trade.status === 'SETTLED' ? 'Settlement complete. Your holdings have been updated.' : 'Proposal closed. The seller’s bonds are available again.'}
        </p>}
      </div>
    </section>
  )
}

export function SettlementProgress({ data }: { data: DashboardData }) {
  const { trade, lastError, auditEvents } = data
  const pending = trade.status === 'PENDING_APPROVAL'
  const settled = trade.status === 'SETTLED'
  const reason = auditEvents.findLast(event => event.action === 'REJECT' && event.outcome === 'OK')?.detail.reason
  const steps = [
    { title: 'Proposal created', detail: 'Bank A reserved the bonds for this trade.', state: 'done' },
    { title: pending ? 'Awaiting Bank B' : settled ? 'Bank B approved' : statusLabels[trade.status],
      detail: pending ? lastError ? 'The attempt failed. Approval is still pending.' : 'The buyer can approve or reject.' : reason || (settled ? 'The trade terms were accepted.' : 'The seller withdrew the proposal.'),
      state: pending ? 'active' : 'done' },
    { title: pending ? 'Settlement' : settled ? 'Assets exchanged' : 'Bonds released',
      detail: pending ? 'Holdings update only after confirmation.' : settled ? 'Bonds and cash moved together in this demo.' : 'No assets transferred between banks.',
      state: pending ? '' : 'done' },
  ]
  return (
    <section className="panel panel-inner" aria-labelledby="progress-title">
      <h2 id="progress-title">Settlement progress</h2>
      <ol className="lifecycle">
        {steps.map((step, index) => <li key={index}>
          <span className={`step-dot ${step.state}`} aria-hidden="true">{step.state === 'done' ? '✓' : index + 1}</span>
          <p className="step-title">{step.title}</p><p className="step-detail">{step.detail}</p>
        </li>)}
      </ol>
    </section>
  )
}

const eventLabels: Record<AuditEvent['action'], string> = {
  PROPOSE: 'Trade proposed', VIEW: 'Proposal viewed', APPROVE: 'Approval attempted', REJECT: 'Trade rejected', WITHDRAW: 'Proposal withdrawn',
}

export function ActivityTable({ events }: { events: AuditEvent[] }) {
  return (
    <section className="panel" id="activity" aria-labelledby="activity-title">
      <div className="activity-heading"><h2 id="activity-title">Trade activity</h2><span>All times UTC</span></div>
      <div className="table-wrap">
        <table>
          <caption className="sr-only">Events for the displayed trade</caption>
          <thead><tr><th scope="col">Event</th><th scope="col">Actor</th><th scope="col">Time</th><th scope="col">Result</th></tr></thead>
          <tbody>{events.map(event => <tr key={event.id}>
            <td><span className="event-name">{event.outcome !== 'OK' ? `${event.action.toLowerCase()} attempt` : event.action === 'APPROVE' ? 'Trade settled' : eventLabels[event.action]}</span>
              {(event.detail.reason || event.detail.message) && <span className="audit-detail">{event.detail.reason || event.detail.message}</span>}
            </td>
            <td>{bankName(event.actor)}</td>
            <td className="number"><time dateTime={event.at}>{new Date(event.at).toISOString().slice(11, 19)}<span className="audit-date">{new Date(event.at).toISOString().slice(0, 10)}</span></time></td>
            <td><span className={`result ${event.outcome !== 'OK' ? 'fail' : event.action === 'VIEW' ? 'neutral' : ''}`} title={event.outcome}>
              {event.outcome === 'OK' ? 'OK' : event.outcome === 'E_INSUFFICIENT_FUNDS' ? 'Insufficient funds' : 'Failed'}
            </span></td>
          </tr>)}</tbody>
        </table>
        {events.length === 0 && <p className="empty-state">No activity for this trade yet.</p>}
      </div>
    </section>
  )
}

export function FeeEstimatePanel({ estimate }: { estimate: FeeEstimate }) {
  return (
    <section className="panel panel-inner" id="fees" aria-labelledby="fee-title">
      <div className="fee-heading"><h2 id="fee-title">Fee estimate</h2><span className="estimate-tag">{estimate.calibrated ? 'Calibrated' : 'Uncalibrated'}</span></div>
      <p className="fee-intro">{estimate.scope}</p>
      <p className="fee-value number"><strong>${estimate.feeUsd}</strong><span>USD · illustrative</span></p>
      <dl className="fee-list">
        <div><dt>Ledger transactions</dt><dd>{estimate.txCount}</dd></div>
        <div><dt>Traffic bytes</dt><dd>{estimate.trafficBytes.toLocaleString('en-US')}</dd></div>
        <div><dt>CC burned</dt><dd>{estimate.ccBurned}</dd></div>
        <div><dt>CC rewarded</dt><dd>{estimate.ccRewarded}</dd></div>
        <div className="net"><dt>Net CC cost</dt><dd>{estimate.netCc}</dd></div>
      </dl>
      <details className="assumptions"><summary>Assumptions · {estimate.assumptionsDate}</summary><p>{estimate.assumptions}</p></details>
    </section>
  )
}
