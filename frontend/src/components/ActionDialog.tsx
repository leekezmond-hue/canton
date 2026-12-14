import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { formatAmount } from '../lib/amounts.ts'
import type { Trade, TradeAction } from '../types.ts'
import { bankName } from './Dashboard.tsx'

const labels: Record<TradeAction, string> = {
  approve: 'Approve trade', reject: 'Reject trade', withdraw: 'Withdraw proposal',
}

export function ActionDialog({ action, trade, busy, onConfirm, onClose }: {
  action: TradeAction
  trade: Trade
  busy: boolean
  onConfirm: (action: TradeAction, reason?: string) => Promise<void>
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const [reason, setReason] = useState('')

  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    cancel.current?.focus()
    return () => element?.close()
  }, [])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    await onConfirm(action, reason)
    onClose()
    requestAnimationFrame(() => document.getElementById('trade-status')?.focus())
  }

  return (
    <dialog ref={dialog} aria-labelledby="dialog-title" aria-describedby="dialog-description" onCancel={event => {
      event.preventDefault()
      if (!busy) onClose()
    }}>
      <form onSubmit={submit} className="dialog-body" aria-busy={busy}>
        <span className="eyebrow dialog-eyebrow">Confirm action</span>
        <h2 id="dialog-title">{labels[action]}?</h2>
        <p id="dialog-description">
          {action === 'approve' ? 'Confirm the exchange below. Your holdings update only if the mock settlement succeeds.' :
            action === 'reject' ? 'This closes the proposal and releases the seller’s reserved bonds.' :
              'This cancels your proposal and makes your reserved bonds available again.'}
        </p>
        <div className="dialog-trade">
          <strong>{bankName(trade.seller)} → {bankName(trade.buyer)}</strong><br />
          {formatAmount(trade.bondLeg.quantity)} {trade.bondLeg.instrument} for {formatAmount(trade.cashLeg.amount)} {trade.cashLeg.instrument}
        </div>
        {action === 'reject' && <>
          <label className="reason-label" htmlFor="rejection-reason">Reason (optional)</label>
          <textarea id="rejection-reason" value={reason} onChange={event => setReason(event.target.value)} maxLength={160} disabled={busy} placeholder="e.g. Trade terms not accepted" />
        </>}
        <p className="dialog-disclaimer">Simulated assets only. No live transaction will be sent.</p>
        <div className="dialog-actions">
          <button ref={cancel} type="button" className="btn" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="submit" className={`btn ${action === 'approve' ? 'primary' : 'danger'}`} disabled={busy}>
            {busy ? 'Processing…' : labels[action]}
          </button>
        </div>
      </form>
    </dialog>
  )
}
