import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { formatAmount, isPositiveAmount, pricePerUnit } from '../lib/amounts.ts'
import { errorLabels } from '../lib/errors.ts'
import { Loading, TradeError } from './Feedback.tsx'
import { validateProposal } from '../lib/proposal.ts'
import type { ProposalFieldErrors, ProposalFields } from '../lib/proposal.ts'
import type { ApiError, Bank, Holding, ProposalRequest, ProposalFeedback } from '../types.ts'
import { bankName } from './Dashboard.tsx'

export function ProposalDialog({ bank, holdings, bondIssuerId, busy, needsRefresh, mock = true, onConfirm, onClose }: {
  bank: Bank
  holdings: Holding[]
  bondIssuerId?: string
  busy: boolean
  needsRefresh: boolean
  mock?: boolean
  onConfirm: (request: ProposalRequest, requestId: string) => Promise<ProposalFeedback | null>
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const cashInput = useRef<HTMLInputElement>(null)
  const errorPanel = useRef<HTMLDivElement>(null)
  const submitting = useRef(false)
  const previousRequest = useRef<{ body: ProposalRequest; id: string } | null>(null)
  const [retrySameRequest, setRetrySameRequest] = useState(false)
  const bonds = holdings.filter(item => item.owner === bank && item.instrument === 'MOCK-BOND' && isPositiveAmount(item.amount))
  const available = bonds.filter(item => !item.locked)
  const [fields, setFields] = useState<ProposalFields>(() => ({ buyer: bank === 'BankA' ? 'BankB' : 'BankA', bondHoldingId: available[0]?.contractId ?? '', cashAmount: '500' }))
  const [fieldErrors, setFieldErrors] = useState<ProposalFieldErrors>({})
  const [failure, setFailure] = useState<ApiError | null>(null)
  const selected = bonds.find(item => item.contractId === fields.bondHoldingId)
  const price = selected && isPositiveAmount(fields.cashAmount) ? pricePerUnit(fields.cashAmount.trim(), selected.amount) : null

  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    cashInput.current?.focus()
    return () => element?.close()
  }, [])

  function change(field: keyof ProposalFields, value: string) {
    setFields(previous => ({ ...previous, [field]: value }))
    setFieldErrors(previous => ({ ...previous, [field]: undefined }))
    setFailure(null)
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || submitting.current || needsRefresh) return
    let request = retrySameRequest ? previousRequest.current : null
    if (!request) {
      const validation = validateProposal(fields, bank, holdings)
      if (!validation.ok) {
        setFieldErrors(validation.fields)
        setFailure(validation.error ?? null)
        const first = Object.keys(validation.fields)[0]
        requestAnimationFrame(() => document.getElementById(`proposal-${first}`)?.focus())
        return
      }
      request = { body: structuredClone(validation.request), id: crypto.randomUUID() }
      previousRequest.current = request
    }
    setFieldErrors({})
    setFailure(null)
    submitting.current = true
    try {
      const result = await onConfirm(request.body, request.id)
      if (result?.ok) {
        onClose()
        requestAnimationFrame(() => (document.getElementById('trade-status') ?? document.getElementById('read-error'))?.focus())
      } else if (result) {
        setFailure(result.error)
        requestAnimationFrame(() => errorPanel.current?.focus())
        setRetrySameRequest(Boolean(result.retrySameRequest))
        if (!result.retrySameRequest) previousRequest.current = null
      }
    } finally { submitting.current = false }
  }

  const unavailableCode = bonds.length ? 'E_ASSET_LOCKED' : 'E_WRONG_ASSET'
  return (
    <dialog className="proposal-dialog" ref={dialog} aria-labelledby="proposal-title" aria-describedby="proposal-description" onCancel={event => {
      event.preventDefault()
      if (!busy && !submitting.current) onClose()
    }}>
      <form noValidate onSubmit={submit} className="dialog-body" aria-busy={busy}>
        <span className="eyebrow dialog-eyebrow">New trade</span>
        <h2 id="proposal-title">Build a proposal</h2>
        <p id="proposal-description">Choose the bonds to sell and the payment to request. The buyer decides whether to accept.</p>
        <div className="proposal-fields">
          <div className="form-field"><label htmlFor="proposal-seller">Seller</label><input id="proposal-seller" readOnly value={bankName(bank)} /><small>{mock ? 'Selected bank' : 'Signed-in bank'}</small></div>
          <div className="form-field"><label htmlFor="proposal-buyer">Buyer</label>
            <select id="proposal-buyer" disabled={busy || retrySameRequest} value={fields.buyer} onChange={event => change('buyer', event.target.value)} aria-invalid={Boolean(fieldErrors.buyer)} aria-describedby={fieldErrors.buyer ? 'buyer-error' : undefined}>
              <option value={bank === 'BankA' ? 'BankB' : 'BankA'}>{bankName(bank === 'BankA' ? 'BankB' : 'BankA')}</option>
            </select>{fieldErrors.buyer && <span className="field-error" id="buyer-error">{fieldErrors.buyer}</span>}
          </div>
          <div className="form-field form-field-wide"><label htmlFor="proposal-bondHoldingId">Bond holding</label>
            <select id="proposal-bondHoldingId" disabled={busy || retrySameRequest} value={fields.bondHoldingId} onChange={event => change('bondHoldingId', event.target.value)} aria-invalid={Boolean(fieldErrors.bondHoldingId)} aria-describedby="bond-hint bond-error">
              <option value="">Choose a holding</option>
              {bonds.map((item, index) => <option key={item.contractId} value={item.contractId} disabled={item.locked}>
                {index + 1} · {formatAmount(item.amount)} MOCK-BOND{item.locked ? ' (reserved)' : ''}
              </option>)}
            </select>
            <small id="bond-hint">The full selected holding is reserved for this proposal.</small>
            {selected && <details className="proposal-ids">
              <summary>Issuer and contract ID</summary>
              <p>Issuer <span className="mono">{selected.issuer}</span></p>
              <p>Contract <span className="mono">{selected.contractId}</span></p>
            </details>}
            <span className="field-error" id="bond-error">{fieldErrors.bondHoldingId}</span>
          </div>
          <div className="form-field"><label htmlFor="proposal-quantity">Bond quantity</label><input id="proposal-quantity" readOnly value={selected ? formatAmount(selected.amount) : '—'} /><small>Issued by {selected && selected.issuer !== bondIssuerId ? selected.issuer : 'BondIssuer'}.</small></div>
          <div className="form-field"><label htmlFor="proposal-cashAmount">Total payment · MOCK-CASH</label>
            <input ref={cashInput} id="proposal-cashAmount" type="text" inputMode="decimal" autoComplete="off" maxLength={29} value={fields.cashAmount} onChange={event => change('cashAmount', event.target.value)} disabled={busy || retrySameRequest} aria-invalid={Boolean(fieldErrors.cashAmount)} aria-describedby="cash-hint cash-error" />
            <small id="cash-hint">Issued by CashIssuer. Enter the total for all bonds.</small><span className="field-error" id="cash-error">{fieldErrors.cashAmount}</span>
          </div>
        </div>
        <div className="proposal-summary" aria-live="polite"><span>Price per bond</span><strong>{price ? `${price.approximate ? '≈ ' : ''}${formatAmount(price.amount)} MOCK-CASH` : '—'}</strong></div>
        {!available.length && <div className="error" role="status"><strong>{errorLabels[unavailableCode]}</strong><p>{bonds.length ? 'Resolve the existing proposals, then refresh your holdings.' : 'This bank has no bonds available to sell.'}</p><span className="error-code mono">{unavailableCode}</span></div>}
        {failure && <div ref={errorPanel} tabIndex={-1}><TradeError error={failure} uncertain={retrySameRequest} /></div>}
        {needsRefresh && <p role="alert">Close this dialog and refresh the dashboard before trying again.</p>}
        <p className="dialog-disclaimer">{mock ? 'Mock demo' : 'Local Canton demo'} · Creating a proposal reserves bonds. Cash moves only after buyer approval.</p>
        <div className="dialog-actions">
          <button type="button" className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button type="submit" className="btn primary" disabled={busy || needsRefresh || !available.length}>{busy ? <Loading label="Creating…" /> : retrySameRequest ? 'Retry same request' : 'Create proposal'}</button>
        </div>
      </form>
    </dialog>
  )
}
