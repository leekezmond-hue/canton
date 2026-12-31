import { formatAmount } from '../lib/amounts.ts'
import { summarizeHoldings } from '../lib/holdings.ts'
import type { HoldingsOverview } from '../lib/holdings.ts'
import type { Bank, Holding, PartyIds } from '../types.ts'
import { bankName } from './Dashboard.tsx'
import { Icon } from './Icon.tsx'
import { Loading } from './Feedback.tsx'

export function HoldingsDashboard({ bank, holdings, loading, busy, refreshing = false, partyIds, error, updatedAt, onRefresh, mock }: {
  bank: Bank
  holdings: Holding[]
  loading: boolean
  busy: boolean
  refreshing?: boolean
  partyIds?: PartyIds
  error: string | null
  updatedAt: string | null
  onRefresh: () => void
  mock: boolean
}) {
  let overview: HoldingsOverview | null = null
  let displayError = error
  if (!loading && !error) {
    try { overview = summarizeHoldings(holdings, bank) }
    catch { displayError = 'Holdings could not be calculated from the returned data. Refresh to try again.' }
  }

  return <section className="holdings-dashboard" id="holdings" aria-labelledby="holdings-title" aria-busy={loading || busy || refreshing}>
    <div className="section-label holdings-heading">
      <h2 id="holdings-title">Your holdings · {bankName(bank)}</h2>
      <div className="holdings-refresh">
        {!loading && !displayError && updatedAt && <p>{!mock && 'Auto-refresh 5s · '}Updated <time dateTime={updatedAt} title={updatedAt}>{new Date(updatedAt).toISOString().slice(11, 19)} UTC</time></p>}
        {!error && <button type="button" className="btn" disabled={loading || busy || refreshing} onClick={onRefresh} aria-label="Refresh dashboard">
          {refreshing ? <Loading label="Refreshing…" /> : <><Icon name="refresh" />Refresh</>}
        </button>}
      </div>
    </div>
    {loading ? <div className="panel loading-state"><Loading label={`Loading ${bankName(bank)}’s holdings…`} /></div> : displayError ?
      <div className="panel holdings-unavailable">{error ? 'Balances are hidden until the next successful refresh.' : displayError}</div> : overview && <>
        {busy && <p className="holdings-update" role="status">Waiting for confirmation. Showing the last confirmed balances.</p>}
        {overview.groups.length ? <>
          <div className="holdings">
            {overview.groups.map(group => <article className="holding-card holding-summary" key={group.key}>
              <div className="holding-summary-heading">
                <h3 className="asset-heading"><span aria-hidden="true" className={`asset-symbol ${group.instrument === 'MOCK-CASH' ? 'cash' : ''}`}>{group.instrument === 'MOCK-CASH' ? '$' : 'B'}</span>{group.instrument}</h3>
                <span className="holding-record-count">{group.holdingCount} {group.holdingCount === 1 ? 'holding' : 'holdings'}</span>
              </div>
              <p className="holding-issuer">Issuer <span title={group.issuer}>{group.issuer === partyIds?.BondIssuer ? 'BondIssuer' : group.issuer === partyIds?.CashIssuer ? 'CashIssuer' : group.issuer}</span></p>
              <dl className="holding-balances">
                <div className="holding-total"><dt>Total owned</dt><dd className="holding-value number">{formatAmount(group.total)}</dd></div>
                <div><dt>Available</dt><dd className="number available-amount">{formatAmount(group.available)}</dd></div>
                <div><dt>Reserved</dt><dd className={`number ${group.reserved !== '0' ? 'reserved-amount' : ''}`}>{formatAmount(group.reserved)}</dd></div>
              </dl>
            </article>)}
          </div>
          {overview.groups.some(group => group.instrument === 'MOCK-CASH' && group.holdingCount > 1) && <p className="holdings-note">Cash may be spread across separate holdings. Approval requires one cash holding that covers the full payment.</p>}
          <details className="panel holding-details">
            <summary>Individual holdings <span>({overview.holdings.length})</span></summary>
            <p className="holdings-note">Total owned includes reserved assets. Reserved holdings cannot be used in another trade.</p>
            <div className="table-wrap" role="region" aria-label="Individual holdings" tabIndex={0}>
              <table className="holdings-table">
                <caption className="sr-only">Owned holdings for {bankName(bank)}, including issuer, owner, contract ID, quantity and availability</caption>
                <thead><tr><th scope="col">Asset / issuer</th><th scope="col">Owner</th><th scope="col">Contract ID</th><th scope="col">Amount</th><th scope="col">Availability</th></tr></thead>
                <tbody>{overview.holdings.map(holding => <tr key={holding.contractId}>
                  <td><strong>{holding.instrument}</strong><span className="holding-detail-text">{holding.issuer}</span></td>
                  <td><span className="holding-detail-text mono">{holding.owner === 'BankA' || holding.owner === 'BankB' ? partyIds?.[holding.owner] ?? holding.owner : holding.owner}</span></td>
                  <td><span className="holding-detail-text mono">{holding.contractId}</span></td>
                  <td className="number">{formatAmount(holding.amount)}</td>
                  <td><span className={`holding-availability ${holding.locked ? 'locked' : ''}`}>{holding.locked ? 'Reserved' : holding.amount === '0' ? 'Empty' : 'Available'}</span></td>
                </tr>)}</tbody>
              </table>
            </div>
          </details>
        </> : <div className="panel empty-state" role="status"><strong>No owned holdings</strong><p>No asset holdings were returned for {bankName(bank)}.</p></div>}
      </>}
  </section>
}
