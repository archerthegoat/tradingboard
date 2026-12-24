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

  test('root html preserves 16px default font-size while body carries text-body so text-xs computes to a true >=12px floor', async () => {
    const css = readFileSync(INDEX_CSS_PATH, 'utf8')
    const baseLayerMatch = css.match(/@layer\s+base\s*\{([\s\S]*)\}\s*$/)
    expect(baseLayerMatch).not.toBeNull()
    const baseLayer = baseLayerMatch![1]!

    const htmlBlockMatch = baseLayer.match(/\bhtml\s*\{([^}]*)\}/)
    const bodyBlockMatch = baseLayer.match(/\bbody\s*\{([^}]*)\}/)
    expect(htmlBlockMatch).not.toBeNull()
    expect(bodyBlockMatch).not.toBeNull()

    const htmlBlock = htmlBlockMatch![1]!
    const bodyBlock = bodyBlockMatch![1]!

    // html MUST NOT shrink root 1rem via text-body / smaller text utility or sub-16px font-size
    expect(htmlBlock).not.toMatch(/\btext-(?:body|table|caption|sm|xs)\b/)
    expect(htmlBlock).not.toMatch(/font-size\s*:/i)
    // body carries text-body (0.875rem = 14px at 16px root)
    expect(bodyBlock).toMatch(/\btext-body\b/)

    // Verify Tailwind v4 compiled output emits no root html font-size shrink and attaches var(--text-body) on body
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
    const output = compiled.build(['text-xs', 'text-table', 'text-body', 'text-heading', 'text-kpi'])

    const compiledHtmlBlocks = [...output.matchAll(/(?:^|[\s}])html\s*\{([^}]*)\}/g)].map((m) => m[1]!)
    expect(compiledHtmlBlocks.length).toBeGreaterThan(0)
    for (const block of compiledHtmlBlocks) {
      const fontSizeMatch = block.match(/font-size\s*:\s*([^;]+)/i)
      if (fontSizeMatch) {
        const val = fontSizeMatch[1]!.trim()
        expect(val).not.toMatch(/--text-(?:body|table|caption|sm|xs)/)
        const pxMatch = val.match(/^(\d+(?:\.\d+)?)px$/i)
        if (pxMatch) expect(Number(pxMatch[1])).toBeGreaterThanOrEqual(16)
        const remMatch = val.match(/^(\d+(?:\.\d+)?)rem$/i)
        if (remMatch) expect(Number(remMatch[1])).toBeGreaterThanOrEqual(1)
        const pctMatch = val.match(/^(\d+(?:\.\d+)?)%$/i)
        if (pctMatch) expect(Number(pctMatch[1])).toBeGreaterThanOrEqual(100)
      }
    }

    const compiledBodyBlocks = [...output.matchAll(/(?:^|[\s}])body\s*\{([^}]*)\}/g)].map((m) => m[1]!)
    expect(compiledBodyBlocks.some((b) => /font-size\s*:\s*(?:var\(--text-body\)|0\.875rem)/.test(b))).toBe(true)
    expect(output).toMatch(/--text-xs\s*:\s*0\.75rem/)
  })

  test('v21 Daylight Layered (雾面极昼) tokens, --text-hero, --color-surface-elevated, Tier 1 blur<=14px, and Tier 2 porcelain well compile cleanly with zero dark themes or neon glow', async () => {
    const css = readFileSync(INDEX_CSS_PATH, 'utf8')
    expect(css).toContain('--tb-canvas: #EBF0F7')
    expect(css).toContain('--tb-surface: #FFFFFF')
    expect(css).toContain('--tb-elevated: #F8FAFC')
    expect(css).toContain('--tb-hover: #F1F5F9')
    expect(css).toContain('--tb-text-primary: #0F172A')
    expect(css).toContain('--tb-text-secondary: #334155')
    expect(css).toContain('--tb-text-muted: #64748B')
    expect(css).toContain('--tb-pos: #047857')
    expect(css).toContain('--tb-warn: #B45309')
    expect(css).toContain('--tb-neg: #BE123C')
    expect(css).toContain('--tb-info: #2563EB')
    expect(css).toContain('--tb-strat: #0284C7')
    expect(css).toContain('--tb-violet: #6D28D9')
    expect(css).toContain('--color-surface-elevated: var(--tb-elevated)')
    expect(css).toMatch(/--text-hero\s*:\s*2\.25rem/)
    expect(css).toMatch(/--text-hero--letter-spacing\s*:\s*-0\.025em/)
    expect(css).toContain('.tb-plate')
    expect(css).toContain('.tb-porcelain')
    expect(css).toContain('.tb-plate-hairline')
    expect(css).toContain('.tb-quartz-bar')
    expect(css).toContain('.tb-quartz-rail')
    expect(css).toContain('.tb-glow-stress')
    expect(css).toContain('.tb-offscreen-pill')
    expect(css).toContain('.tb-dock-pill')
    expect(css).toContain('.tb-dock-trough')
    expect(css).toContain('.tb-disclosure-body')
    expect(css).toContain('.tb-disclosure-inner')
    expect(css).toContain('.tb-hero-metallic')
    expect(css).toContain('backdrop-filter: blur(14px) saturate(165%)')
    // Strict single-theme daylight & performance invariants: zero dark theme selectors, zero nested blur inside .tb-porcelain, zero 24px neon glow
    expect(css).not.toMatch(/\[data-theme\s*=\s*['"]?(?:dark|champagne)['"]?\]/)
    expect(css).not.toMatch(/0\s+0\s+24px/)
    expect(css).not.toMatch(/blur\((?:1[5-9]|[2-9]\d)px\)/)
    const porcelainBlock = css.match(/\.tb-porcelain\s*\{([^}]*)\}/)?.[1] ?? ''
    expect(porcelainBlock).toContain('rgba(255, 255, 255, 0.92)')
    expect(porcelainBlock).not.toMatch(/backdrop-filter/i)
    const backdropBefore = css.match(/\.tb-warroom-bg::before\s*\{([^}]*)\}/)?.[1] ?? ''
    expect(backdropBefore).toMatch(/z-index\s*:\s*-1\s*;/)
    expect(backdropBefore).not.toMatch(/z-index\s*:\s*0\s*;/)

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
    const output = compiled.build([
      'text-hero',
      'bg-surface-elevated',
      'tb-plate',
      'tb-porcelain',
      'tb-plate-hairline',
      'tb-quartz-bar',
      'tb-quartz-rail',
      'tb-glow-stress',
      'tb-offscreen-pill',
    ])
    expect(output).toMatch(/\.text-hero\s*\{[^}]*font-size:\s*(?:var\(--text-hero\)|2\.25rem)/)
    expect(output).toMatch(/\.text-hero\s*\{[^}]*letter-spacing:\s*(?:var\(--tw-tracking,\s*-0\.025em\)|var\(--text-hero--letter-spacing\)|-0\.025em)/)
    expect(output).toMatch(/\.bg-surface-elevated\s*\{\s*background-color:\s*var\(--tb-elevated\)/)
    expect(output).toContain('.tb-plate')
    expect(output).toContain('.tb-porcelain')
    expect(output).toContain('.tb-plate-hairline')
    expect(output).toContain('.tb-quartz-bar')
    expect(output).toContain('.tb-quartz-rail')
    expect(output).toContain('.tb-glow-stress')
    expect(output).toContain('.tb-offscreen-pill')
  })
})
