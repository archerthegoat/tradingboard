// @vitest-environment node
import { describe, expect, it } from 'vitest'

const ALL_SOURCE_FILES = import.meta.glob<string>('./**/*.{ts,tsx}', {
  query: '?raw',
  import: 'default',
  eager: true,
})

const ALL_STYLE_AND_SOURCE_FILES = import.meta.glob<string>('./**/*.{ts,tsx,css}', {
  query: '?raw',
  import: 'default',
  eager: true,
})

function isProductionSource(relPath: string): boolean {
  return (
    !relPath.endsWith('.test.ts') &&
    !relPath.endsWith('.test.tsx') &&
    !relPath.endsWith('.spec.ts') &&
    !relPath.endsWith('.spec.tsx') &&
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

describe('v6 Obsidian Dark repo-wide typography floor & retired-directory guards', () => {
  it('enforces ZERO <12px Tailwind classes, SVG/JS fontSize < 12, or CSS font-size < 12px across ALL frontend/src prod files', () => {
    const entries = Object.entries(ALL_STYLE_AND_SOURCE_FILES)
      .filter(([relPath]) => isProductionSource(relPath))
      .sort(([a], [b]) => a.localeCompare(b))

    expect(entries.length).toBeGreaterThanOrEqual(40)
    expect(entries.some(([p]) => p === './index.css')).toBe(true)

    const twSub12PxRe = /text-\[(?:[0-9]|1[01])(?:\.\d+)?px\]/g
    const twSub12RemRe = /text-\[0\.(?:[0-6]\d*|7[0-4]\d*)rem\]/g
    const twMicroRe = /\btext-(?:2xs|3xs|xxs)\b/g
    const svgAttrRe = /fontSize\s*=\s*(?:["'](\d+(?:\.\d+)?)["']|\{(\d+(?:\.\d+)?)\})/g
    const jsPropRe = /\bfontSize\s*:\s*['"]?(\d+(?:\.\d+)?)(?:px)?['"]?/g
    const cssFontSizeRe = /font-size\s*:\s*(\d+(?:\.\d+)?)px/gi

    const violations: string[] = []
    for (const [relPath, content] of entries) {
      for (const m of content.matchAll(twSub12PxRe)) violations.push(`${relPath}: ${m[0]}`)
      for (const m of content.matchAll(twSub12RemRe)) violations.push(`${relPath}: ${m[0]}`)
      for (const m of content.matchAll(twMicroRe)) violations.push(`${relPath}: ${m[0]}`)
      for (const m of content.matchAll(svgAttrRe)) {
        const size = Number(m[1] ?? m[2])
        if (size < 12) violations.push(`${relPath}: fontSize=${size}`)
      }
      for (const m of content.matchAll(jsPropRe)) {
        const size = Number(m[1])
        if (size < 12) violations.push(`${relPath}: fontSize:${size}`)
      }
      for (const m of content.matchAll(cssFontSizeRe)) {
        const size = Number(m[1])
        if (size < 12) violations.push(`${relPath}: font-size:${size}px`)
      }
    }

    expect(violations, `Sub-12px font regressions found:\n${violations.join('\n')}`).toEqual([])
  })

  it('enforces retired pages/events/ directory stays deleted with zero imports across frontend/src', () => {
    const ghostFiles = Object.keys(ALL_STYLE_AND_SOURCE_FILES).filter((p) => p.startsWith('./pages/events/'))
    expect(ghostFiles).toEqual([])

    const importHits: string[] = []
    for (const [relPath, content] of Object.entries(ALL_SOURCE_FILES)) {
      if (!isProductionSource(relPath)) continue
      if (/from\s+['"][^'"]*(?:pages\/events|\.\.\/events)/.test(content)) {
        importHits.push(relPath)
      }
    }
    expect(importHits).toEqual([])
  })
})
