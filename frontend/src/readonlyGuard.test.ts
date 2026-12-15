// @vitest-environment node
import { describe, expect, it } from 'vitest'

const ALL_SOURCE_FILES = import.meta.glob<string>('./**/*.{ts,tsx}', {
  query: '?raw',
  import: 'default',
  eager: true,
})

function isProductionSource(relPath: string): boolean {
  return (
    !relPath.endsWith('.test.ts') &&
    !relPath.endsWith('.test.tsx') &&
    !relPath.endsWith('.d.ts') &&
    relPath !== './test-setup.ts'
  )
}

describe('v4 Pure Read-Only Web Board static guard', () => {
  it('enforces ZERO useMutation hooks and ZERO write API calls across all non-test frontend source files', () => {
    const entries = Object.entries(ALL_SOURCE_FILES)
      .filter(([relPath]) => isProductionSource(relPath))
      .sort(([a], [b]) => a.localeCompare(b))

    expect(entries.length).toBeGreaterThan(20)
    expect(entries.some(([p]) => p === './api/queries.ts')).toBe(true)

    const mutationHits: string[] = []
    const writeApiHits: string[] = []

    for (const [relPath, content] of entries) {
      if (/\buseMutation\b/.test(content)) {
        mutationHits.push(relPath)
      }
      if (/\bapi\.(POST|PUT|DELETE|PATCH)\b/.test(content)) {
        writeApiHits.push(relPath)
      }
    }

    expect(mutationHits, `Forbidden useMutation found in: ${mutationHits.join(', ')}`).toEqual([])
    expect(writeApiHits, `Forbidden write API calls found in: ${writeApiHits.join(', ')}`).toEqual([])
  })
})
