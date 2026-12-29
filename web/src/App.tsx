import { useCallback, useEffect, useState } from 'react'
import { AddGame, GameDetails } from './GameDialogs'
import { Auth } from './Auth'
import { ImportCenter } from './ImportCenter'
import { Library } from './Library'
import { Settings } from './Settings'
import { api, ApiError, KINDS, STORES, type Game, type Kind } from './api'

const PAGES: { hash: string; name: string; kind?: Kind; icon: string }[] = [
  { hash: '#', name: 'Games', kind: 'game', icon: 'M7 8h10a5 5 0 0 1 4.8 6.2l-.5 2a2.6 2.6 0 0 1-4.6.9L15 15H9l-1.7 2.1a2.6 2.6 0 0 1-4.6-.9l-.5-2A5 5 0 0 1 7 8ZM8 10.5v3M6.5 12h3M16 11h.01M18 13h.01' },
  { hash: '#apps', name: 'Apps', kind: 'app', icon: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z' },
  { hash: '#movies', name: 'Movies', kind: 'movie', icon: 'M4 4h16v16H4zM8 4v16M16 4v16M4 9h4M4 15h4M16 9h4M16 15h4' },
  { hash: '#books', name: 'Books', kind: 'book', icon: 'M12 6c-2-1.6-5-2-9-2v14c4 0 7 .4 9 2 2-1.6 5-2 9-2V4c-4 0-7 .4-9 2ZM12 6v14' },
  { hash: '#subscriptions', name: 'Subscriptions', kind: 'subscription', icon: 'M4 5h16v15H4zM4 10h16M8 3v4M16 3v4M9 15l2 2 4-4' },
  { hash: '#import', name: 'Import', icon: 'M12 3v12M7 10l5 5 5-5M4 20h16' },
  { hash: '#settings', name: 'Settings', icon: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 4.5v5M9 14.5v5' },
]

function Icon({ path }: { path: string }) {
  return <svg className="icon" viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>
}

export function App() {
  const [hash, setHash] = useState(location.hash)
  const [games, setGames] = useState<Game[]>()
  const [error, setError] = useState('')
  const [signedOut, setSignedOut] = useState(false)
  const [adding, setAdding] = useState(false)
  const [openId, setOpenId] = useState<string>()
  const [small, setSmall] = useState(localStorage.sidebar === 'small')

  const reload = useCallback(
    () => api<Game[]>('GET', '/games').then((g) => (setGames(g), setError(''), setSignedOut(false)),
      (e) => e instanceof ApiError && e.status === 401 ? setSignedOut(true) : setError(e.message)),
    [],
  )
  useEffect(() => {
    reload()
    const onHash = () => setHash(location.hash)
    addEventListener('hashchange', onHash)
    return () => removeEventListener('hashchange', onHash)
  }, [reload])

  const page = PAGES.find((p) => p.hash === hash.split('/')[0]) ?? PAGES[0]
  const kind = page.kind ?? 'game'
  const open = games?.find((g) => g.id === openId)
  const stores = [...new Set([...STORES, ...(games ?? []).flatMap((g) => g.ownerships.map((o) => o.store))])].filter(Boolean)
  const accounts = [...new Set((games ?? []).flatMap((g) => g.ownerships.map((o) => o.account)))].filter(Boolean)
  const shrink = () => {
    localStorage.sidebar = small ? 'wide' : 'small'
    setSmall(!small)
  }

  if (signedOut) return <Auth onDone={reload} />
  return (
    <div className={small ? 'app small' : 'app'}>
      <header>
        <h1>Trove</h1>
        <button className="primary" onClick={() => setAdding(true)}>Add {page.kind ? KINDS[kind].one : 'item'}</button>
      </header>
      <aside>
        <nav aria-label="Sections">
          {PAGES.map((p) => (
            <a key={p.hash} href={p.hash} title={small ? p.name : undefined} aria-current={p === page ? 'page' : undefined}>
              <Icon path={p.icon} /><span>{p.name}</span>
              {p.kind && games && <small aria-hidden="true">{games.filter((g) => g.kind === p.kind).length}</small>}
            </a>
          ))}
        </nav>
        <button className="shrink" aria-expanded={!small} title={small ? 'Widen the sidebar' : undefined} onClick={shrink}>
          <Icon path={small ? 'M9 5l7 7-7 7' : 'M15 5l-7 7 7 7'} /><span>{small ? 'Widen the sidebar' : 'Shrink'}</span>
        </button>
      </aside>
      <main>
        {error && <p className="error" role="alert">{error} <button onClick={reload}>Try again</button></p>}
        {games && (page.name === 'Import' ? <ImportCenter id={hash.split('/')[1]} games={games} onAdded={reload} />
          : page.name === 'Settings' ? <Settings games={games} onChange={reload} />
          : <Library key={kind} kind={kind} games={games} onOpen={setOpenId} onAdd={() => setAdding(true)} onChange={reload} />)}
      </main>
      <datalist id="stores">{stores.map((s) => <option key={s} value={s} />)}</datalist>
      <datalist id="accounts">{accounts.map((a) => <option key={a} value={a} />)}</datalist>
      {adding && <AddGame initial={kind} onClose={() => setAdding(false)} onChange={reload} />}
      {open && <GameDetails key={open.id} game={open} onClose={() => setOpenId(undefined)} onChange={reload} />}
    </div>
  )
}
