import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'

export type UrlStateOptions<T extends string> = {
  /** Allowed non-empty values; invalid values fall back to `defaultValue` and are normalized via replace. */
  allowed?: readonly T[]
  /** Legacy query param alias that is read once and replaced into `key`. */
  alias?: string
  /** Optional transform applied to raw query values (e.g. `.toUpperCase()`). */
  normalize?: (raw: string) => string
}

/**
 * Typed URL search-param state:
 * - Default value is omitted from the URL so links stay clean.
 * - Updates default to `replace: true` so row/tab clicks do not pollute Back history.
 * - Invalid values or legacy aliases silently normalize via `replace`.
 */
export function useUrlState<T extends string>(
  key: string,
  defaultValue: T,
  options: UrlStateOptions<T> = {},
): [T, (next: T, opts?: { replace?: boolean }) => void] {
  const { allowed, alias, normalize } = options
  const [params, setParams] = useSearchParams()

  const rawPrimary = params.get(key)
  const rawAlias = alias ? params.get(alias) : null
  const raw = rawPrimary ?? rawAlias

  const parse = useCallback(
    (input: string | null): { value: T; needsCleanup: boolean } => {
      if (input == null || input.trim() === '') {
        return { value: defaultValue, needsCleanup: rawPrimary !== null || rawAlias !== null }
      }
      const transformed = (normalize ? normalize(input.trim()) : input.trim()) as T
      if (allowed && !allowed.includes(transformed)) {
        return { value: defaultValue, needsCleanup: true }
      }
      const isDefault = transformed === defaultValue
      const needsCleanup = rawAlias !== null || isDefault || rawPrimary !== transformed
      return { value: transformed, needsCleanup }
    },
    [allowed, defaultValue, normalize, rawAlias, rawPrimary],
  )

  const { value, needsCleanup } = parse(raw)

  useEffect(() => {
    if (!needsCleanup) return
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        if (alias) next.delete(alias)
        if (value === defaultValue) next.delete(key)
        else next.set(key, value)
        return next
      },
      { replace: true },
    )
  }, [alias, defaultValue, key, needsCleanup, setParams, value])

  const setValue = useCallback(
    (nextVal: T, opts?: { replace?: boolean }) => {
      const replace = opts?.replace ?? true
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          if (alias) next.delete(alias)
          if (nextVal === defaultValue || nextVal === '') next.delete(key)
          else next.set(key, nextVal)
          return next
        },
        { replace },
      )
    },
    [alias, defaultValue, key, setParams],
  )

  return [value, setValue]
}

/** LocalStorage-backed personal preference (safe in SSR/jsdom/private-mode). */
export function useLocalStorageState<T>(key: string, initial: T): [T, (next: T | ((prev: T) => T)) => void] {
  const [state, setState] = useState<T>(() => {
    try {
      const raw = window.localStorage.getItem(key)
      if (raw == null) return initial
      return JSON.parse(raw) as T
    } catch {
      return initial
    }
  })

  const setValue = useCallback(
    (next: T | ((prev: T) => T)) => {
      setState((prev) => {
        const resolved = typeof next === 'function' ? (next as (p: T) => T)(prev) : next
        try {
          window.localStorage.setItem(key, JSON.stringify(resolved))
        } catch {
          // Ignore quota/privacy errors.
        }
        return resolved
      })
    },
    [key],
  )

  return [state, setValue]
}
