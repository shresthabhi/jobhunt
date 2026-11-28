// "New since last visit".
// localStorage keeps when you last opened the app; sessionStorage pins this session's baseline,
// so reloading the page doesn't make everything "seen" again. Times are UTC ISO strings.

const LAST = 'jobhunt.lastVisit'
const BASE = 'jobhunt.visitBaseline'

function read(store: Storage, key: string): string | null {
  try {
    return store.getItem(key)
  } catch {
    return null
  }
}
function write(store: Storage, key: string, value: string) {
  try {
    store.setItem(key, value)
  } catch {
    /* storage unavailable: feature degrades to "no baseline" */
  }
}

/** Baseline for this browser session: the previous visit's time, or null on a first visit. */
export function visitBaseline(): string | null {
  const pinned = read(sessionStorage, BASE)
  if (pinned !== null) return pinned || null
  const prev = read(localStorage, LAST)
  write(sessionStorage, BASE, prev ?? '')
  write(localStorage, LAST, new Date().toISOString())
  return prev
}

/** "Mark all as seen": move the baseline to now. */
export function markAllSeen(): string {
  const now = new Date().toISOString()
  write(sessionStorage, BASE, now)
  write(localStorage, LAST, now)
  return now
}

/** Backend datetimes are naive UTC. */
export function utc(d: string): Date {
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(d) ? d : d + 'Z')
}

export function isNewSince(firstSeen: string, baseline: string | null): boolean {
  return baseline !== null && utc(firstSeen) > new Date(baseline)
}
