import { useState, type FormEvent } from 'react'
import { api } from './api'
import { useAction } from './GameDialogs'

/** Sign in and sign up. The server then keeps this browser signed in. */
export function Auth({ onDone }: { onDone: () => Promise<void> }) {
  const [joining, setJoining] = useState(false)
  const { error, busy, run, setError } = useAction()
  const show = (signup: boolean) => { setJoining(signup); setError('') }
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const body = Object.fromEntries(new FormData(e.currentTarget))
    run(async () => {
      await api('POST', joining ? '/signup' : '/login', body)
      localStorage.account = body.name
      await onDone()
    })
  }
  return (
    <main className="auth">
      <h1>Trove</h1>
      <form className="card" onSubmit={submit}>
        <div className="tabs" role="group" aria-label="Account">
          <button type="button" aria-pressed={!joining} onClick={() => show(false)}>Sign in</button>
          <button type="button" aria-pressed={joining} onClick={() => show(true)}>Sign up</button>
        </div>
        <label>Name or email<input name="name" autoComplete="username" required maxLength={100} /></label>
        <label>Password
          <input key={String(joining)} name="password" type="password" required minLength={joining ? 12 : undefined} maxLength={200} autoComplete={joining ? 'new-password' : 'current-password'} />
          {joining && <small>At least 12 characters.</small>}
        </label>
        {joining && (
          <label>Library password
            <input name="library_password" type="password" required autoComplete="off" />
            <small>The password you used until now, set as APP_PASSWORD on the server. It is only needed here.</small>
          </label>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{busy ? 'One moment…' : joining ? 'Sign up' : 'Sign in'}</button>
        <small>{joining ? 'You stay signed in on this browser.' : 'Forgot your password? Sign up again with the same name to set a new one.'}</small>
      </form>
    </main>
  )
}
