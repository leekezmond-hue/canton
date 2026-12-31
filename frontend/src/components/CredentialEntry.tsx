import { useState } from 'react'
import { Loading } from './Feedback.tsx'
import { Icon, Mark } from './Icon.tsx'

type EntryProps = { error: string | null } & (
  | { onSubmit: (token: string) => void }
  | { onRetry: () => void; onCancel: () => void }
)

export function CredentialEntry(props: EntryProps) {
  const [value, setValue] = useState('')
  const connecting = !('onSubmit' in props) && !props.error
  return <main className="login-page">
    <div className="login-panel">
      <div className="login-brand">
        <div className="brand"><Mark /><span className="brand-name">canton</span></div>
        <div className="login-heading">
          <p className="eyebrow">Settlement demo</p>
          <h1>Bond settlement</h1>
          <p>Two banks exchange bonds and cash in a single transaction.</p>
        </div>
        <div className="login-exchange" aria-hidden="true">
          <div><Icon name="bank" /><strong>Bank A</strong><span>Seller</span></div>
          <Icon name="trade" />
          <div><Icon name="bank" /><strong>Bank B</strong><span>Buyer</span></div>
        </div>
        <small>NUS FinTech Society · Simulated assets only</small>
      </div>
      <section className="login-form" aria-labelledby="credential-title">
        <span className="eyebrow">Local Canton</span>
        <h2 id="credential-title">{'onSubmit' in props ? 'Sign in to your bank' : connecting ? 'Connecting to Canton' : 'Couldn’t load the dashboard'}</h2>
        {'onSubmit' in props ? <>
          <p>Use the demo token for Bank A or Bank B. To view both banks, sign in separately in two tabs.</p>
          <form onSubmit={event => { event.preventDefault(); if (value.trim()) props.onSubmit(value.trim()) }}>
            <label htmlFor="bearer-token">Bank token</label>
            <input id="bearer-token" type="password" autoComplete="off" spellCheck={false} placeholder="Paste your token"
              required value={value} onChange={event => setValue(event.target.value)} aria-describedby="token-hint" />
            {props.error && <p className="error" role="alert">{props.error}</p>}
            <button type="submit" className="btn primary" disabled={!value.trim()}>Connect <Icon name="arrow" /></button>
          </form>
          <p id="token-hint"><Icon name="shield" />Your token stays in this tab’s memory until you log out or reload.</p>
        </> : <>
          {props.error ? <div className="error" role="alert">{props.error}</div>
            : <Loading label="Checking your bank and loading balances…" />}
          <div className="login-actions">
            {props.error && <button type="button" className="btn primary" onClick={props.onRetry}>Retry connection</button>}
            <button type="button" className="btn" onClick={props.onCancel}>{connecting ? 'Cancel' : 'Use another token'}</button>
          </div>
        </>}
      </section>
    </div>
  </main>
}
