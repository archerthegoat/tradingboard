import { QueryClient } from '@tanstack/react-query'
import { describe, expect, test } from 'vitest'
import {
  DEFAULT_CACHE_MAX_AGE_MS,
  FAST_CACHE_MAX_AGE_MS,
  getMaxAgeMsForQueryKey,
  hydrateQueryClient,
  PERSIST_DB_NAME,
} from './queryPersist'

function createMemoryIndexedDB() {
  const stores = new Map<string, Map<string, unknown>>()
  const ensureStore = (name: string) => {
    let s = stores.get(name)
    if (!s) {
      s = new Map()
      stores.set(name, s)
    }
    return s
  }
  const makeRequest = (exec: () => unknown) => {
    const req: { result?: unknown; onsuccess?: (() => void) | null; onerror?: (() => void) | null } = {}
    queueMicrotask(() => {
      try {
        req.result = exec()
        req.onsuccess?.()
      } catch {
        req.onerror?.()
      }
    })
    return req
  }
  const factory = {
    open() {
      const db = {
        objectStoreNames: { contains: (name: string) => stores.has(name) },
        createObjectStore: (name: string) => ensureStore(name),
        close: () => undefined,
        transaction: (names: string[]) => {
          const tx: {
            oncomplete?: (() => void) | null
            onerror?: (() => void) | null
            onabort?: (() => void) | null
            objectStore: (storeName: string) => unknown
          } = {
            objectStore: (storeName: string) => {
              const s = ensureStore(storeName)
              return {
                get: (k: string) => makeRequest(() => s.get(k)),
                getAll: () => makeRequest(() => [...s.values()]),
                put: (val: { id?: string; hash?: string }) =>
                  makeRequest(() => {
                    const key = val.id ?? val.hash ?? ''
                    s.set(key, val)
                    return key
                  }),
                delete: (k: string) => makeRequest(() => s.delete(k)),
                clear: () => makeRequest(() => s.clear()),
              }
            },
          }
          void names
          setTimeout(() => tx.oncomplete?.(), 0)
          return tx
        },
      }
      const openReq: {
        result?: unknown
        onupgradeneeded?: (() => void) | null
        onsuccess?: (() => void) | null
        onerror?: (() => void) | null
        onblocked?: (() => void) | null
      } = {}
      queueMicrotask(() => {
        openReq.result = db
        if (stores.size === 0) openReq.onupgradeneeded?.()
        openReq.onsuccess?.()
      })
      return openReq
    },
  }
  return { idb: factory as unknown as IDBFactory, stores }
}

describe('queryPersist v8 stale hydration guard', () => {
  test('uses tb_rq_cache_v8 and applies 30m max-age to fast roots vs 6h to others', () => {
    expect(PERSIST_DB_NAME).toBe('tb_rq_cache_v8')
    expect(FAST_CACHE_MAX_AGE_MS).toBe(30 * 60 * 1000)
    expect(DEFAULT_CACHE_MAX_AGE_MS).toBe(6 * 60 * 60 * 1000)
    for (const root of [
      'radar',
      'market',
      'volatility',
      'production-signals',
      'quant',
      'portfolio',
      'events',
      'strategies',
      'factor-lab',
    ]) {
      expect(getMaxAgeMsForQueryKey([root])).toBe(30 * 60 * 1000)
    }
    expect(getMaxAgeMsForQueryKey(['symbol-meta', 'SPY'])).toBe(6 * 60 * 60 * 1000)
  })

  test('skips expired records during hydrateQueryClient while keeping fresh records', async () => {
    const { idb, stores } = createMemoryIndexedDB()
    const now = Date.now()
    stores.set('meta', new Map([['state', { id: 'state', generation: 7, updatedAt: now }]]))
    stores.set(
      'queries',
      new Map([
        [
          'radar-fresh',
          {
            hash: 'radar-fresh',
            queryKey: ['radar'],
            data: { ok: 'fresh' },
            dataUpdatedAt: now - 10 * 60 * 1000,
            generation: 7,
          },
        ],
        [
          'signals-stale',
          {
            hash: 'signals-stale',
            queryKey: ['production-signals'],
            data: { ok: 'stale' },
            dataUpdatedAt: now - 35 * 60 * 1000,
            generation: 7,
          },
        ],
        [
          'factor-stale',
          {
            hash: 'factor-stale',
            queryKey: ['factor-lab'],
            data: { ok: 'stale-factor' },
            dataUpdatedAt: now - 31 * 60 * 1000,
            generation: 7,
          },
        ],
        [
          'slow-fresh',
          {
            hash: 'slow-fresh',
            queryKey: ['symbol-meta', 'SPY'],
            data: { ok: 'still-valid-at-2h' },
            dataUpdatedAt: now - 2 * 60 * 60 * 1000,
            generation: 7,
          },
        ],
        [
          'slow-stale',
          {
            hash: 'slow-stale',
            queryKey: ['symbol-meta', 'QQQ'],
            data: { ok: 'expired-at-7h' },
            dataUpdatedAt: now - 7 * 60 * 60 * 1000,
            generation: 7,
          },
        ],
      ]),
    )

    const client = new QueryClient()
    const res = await hydrateQueryClient(client, { indexedDB: idb })

    expect(res.hydrated).toBe(true)
    expect(res.generation).toBe(7)
    expect(res.restoredCount).toBe(2)
    expect(client.getQueryData(['radar'])).toEqual({ ok: 'fresh' })
    expect(client.getQueryData(['symbol-meta', 'SPY'])).toEqual({ ok: 'still-valid-at-2h' })
    expect(client.getQueryData(['production-signals'])).toBeUndefined()
    expect(client.getQueryData(['factor-lab'])).toBeUndefined()
    expect(client.getQueryData(['symbol-meta', 'QQQ'])).toBeUndefined()
  })
})
