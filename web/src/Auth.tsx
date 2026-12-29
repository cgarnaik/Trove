import type { FormEvent } from 'react'
import { api } from './api'
import { useAction } from './GameDialogs'

/** The sign-in page. The server then keeps this browser signed in. */
export function Auth({ onDone }: { onDone: () => Promise<void> }) {
  const { error, busy, run } = useAction()
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const body = Object.fromEntries(new FormData(e.currentTarget))
    run(async () => {
      await api('POST', '/login', body)
      localStorage.signedIn = 'yes'
      await onDone()
    })
  }
  return (
    <main className="auth">
      <h1>Trove</h1>
      <form className="card" onSubmit={submit}>
        <h2>Sign in</h2>
        <label>Password<input name="password" type="password" autoComplete="current-password" required autoFocus /></label>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{busy ? 'One moment…' : 'Sign in'}</button>
        <small>You stay signed in on this browser.</small>
      </form>
    </main>
  )
}
