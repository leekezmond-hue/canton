import type { ErrorCode } from '../types.ts'

export const errorLabels: Record<ErrorCode, string> = {
  E_INSUFFICIENT_FUNDS: 'Not enough cash to settle this trade.',
  E_UNAUTHORIZED: 'This bank cannot perform that action.',
  E_TRADE_NOT_PENDING: 'This trade is no longer awaiting approval.',
  E_DUPLICATE_REQUEST: 'This request conflicts with an earlier request.',
  E_REQUEST_IN_PROGRESS: 'This request is already being processed. Retry the same request shortly.',
  E_LEDGER_ERROR: 'The operation could not be completed.',
  E_WRONG_ASSET: 'No matching asset holding is available.',
  E_ASSET_LOCKED: 'These bonds are already reserved for another trade.',
}
