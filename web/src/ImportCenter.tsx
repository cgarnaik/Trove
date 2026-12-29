import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { api, day, isEpic, isPlay, KINDS, money, TYPES, year, type Game, type Import, type Kind, type ImportRow, type ImportSummary, type RowState } from './api'
import { Dialog, EpicPlatformField, epicPlatforms, GameSearch, OwnershipFields, PictureField, readOwnership, StoreFields, useAction } from './GameDialogs'
import { Cover, Pager, plain, usePages, useView, ViewSwitch } from './Library'

const STATES: Record<RowState, string> = {
  review: 'Needs review', confirmed: 'Ready to add', duplicate: 'Already owned', failed: 'Lookup failed',
  pending: 'Matching', skipped: 'Skipped', added: 'Added',
}
const ORDER = Object.keys(STATES) as RowState[]

export function ImportCenter({ id, games, onAdded }: { id?: string; games: Game[]; onAdded: () => void }) {
  return id ? <Review key={id} id={id} onAdded={onAdded} /> : <Start games={games} />
}

type Known = { store: string; account: string; count: number; added: string; latest: string; title: string }

/** For each store account: how many games it has, when one was last added, and the newest purchase. */
function knownAccounts(games: Game[]) {
  const found = new Map<string, Known>()
  for (const g of games) for (const o of g.ownerships) {
    if (!o.store) continue
    const key = `${o.store}\n${o.account.toLowerCase()}`
    const k = found.get(key) ?? { store: o.store, account: o.account, count: 0, added: '', latest: '', title: '' }
    k.count++
    if ((o.added_at ?? '') > k.added) k.added = o.added_at!
    if ((o.purchase_date ?? '') > k.latest) { k.latest = o.purchase_date!; k.title = g.title }
    found.set(key, k)
  }
  return [...found.values()].sort((a, b) => a.store.localeCompare(b.store) || a.account.localeCompare(b.account))
}

function Start({ games }: { games: Game[] }) {
  const known = useMemo(() => knownAccounts(games), [games])
  const [from, setFrom] = useState<Known>()
  const [files, setFiles] = useState(false)
  const paste = useRef<HTMLTextAreaElement>(null)
  const [history, setHistory] = useState<ImportSummary[]>([])
  const past = usePages('history', history, '')
  const { error, busy, run } = useAction()
  const load = () => api<ImportSummary[]>('GET', '/imports').then(setHistory)
  useEffect(() => { run(load) }, [])
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    // An empty file input still submits one nameless file.
    if (!(form.get('files') as File)?.name) form.delete('files')
    // The server takes at most 1 MB as text, and the HTML of a long history is more.
    const text = String(form.get('text'))
    if (text.length > 300_000) {
      form.delete('text')
      form.append('files', new File([text], 'Pasted text.txt'))
    }
    run(async () => {
      const { id } = await api<{ id: string }>('POST', '/imports', form)
      location.hash = `#import/${id}`
    })
  }
  return (
    <>
      <h2>Import</h2>
      <p>Paste an order history from Epic Games, Steam, GOG, Google Play or Legacy Games. Google Play orders are sorted into games, apps, movies, books and subscriptions. Nothing joins your library until you press Add. Add-ons and extras in an order history are skipped; you can still add them from there.</p>
      {known.length > 0 && (
        <>
          <h3>Where you left off</h3>
          <ul className="cards">
            {known.map((k) => (
              <li className="card" key={`${k.store}\n${k.account}`} aria-current={from === k || undefined}>
                <div><strong>{k.store}</strong><small>{k.account || 'No account set'}</small></div>
                <dl className="facts">
                  <div><dt>Newest game</dt><dd>{k.title ? `${k.title}, ${day(k.latest)}` : 'No dates saved'}</dd></div>
                  <div><dt>Last added</dt><dd>{day(k.added)}</dd></div>
                  <div><dt>Copies</dt><dd>{k.count}</dd></div>
                </dl>
                <button aria-label={`Add newer games from ${k.store} ${k.account}`} onClick={() => { setFrom(k); setFiles(false); setTimeout(() => paste.current?.focus()) }}>Add newer games</button>
              </li>
            ))}
          </ul>
        </>
      )}
      <h3>Add from text or files</h3>
      <form className="import-form card" onSubmit={submit}>
        {from && (
          <p role="status" className="notice">
            Adding to {from.store}{from.account && `, ${from.account}`}. {from.latest
              ? `In your ${from.store} order history, copy from the top down to “${from.title}” (${day(from.latest)}). Copying a few older ones too is fine: games you already have are not added twice.`
              : 'Paste your newer games. Games you already have are not added twice.'}
          </p>
        )}
        <div className="tabs" role="group" aria-label="Add from">
          <button type="button" aria-pressed={!files} onClick={() => setFiles(false)}>Paste text</button>
          <button type="button" aria-pressed={files} onClick={() => setFiles(true)}>Choose files</button>
        </div>
        {/* Both stay in the form, so switching loses nothing. */}
        <label hidden={files}>Game names, one per line, purchase emails, or an order history<textarea ref={paste} name="text" rows={9} />
          <small>To mix stores, put a heading such as “Epic (you@mail.com)” above each store’s games. For Google Play you can also paste the HTML of the order history page: its links find the exact apps.</small>
        </label>
        <label hidden={!files}>Files
          <input name="files" type="file" multiple accept=".csv,.tsv,.xlsx,.xlsm,.json,.txt,.png,.jpg,.jpeg,.webp,.bmp" />
          <small>CSV, Excel, JSON, TXT, or screenshots. Spreadsheets need a column named Title, Game or Name.</small>
        </label>
        <div className="fields">
          <StoreFields key={from && `${from.store}\n${from.account}`} own={from} />
          <EpicPlatformField />
        </div>
        <small>Used for games whose store or account the text does not name. An order history needs the account.</small>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{busy ? 'Reading…' : 'Find matches'}</button>
      </form>
      {history.length > 0 && <h3>Import history</h3>}
      <ul className="copies">
        {past.items.map((i) => (
          <li key={i.id}>
            <span>
              <a href={`#import/${i.id}`}>{i.sources.length ? i.sources.map((s) => [s.store, s.account].filter(Boolean).join(' · ')).join(', ') : i.name}</a>
              {i.sources.filter((s) => s.latest_date).map((s) => (
                <small key={`${s.store}\n${s.account}`}>Newest{i.sources.length > 1 && ` from ${[s.store, s.account].filter(Boolean).join(' · ')}`}: {s.latest_title}, {day(s.latest_date)}</small>
              ))}
              <small>
                {i.name}, added {new Date(i.created_at).toLocaleString()} · {ORDER.filter((s) => i.counts[s]).map((s) => `${i.counts[s]} ${STATES[s].toLowerCase()}`).join(', ')}
              </small>
            </span>
            <button disabled={busy} onClick={() => confirm('Delete this import from the history? Games already added stay in your library.') &&
              run(async () => { await api('DELETE', `/imports/${i.id}`); await load() })}>Delete</button>
          </li>
        ))}
      </ul>
      <Pager pages={past} noun="imports" />
    </>
  )
}

function Review({ id, onAdded }: { id: string; onAdded: () => void }) {
  const [data, setData] = useState<Import>()
  const [tab, setTab] = useState<RowState>()
  const [added, setAdded] = useState(0)
  const [query, setQuery] = useState('')
  const [view, setView] = useView('import', 'list')
  const [searching, setSearching] = useState<ImportRow>()
  const { error, busy, run } = useAction()
  const load = useCallback(() => api<Import>('GET', `/imports/${id}`).then(setData), [id])
  useEffect(() => { run(load) }, [load])

  const count = (s: RowState) => data?.rows.filter((r) => r.state === s).length ?? 0
  const pending = count('pending')
  useEffect(() => {
    if (!pending) return
    const t = setTimeout(() => load().catch(() => setData((d) => d && { ...d })), 1000)
    return () => clearTimeout(t)
  }, [data, pending, load])

  const tabs = ORDER.filter(count)
  const current = tab && count(tab) ? tab : tabs[0]
  const list = usePages('import', (data?.rows ?? []).filter((r) => r.state === current && plain(r.title).includes(plain(query.trim()))), `${current}\n${query}`)

  if (!data) return error ? <p className="error" role="alert">{error} <a href="#import">Back to import</a></p> : <p>Loading…</p>
  const patch = (row: ImportRow, body: object) =>
    run(async () => { await api('PATCH', `/import-rows/${row.id}`, body); await load() })
  const ready = count('confirmed')
  const unknown = count('failed') + data.rows.filter((r) => r.state === 'review' && !r.metadata_id && isPlay(r.data.store)).length

  return (
    <>
      <p><a href="#import">Back to import</a></p>
      <h2>{[...new Set(data.rows.map((r) => [r.data.store, r.data.account].filter(Boolean).join(' · ')))].filter(Boolean).slice(0, 3).join(', ') || data.name}</h2>
      {pending > 0 && (
        <p role="status">
          <progress max={data.rows.length} value={data.rows.length - pending} /> Matching {data.rows.length - pending} of {data.rows.length}
        </p>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {added > 0 && <p role="status">Added {added} {added === 1 ? 'item' : 'items'}. <a href="#">See your games</a>{(Object.keys(KINDS) as Kind[]).filter((k) => k !== 'game' && data.rows.some((r) => r.state === 'added' && r.data.kind === k)).map((k) => <span key={k}>, <a href={`#${KINDS[k].many}`}>{KINDS[k].many}</a></span>)}</p>}
      <div className="bar sticky">
        <div className="tabs" role="group" aria-label="Show">
          {tabs.map((s) => <button key={s} aria-pressed={s === current} onClick={() => setTab(s)}>{STATES[s]} {count(s)}</button>)}
        </div>
        {unknown > 0 && <button disabled={busy || pending > 0} onClick={() => run(async () => { await api('POST', `/imports/${id}/retry`); await load() })}>Look up {unknown} again</button>}
        <button className="primary" disabled={busy || pending > 0 || !ready} onClick={() => run(async () => {
          setAdded((await api<{ added: number }>('POST', `/imports/${id}/commit`)).added)
          await load()
          onAdded()
        })}>Add {ready} to library</button>
      </div>
      <div className="toolbar" ref={list.top}>
        <label className="grow"><span className="sr">Search this import</span>
          <input type="search" placeholder={`Search ${STATES[current]?.toLowerCase() ?? 'this import'}`} value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
        <ViewSwitch view={view} onChange={setView} />
      </div>
      {!list.total && query.trim() && <p>No games match in this tab.</p>}
      <ul className={view === 'grid' ? 'rows tiles' : 'rows'}>
        {list.items.map((r) => (
          <Row key={r.id} row={r} details={view === 'details'} metadata={data.metadata} busy={busy} patch={(b) => patch(r, b)} onPicture={load} onSearch={() => setSearching(r)} />
        ))}
      </ul>
      <Pager pages={list} noun="items" />
      {searching && (
        <Dialog title={`Match “${searching.title}”`} onClose={() => setSearching(undefined)}>
          <GameSearch initial={searching.title} play={isPlay(searching.data.store)} kind={searching.data.kind} onPick={(title, meta, website) => {
            patch(searching, { metadata_id: meta?.metadata_id ?? null, state: 'confirmed', ...(meta ? {} : { title }), ...(website && { website }) })
            setSearching(undefined)
          }} />
        </Dialog>
      )}
    </>
  )
}

function Row({ row, details, metadata, busy, patch, onPicture, onSearch }: {
  row: ImportRow; details: boolean; metadata: Import['metadata']; busy: boolean; patch: (b: object) => void; onPicture: () => Promise<void>; onSearch: () => void
}) {
  const [editing, setEditing] = useState<'copy' | 'picture'>()
  const match = row.metadata_id ? metadata[row.metadata_id] : undefined
  const open = row.state !== 'added' && row.state !== 'pending'
  const d = row.data
  const copy = [d.store, d.account || (d.store && 'no account set'), d.edition, d.platform, d.purchase_date, d.purchase_price != null && `${d.purchase_price} ${d.currency ?? ''}`]
  return (
    <li>
      <Cover game={{ title: match?.title ?? '', cover_url: d.cover_url || match?.cover_url || d.icon || null }} />
      <div className="detected">
        <strong>{row.title}</strong>
        <small>{copy.filter(Boolean).join(' · ') || 'No store set'}</small>
        {(d.website || d.page) && <small><a href={d.website || d.page} target="_blank" rel="noreferrer">Store link</a></small>}
        {row.note && <small className="warn">{row.note}</small>}
      </div>
      {open ? (
        <label className="match">Match
          <select value={row.metadata_id ?? ''} disabled={busy}
            onChange={(e) => patch({ metadata_id: e.target.value || null, state: 'confirmed' })}>
            <option value="">No match, keep the name as typed</option>
            {[...new Set([...row.candidates, ...(row.metadata_id ? [row.metadata_id] : [])])].map((c) => (
              <option key={c} value={c}>{metadata[c]?.title ?? row.title} {year(metadata[c]?.release_date ?? null)}</option>
            ))}
          </select>
        </label>
      ) : <span className="match">{match?.title}</span>}
      {open && isPlay(d.store) && (
        <label>Section
          <select value={d.kind ?? 'game'} disabled={busy} onChange={(e) => patch({ kind: e.target.value })}>
            {(Object.keys(KINDS) as Kind[]).map((k) => <option key={k} value={k}>{KINDS[k].one[0].toUpperCase() + KINDS[k].one.slice(1)}</option>)}
          </select>
        </label>
      )}
      {open && isEpic(d.store) && (
        <label>Platform
          <select value={d.platform} disabled={busy} onChange={(e) => patch({ platform: e.target.value })}>
            {epicPlatforms(d.platform).map((p) => <option key={p} value={p}>{p || 'Not set'}</option>)}
          </select>
        </label>
      )}
      {open && (
        <div className="actions">
          {row.state === 'duplicate' && <button disabled={busy} onClick={() => patch({ keep_duplicate: true })}>Add anyway</button>}
          {(row.state === 'review' || row.state === 'failed' || row.state === 'skipped') && (
            <button className="primary" disabled={busy} onClick={() => patch({ state: 'confirmed' })}>{row.metadata_id ? 'Confirm' : 'Keep as typed'}</button>
          )}
          <button disabled={busy} onClick={onSearch}>Search</button>
          <button aria-expanded={editing === 'copy'} onClick={() => setEditing(editing === 'copy' ? undefined : 'copy')}>Edit copy</button>
          <button aria-expanded={editing === 'picture'} onClick={() => setEditing(editing === 'picture' ? undefined : 'picture')}>Picture</button>
          {row.state !== 'skipped' && <button disabled={busy} onClick={() => patch({ state: 'skipped' })}>Skip</button>}
        </div>
      )}
      {details && (
        <dl className="facts">
          {[['Store', d.store], ['Account', d.account], ['Platform', d.platform], ['Edition', d.edition], ['Ownership', TYPES[d.ownership_type]],
            ['Bought', d.purchase_date], ['Price', d.purchase_price != null && money(d.purchase_price, d.currency)],
            ['Released', match?.release_date], ['From', d.source]].map(([k, v]) => <div key={String(k)}><dt>{k}</dt><dd>{v || 'Not set'}</dd></div>)}
        </dl>
      )}
      {open && editing === 'picture' && (
        <div className="panel"><PictureField path={`/import-rows/${row.id}`} title={row.title} kind={d.kind} picture={d.cover_url} onChange={onPicture} /></div>
      )}
      {editing === 'copy' && (
        <form className="panel" onSubmit={(e) => { e.preventDefault(); patch({ ownership: readOwnership(e.currentTarget) }); setEditing(undefined) }}>
          <OwnershipFields own={d} />
          <button className="primary" disabled={busy}>Save copy</button>
        </form>
      )}
    </li>
  )
}
