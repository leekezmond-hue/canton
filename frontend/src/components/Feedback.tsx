import { tradeError } from '../lib/errors.ts'
import type { ApiError } from '../types.ts'

export function TradeError({ error, uncertain, cashAmount }: {
  error: ApiError
  uncertain?: boolean
  cashAmount?: string
}) {
  const { title, next } = tradeError(error, uncertain, cashAmount)
  return <div className="error" role="alert">
    <strong>{title}</strong>
    <p>{next}</p>
    <details className="error-detail">
      <summary>{error.errorCode}</summary>
      <p>{error.message}</p>
    </details>
  </div>
}

export function Loading({ label }: { label: string }) {
  return <span className="loading-label" role="status"><span className="spinner" aria-hidden="true" />{label}</span>
}
