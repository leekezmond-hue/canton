import type { Holding } from '../types.ts'
import { normalizeAmount, sumAmounts } from './amounts.ts'

export interface HoldingSummary {
  key: string
  instrument: Holding['instrument']
  issuer: string
  total: string
  available: string
  reserved: string
  holdingCount: number
}

export interface HoldingsOverview {
  holdings: Holding[]
  groups: HoldingSummary[]
}

/** Summarize only exact ownership matches. Different issuers remain separate. */
export function summarizeHoldings(holdings: readonly Holding[], owner: string): HoldingsOverview {
  const owned = holdings.filter(holding => holding.owner === owner)
    .map(holding => ({ ...holding, amount: normalizeAmount(holding.amount) }))
  const ids = new Set<string>()
  const groups = new Map<string, Holding[]>()
  for (const holding of owned) {
    if (!holding.contractId || ids.has(holding.contractId)) throw new Error('Holdings contain a missing or duplicate contract ID.')
    ids.add(holding.contractId)
    const key = JSON.stringify([holding.instrument, holding.issuer])
    const group = groups.get(key) ?? []
    group.push(holding)
    groups.set(key, group)
  }
  const summaries = [...groups].map(([key, group]): HoldingSummary => ({
    key, instrument: group[0].instrument, issuer: group[0].issuer,
    total: sumAmounts(group.map(holding => holding.amount)),
    available: sumAmounts(group.filter(holding => !holding.locked).map(holding => holding.amount)),
    reserved: sumAmounts(group.filter(holding => holding.locked).map(holding => holding.amount)),
    holdingCount: group.length,
  }))
  const order = (a: Pick<Holding, 'instrument' | 'issuer'>, b: Pick<Holding, 'instrument' | 'issuer'>) =>
    a.instrument.localeCompare(b.instrument) || a.issuer.localeCompare(b.issuer)
  return {
    groups: summaries.sort(order),
    holdings: owned.sort((a, b) => order(a, b) || a.contractId.localeCompare(b.contractId)),
  }
}
