export const STATUSES = {
  wishlist: 'Wishlist', owned: 'Owned', backlog: 'Backlog', playing: 'Currently playing', completed: 'Completed',
  completed_100: '100% completed', dropped: 'Dropped', on_hold: 'On hold',
  active: 'Active', cancelled: 'Cancelled',
}
export const KINDS = {
  game: { one: 'game', many: 'games', title: 'All games' },
  app: { one: 'app', many: 'apps', title: 'Apps' },
  movie: { one: 'movie', many: 'movies', title: 'Movies' },
  book: { one: 'book', many: 'books', title: 'Books' },
  subscription: { one: 'subscription', many: 'subscriptions', title: 'Subscriptions' },
}
export type Kind = keyof typeof KINDS
export const isMedia = (kind: Kind) => kind === 'movie' || kind === 'book'
/** The statuses that make sense in a section. */
export const statusesOf = (kind: Kind) => (Object.entries(STATUSES) as [Status, string][]).filter(([s]) =>
  kind === 'subscription' ? s === 'active' || s === 'cancelled' : kind === 'app' ? s === 'owned' || s === 'wishlist' : isMedia(kind) ? s === 'owned' || s === 'wishlist' || s === 'completed' : s !== 'active' && s !== 'cancelled')
export const TYPES = {
  purchased: 'Paid', free: 'Free', subscription: 'Subscription', physical: 'Physical copy', borrowed: 'Borrowed',
}
export const STORES = [
  'Steam', 'Epic Games', 'GOG', 'EA App', 'Ubisoft', 'Battle.net', 'STOVE', 'Amazon Luna', 'itch.io', 'Digiphile',
  'Microsoft Store', 'Xbox', 'PlayStation', 'Nintendo', 'Riot Games', 'Legacy Games', 'Google Play', 'App Store',
]
export const isEpic = (store: string) => /^epic( games)?( store)?$/i.test(store.trim())
export const isPlay = (store: string) => /^google play( store)?$|^play store$/i.test(store.trim())
/** Copies for a phone or tablet, from any store. */
export const isMobile = (o: { store: string; platform: string }) =>
  /mobile|android|ios|iphone|ipad/i.test(o.platform) || (!o.platform && (isPlay(o.store) || /^app store$/i.test(o.store)))
export type Status = keyof typeof STATUSES

export type Own = {
  store: string
  account: string
  edition: string
  platform: string
  purchase_date: string | null
  purchase_price: number | null
  currency: string | null
  ownership_type: keyof typeof TYPES
}
export type Ownership = Own & { id: string; source: string; added_at: string | null }
export type Meta = {
  metadata_id: string | null
  title: string
  cover_url: string | null
  background_url: string | null
  description: string | null
  release_date: string | null
  website: string | null
  developers: string[]
  publishers: string[]
  genres: string[]
  platforms: string[]
}
export type Game = Meta & {
  id: string
  kind: Kind
  status: Status
  rating: number | null
  hours_played: number
  favorite: boolean
  notes: string
  added_at: string
  ownerships: Ownership[]
}
export type RowState = 'pending' | 'confirmed' | 'review' | 'duplicate' | 'failed' | 'skipped' | 'added'
export type ImportRow = {
  id: string
  title: string
  state: RowState
  metadata_id: string | null
  candidates: string[]
  note: string
  data: Own & { source: string; kind?: Kind; cover_url?: string; website?: string; icon?: string; page?: string }
}
export type ImportSummary = { id: string; name: string; created_at: string; counts: Partial<Record<RowState, number>>; sources: Source[] }
export type Source = { store: string; account: string; latest_date: string | null; latest_title: string }
export type Import = {
  id: string
  name: string
  rows: ImportRow[]
  metadata: Record<string, Pick<Meta, 'title' | 'cover_url' | 'release_date'>>
}

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message)
  }
}

export async function api<T = void>(method: string, path: string, body?: object): Promise<T> {
  const form = body instanceof FormData
  const r = await fetch(`/api${path}`, {
    method,
    headers: body && !form ? { 'Content-Type': 'application/json' } : undefined,
    body: form ? body : body && JSON.stringify(body),
  }).catch(() => {
    throw new ApiError('The library server is not running. Start it and try again.', 0)
  })
  if (r.ok) return r.status === 204 ? (undefined as T) : r.json()
  const detail = (await r.json().catch(() => null))?.detail
  const message = Array.isArray(detail)
    ? detail.map((d) => `${d.loc.at(-1).replaceAll('_', ' ')}: ${d.msg}`).join('. ')
    : detail
  throw new ApiError(message || `The server answered with an error (${r.status}).`, r.status)
}

/** A day such as 26 Dec 2026, from a date or a time. */
export const day = (d: string | null) =>
  d ? new Date(d.length === 10 ? `${d}T00:00` : d).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : ''
export const year = (d: string | null) => d?.slice(0, 4) ?? ''
export const money = (n: number, currency: string | null) =>
  currency ? new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(n) : n.toFixed(2)
