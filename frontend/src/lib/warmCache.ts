import type { QueryClient, QueryKey } from '@tanstack/react-query'
import { useSyncExternalStore } from 'react'

export const WARM_CACHE_KEY = 'tb:warm-cache:v1'
export const WARM_CACHE_SCHEMA = 4
export const WARM_CACHE_MAX_AGE_MS = 24 * 60 * 60 * 1000
export const WARM_CACHE_MAX_CHARS = 1_800_000

type CacheSpec = {
  id: string
  queryKey: QueryKey
  optional?: boolean
}

const PERSISTED_SPECS: readonly CacheSpec[] = [
  { id: 'market', queryKey: ['market'] },
  { id: 'breadth', queryKey: ['breadth'] },
  { id: 'volatility', queryKey: ['volatility'] },
  { id: 'sectors', queryKey: ['sectors'] },
  { id: 'valuation', queryKey: ['valuation', '', ''] },
  // Momentum payload can be ~550KB; persisted only when total snapshot stays under budget.
  { id: 'momentum', queryKey: ['momentum'], optional: true },
]

type StoredPayload = {
  schema: number
  generation: number
  savedAt: number
  entries: Record<string, unknown>
}

export type WarmCacheState = {
  restored: boolean
  restoredGeneration: number | null
  verifiedGeneration: number | null
  verified: boolean
  hydratedAt: number
}

let state: WarmCacheState = {
  restored: false,
  restoredGeneration: null,
  verifiedGeneration: null,
  verified: false,
  hydratedAt: 0,
}

const listeners = new Set<() => void>()

function emit() {
  for (const fn of listeners) fn()
}

function defaultStorage(): Storage | null {
  try {
    return typeof window !== 'undefined' && window.localStorage ? window.localStorage : null
  } catch {
    return null
  }
}

export function resetWarmCacheState() {
  state = { restored: false, restoredGeneration: null, verifiedGeneration: null, verified: false, hydratedAt: 0 }
  emit()
}

export function clearWarmCache(storage?: Storage | null) {
  const target = storage === undefined ? defaultStorage() : storage
  try {
    target?.removeItem(WARM_CACHE_KEY)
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

    state = {
      restored: true,
      restoredGeneration: parsed.generation,
      verifiedGeneration: null,
      verified: false,
      hydratedAt,
    }
    emit()
    return parsed.generation
  } catch {
    try {
      target.removeItem(WARM_CACHE_KEY)
    } catch {
      // Ignore restricted storage environments.
    }
    return null
  }
}

/**
 * Reconciles live `/api/status` generation with any warm-cached snapshot at most once per boot.
 * Returns `true` only on the first verification when restored cache came from an older generation.
 */
export function markWarmCacheVerified(liveGeneration: number): boolean {
  if (!state.restored || state.verified) return false
  const mismatched = state.restoredGeneration !== null && state.restoredGeneration !== liveGeneration
  state = {
    restored: true,
    restoredGeneration: state.restoredGeneration,
    verifiedGeneration: liveGeneration,
    verified: true,
    hydratedAt: state.hydratedAt,
  }
  emit()
  return mismatched
}

function serializeSnapshot(queryClient: QueryClient, generation: number): string | null {
  const requiredEntries: Record<string, unknown> = {}
  const optionalEntries: Record<string, unknown> = {}

  for (const spec of PERSISTED_SPECS) {
    const queryState = queryClient.getQueryState(spec.queryKey)
    const isFreshFromServer =
      queryState != null &&
      queryState.status === 'success' &&
      queryState.data !== undefined &&
      !queryState.isInvalidated &&
      queryState.fetchStatus === 'idle' &&
      (state.restoredGeneration === generation
        ? true
        : queryState.dataUpdatedAt > state.hydratedAt)
    if (isFreshFromServer) {
      if (spec.optional) optionalEntries[spec.id] = queryState.data
      else requiredEntries[spec.id] = queryState.data
    }
  }

  if (Object.keys(requiredEntries).length === 0 && Object.keys(optionalEntries).length === 0) {
    return null
  }

  const withOptional: StoredPayload = {
    schema: WARM_CACHE_SCHEMA,
    generation,
    savedAt: Date.now(),
    entries: { ...requiredEntries, ...optionalEntries },
  }
  const fullJson = JSON.stringify(withOptional)
  if (fullJson.length <= WARM_CACHE_MAX_CHARS) return fullJson

  if (Object.keys(requiredEntries).length === 0) return null
  const withoutOptional: StoredPayload = {
    schema: WARM_CACHE_SCHEMA,
    generation,
    savedAt: Date.now(),
    entries: requiredEntries,
  }
  const compactJson = JSON.stringify(withoutOptional)
  return compactJson.length <= WARM_CACHE_MAX_CHARS ? compactJson : null
}

export function attachWarmCachePersistence(
  queryClient: QueryClient,
  storage?: Storage | null,
  debounceMs = 400,
): () => void {
  const target = storage === undefined ? defaultStorage() : storage
  if (!target) return () => undefined

  let timer: ReturnType<typeof setTimeout> | null = null
  const watchedRoots = new Set(['status', 'market', 'breadth', 'volatility', 'sectors', 'valuation', 'momentum'])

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
    if (typeof gen !== 'number' || !Number.isFinite(gen)) return
    if (state.restored && !state.verified) return
    try {
      const payload = serializeSnapshot(queryClient, gen)
      if (payload) target.setItem(WARM_CACHE_KEY, payload)
    } catch {
      // Ignore QuotaExceededError or private-mode write errors without crashing UI.
    }
  }

  const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
    if (event.type !== 'updated' || event.action.type !== 'success') return
    const root = String(event.query.queryKey[0] ?? '')
    if (!watchedRoots.has(root)) return
    if (timer !== null) clearTimeout(timer)
    timer = setTimeout(flush, debounceMs)
  })

  return () => {
    unsubscribe()
    if (timer !== null) clearTimeout(timer)
  }
}

export function useWarmCacheStatus(): WarmCacheState {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb)
      return () => {
        listeners.delete(cb)
      }
    },
    () => state,
    () => state,
  )
}
