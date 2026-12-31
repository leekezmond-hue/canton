import { formatAmount } from '../lib/amounts.ts'
import type { Bank, Trade } from '../types.ts'
import { bankName } from './Dashboard.tsx'
import { Loading } from './Feedback.tsx'

export function PendingTrades({ trades, bank, selectedId, disabled, loading, error, onSelect, mock }: {
  trades: Trade[]
  bank: Bank
  selectedId: string | null
  disabled: boolean
  loading: boolean
  error: string | null
  onSelect: (tradeId: string) => void
  mock: boolean
}) {
  return <section className="panel pending-panel" id="pending-trades" aria-labelledby="pending-title" aria-busy={loading}>
    <div className="pending-heading">
      <h2 id="pending-title">Pending trades <span className="pending-count">{loading || error ? '—' : trades.length}</span></h2>
      {trades.length > 0 && <p>{bank === 'BankB' ? 'Review a proposal to approve or reject it.' : 'Awaiting a decision from Bank B.'}</p>}
    </div>
    {loading ? <p className="empty-state"><Loading label="Loading pending trades…" /></p> : error ? <p className="empty-state">Pending trades are unavailable.</p> : trades.length ? <div className="table-wrap" role="region" aria-label="Pending proposals" tabIndex={0}>
      <table className="pending-table">
        <caption className="sr-only">Pending proposals involving {bankName(bank)}, newest first</caption>
        <thead><tr><th scope="col">Proposal</th><th scope="col">Bonds</th><th scope="col">Total cash</th><th scope="col">Created · UTC</th><th scope="col">Review</th></tr></thead>
        <tbody>{trades.map(trade => <tr key={trade.tradeId} className={trade.tradeId === selectedId ? 'selected-trade' : undefined}>
          <th scope="row"><span className="mono pending-id">{trade.tradeId}</span><span className="pending-parties">{bankName(trade.seller)} → {bankName(trade.buyer)}</span></th>
          <td className="number" data-label="Bonds">{formatAmount(trade.bondLeg.quantity)}<small>MOCK-BOND</small></td>
          <td className="number" data-label="Total cash">{formatAmount(trade.cashLeg.amount)}<small>MOCK-CASH</small></td>
          <td className="number" data-label="Created · UTC"><time dateTime={trade.createdAt}>{new Date(trade.createdAt).toISOString().slice(0, 10)}<small>{new Date(trade.createdAt).toISOString().slice(11, 19)}</small></time></td>
          <td><button type="button" className="btn" disabled={disabled} aria-label={`Review ${trade.tradeId}`} aria-current={trade.tradeId === selectedId ? 'true' : undefined} onClick={() => onSelect(trade.tradeId)}>{trade.tradeId === selectedId ? 'Selected' : 'Review'}</button></td>
        </tr>)}</tbody>
      </table>
    </div> : <div className="empty-state" role="status">
      {bank === 'BankA' ? 'No proposals are waiting for approval.' : mock
        ? 'Switch to Bank A to create a proposal, then return here to review it.'
        : 'New proposals appear here automatically. To propose, sign in with Bank A’s token in a separate tab.'}
    </div>}
  </section>
}
