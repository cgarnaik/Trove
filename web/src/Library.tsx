import { Fragment, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { useAction } from './GameDialogs'
import { api, day, isEpic, isMedia, isMobile, KINDS, money, STATUSES, statusesOf, TYPES, year, type Game, type Kind, type Ownership, type Status } from './api'

/** What each sort compares, and its order before and after the button beside it is pressed. */
const SORTS: Record<string, { value: (g: Game) => string | number; down?: boolean; order: [string, string] }> = {
  'Recently added': { value: (g) => g.added_at, down: true, order: ['Newest first', 'Oldest first'] },
  Name: { value: (g) => g.title, order: ['A to Z', 'Z to A'] },
  'Release date': { value: (g) => g.release_date ?? '', down: true, order: ['Newest first', 'Oldest first'] },
  'Purchase date': { value: (g) => lastBought(g), down: true, order: ['Newest first', 'Oldest first'] },
  'Price paid': { value: (g) => paid(g), down: true, order: ['High to low', 'Low to high'] },
  Category: { value: (g) => g.genres[0], order: ['A to Z', 'Z to A'] },
}
const { compare } = new Intl.Collator(undefined, { numeric: true })
const sorter = (sort: string, reversed: boolean) => (a: Game, b: Game) => {
  const { value, down = false } = SORTS[sort]
  const [x, y] = [value(a), value(b)]
  if (x === '' || y === '') return x === y ? 0 : x === '' ? 1 : -1  // without a date it comes last in both orders
  const order = typeof x === 'number' ? x - (y as number) : compare(x, y as string)
  return (down !== reversed ? -order : order) || (sort === 'Category' ? compare(a.title, b.title) : 0)
}
// shortcut: adds amounts as they are, convert them when prices in several currencies must be compared
const paid = (g: Game) => g.ownerships.reduce((sum, o) => sum + (o.purchase_price ?? 0), 0)
const lastBought = (g: Game) => g.ownerships.reduce((d, o) => (o.purchase_date && o.purchase_date > d ? o.purchase_date : d), '')

/** Google Play calls all of these Personalization or Tools, so their names tell them apart. */
const APP_TYPES: [string, RegExp][] = [
  ['Watch faces', /watch ?faces?\b/i], ['Icon packs', /\bicon ?packs?\b|\bicons\b/i], ['Wallpapers', /wallpapers?\b|\bklwp\b/i],
  ['Widgets', /\bwidgets?\b|kwgt/i], ['Launchers', /\blauncher\b/i], ['Keyboards', /\bkeyboards?\b/i],
]
/** Descriptions often mention wallpapers and widgets in passing, so only these are read from there. */
const HINTS: [string, RegExp][] = [['Watch faces', /watch ?faces?\b|\bwear ?os\b|\bcomplications?\b/i], ['Icon packs', /\bicon ?packs?\b/i]]
const appCategory = (g: Game) => {
  const given = g.genres[0] ?? 'Other'
  const type = APP_TYPES.find(([, name]) => name.test(g.title))
    ?? (given === 'Personalization' ? HINTS.find(([, words]) => words.test(`${g.title} ${g.description ?? ''}`)) : undefined)
  return type?.[0] ?? (given === 'Education' ? 'Learning' : given)
}
export const plain = (s: string) => s.normalize('NFKD').replace(/[\p{M}™®'’]/gu, '').toLowerCase()

export function Cover({ game }: { game: { title: string; cover_url: string | null } }) {
  const [broken, setBroken] = useState<string>()
  return game.cover_url && broken !== game.cover_url ? (
    <img className="cover" src={game.cover_url} alt="" loading="lazy" onError={() => setBroken(game.cover_url!)}
      // App icons and wide pictures are shown whole instead of cut to the shape of a box.
      onLoad={(e) => { const i = e.currentTarget, shape = i.naturalWidth / i.naturalHeight; i.classList.toggle('whole', shape > 0.85); i.classList.toggle('square', shape > 0.85 && shape < 1.15) }} />
  ) : (
    <span className="cover blank" aria-hidden="true">{game.title}</span>
  )
}

const VIEWS = { grid: 'Grid', list: 'List', details: 'Details' }
export type View = keyof typeof VIEWS

/** The chosen view, remembered in this browser for each page. */
export function useView(page: string, initial: View) {
  const [view, setView] = useState<View>(() => (localStorage[`view-${page}`] in VIEWS ? localStorage[`view-${page}`] : initial))
  return [view, (v: View) => { localStorage[`view-${page}`] = v; setView(v) }] as const
}

export function ViewSwitch({ view, onChange }: { view: View; onChange: (v: View) => void }) {
  return (
    <div className="tabs" role="group" aria-label="View">
      {(Object.keys(VIEWS) as View[]).map((v) => <button key={v} aria-pressed={v === view} onClick={() => onChange(v)}>{VIEWS[v]}</button>)}
    </div>
  )
}

const unique = (copies: Ownership[], read: (o: Ownership) => string | false | null) => [...new Set(copies.map(read))].filter(Boolean)

function Pick({ label, value, options, onChange }: {
  label: string; value: string; options: [string, string][]; onChange: (v: string) => void
}) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select>
    </label>
  )
}

function Pills({ label, value, options, onChange }: Parameters<typeof Pick>[0]) {
  return (
    <div className="chips wide" role="group" aria-label={label}>
      {options.map(([v, text]) => <button key={v} aria-pressed={v === value} onClick={() => onChange(v)}>{text}</button>)}
    </div>
  )
}

const SIZES = [21, 42, 63, 105]

/** One page of a list. Another filter (key) starts at the first page again; the size is remembered in this browser. */
export function usePages<T>(name: string, items: T[], key: string) {
  const [size, setSize] = useState<number>(() => Number(localStorage[`page-size-${name}`] ?? SIZES[0]))
  const [at, setAt] = useState({ key, page: 1 })
  const pages = size ? Math.max(1, Math.ceil(items.length / size)) : 1
  const page = Math.min(at.key === key ? at.page : 1, pages)
  const top = useRef<HTMLDivElement>(null)
  return {
    items: size ? items.slice((page - 1) * size, page * size) : items, total: items.length, page, pages, size, top,
    go: (p: number) => { setAt({ key, page: p }); top.current?.scrollIntoView() },
    resize: (n: number) => { localStorage[`page-size-${name}`] = String(n); setSize(n); setAt({ key, page: 1 }) },
  }
}

export function Pager({ pages: p, noun }: { pages: ReturnType<typeof usePages>; noun: string }) {
  if (p.total <= SIZES[0]) return null
  const near = [...new Set([1, p.page - 1, p.page, p.page + 1, p.pages])].filter((n) => n >= 1 && n <= p.pages)
  const first = p.size ? (p.page - 1) * p.size + 1 : 1
  return (
    <nav className="pager" aria-label="Pages">
      <span>{first}–{p.size ? Math.min(p.page * p.size, p.total) : p.total} of {p.total} {noun}</span>
      {p.pages > 1 && (
        <span className="pages">
          <button disabled={p.page === 1} onClick={() => p.go(p.page - 1)}>Previous</button>
          {near.map((n, i) => (
            <Fragment key={n}>
              {i > 0 && n - near[i - 1] > 1 && <span>…</span>}
              <button aria-label={`Page ${n}`} aria-current={n === p.page ? 'page' : undefined} onClick={() => p.go(n)}>{n}</button>
            </Fragment>
          ))}
          <button disabled={p.page === p.pages} onClick={() => p.go(p.page + 1)}>Next</button>
        </span>
      )}
      <label>Per page
        <select value={p.size} onChange={(e) => p.resize(Number(e.target.value))}>
          {SIZES.map((n) => <option key={n} value={n}>{n}</option>)}
          <option value={0}>All</option>
        </select>
      </label>
    </nav>
  )
}

type Sync = { running: boolean; left: number }

/** Fetches missing pictures and data. It also shows a search that the server started by itself. */
function useSync(onChange: () => Promise<void>) {
  const [state, setState] = useState<Sync>({ running: false, left: 0 })
  const [done, setDone] = useState(false)
  const { error, run } = useAction()
  const look = () => api<Sync>('GET', '/sync')
  useEffect(() => { look().then(setState, () => {}) }, [])
  useEffect(() => {
    if (!state.running) return
    const t = setInterval(() => look().then(async (next) => {
      await onChange()
      setState(next)
      setDone(!next.running)
    }, () => {}), 2000)
    return () => clearInterval(t)
  }, [state.running, onChange])
  const start = () => run(async () => {
    setDone(false)
    await api('POST', '/sync')
    setState(await look().then((s) => ({ ...s, running: true })))
  })
  return { ...state, done, error, start }
}

const NO_ACCOUNT = 'none'
const NO_PLATFORM = 'none'
const isPC = (o: Ownership) =>
  !isMobile(o) && !(isEpic(o.store) && !o.platform) && !/ps\d|playstation|xbox|switch|nintendo/i.test(`${o.platform} ${o.store}`)

/** Where a game is owned, with the number of copies there. Epic has its own mobile store. */
const places = (g: Game) => {
  const n = new Map<string, number>()
  for (const o of g.ownerships) {
    const place = `${o.store || 'Unknown store'}${isEpic(o.store) && isMobile(o) ? ' Mobile' : ''}`
    n.set(place, (n.get(place) ?? 0) + 1)
  }
  return [...n]
}

export function Library({ kind, games: all, onOpen, onAdd, onChange }: {
  kind: Kind; games: Game[]; onOpen: (id: string) => void; onAdd: () => void; onChange: () => Promise<void>
}) {
  const games = useMemo(() => all.filter((g) => g.kind === kind).map((g) => (kind === 'app' ? { ...g, genres: [appCategory(g)] } : g)), [all, kind])
  const { one, many, title } = KINDS[kind]
  const page = kind === 'game' ? 'library' : kind
  const { error, busy, run } = useAction()
  const sync = useSync(onChange)
  const [open, setOpen] = useState(false)
  const [account, setAccount] = useState('')
  const [cost, setCost] = useState('')
  const [platform, setPlatform] = useState('')
  const [view, setView] = useView(page, 'grid')
  const [query, setQuery] = useState('')
  const [store, setStore] = useState('')
  const [genre, setGenre] = useState('')
  const [picture, setPicture] = useState('')
  const [several, setSeveral] = useState('')
  const [link, setLink] = useState('')
  const [status, setStatus] = useState('')
  const [sort, setSort] = useState('Recently added')
  const [reversed, setReversed] = useState(false)

  const stats = useMemo(() => {
    const owned = games.filter((g) => g.ownerships.length)
    const spent: Record<string, number> = {}
    for (const o of games.flatMap((g) => g.ownerships))
      if (o.purchase_price) spent[o.currency ?? ''] = (spent[o.currency ?? ''] ?? 0) + o.purchase_price
    const money_ = ['Spent', Object.entries(spent).map(([c, n]) => money(n, c || null)).join(' + ') || '0']
    const is = (s: Status) => String(games.filter((g) => g.status === s).length)
    if (kind === 'subscription') return [['Active', is('active')], ['Cancelled', is('cancelled')], ['Payments', String(games.reduce((n, g) => n + g.ownerships.length, 0))], money_]
    if (kind !== 'game') {
      const free = owned.filter((g) => g.ownerships.every((o) => o.ownership_type === 'free')).length
      return [[title, String(owned.length)], ['Paid', String(owned.length - free)], ['Free', String(free)], money_]
    }
    const done = owned.filter((g) => g.status.startsWith('completed')).length
    return [
      ['Games owned', String(owned.length)],
      ['Playing now', String(games.filter((g) => g.status === 'playing').length)],
      ['Completed', owned.length ? `${Math.round((done / owned.length) * 100)}%` : '0%'],
      money_,
    ]
  }, [games, kind])

  const count = (values: string[]) => {
    const n = new Map<string, number>()
    for (const v of values) if (v) n.set(v, (n.get(v) ?? 0) + 1)
    return [...n].sort(([a], [b]) => a.localeCompare(b)).map(([v, c]): [string, string] => [v, `${v} (${c})`])
  }
  const stores = useMemo(() => count(games.flatMap((g) => [...new Set(g.ownerships.map((o) => o.store))])), [games])
  const accounts = useMemo(() => count(games.flatMap((g) => [...new Set(g.ownerships.map((o) => o.account))])), [games])
  const genres = useMemo(() => {
    const found = count(games.flatMap((g) => g.genres))
    return kind === 'app' && !found.some(([c]) => c === 'Watch faces') ? [...found, ['Watch faces', 'Watch faces (0)'] as [string, string]] : found
  }, [games, kind])

  const epic = isEpic(store)
  // Store, account, platform and cost must hold for the same copy.
  const matches = (o: Ownership) =>
    (!store || o.store === store) && (!account || o.account === (account === NO_ACCOUNT ? '' : account)) &&
    (!platform || (platform === 'Mobile' ? isMobile(o) : platform === NO_PLATFORM ? isEpic(o.store) && !o.platform : isPC(o))) &&
    (!cost || (cost === 'free' ? o.ownership_type === 'free' : o.ownership_type === 'purchased' || o.ownership_type === 'physical'))
  const shown = useMemo(() => games.filter((g) =>
    plain(g.title).includes(plain(query.trim())) &&
    ((!store && !account && !cost && !platform) || g.ownerships.some(matches)) &&
    (!genre || g.genres.includes(genre)) &&
    (!picture || !g.cover_url) &&
    (!several || places(g).length > 1) &&
    (!link || !g.website) &&
    (!status || g.status === status)).sort(sorter(sort, reversed)), [games, query, store, account, platform, cost, genre, picture, several, link, status, sort, reversed])
  const noPicture = games.filter((g) => !g.cover_url).length
  // A search lists every copy; browsing shows each game once.
  const tiles = shown.flatMap((g) => {
    const copies = g.ownerships.filter(matches)
    return query.trim() && copies.length ? copies.map((o) => ({ g, copies: [o] })) : [{ g, copies }]
  })
  const list = usePages(page, tiles, [query, store, account, platform, cost, genre, picture, several, link, status, sort, reversed].join('\n'))
  const devices = useMemo(() => ({
    PC: games.filter((g) => g.ownerships.some(isPC)).length, Mobile: games.filter((g) => g.ownerships.some(isMobile)).length,
    none: games.filter((g) => g.ownerships.some((o) => isEpic(o.store) && !o.platform)).length,
  }), [games])
  const markable = query.trim() || store || account || cost || platform || genre || status
    ? tiles.flatMap((t) => t.copies).filter((o) => o.ownership_type === 'free' || o.ownership_type === 'purchased') : []
  const epicCopies = epic ? tiles.flatMap((t) => t.copies) : []
  const markPlatform = (value: 'PC' | 'Mobile') => {
    const ids = epicCopies.filter((o) => o.platform !== value).map((o) => o.id)
    if (!ids.length) return alert(`These are all set to ${value} already.`)
    if (!confirm(`Set ${ids.length} Epic ${ids.length === 1 ? 'copy' : 'copies'} to ${value}?`)) return
    run(async () => {
      await api('POST', '/ownerships/mark', { ids, platform: value })
      await onChange()
    })
  }
  const mark = (ownership_type: 'free' | 'purchased') => {
    const ids = markable.filter((o) => o.ownership_type !== ownership_type).map((o) => o.id)
    const label = ownership_type === 'free' ? 'free' : 'paid'
    if (!ids.length) return alert(`These are all marked ${label} already.`)
    if (!confirm(`Mark ${ids.length} ${ids.length === 1 ? 'copy' : 'copies'} as ${label}?`)) return
    run(async () => {
      await api('POST', '/ownerships/mark', { ids, ownership_type })
      await onChange()
    })
  }
  const fillAccount = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const value = String(new FormData(e.currentTarget).get('account')).trim()
    run(async () => {
      await api('POST', '/accounts', { store, account: value })
      await onChange()
      setAccount(value)
    })
  }

  if (!games.length)
    return (
      <section className="empty">
        <h2>No {many} yet</h2>
        <p>{kind === 'game' ? 'Bring in every game you own at once from a list, a spreadsheet or a screenshot, or add them one at a time.'
          : `Paste your Google Play order history on the Import page. It sorts every order into its section by itself. Or add one ${one} at a time.`}</p>
        <a className="button primary" href="#import">Import</a> <button onClick={onAdd}>Add one {one}</button>
      </section>
    )

  // A search shows each copy by itself, and payments for a subscription are not copies.
  const pills = (g: Game) => !query.trim() && kind !== 'subscription' && g.ownerships.length > 1
  const label = (options: [string, string][], value: string) => options.find(([v]) => v === value)?.[1] ?? value
  const FREE: [string, string][] = [['', 'Free and paid'], ['free', 'Free'], ['paid', 'Paid']]
  const inUse: [string, () => void][] = [
    [account && (account === NO_ACCOUNT ? 'No account set' : account), () => setAccount('')],
    [platform && (platform === NO_PLATFORM ? 'Epic platform not set' : `${platform} only`), () => setPlatform('')],
    [cost && label(FREE, cost), () => setCost('')], [genre, () => setGenre('')],
    [status && STATUSES[status as Status], () => setStatus('')], [picture && 'No picture', () => setPicture('')],
    [several && 'In several stores', () => setSeveral('')], [link && 'No link', () => setLink('')],
  ].filter((f): f is [string, () => void] => !!f[0])
  const clear = () => { setStore(''); inUse.forEach(([, reset]) => reset()) }

  return (
    <>
      <div className="page-head">
        <h2>{title}</h2>
        <button disabled={sync.running} onClick={sync.start}>
          <svg className={sync.running ? 'icon turning' : 'icon'} viewBox="0 0 24 24" aria-hidden="true"><path d="M20 11a8 8 0 0 0-14.3-4L3 9.5M3 4v5.5h5.5M4 13a8 8 0 0 0 14.3 4l2.7-2.5M21 20v-5.5h-5.5" /></svg>
          {sync.running ? 'Syncing…' : 'Re-sync'}
        </button>
      </div>
      {(sync.running || sync.done || sync.error) && (
        <p role="status" className="notice">
          {sync.error ? <span className="error">{sync.error}</span>
            : sync.running ? `Fetching missing pictures and data${sync.left ? `, ${sync.left} to go` : ''}. You can keep using the library.`
            : sync.left ? `Stopped with ${sync.left} left, because a source did not answer. Try again in a few minutes.`
            : noPicture ? `Re-sync finished. ${noPicture} ${noPicture === 1 ? `${one} has` : `${many} have`} no picture anywhere we look; open one to upload your own.`
            : `Re-sync finished. ${kind === 'game' ? 'Every game' : `Every ${one}`} has a picture.`}
          {!sync.running && noPicture > 0 && <button onClick={() => { clear(); setPicture('none') }}>Show {noPicture === 1 ? 'it' : 'them'}</button>}
        </p>
      )}
      <dl className="stats">{stats.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>

      <div className="toolbar">
        <label className="grow"><span className="sr">Search {many}</span>
          <input type="search" placeholder={`Search your ${many}`} value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
        <button aria-expanded={open} aria-controls="filters" onClick={() => setOpen(!open)}>Filters{inUse.length > 0 && ` (${inUse.length})`}</button>
        <label className="inline">Sort
          <select value={sort} onChange={(e) => { setSort(e.target.value); setReversed(false) }}>{Object.keys(SORTS).filter((k) => (kind === 'game' || isMedia(kind) || k !== 'Release date') && (kind === 'app' || k !== 'Category')).map((k) => <option key={k}>{k}</option>)}</select>
        </label>
        <button className="square-button" aria-pressed={reversed} aria-label={`Reverse order, now ${SORTS[sort].order[+reversed]}`} title={SORTS[sort].order[+reversed]} onClick={() => setReversed(!reversed)}>
          <svg className="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4v16M3 16l4 4 4-4M13 6h8M13 12h6M13 18h3" /></svg>
        </button>
        <ViewSwitch view={view} onChange={setView} />
      </div>
      {kind === 'game' && devices.Mobile + devices.none > 0 && (
        <div className="segments" role="group" aria-label="Device">
          {([['', 'All devices', games.length], ['PC', 'PC', devices.PC], ['Mobile', 'Mobile only', devices.Mobile], [NO_PLATFORM, 'Epic, not set', devices.none]] as [string, string, number][])
            .filter(([v, , n]) => n || !v || v === platform)
            .map(([v, name, n]) => <button key={v} aria-pressed={platform === v} onClick={() => setPlatform(v)}>{name} <small>{n}</small></button>)}
        </div>
      )}
      <Pills label="Store" value={store} onChange={setStore} options={[['', 'All stores'], ...stores]} />
      {open && (
        <div className="filters card" id="filters">
          {kind !== 'subscription' && genres.length > 0 && <Pills label={kind === 'app' ? 'Category' : 'Genre'} value={genre} onChange={setGenre} options={[['', kind === 'app' ? 'All categories' : 'All genres'], ...genres]} />}
          <Pick label="Account" value={account} onChange={setAccount} options={[['', 'All accounts'], ...accounts, [NO_ACCOUNT, 'No account set']]} />
          <Pick label="Free or paid" value={cost} onChange={setCost} options={FREE} />
          {kind === 'subscription' && <Pick label="Category" value={genre} onChange={setGenre} options={[['', 'All categories'], ...genres]} />}
          <Pick label="Status" value={status} onChange={setStatus} options={[['', 'Any status'], ...statusesOf(kind)]} />
          <Pick label="Picture" value={picture} onChange={setPicture} options={[['', 'Any'], ['none', 'No picture']]} />
          <Pick label="Store link" value={link} onChange={setLink} options={[['', 'Any'], ['none', `No link (${games.filter((g) => !g.website).length})`]]} />
          {kind !== 'subscription' && <Pick label="Owned in" value={several} onChange={setSeveral} options={[['', 'Any number of stores'], ['several', `Several stores (${games.filter((g) => places(g).length > 1).length})`]]} />}
        </div>
      )}
      <div className="bar" ref={list.top}>
        <span role="status">{query.trim() && tiles.length > shown.length ? `${tiles.length} copies of ${shown.length} ${shown.length === 1 ? one : many}` : shown.length === games.length ? `${games.length} ${games.length === 1 ? one : many}` : `${shown.length} of ${games.length} ${many}`}</span>
        {inUse.length > 0 && (
          <span className="chips used">
            {inUse.map(([name, reset]) => <button key={name} aria-label={`Remove filter ${name}`} onClick={reset}>{name} <span aria-hidden="true">×</span></button>)}
            <button className="link" onClick={clear}>Clear filters</button>
          </span>
        )}
      </div>
      {(markable.length > 0 || epicCopies.length > 0) && (
        <details className="card">
          <summary>Change all {Math.max(markable.length, epicCopies.length)} copies shown here at once</summary>
          {epicCopies.length > 0 && (
            <p className="actions mark">Epic platform
              <button disabled={busy} onClick={() => markPlatform('PC')}>PC</button>
              <button disabled={busy} onClick={() => markPlatform('Mobile')}>Mobile</button>
            </p>
          )}
          {markable.length > 0 && (
            <p className="actions mark">Free or paid
              <button disabled={busy} onClick={() => mark('free')}>Free</button>
              <button disabled={busy} onClick={() => mark('purchased')}>Paid</button>
            </p>
          )}
        </details>
      )}
      {store && account === NO_ACCOUNT && shown.length > 0 && (
        <form className="search" onSubmit={fillAccount}>
          <label className="grow">Account email or ID for every {store} copy without one
            <input name="account" list="accounts" required maxLength={100} />
          </label>
          <button className="primary" disabled={busy}>Set account</button>
        </form>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {!shown.length && <p>No {many} match these filters.</p>}
      {view === 'grid' && (
        <ul className={kind === 'game' || isMedia(kind) ? 'grid' : 'grid icons'}>
          {list.items.map(({ g, copies }) => (
            <li key={query.trim() && copies[0] ? copies[0].id : g.id}>
              <button className="tile" onClick={() => onOpen(g.id)}>
                <Cover game={g} />
                <strong>{g.favorite && <span aria-label="Favorite">★ </span>}{g.title}</strong>
                <small>{[kind === 'app' ? g.genres[0] : year(g.release_date), ...(pills(g) ? [] : new Set(copies.map((o) => o.store)))].filter(Boolean).join(' · ')}</small>
                {query.trim() && copies[0]
                  ? <small>{[copies[0].account || 'No account set', copies[0].platform, copies[0].edition].filter(Boolean).join(' · ')}</small>
                  : pills(g) ? <span className="pills">{places(g).map(([place, n]) => <small key={place}>{place}{n > 1 && ` ×${n}`}</small>)}</span>
                  : g.ownerships.length > 1 && <small>{g.ownerships.length} payments</small>}
                {copies.length > 0 && copies.every((o) => o.ownership_type === 'free') && <small className="tag">Free</small>}
                {g.status !== 'owned' && <small className="tag">{STATUSES[g.status as Status]}</small>}
              </button>
            </li>
          ))}
        </ul>
      )}
      {view === 'list' && (
        <ul className="lines">
          {list.items.map(({ g, copies }) => (
            <li key={query.trim() && copies[0] ? copies[0].id : g.id}>
              <button onClick={() => onOpen(g.id)}>
                <Cover game={g} />
                <span>
                  <strong>{g.favorite && <span aria-label="Favorite">★ </span>}{g.title}</strong>
                  <small>{[year(g.release_date), ...unique(copies, (o) => [o.store, o.account, o.platform].filter(Boolean).join(' '))].filter(Boolean).join(' · ')}</small>
                </span>
                <small className="tag">
                  {[copies.length > 0 && copies.every((o) => o.ownership_type === 'free') && 'Free', g.status !== 'owned' && STATUSES[g.status]].filter(Boolean).join(' · ')}
                </small>
              </button>
            </li>
          ))}
        </ul>
      )}
      {view === 'details' && (
        <div className="table" tabIndex={0} role="region" aria-label="Games in detail">
          <table>
            <thead><tr>{['Game', 'Store', 'Account', 'Platform', 'Free or paid', 'Bought', 'Price', 'Added', 'Status', 'Released', 'Genres'].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
            <tbody>
              {list.items.map(({ g, copies }) => (
                <tr key={query.trim() && copies[0] ? copies[0].id : g.id}>
                  <th scope="row"><button onClick={() => onOpen(g.id)}>{g.title}</button></th>
                  {[(o: Ownership) => o.store, (o: Ownership) => o.account, (o: Ownership) => o.platform, (o: Ownership) => TYPES[o.ownership_type],
                    (o: Ownership) => o.purchase_date, (o: Ownership) => o.purchase_price != null && money(o.purchase_price, o.currency),
                    (o: Ownership) => day(o.added_at)]
                    .map((read, n) => <td key={n}>{unique(copies, read).join(', ')}</td>)}
                  <td>{STATUSES[g.status]}</td><td>{g.release_date}</td><td>{g.genres.join(', ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pager pages={list} noun={tiles.length > shown.length ? 'copies' : many} />
    </>
  )
}
