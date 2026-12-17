import { formatAmount } from '../lib/amounts.ts'
import type { Bank, Trade } from '../types.ts'
import { bankName } from './Dashboard.tsx'

export function PendingTrades({ trades, bank, selectedId, disabled, loading, error, onSelect, onRefresh }: {
  trades: Trade[]
  bank: Bank
  selectedId: string | null
  disabled: boolean
  loading: boolean
  error: string | null
  onSelect: (tradeId: string) => void
  onRefresh: () => void
}) {
  return <section className="panel pending-panel" id="pending-trades" aria-labelledby="pending-title" aria-busy={loading}>
    <div className="pending-heading">
      <div><h2 id="pending-title">Pending trades <span className="pending-count">{loading || error ? '—' : trades.length}</span></h2>
        <p>{bank === 'BankB' ? 'Choose a proposal to review and decide.' : 'Your proposals awaiting the buyer’s decision.'}</p></div>
      <button type="button" className="btn" disabled={disabled || loading} onClick={onRefresh}>Refresh</button>
    </div>
    {loading ? <p className="empty-state" role="status">Loading pending trades…</p> : error ? <p className="empty-state">Pending trades are unavailable. Refresh to load their current status.</p> : trades.length ? <div className="table-wrap">
      <table className="pending-table">
        <caption className="sr-only">Pending proposals involving {bankName(bank)}, newest first</caption>
        <thead><tr><th scope="col">Proposal</th><th scope="col">Bonds</th><th scope="col">Total cash</th><th scope="col">Created · UTC</th><th scope="col">Review</th></tr></thead>
        <tbody>{trades.map(trade => <tr key={trade.tradeId} className={trade.tradeId === selectedId ? 'selected-trade' : undefined}>
          <th scope="row"><span className="mono pending-id">{trade.tradeId}</span><span className="pending-parties">{bankName(trade.seller)} → {bankName(trade.buyer)}</span></th>
          <td className="number">{formatAmount(trade.bondLeg.quantity)}<small>MOCK-BOND</small></td>
          <td className="number">{formatAmount(trade.cashLeg.amount)}<small>MOCK-CASH</small></td>
          <td className="number"><time dateTime={trade.createdAt}>{new Date(trade.createdAt).toISOString().slice(11, 19)}<small>{new Date(trade.createdAt).toISOString().slice(0, 10)}</small></time></td>
          <td><button type="button" className="btn" disabled={disabled} aria-label={`Review ${trade.tradeId}`} aria-current={trade.tradeId === selectedId ? 'true' : undefined} onClick={() => onSelect(trade.tradeId)}>{trade.tradeId === selectedId ? 'Selected' : 'Review'}</button></td>
        </tr>)}</tbody>
      </table>
    </div> : <div className="empty-state" role="status"><strong>No pending trades</strong><p>{bank === 'BankA' ? 'Create a proposal to start a new trade.' : 'New proposals from Bank A will appear here.'}</p></div>}
  </section>
}
