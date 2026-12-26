import type { QueryClient, QueryKey } from '@tanstack/react-query'

export const PERSIST_DB_NAME = 'tb_rq_cache_v8'
const PERSIST_DB_VERSION = 1
const STORE_META = 'meta'
const STORE_QUERIES = 'queries'
const META_KEY = 'state'
const MAX_PERSISTED_ENTRIES = 80
const WRITE_DEBOUNCE_MS = 120
export const FAST_CACHE_MAX_AGE_MS = 30 * 60 * 1000
export const DEFAULT_CACHE_MAX_AGE_MS = 6 * 60 * 60 * 1000

const FAST_CHANGING_ROOTS = new Set([
  'radar',
  'market',
  'volatility',
  'production-signals',
  'quant',
  'portfolio',
  'events',
  'strategies',
  'factor-lab',
])

const NON_PERSISTED_ROOTS = new Set([
  'status',
  'status-stale',
  'ai-health',
])

type PersistedMetaRecord = {
  id: string
  generation: number
  updatedAt: number
}

type PersistedQueryRecord = {
  hash: string
  queryKey: readonly unknown[]
  data: unknown
  dataUpdatedAt: number
  generation: number
}

export type HydrateResult = {
  hydrated: boolean
  generation: number | null
  restoredCount: number
}

export type QueryPersistOptions = {
  indexedDB?: IDBFactory | null
  dbName?: string
}

const hydratedGenerationByClient = new WeakMap<QueryClient, number>()
const activeGenerationByClient = new WeakMap<QueryClient, number>()
const dbNameByClient = new WeakMap<QueryClient, string>()
const idbFactoryByClient = new WeakMap<QueryClient, IDBFactory | null>()

function resolveIndexedDB(customIdb?: IDBFactory | null): IDBFactory | null {
  if (customIdb !== undefined) return customIdb
  try {
    if (typeof globalThis !== 'undefined' && 'indexedDB' in globalThis && globalThis.indexedDB) {
      return globalThis.indexedDB
    }
  } catch {
    // Private browsing / restricted iframe can throw SecurityError on indexedDB access.
  }
  return null
}

function getClientIdb(queryClient: QueryClient, override?: IDBFactory | null): IDBFactory | null {
  if (override !== undefined) return override
  if (idbFactoryByClient.has(queryClient)) return idbFactoryByClient.get(queryClient) ?? null
  return resolveIndexedDB()
}

function getClientDbName(queryClient: QueryClient, override?: string): string {
  return override ?? dbNameByClient.get(queryClient) ?? PERSIST_DB_NAME
}

export function isPersistableQueryKey(queryKey: QueryKey): boolean {
  if (!Array.isArray(queryKey) || queryKey.length === 0) return false
  const root = queryKey[0]
  if (typeof root !== 'string') return false
  if (NON_PERSISTED_ROOTS.has(root) || root.startsWith('ai-') || root.startsWith('sidecar-')) return false
  return true
}

export function getMaxAgeMsForQueryKey(queryKey: QueryKey): number {
  const root = Array.isArray(queryKey) && typeof queryKey[0] === 'string' ? queryKey[0] : ''
  return FAST_CHANGING_ROOTS.has(root) ? FAST_CACHE_MAX_AGE_MS : DEFAULT_CACHE_MAX_AGE_MS
}

function openCacheDb(idb: IDBFactory, dbName: string): Promise<IDBDatabase | null> {
  return new Promise((resolve) => {
    try {
      const req = idb.open(dbName, PERSIST_DB_VERSION)
      req.onupgradeneeded = () => {
        const db = req.result
        if (!db.objectStoreNames.contains(STORE_META)) {
          db.createObjectStore(STORE_META, { keyPath: 'id' })
        }
        if (!db.objectStoreNames.contains(STORE_QUERIES)) {
          db.createObjectStore(STORE_QUERIES, { keyPath: 'hash' })
        }
      }
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => resolve(null)
      req.onblocked = () => resolve(null)
    } catch {
      resolve(null)
    }
  })
}

function readAllRecords(
  db: IDBDatabase,
): Promise<{ meta: PersistedMetaRecord | null; records: PersistedQueryRecord[] }> {
  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_META, STORE_QUERIES], 'readonly')
      const metaReq = tx.objectStore(STORE_META).get(META_KEY)
      const queriesReq = tx.objectStore(STORE_QUERIES).getAll()
      let meta: PersistedMetaRecord | null = null
      let records: PersistedQueryRecord[] = []
      metaReq.onsuccess = () => {
        const raw = metaReq.result as PersistedMetaRecord | undefined
        meta = raw && typeof raw.generation === 'number' ? raw : null
      }
      queriesReq.onsuccess = () => {
        const raw = queriesReq.result
        records = Array.isArray(raw) ? (raw as PersistedQueryRecord[]) : []
      }
      tx.oncomplete = () => resolve({ meta, records })
      tx.onerror = () => resolve({ meta: null, records: [] })
      tx.onabort = () => resolve({ meta: null, records: [] })
    } catch {
      resolve({ meta: null, records: [] })
    }
  })
}

function writeBatch(
  db: IDBDatabase,
  generation: number,
  records: readonly PersistedQueryRecord[],
  pruneHashes: readonly string[] = [],
): Promise<boolean> {
  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_META, STORE_QUERIES], 'readwrite')
      const metaStore = tx.objectStore(STORE_META)
      const queryStore = tx.objectStore(STORE_QUERIES)
      metaStore.put({ id: META_KEY, generation, updatedAt: Date.now() } satisfies PersistedMetaRecord)
      for (const hash of pruneHashes) {
        queryStore.delete(hash)
      }
      for (const rec of records) {
        try {
          queryStore.put(rec)
        } catch {
          // Skip non-cloneable payloads silently.
        }
      }
      tx.oncomplete = () => resolve(true)
      tx.onerror = () => resolve(false)
      tx.onabort = () => resolve(false)
    } catch {
      resolve(false)
    }
  })
}

function clearAndStampGeneration(db: IDBDatabase, nextGeneration: number | null): Promise<boolean> {
  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_META, STORE_QUERIES], 'readwrite')
      const metaStore = tx.objectStore(STORE_META)
      const queryStore = tx.objectStore(STORE_QUERIES)
      queryStore.clear()
      if (nextGeneration !== null) {
        metaStore.put({
          id: META_KEY,
          generation: nextGeneration,
          updatedAt: Date.now(),
        } satisfies PersistedMetaRecord)
      } else {
        metaStore.clear()
      }
      tx.oncomplete = () => resolve(true)
      tx.onerror = () => resolve(false)
      tx.onabort = () => resolve(false)
    } catch {
      resolve(false)
    }
  })
}

function snapshotPersistableQueries(queryClient: QueryClient, generation: number): PersistedQueryRecord[] {
  const candidates: PersistedQueryRecord[] = []
  for (const query of queryClient.getQueryCache().getAll()) {
    if (!isPersistableQueryKey(query.queryKey)) continue
    if (query.state.status !== 'success') continue
    if (query.state.data === undefined || query.state.data === null) continue
    if (query.state.isInvalidated) continue
    candidates.push({
      hash: query.queryHash,
      queryKey: query.queryKey,
      data: query.state.data,
      dataUpdatedAt: query.state.dataUpdatedAt || Date.now(),
      generation,
    })
  }
  candidates.sort((a, b) => b.dataUpdatedAt - a.dataUpdatedAt)
  return candidates.slice(0, MAX_PERSISTED_ENTRIES)
}

/** Return the generation of queries restored from IndexedDB for this QueryClient (or null). */
export function getHydratedGeneration(queryClient: QueryClient): number | null {
  return hydratedGenerationByClient.get(queryClient) ?? null
}

/** Return the latest live generation observed by this QueryClient (or null). */
export function getActiveGeneration(queryClient: QueryClient): number | null {
  return activeGenerationByClient.get(queryClient) ?? null
}

/**
 * Rehydrate previously persisted GET query cache entries from native IndexedDB
 * into `queryClient`. Safe no-op in jsdom, private browsing, or quota-restricted environments.
 */
export async function hydrateQueryClient(
  queryClient: QueryClient,
  options?: QueryPersistOptions,
): Promise<HydrateResult> {
  const dbName = options?.dbName ?? PERSIST_DB_NAME
  const idb = resolveIndexedDB(options?.indexedDB)
  dbNameByClient.set(queryClient, dbName)
  if (options?.indexedDB !== undefined) {
    idbFactoryByClient.set(queryClient, options.indexedDB)
  }

  if (!idb) {
    return { hydrated: false, generation: null, restoredCount: 0 }
  }

  const db = await openCacheDb(idb, dbName)
  if (!db) {
    return { hydrated: false, generation: null, restoredCount: 0 }
  }

  try {
    const { meta, records } = await readAllRecords(db)
    if (!meta || records.length === 0) {
      return { hydrated: false, generation: meta?.generation ?? null, restoredCount: 0 }
    }

    // If live `/api/status` already resolved with a different generation while IDB was opening,
    // discard stale persisted entries immediately rather than hydrating stale data.
    const liveGen = activeGenerationByClient.get(queryClient)
    if (liveGen !== undefined && liveGen !== meta.generation) {
      await clearAndStampGeneration(db, liveGen)
      return { hydrated: false, generation: liveGen, restoredCount: 0 }
    }

    let restoredCount = 0
    const now = Date.now()
    for (const rec of records) {
      if (rec.generation !== meta.generation) continue
      if (!isPersistableQueryKey(rec.queryKey)) continue
      if (rec.data === undefined || rec.data === null) continue
      if (
        typeof rec.dataUpdatedAt !== 'number' ||
        !Number.isFinite(rec.dataUpdatedAt) ||
        now - rec.dataUpdatedAt > getMaxAgeMsForQueryKey(rec.queryKey)
      ) {
        continue
      }
      const existing = queryClient.getQueryState(rec.queryKey)
      if (existing?.status === 'success' && (existing.dataUpdatedAt ?? 0) >= rec.dataUpdatedAt) {
        continue
      }
      queryClient.setQueryData(rec.queryKey, rec.data, { updatedAt: rec.dataUpdatedAt })
      restoredCount += 1
    }

    if (restoredCount > 0) {
      hydratedGenerationByClient.set(queryClient, meta.generation)
    }
    return {
      hydrated: restoredCount > 0,
      generation: meta.generation,
      restoredCount,
    }
  } catch {
    return { hydrated: false, generation: null, restoredCount: 0 }
  } finally {
    try {
      db.close()
    } catch {
      // ignore close errors
    }
  }
}

/**
 * Synchronize the persisted IndexedDB generation with `/api/status.generation`.
 * When the generation advances (either live or compared to a hydrated snapshot),
 * flushes stale IndexedDB records and stamps the new generation.
 */
export async function syncPersistedGeneration(
  queryClient: QueryClient,
  generation: number,
  options?: QueryPersistOptions,
): Promise<{ flushed: boolean }> {
  const prevActive = activeGenerationByClient.get(queryClient)
  const prevHydrated = hydratedGenerationByClient.get(queryClient)
  activeGenerationByClient.set(queryClient, generation)

  const idb = getClientIdb(queryClient, options?.indexedDB)
  const dbName = getClientDbName(queryClient, options?.dbName)
  if (!idb) {
    if (prevHydrated !== undefined && prevHydrated !== generation) {
      hydratedGenerationByClient.delete(queryClient)
      return { flushed: true }
    }
    return { flushed: false }
  }

  const db = await openCacheDb(idb, dbName)
  if (!db) return { flushed: false }

  try {
    const { meta } = await readAllRecords(db)
    const needsFlush =
      (meta !== null && meta.generation !== generation) ||
      (prevActive !== undefined && prevActive !== generation) ||
      (prevHydrated !== undefined && prevHydrated !== generation)

    if (needsFlush) {
      await clearAndStampGeneration(db, generation)
      hydratedGenerationByClient.delete(queryClient)
      return { flushed: true }
    }

    if (meta === null) {
      // First time persisting for this generation — flush current successful queries.
      const snapshot = snapshotPersistableQueries(queryClient, generation)
      await writeBatch(db, generation, snapshot)
    }
    return { flushed: false }
  } catch {
    return { flushed: false }
  } finally {
    try {
      db.close()
    } catch {
      // ignore close errors
    }
  }
}

/** Flush all persisted queries from IndexedDB for this client. */
export async function clearPersistedCache(
  queryClient: QueryClient,
  options?: QueryPersistOptions,
): Promise<void> {
  hydratedGenerationByClient.delete(queryClient)
  const idb = getClientIdb(queryClient, options?.indexedDB)
  const dbName = getClientDbName(queryClient, options?.dbName)
  if (!idb) return

  const db = await openCacheDb(idb, dbName)
  if (!db) return
  try {
    await clearAndStampGeneration(db, null)
  } finally {
    try {
      db.close()
    } catch {
      // ignore close errors
    }
  }
}

/**
 * Subscribe to `queryClient`'s QueryCache and persist successful GET queries into
 * IndexedDB using debounced single-transaction batches keyed by `/api/status.generation`.
 * Returns an unsubscribe cleanup callback.
 */
export function attachQueryPersistence(
  queryClient: QueryClient,
  options?: QueryPersistOptions,
): () => void {
  const dbName = options?.dbName ?? dbNameByClient.get(queryClient) ?? PERSIST_DB_NAME
  const idb = getClientIdb(queryClient, options?.indexedDB)
  dbNameByClient.set(queryClient, dbName)
  if (options?.indexedDB !== undefined) {
    idbFactoryByClient.set(queryClient, options.indexedDB)
  }
  if (!idb) return () => undefined

  const pending = new Map<string, PersistedQueryRecord>()
  let timer: ReturnType<typeof setTimeout> | null = null
  let disposed = false

  const flushPending = async () => {
    if (disposed || pending.size === 0) return
    const gen = activeGenerationByClient.get(queryClient) ?? hydratedGenerationByClient.get(queryClient)
    if (gen === undefined) return

    const batch = [...pending.values()].map((rec) => ({ ...rec, generation: gen }))
    pending.clear()

    const db = await openCacheDb(idb, dbName)
    if (!db) return
    try {
      const { meta, records } = await readAllRecords(db)
      const trimmedBatch = batch.slice(-MAX_PERSISTED_ENTRIES)
      if (meta !== null && meta.generation !== gen) {
        await clearAndStampGeneration(db, gen)
        await writeBatch(db, gen, trimmedBatch)
      } else {
        const incomingHashes = new Set(trimmedBatch.map((r) => r.hash))
        const retained = records.filter((r) => r.generation === gen && !incomingHashes.has(r.hash))
        const overflow = retained.length + trimmedBatch.length - MAX_PERSISTED_ENTRIES
        const pruneHashes =
          overflow > 0
            ? retained
                .sort((a, b) => a.dataUpdatedAt - b.dataUpdatedAt)
                .slice(0, overflow)
                .map((r) => r.hash)
            : []
        await writeBatch(db, gen, trimmedBatch, pruneHashes)
      }
    } catch {
      // Graceful no-op on quota or storage failures.
    } finally {
      try {
        db.close()
      } catch {
        // ignore close errors
      }
    }
  }

  const scheduleFlush = () => {
    if (disposed) return
    if (timer !== null) clearTimeout(timer)
    timer = setTimeout(() => {
      timer = null
      void flushPending()
    }, WRITE_DEBOUNCE_MS)
  }

  const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
    if (disposed) return
    if (event.type !== 'updated') return
    if (event.action.type !== 'success') return
    const q = event.query
    if (!isPersistableQueryKey(q.queryKey)) return
    if (q.state.data === undefined || q.state.data === null) return

    const gen = activeGenerationByClient.get(queryClient) ?? hydratedGenerationByClient.get(queryClient)
    if (gen === undefined) return

    pending.set(q.queryHash, {
      hash: q.queryHash,
      queryKey: q.queryKey,
      data: q.state.data,
      dataUpdatedAt: q.state.dataUpdatedAt || Date.now(),
      generation: gen,
    })
    scheduleFlush()
  })

  return () => {
    disposed = true
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
    pending.clear()
    unsubscribe()
  }
}
