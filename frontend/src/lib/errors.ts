import type { ApiError, ErrorCode } from '../types.ts'
import { formatAmount } from './amounts.ts'

export const errorLabels: Record<ErrorCode, string> = {
  E_INSUFFICIENT_FUNDS: 'Not enough cash to settle this trade.',
  E_UNAUTHORIZED: 'This bank cannot perform that action.',
  E_TRADE_NOT_PENDING: 'This trade is no longer awaiting approval.',
  E_DUPLICATE_REQUEST: 'This request conflicts with an earlier request.',
  E_REQUEST_IN_PROGRESS: 'This request is still processing.',
  E_LEDGER_ERROR: 'The operation could not be completed.',
  E_WRONG_ASSET: 'No matching asset holding is available.',
  E_ASSET_LOCKED: 'These bonds are already reserved for another trade.',
}

export function tradeError(error: ApiError, uncertain = false, cashAmount?: string) {
  if (uncertain) return {
    title: error.errorCode === 'E_REQUEST_IN_PROGRESS' ? errorLabels.E_REQUEST_IN_PROGRESS : 'Outcome not confirmed',
    next: 'Refresh to check the result, or retry the same request. Do not start a new trade.',
  }
  const recovery: Record<ErrorCode, string> = {
    E_INSUFFICIENT_FUNDS: `The buyer needs one cash holding covering ${cashAmount ? formatAmount(cashAmount) + ' MOCK-CASH' : 'the full payment'}. No assets moved. The proposal stays pending.`,
    E_UNAUTHORIZED: 'Check which bank you are using. Only the buyer may approve or reject, and only the seller may withdraw.',
    E_TRADE_NOT_PENDING: 'Check settlement history for the latest outcome.',
    E_DUPLICATE_REQUEST: 'Check the existing trade before submitting a new request.',
    E_REQUEST_IN_PROGRESS: 'Wait for confirmation before retrying the same request.',
    E_LEDGER_ERROR: 'Refresh the dashboard and check the latest status before trying again.',
    E_WRONG_ASSET: 'Refresh holdings, then check the asset, issuer and quantity before proposing again.',
    E_ASSET_LOCKED: 'Choose an available holding or wait for the current proposal to close.',
  }
  return { title: errorLabels[error.errorCode], next: recovery[error.errorCode] }
}

export function signInError(message: string): string {
  if (/expired/i.test(message)) return 'Your token expired. Sign in with a fresh bank token and check the latest trade status.'
  if (/invalid/i.test(message)) return 'This token was not recognised. Paste only the token value for your bank.'
  return 'Your session ended. Sign in again with a valid bank token and check the latest trade status.'
}
