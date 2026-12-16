// @vitest-environment node
/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { compile } from 'tailwindcss'
import { describe, expect, test } from 'vitest'

const INDEX_CSS_PATH = resolve(dirname(fileURLToPath(import.meta.url)), '../index.css')
const TAILWIND_CSS_PATH = resolve(
  dirname(fileURLToPath(import.meta.url)),
  '../../node_modules/tailwindcss/index.css',
)

describe('v6.1 War-Room CSS token & Tailwind compilation invariants', () => {
  test('index.css defines --color-primary in @theme inline plus War-Room atmosphere, glass, and redline pulse utilities, and Tailwind emits .bg-primary', async () => {
    const css = readFileSync(INDEX_CSS_PATH, 'utf8')
    expect(css).toMatch(/@theme\s+inline[\s\S]*--color-primary\s*:\s*var\(--tb-text-primary\)/)
    expect(css).toContain('--color-glow-info')
    expect(css).toContain('--color-glow-pos')
    expect(css).toContain('--color-glow-neg')
    expect(css).toContain('--color-glow-warn')
    expect(css).toContain('.tb-warroom-bg')
    expect(css).toContain('.tb-glass')
    expect(css).toContain('@keyframes tb-redline-pulse')
    expect(css).toContain('.tb-pulse-redline')

    // Compile through Tailwind v4 directly to prove `.bg-primary` is genuinely emitted (fixes P0 invisible-dot bug).
    const compiled = await compile(css, {
      loadStylesheet: async (id) => {
        if (id === 'tailwindcss') {
          return {
            path: TAILWIND_CSS_PATH,
            base: dirname(TAILWIND_CSS_PATH),
            content: readFileSync(TAILWIND_CSS_PATH, 'utf8'),
          }
        }
        throw new Error(`Unexpected stylesheet import: ${id}`)
      },
    })
    const output = compiled.build(['bg-primary', 'text-primary', 'tb-warroom-bg', 'tb-glass', 'tb-pulse-redline'])
    expect(output).toMatch(/\.bg-primary\s*\{\s*background-color:\s*var\(--tb-text-primary\)/)
    expect(output).toContain('.tb-warroom-bg')
    expect(output).toContain('.tb-glass')
    expect(output).toContain('.tb-pulse-redline')
  })
})
