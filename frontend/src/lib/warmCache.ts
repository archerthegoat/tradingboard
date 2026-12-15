import type { QueryClient, QueryKey } from '@tanstack/react-query'

export const WARM_CACHE_KEY = 'tb:warm-cache:v1'
export const WARM_CACHE_SCHEMA = 4
export const WARM_CACHE_MAX_AGE_MS = 24 * 60 * 60 * 1000
export const WARM_CACHE_MAX_CHARS = 400_000

const PERSISTED_SPECS: readonly { id: string; queryKey: QueryKey }[] = [
  { id: 'market', queryKey: ['market'] },
  { id: 'breadth', queryKey: ['breadth'] },
  { id: 'volatility', queryKey: ['volatility'] },
  { id: 'sectors', queryKey: ['sectors'] },
  { id: 'valuation', queryKey: ['valuation', ''] },
]

type StoredPayload = {
  schema: number
  generation: number
  savedAt: number
  entries: Record<string, unknown>
}

let state = {
  restored: false,
  restoredGeneration: null as number | null,
  verified: false,
  hydratedAt: 0,
}

function defaultStorage(): Storage | null {
  try {
    return typeof window !== 'undefined' && window.localStorage ? window.localStorage : null
  } catch {
    return null
  }
}

export function resetWarmCacheState() {
  state = { restored: false, restoredGeneration: null, verified: false, hydratedAt: 0 }
}

export function clearWarmCache(storage?: Storage | null) {
  try {
    ;(storage === undefined ? defaultStorage() : storage)?.removeItem(WARM_CACHE_KEY)
  } catch {
    // Ignore restricted storage environments.
  }
}

export function hydrateWarmCache(queryClient: QueryClient, storage?: Storage | null): number | null {
  const target = storage === undefined ? defaultStorage() : storage
  if (!target) return null
  try {
    const raw = target.getItem(WARM_CACHE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<StoredPayload>
    if (
      parsed.schema !== WARM_CACHE_SCHEMA ||
      typeof parsed.generation !== 'number' ||
      !Number.isFinite(parsed.generation) ||
      typeof parsed.savedAt !== 'number' ||
      Date.now() - parsed.savedAt > WARM_CACHE_MAX_AGE_MS ||
      !parsed.entries ||
      typeof parsed.entries !== 'object'
    ) {
      target.removeItem(WARM_CACHE_KEY)
      return null
    }

    const hydratedAt = Date.now()
    let hydratedCount = 0
    for (const spec of PERSISTED_SPECS) {
      const value = parsed.entries[spec.id]
      if (value != null && typeof value === 'object' && !Array.isArray(value)) {
        queryClient.setQueryData(spec.queryKey, value, { updatedAt: hydratedAt })
        hydratedCount += 1
      }
    }
    if (hydratedCount === 0) {
      target.removeItem(WARM_CACHE_KEY)
      return null
    }

    state = { restored: true, restoredGeneration: parsed.generation, verified: false, hydratedAt }
    return parsed.generation
  } catch {
    clearWarmCache(target)
    return null
  }
}

export function markWarmCacheVerified(liveGeneration: number): boolean {
  if (!state.restored || state.verified) return false
  const mismatched = state.restoredGeneration !== null && state.restoredGeneration !== liveGeneration
  state = { ...state, verified: true }
  return mismatched
}

export function attachWarmCachePersistence(
  queryClient: QueryClient,
  storage?: Storage | null,
  debounceMs = 400,
): () => void {
  const target = storage === undefined ? defaultStorage() : storage
  if (!target) return () => undefined

  let timer: ReturnType<typeof setTimeout> | null = null
  const watchedRoots = new Set(['status', 'market', 'breadth', 'volatility', 'sectors', 'valuation'])

  const flush = () => {
    timer = null
    const statusState = queryClient.getQueryState<{ generation?: number }>(['status'])
    if (
      statusState == null ||
      statusState.status !== 'success' ||
      statusState.isInvalidated ||
      statusState.fetchStatus !== 'idle'
    ) {
      return
    }
    const gen = statusState.data?.generation
    if (typeof gen !== 'number' || !Number.isFinite(gen) || (state.restored && !state.verified)) return
    const entries: Record<string, unknown> = {}
    for (const spec of PERSISTED_SPECS) {
      const qs = queryClient.getQueryState(spec.queryKey)
      if (
        qs != null &&
        qs.status === 'success' &&
        qs.data !== undefined &&
        !qs.isInvalidated &&
        qs.fetchStatus === 'idle' &&
        (state.restoredGeneration === gen || qs.dataUpdatedAt > state.hydratedAt)
      ) {
        entries[spec.id] = qs.data
      }
    }
    if (Object.keys(entries).length === 0) return
    try {
      const json = JSON.stringify({ schema: WARM_CACHE_SCHEMA, generation: gen, savedAt: Date.now(), entries })
      if (json.length <= WARM_CACHE_MAX_CHARS) target.setItem(WARM_CACHE_KEY, json)
    } catch {
      // Ignore quota/private-mode errors.
    }
  }

  const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
    if (event.type !== 'updated' || event.action.type !== 'success') return
    if (!watchedRoots.has(String(event.query.queryKey[0] ?? ''))) return
    if (timer !== null) clearTimeout(timer)
    timer = setTimeout(flush, debounceMs)
  })

  return () => {
    unsubscribe()
    if (timer !== null) clearTimeout(timer)
  }
}
