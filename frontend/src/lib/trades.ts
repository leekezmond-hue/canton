import type { Bank, Trade, TradeAction } from '../types.ts'

export const isTradeParty = (trade: Trade, bank: Bank): boolean => trade.seller === bank || trade.buyer === bank

export function pendingFor(trades: Trade[], bank: Bank): Trade[] {
  return trades.filter(trade => isTradeParty(trade, bank) && trade.status === 'PENDING_APPROVAL')
    .sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt) || a.tradeId.localeCompare(b.tradeId))
}

export type HistoryFilter = 'ALL' | Exclude<Trade['status'], 'PENDING_APPROVAL'>

// Rejections and withdrawals have no completion timestamp in the API.
// Use creation time for a consistent order across all outcomes.
export function historyFor(trades: readonly Trade[], bank: Bank, outcome: HistoryFilter = 'ALL', query = ''): Trade[] {
  const search = query.trim().toLowerCase()
  return trades.filter(trade =>
    isTradeParty(trade, bank) && trade.status !== 'PENDING_APPROVAL' &&
    (outcome === 'ALL' || trade.status === outcome) &&
    trade.tradeId.toLowerCase().includes(search)
  ).sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt) || a.tradeId.localeCompare(b.tradeId))
}

export function canAct(trade: Trade, bank: Bank, action: TradeAction): boolean {
  return trade.status === 'PENDING_APPROVAL' && bank === (action === 'withdraw' ? trade.seller : trade.buyer)
}
