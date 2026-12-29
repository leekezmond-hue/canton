import { useState } from 'react'

export function CredentialEntry({ error, onSubmit }: { error: string | null; onSubmit: (token: string) => void }) {
  const [value, setValue] = useState('')
  return (
    <main className="content" id="overview" tabIndex={-1}>
      <section className="panel panel-inner" aria-labelledby="credential-title">
        <span className="eyebrow">Live API access</span>
        <h1 id="credential-title">Enter your demo credential</h1>
        <p>Use the bearer token generated for your BankA or BankB party. It stays in this browser session memory only.</p>
        {error && <p className="error" role="alert">{error}</p>}
        <form onSubmit={event => { event.preventDefault(); onSubmit(value) }}>
          <label htmlFor="bearer-token">Bearer token</label>
          <input id="bearer-token" type="password" autoComplete="off" value={value} onChange={event => setValue(event.target.value)} />
          <button type="submit" className="btn primary" disabled={!value.trim()}>Connect</button>
        </form>
      </section>
    </main>
  )
}
