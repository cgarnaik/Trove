import { useState, type FormEvent } from 'react'
import { api, type Game } from './api'
import { useAction } from './GameDialogs'
import { Cover, plain } from './Library'

export function Settings({ games, onChange }: { games: Game[]; onChange: () => Promise<void> }) {
  const [query, setQuery] = useState('')
  const [done, setDone] = useState('')
  const { error, busy, run } = useAction()
  // Newest first; a search puts names that start with it first.
  const wanted = plain(query.trim())
  const found = games.filter((g) => plain(g.title).includes(wanted))
    .sort((a, b) => (wanted ? Number(plain(b.title).startsWith(wanted)) - Number(plain(a.title).startsWith(wanted)) : 0) || b.added_at.localeCompare(a.added_at))
  const shown = found.slice(0, 5)

  const remove = (g: Game) => {
    const copies = g.ownerships.length > 1 ? ` and all ${g.ownerships.length} copies` : ''
    if (!confirm(`Remove ${g.title}${copies} from your library?`)) return
    run(async () => {
      await api('DELETE', `/games/${g.id}`)
      await onChange()
      setDone(`Removed ${g.title}.`)
    })
  }
  const restore = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    run(async () => {
      const { id } = await api<{ id: string }>('POST', '/imports', form)
      location.hash = `#import/${id}`
    })
  }
  const removeAll = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = e.currentTarget
    run(async () => {
      const r = await api<{ removed: number; backup: string }>('DELETE', '/games')
      form.reset()
      await onChange()
      setDone(`Removed ${r.removed} items. A database copy was saved as data/${r.backup}.`)
    })
  }

  return (
    <>
      <h2>Settings</h2>
      {done && <p role="status" className="notice">{done}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="cards">
        <section className="card">
          <h3>Export a backup</h3>
          <p>JSON holds everything, your own pictures too, and can be imported again. CSV is for Excel. Both include your account names.</p>
          <p className="actions">
            <a className="button primary" href="/api/export.json">Export JSON backup</a>
            <a className="button" href="/api/export.csv">Export CSV</a>
          </p>
        </section>
        <section className="card">
          <h3>Import a backup</h3>
          <p>You see what the backup holds before anything is added. Copies you already have are left alone.</p>
          <form className="search" onSubmit={restore}>
            <label className="grow">JSON backup<input name="files" type="file" accept=".json" required /></label>
            <button className="primary" disabled={busy}>{busy ? 'Working…' : 'Import backup'}</button>
          </form>
        </section>
      </div>
      {localStorage.account && (
        <section className="card">
          <h3>Account</h3>
          <p>Signed in as {localStorage.account}. This browser stays signed in until you sign out.</p>
          <button disabled={busy} onClick={() => run(async () => {
            await api('POST', '/logout')
            localStorage.removeItem('account')
            location.reload()
          })}>Sign out</button>
        </section>
      )}
      <section className="card">
        <h3>Remove one item</h3>
        <label><span className="sr">Find an item to remove</span>
          <input type="search" placeholder="Search by name" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
        <p className="hint" role="status">
          {!games.length ? 'Your library is empty.' : !found.length ? 'Nothing matches.'
            : wanted ? (found.length > 5 ? `First 5 of ${found.length} matches. Type more of the name to narrow it down.` : `${found.length} found.`)
            : 'Your newest items. Search to find any other game, app or subscription.'}
        </p>
        <ul className="five">
          {shown.map((g) => (
            <li key={g.id}>
              <Cover game={g} />
              <strong title={g.title}>{g.title}</strong>
              <small>{[...new Set(g.ownerships.map((o) => o.store))].filter(Boolean).join(', ')}</small>
              <button className="danger" disabled={busy} aria-label={`Remove ${g.title}`} onClick={() => remove(g)}>Remove</button>
            </li>
          ))}
        </ul>
      </section>
      <section className="card risky">
        <h3>Remove everything</h3>
        <p>
          This empties the library, including prices, notes and ratings. Your import history stays.
          A database copy is saved first, but the easy way back is a JSON backup, so export one before you do this.
        </p>
        <form className="search" onSubmit={removeAll}>
          <label className="grow">Type “remove all” to confirm
            <input name="confirm" required pattern="\s*[Rr]emove all\s*" title="remove all" autoComplete="off" />
          </label>
          <button className="danger" disabled={busy || !games.length}>Remove all {games.length} items</button>
        </form>
      </section>
    </>
  )
}
