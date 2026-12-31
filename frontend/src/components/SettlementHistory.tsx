import { useState } from 'react'
import { formatAmount } from '../lib/amounts.ts'
import { historyFor } from '../lib/trades.ts'
import type { HistoryFilter } from '../lib/trades.ts'
import type { Bank, Trade } from '../types.ts'
import { bankName, statusLabels, TradeStatusBadge } from './Dashboard.tsx'
import { Icon } from './Icon.tsx'

const outcomes = ['SETTLED', 'REJECTED', 'WITHDRAWN'] as const

function UtcTime({ value }: { value: string }) {
  const iso = new Date(value).toISOString()
  return <time dateTime={value} className="number">{iso.slice(0, 10)} <small>{iso.slice(11, 19)}</small></time>
}

export function SettlementHistory({ trades, bank, selectedId, disabled, onSelect }: {
  trades: Trade[]
  bank: Bank
  selectedId?: string
  disabled: boolean
  onSelect: (id: string) => void
}) {
  const [outcome, setOutcome] = useState<HistoryFilter>('ALL')
  const [query, setQuery] = useState('')
  const rows = historyFor(trades, bank, outcome, query)
  const filtered = Boolean(query.trim()) || outcome !== 'ALL'

  return <section className="panel history-panel" id="history" aria-labelledby="history-title">
    <div className="history-heading">
      <div>
        <h2 id="history-title">Settlement history <span className="pending-count" aria-live="polite">{rows.length}</span></h2>
        <p>Closed trades for {bankName(bank)}, newest proposals first.</p>
      </div>
      <div className="history-controls">
        <label className="history-search"><Icon name="search" />
          <span className="sr-only">Search by trade ID</span>
          <input type="search" placeholder="Search by trade ID" value={query} onChange={event => setQuery(event.target.value)} />
        </label>
        <label><span className="sr-only">Filter by outcome</span>
          <select value={outcome} onChange={event => setOutcome(event.target.value as HistoryFilter)}>
            <option value="ALL">All outcomes</option>
            {outcomes.map(value => <option key={value} value={value}>{statusLabels[value]}</option>)}
          </select>
        </label>
      </div>
    </div>
    {rows.length ? <div className="table-wrap" role="region" aria-label="Closed trades" tabIndex={0}>
      <table className="history-table">
        <caption className="sr-only">Closed proposals. Settlement time applies only to settled trades.</caption>
        <thead><tr>
          <th scope="col">Trade ID</th><th scope="col">Bonds</th><th scope="col">Total cash</th>
          <th scope="col">Created · UTC</th><th scope="col">Settled · UTC</th>
          <th scope="col">Outcome</th><th scope="col"><span className="sr-only">Details</span></th>
        </tr></thead>
        <tbody>{rows.map(trade => <tr key={trade.tradeId} className={trade.tradeId === selectedId ? 'selected-trade' : undefined}>
          <th scope="row">
            <span className="mono pending-id">{trade.tradeId}</span>
            <span className="pending-parties">{bankName(trade.seller)} → {bankName(trade.buyer)}</span>
          </th>
          <td className="number" data-label="Bonds">{formatAmount(trade.bondLeg.quantity)}<small>MOCK-BOND</small></td>
          <td className="number" data-label="Total cash">{formatAmount(trade.cashLeg.amount)}<small>MOCK-CASH</small></td>
          <td data-label="Created · UTC"><UtcTime value={trade.createdAt} /></td>
          <td data-label="Settled · UTC">{trade.status === 'SETTLED' && trade.settledAt ? <UtcTime value={trade.settledAt} /> : '—'}</td>
          <td data-label="Outcome"><TradeStatusBadge status={trade.status} /></td>
          <td><button className="btn" type="button" aria-label={`View ${trade.tradeId}`}
            aria-current={trade.tradeId === selectedId ? 'true' : undefined} disabled={disabled}
            onClick={() => onSelect(trade.tradeId)}>View <Icon name="arrow" /></button></td>
        </tr>)}</tbody>
      </table>
    </div> : <div className="empty-state" role="status">
      {filtered ? <><p>No trades match these filters.</p>
        <button type="button" className="btn" onClick={() => { setQuery(''); setOutcome('ALL') }}>Clear filters</button></>
        : <p>Settled, rejected and withdrawn trades will appear here.</p>}
    </div>}
  </section>
}
