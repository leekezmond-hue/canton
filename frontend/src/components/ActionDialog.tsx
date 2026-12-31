import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { formatAmount } from '../lib/amounts.ts'
import { createDecisionRequest } from '../lib/decision.ts'
import { Loading, TradeError } from './Feedback.tsx'
import { canAct } from '../lib/trades.ts'
import type { ActionFeedback, Bank, DecisionRequest, Trade, TradeAction } from '../types.ts'
import { bankName } from './Dashboard.tsx'

const labels: Record<TradeAction, string> = {
  approve: 'Approve trade', reject: 'Reject trade', withdraw: 'Withdraw proposal',
}

export function ActionDialog({ action, trade, bank, busy, needsRefresh, mock = true, onConfirm, onClose }: {
  action: TradeAction
  trade: Trade
  bank: Bank
  busy: boolean
  needsRefresh: boolean
  mock?: boolean
  onConfirm: (command: DecisionRequest) => Promise<ActionFeedback | null>
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const errorPanel = useRef<HTMLDivElement>(null)
  const submitting = useRef(false)
  const [request] = useState(() => createDecisionRequest(trade.tradeId, action))
  const [reason, setReason] = useState('')
  const [failure, setFailure] = useState<Extract<ActionFeedback, { ok: false }> | null>(null)
  const permitted = canAct(trade, bank, action) && failure?.error.errorCode !== 'E_TRADE_NOT_PENDING'

  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    cancel.current?.focus()
    return () => element?.close()
  }, [])

  function close() {
    if (!busy && !submitting.current) onClose()
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || submitting.current || needsRefresh || !permitted) return
    submitting.current = true
    try {
      const result = await onConfirm(request.get(reason))
      if (!result) return
      request.finish(result)
      if (result.ok) {
        onClose()
        requestAnimationFrame(() => (document.getElementById('trade-status') ?? document.getElementById('read-error'))?.focus())
      } else {
        setFailure(result)
        requestAnimationFrame(() => errorPanel.current?.focus())
      }
    } finally { submitting.current = false }
  }

  return (
    <dialog ref={dialog} aria-labelledby="dialog-title" aria-describedby="dialog-description" onCancel={event => {
      event.preventDefault()
      close()
    }}>
      <form onSubmit={submit} className="dialog-body" aria-busy={busy}>
        <span className="eyebrow dialog-eyebrow">Confirm action · {bankName(bank)}</span>
        <h2 id="dialog-title">{labels[action]}?</h2>
        <p id="dialog-description">
          {action === 'approve' ? 'Confirm the exchange below. Your holdings update after settlement is confirmed.' :
            action === 'reject' ? 'This closes the proposal and releases the seller’s reserved bonds.' :
              'This cancels your proposal and makes your reserved bonds available again.'}
        </p>
        <div className="dialog-trade">
          <span className="mono dialog-trade-id">{trade.tradeId}</span>
          <strong>{bankName(trade.seller)} → {bankName(trade.buyer)}</strong><br />
          {formatAmount(trade.bondLeg.quantity)} {trade.bondLeg.instrument} for {formatAmount(trade.cashLeg.amount)} {trade.cashLeg.instrument}
        </div>
        {action === 'reject' && <>
          <label className="reason-label" htmlFor="rejection-reason">Reason (optional)</label>
          <textarea id="rejection-reason" value={reason} onChange={event => setReason(event.target.value)} maxLength={160} disabled={busy || failure?.retrySameRequest} placeholder="e.g. Trade terms not accepted" />
        </>}
        {!permitted && !failure && <div className="error" role="alert">This action is unavailable for the selected bank or this trade is already closed.</div>}
        {failure && <div ref={errorPanel} tabIndex={-1}>
          <TradeError error={failure.error} uncertain={failure.retrySameRequest} cashAmount={trade.cashLeg.amount} />
        </div>}
        {needsRefresh && <p role="alert">Close this dialog and refresh the dashboard before trying again.</p>}
        <p className="dialog-disclaimer">{mock ? 'Mock data only. No ledger transaction will be sent.' : 'Simulated assets only. This submits a request to your local Canton backend.'}</p>
        <div className="dialog-actions">
          <button ref={cancel} type="button" className="btn" onClick={close} disabled={busy}>{failure ? 'Close' : 'Cancel'}</button>
          <button type="submit" className={`btn ${action === 'approve' ? 'primary' : 'danger'}`} disabled={busy || needsRefresh || !permitted}>
            {busy ? <Loading label={action === 'approve' ? 'Approving…' : action === 'reject' ? 'Rejecting…' : 'Withdrawing…'} /> : failure?.retrySameRequest ? 'Retry same request' : labels[action]}
          </button>
        </div>
      </form>
    </dialog>
  )
}
