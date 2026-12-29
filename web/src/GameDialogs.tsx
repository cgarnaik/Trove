import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { api, ApiError, day, isEpic, isMedia, isMobile, KINDS, money, statusesOf, TYPES, year, type Game, type Kind, type Meta, type Own, type Ownership, type Status } from './api'
import { Cover } from './Library'

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current!
    d.showModal()
    return () => d.close()
  }, [])
  return (
    <dialog ref={ref} aria-label={title} onCancel={(e) => { e.preventDefault(); onClose() }}>
      <div className="dialog-head"><h2>{title}</h2><button onClick={onClose}>Close</button></div>
      {children}
    </dialog>
  )
}

/** Runs an action, keeping its error message and whether it is still running. */
export function useAction() {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (e) {
      setError((e as Error).message)
    }
    setBusy(false)
  }
  return { error, busy, run, setError }
}

/** Store, account and ownership type. A digital store needs an account; a disc or a borrowed game does not. */
export function StoreFields({ own, platform }: { own?: Partial<Own>; platform?: boolean }) {
  const [store, setStore] = useState(own?.store ?? '')
  const [type, setType] = useState(own?.ownership_type ?? 'purchased')
  const required = !!store.trim() && type !== 'physical' && type !== 'borrowed'
  return (
    <>
      <label>Store<input name="store" list="stores" maxLength={100} value={store} onChange={(e) => setStore(e.target.value)} /></label>
      <label>Account email or ID
        <input name="account" list="accounts" maxLength={100} required={required} defaultValue={own?.account} />
      </label>
      <label>Ownership
        <select name="ownership_type" value={type} onChange={(e) => setType(e.target.value as Own['ownership_type'])}>
          {Object.entries(TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </label>
      {platform && (isEpic(store) ? (
        <label>Platform
          <select name="platform" defaultValue={own ? own.platform : 'PC'}>
            {epicPlatforms(own?.platform).map((p) => <option key={p} value={p}>{p || 'Not set'}</option>)}
          </select>
        </label>
      ) : (
        <label>Platform<input name="platform" maxLength={100} defaultValue={own?.platform} placeholder="PC, PS5…" /></label>
      ))}
    </>
  )
}

/** The choices for an Epic copy, with whatever it holds now. */
export const epicPlatforms = (current = '') => [...new Set(['', 'PC', 'Mobile', current])]

/** Pasted lists and files may hold Epic games without naming the platform. */
export function EpicPlatformField() {
  return (
    <label>Epic Games copies are for
      <select name="epic_platform"><option value="">Work it out for me</option><option>PC</option><option>Mobile</option></select>
    </label>
  )
}

export function OwnershipFields({ own }: { own?: Partial<Own> }) {
  return (
    <div className="fields">
      <StoreFields own={own} platform />
      <label>Edition<input name="edition" maxLength={100} defaultValue={own?.edition} /></label>
      <label>Purchase date<input name="purchase_date" type="date" defaultValue={own?.purchase_date ?? ''} /></label>
      <label>Price<input name="purchase_price" type="number" min="0" step="any" defaultValue={own?.purchase_price ?? ''} /></label>
      <label>Currency
        <input name="currency" pattern="[A-Za-z]{3}" title="Three letters, such as INR" maxLength={3}
          defaultValue={own ? own.currency ?? '' : localStorage.currency ?? 'INR'} />
      </label>
    </div>
  )
}

export function readOwnership(form: HTMLFormElement): Own {
  const f = Object.fromEntries(new FormData(form)) as Record<string, string>
  const currency = f.currency.toUpperCase()
  if (currency) localStorage.currency = currency
  return {
    store: f.store, account: f.account, edition: f.edition, platform: f.platform, ownership_type: f.ownership_type as Own['ownership_type'],
    purchase_date: f.purchase_date || null, purchase_price: f.purchase_price ? Number(f.purchase_price) : null,
    currency: currency || null,
  }
}

const isLink = (s: string) => /^https?:/i.test(s.trim())

/** Searches by name or store link. onPick gets null when the user keeps the typed name without a match, and the link when only that could be used. */
export function GameSearch({ initial = '', play = false, kind = 'app', onPick }: { initial?: string; play?: boolean; kind?: Kind; onPick: (title: string, m: Meta | null, link?: string) => void }) {
  const [query, setQuery] = useState(initial)
  const [results, setResults] = useState<Meta[]>()
  const { error, busy, run } = useAction()
  const submit = (e: FormEvent) => {
    e.preventDefault()
    setResults(undefined)
    run(async () => setResults(await api('GET', `/search?q=${encodeURIComponent(query)}${play ? `&play=true&kind=${kind}` : ''}`)))
  }
  return (
    <>
      <form className="search" onSubmit={submit}>
        <label className="grow">{play ? 'Name or Google Play link' : 'Name or store link'}<input autoFocus required maxLength={2000} value={query} onChange={(e) => setQuery(e.target.value)} /></label>
        <button className="primary" disabled={busy}>{busy ? 'Searching…' : 'Search'}</button>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
      {results && !results.length && !isLink(query) && <p>No match found. {play ? 'It is searched on Google Play.' : 'Console-only games are often missing from the search.'}</p>}
      <ul className="results">
        {results?.map((m) => (
          <li key={m.metadata_id}>
            <button onClick={() => onPick(m.title, m)}><Cover game={m} /><span>{m.title} <small>{year(m.release_date)}</small></span></button>
          </li>
        ))}
      </ul>
      {/^https:/i.test(query.trim()) && (results?.length === 0 || error) && (
        <form className="panel" onSubmit={(e) => { e.preventDefault(); onPick(String(new FormData(e.currentTarget).get('name')).trim(), null, query.trim()) }}>
          <p>No details could be read from this link. The store may have removed the item. You can still save the link with a name.</p>
          <div className="search">
            <label className="grow">Name<input name="name" required pattern=".*\S.*" maxLength={300} defaultValue={isLink(initial) ? '' : initial} /></label>
            <button className="primary">Save this link</button>
          </div>
        </form>
      )}
      {query.trim() && !isLink(query) && (results || error) && <button onClick={() => onPick(query.trim(), null)}>Use “{query.trim()}” without a match</button>}
    </>
  )
}

const loads = (url: string) => new Promise<void>((resolve, reject) => {
  const i = new Image()
  i.onload = () => resolve()
  i.onerror = () => reject(new Error('No picture was found at this link. Copy the address of the picture itself, not of its page.'))
  i.src = url
})

/** Sets the picture of a game or an import row from a file, a search or a link. */
export function PictureField({ path, title, kind = 'game', picture, onChange }: { path: string; title: string; kind?: Kind; picture?: string | null; onChange: () => Promise<void> }) {
  const [results, setResults] = useState<Pick<Meta, 'title' | 'cover_url'>[]>()
  const { error, busy, run } = useAction()
  // An uploaded picture has no address of its own to edit.
  const link = picture?.startsWith('https://') ? picture : ''
  const use = (cover_url: string) => run(async () => {
    if (cover_url) await loads(cover_url)
    await api('PATCH', path, { cover_url })
    await onChange()
    setResults(undefined)
  })
  return (
    <div className="picture-field">
      <label>Choose a file
        <input type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp" disabled={busy} onChange={(e) => {
          const input = e.currentTarget
          if (!input.files?.[0]) return
          const form = new FormData()
          form.set('file', input.files[0])
          run(async () => {
            await api('POST', `${path}/cover`, form)
            await onChange()
            input.value = ''
          })
        }} />
        <small>JPG, PNG, WEBP or GIF. Tall pictures, 600 by 900, fit best.</small>
      </label>
      <form className="search" onSubmit={(e) => {
        e.preventDefault()
        const q = String(new FormData(e.currentTarget).get('q'))
        setResults(undefined)
        run(async () => setResults(await api('GET', `/pictures?q=${encodeURIComponent(q)}&kind=${kind}`)))
      }}>
        <label className="grow">Search for an image<input name="q" type="search" required pattern=".*\S.*" maxLength={300} defaultValue={title} /></label>
        <button disabled={busy}>Search image</button>
      </form>
      {busy && <p role="status">Working…</p>}
      {results && !results.length && <p role="status">No pictures found. Try a shorter name, or use a link.</p>}
      {!!results?.length && (
        <ul className="choices">
          {results.map((r) => (
            <li key={r.cover_url}><button className="tile" disabled={busy} aria-label={`Use the picture of ${r.title}`} onClick={() => use(r.cover_url!)}><Cover game={r} /><small>{r.title}</small></button></li>
          ))}
        </ul>
      )}
      <form className="search" onSubmit={(e) => { e.preventDefault(); use(String(new FormData(e.currentTarget).get('link')).trim()) }}>
        <label className="grow">Image link
          <input key={link} name="link" type="url" required={!link} pattern="https://.*" maxLength={2000} title="A link that starts with https://" placeholder="https://…" defaultValue={link} />
        </label>
        <button disabled={busy}>Use link</button>
      </form>
      {link && <small>To remove this picture, empty the link and press Use link.</small>}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  )
}

/** What a new copy starts with. */
const starter = (kind: Kind, play: boolean): Partial<Own> => ({
  store: kind === 'game' && !play ? '' : 'Google Play', platform: isMedia(kind) ? '' : kind === 'game' && !play ? 'PC' : 'Mobile',
  ownership_type: kind === 'subscription' ? 'subscription' : 'purchased', currency: localStorage.currency ?? 'INR',
})

export function AddGame({ initial, onClose, onChange }: { initial: Kind; onClose: () => void; onChange: () => void }) {
  const [picked, setPicked] = useState<{ title: string; meta: Meta | null; website?: string }>()
  const [kind, setKind] = useState(initial)
  const [play, setPlay] = useState(false)
  const [status, setStatus] = useState<Status>(initial === 'subscription' ? 'active' : 'owned')
  const [repeat, setRepeat] = useState(false)
  const { error, busy, run } = useAction()
  if (!picked)
    return (
      <Dialog title={`Add ${kind === 'app' ? 'an' : 'a'} ${KINDS[kind].one}`} onClose={onClose}>
        <div className="segments" role="group" aria-label="Section">
          {(Object.keys(KINDS) as Kind[]).map((k) => (
            <button key={k} aria-pressed={k === kind} onClick={() => { setKind(k); setStatus(k === 'subscription' ? 'active' : 'owned') }}>{KINDS[k].one[0].toUpperCase() + KINDS[k].one.slice(1)}</button>
          ))}
        </div>
        {kind === 'subscription' ? (
          <form className="search" onSubmit={(e) => { e.preventDefault(); setPicked({ title: String(new FormData(e.currentTarget).get('title')).trim(), meta: null }) }}>
            <label className="grow">Name<input name="title" autoFocus required pattern=".*\S.*" maxLength={300} placeholder="ChatGPT Go" /></label>
            <button className="primary">Next</button>
          </form>
        ) : (
          <>
            {kind === 'game' && <label className="check"><input type="checkbox" checked={play} onChange={(e) => setPlay(e.target.checked)} /> Mobile game, search Google Play</label>}
            <GameSearch key={`${kind}${play}`} play={kind !== 'game' || play} kind={kind} onPick={(title, meta, website) => setPicked({ title, meta, website })} />
          </>
        )}
        <form className="panel" onSubmit={(e) => {
          e.preventDefault()
          const form = new FormData(e.currentTarget)
          run(async () => {
            const { id } = await api<{ id: string }>('POST', '/imports', form)
            location.hash = `#import/${id}`
            onClose()
          })
        }}>
          <label>Or paste from one store: a purchase email or your order history
            <textarea name="text" rows={6} required />
            <small>
              Emails: Epic Games, Steam, GOG, EA. Order history pages: Epic Games, Steam, GOG, Google Play, Legacy Games. A plain list of names works too.
              Prices and dates are filled in for you to check.
            </small>
          </label>
          <div className="fields"><StoreFields /><EpicPlatformField /></div>
          <small>An order history needs the account. The store is found from the text; enter it for a plain list.</small>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="primary" disabled={busy}>{busy ? 'Reading…' : 'Read text'}</button>
        </form>
      </Dialog>
    )
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const ownership = status === 'wishlist' ? null : readOwnership(e.currentTarget)
    run(async () => {
      try {
        await api('POST', '/games', {
          title: picked.title, metadata_id: picked.meta?.metadata_id ?? null, kind, status, ownership, allow_duplicate: repeat, website: picked.website,
        })
      } catch (e) {
        if (e instanceof ApiError && e.status === 409 && ownership) setRepeat(true)
        throw e
      }
      onChange()
      onClose()
    })
  }
  return (
    <Dialog title={picked.title} onClose={onClose}>
      <form onSubmit={submit}>
        <label>Status
          <select value={status} onChange={(e) => setStatus(e.target.value as Status)}>
            {statusesOf(kind).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        {status !== 'wishlist' && <OwnershipFields key={kind} own={starter(kind, play)} />}
        {error && <p className="error" role="alert">{error}</p>}
        <p className="actions">
          <button className="primary" disabled={busy}>{repeat ? 'Add another copy' : 'Add'}</button>
          <button type="button" onClick={() => { setPicked(undefined); setRepeat(false) }}>Back to search</button>
        </p>
      </form>
    </Dialog>
  )
}

export function GameDetails({ game, onClose, onChange }: { game: Game; onClose: () => void; onChange: () => Promise<void> }) {
  const [editing, setEditing] = useState<string>()
  const [panel, setPanel] = useState<'picture' | 'link'>()
  const [linked, setLinked] = useState<Meta>()
  const { kind } = game
  const paid = kind === 'subscription'
  const { error, busy, run } = useAction()
  const act = (method: string, path: string, body?: object, after?: () => void) =>
    run(async () => {
      await api(method, path, body)
      await onChange()
      after?.()
    })
  const save = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
    act('PATCH', `/games/${game.id}`, {
      title: f.title, status: f.status, ...(f.hours_played !== undefined && { rating: f.rating ? Number(f.rating) : null, hours_played: Number(f.hours_played) }), favorite: f.favorite === 'on', notes: f.notes,
    }, onClose)
  }
  const ownForm = (own?: Ownership) => (
    <form className="panel" onSubmit={(e) => {
      e.preventDefault()
      act(own ? 'PUT' : 'POST', own ? `/ownerships/${own.id}` : `/games/${game.id}/ownerships`,
        readOwnership(e.currentTarget), () => setEditing(undefined))
    }}>
      <OwnershipFields own={own} />
      <p className="actions">
        <button className="primary" disabled={busy}>Save copy</button>
        <button type="button" onClick={() => setEditing(undefined)}>Cancel</button>
      </p>
    </form>
  )
  const move = (to: Kind) => act('PATCH', `/games/${game.id}`, {
    kind: to, status: statusesOf(to).some(([s]) => s === game.status) ? game.status : to === 'subscription' ? 'active' : 'owned',
  }, onClose)
  const show = (p: typeof panel) => { setLinked(undefined); setPanel(panel === p ? undefined : p) }
  const link = (m: Meta, keep_picture: boolean) =>
    act('POST', `/games/${game.id}/link`, { metadata_id: m.metadata_id, keep_picture }, () => show(undefined))
  const facts = [
    ['Released', game.release_date], [kind === 'book' ? 'Author' : 'Developer', game.developers.join(', ')], ['Publisher', game.publishers.join(', ')],
    ['Genres', game.genres.join(', ')], ['Platforms', game.platforms.join(', ')],
  ].filter(([, v]) => v)

  return (
    <Dialog title={game.title} onClose={onClose}>
      <div className="overview">
        <Cover game={game} />
        <div>
          {game.description && <p>{game.description}</p>}
          <dl className="facts">{facts.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
          <p className="actions">
            {game.website ? <a className="button primary" href={game.website} target="_blank" rel="noreferrer">Open store</a>
              : <button className="primary" aria-expanded={panel === 'link'} onClick={() => show('link')}>Update link</button>}
            <button aria-expanded={panel === 'picture'} onClick={() => show('picture')}>
              <svg className="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16v4ZM13 7l4 4" /></svg>Edit image
            </button>
            {(Object.keys(KINDS) as Kind[]).filter((k) => k !== kind).map((k) => (
              <button key={k} disabled={busy} onClick={() => move(k)}>Move to {k === 'game' ? 'Games' : KINDS[k].title}</button>
            ))}
          </p>
        </div>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {panel === 'picture' && (
        <div className="panel">
          <PictureField path={`/games/${game.id}`} title={game.title} kind={kind} picture={game.cover_url} onChange={onChange} />
          {game.website && <p className="actions"><button onClick={() => show('link')}>Change store link</button></p>}
        </div>
      )}
      {panel === 'link' && !linked && (
        <div className="panel">
          <GameSearch initial={game.title} play={kind !== 'game' || game.ownerships.some(isMobile)} kind={kind} onPick={(_, meta, website) => {
            if (!meta) return website ? act('PATCH', `/games/${game.id}`, { website }, () => show(undefined)) : show(undefined)
            if (game.cover_url && meta.cover_url && game.cover_url !== meta.cover_url) setLinked(meta)
            else link(meta, false)
          }} />
        </div>
      )}
      {linked && (
        <div className="panel">
          <h3>Which picture do you want?</h3>
          <div className="choices">
            <button className="tile" disabled={busy} onClick={() => link(linked, true)}><Cover game={game} /><strong>Keep my picture</strong></button>
            <button className="tile" disabled={busy} onClick={() => link(linked, false)}><Cover game={linked} /><strong>Use the one from the link</strong></button>
          </div>
        </div>
      )}
      {game.background_url && <img className="hero" src={game.background_url} alt="" />}

      <h3>{paid ? 'Payments' : 'Copies you own'}</h3>
      {!game.ownerships.length && <p>None yet.</p>}
      <ul className="copies">
        {game.ownerships.map((o) => (
          <li key={o.id}>
            {editing === o.id ? ownForm(o) : (
              <>
                <span>
                  <strong>{[o.store || 'Unknown store', o.account, o.edition, o.platform].filter(Boolean).join(' · ')}</strong>
                  <small>
                    {[TYPES[o.ownership_type], o.purchase_date, o.purchase_price != null && money(o.purchase_price, o.currency),
                      o.source === 'manual' ? 'added by hand' : `from ${o.source}`, o.added_at && `added ${day(o.added_at)}`].filter(Boolean).join(' · ')}
                  </small>
                </span>
                <button onClick={() => setEditing(o.id)}>Edit</button>
                <button disabled={busy} onClick={() => confirm('Remove this copy?') && act('DELETE', `/ownerships/${o.id}`)}>Remove</button>
              </>
            )}
          </li>
        ))}
      </ul>
      {editing === 'new' ? ownForm() : <button onClick={() => setEditing('new')}>{paid ? 'Add a payment' : 'Add a copy'}</button>}

      <h3>Your notes</h3>
      <form onSubmit={save}>
        <div className="fields">
          <label>Status
            <select name="status" defaultValue={game.status}>
              {statusesOf(kind).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          {kind === 'game' && <><label>Rating, 1 to 10<input name="rating" type="number" min="1" max="10" defaultValue={game.rating ?? ''} /></label>
          <label>Hours played<input name="hours_played" type="number" min="0" step="any" required defaultValue={game.hours_played} /></label></>}
          <label className="check"><input name="favorite" type="checkbox" defaultChecked={game.favorite} /> Favorite</label>
          <label className="wide">Title<input name="title" required maxLength={300} defaultValue={game.title} /></label>
          <label className="wide">Notes<textarea name="notes" rows={3} defaultValue={game.notes} /></label>
        </div>
        <p className="actions">
          <button className="primary" disabled={busy}>Save</button>
          <button type="button" className="danger" disabled={busy}
            onClick={() => confirm(`Delete ${game.title} and its ${paid ? 'payments' : 'copies'}?`) && act('DELETE', `/games/${game.id}`)}>
            Delete {KINDS[game.kind].one}
          </button>
        </p>
      </form>
    </Dialog>
  )
}
