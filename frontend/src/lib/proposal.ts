import type { ApiError, Bank, Holding, ProposalRequest } from '../types.ts'
import { isPositiveAmount, normalizeAmount } from './amounts.ts'

export interface ProposalFields { buyer: string; bondHoldingId: string; cashAmount: string }
export type ProposalFieldErrors = Partial<Record<keyof ProposalFields, string>>
export type ProposalValidation = { ok: true; request: ProposalRequest } | {
  ok: false; fields: ProposalFieldErrors; error?: ApiError
}

/** Validation shared by the form and mock adapter; the server must validate again. */
export function validateProposal(fields: ProposalFields, seller: Bank, holdings: Holding[]): ProposalValidation {
  const errors: ProposalFieldErrors = {}
  let error: ApiError | undefined
  const buyer = fields.buyer
  if ((buyer !== 'BankA' && buyer !== 'BankB') || buyer === seller) errors.buyer = 'Choose the other bank as the buyer.'
  const holding = holdings.find(item => item.contractId === fields.bondHoldingId && item.owner === seller && item.instrument === 'MOCK-BOND')
  if (!holding || !isPositiveAmount(holding.amount)) {
    errors.bondHoldingId = 'Select an owned bond holding with a positive quantity.'
    error = { status: 'FAILED', errorCode: 'E_WRONG_ASSET', message: errors.bondHoldingId }
  } else if (holding.locked) {
    errors.bondHoldingId = 'This holding is reserved. Choose an unlocked holding.'
    error = { status: 'FAILED', errorCode: 'E_ASSET_LOCKED', message: errors.bondHoldingId }
  }
  if (!isPositiveAmount(fields.cashAmount)) {
    errors.cashAmount = 'Enter an amount greater than 0, with up to 18 integer and 10 decimal digits.'
  }
  if (Object.keys(errors).length || !holding || (buyer !== 'BankA' && buyer !== 'BankB')) return { ok: false, fields: errors, error }
  return {
    ok: true,
    request: {
      buyer,
      bondHoldingId: holding.contractId,
      bondLeg: { instrument: 'MOCK-BOND', issuer: holding.issuer, quantity: normalizeAmount(holding.amount) },
      cashLeg: { instrument: 'MOCK-CASH', issuer: 'CashIssuer', amount: normalizeAmount(fields.cashAmount) },
    },
  }
}
