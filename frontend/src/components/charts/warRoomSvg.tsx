const GLOW_KEYS = ['cyan', 'emerald', 'rose', 'amber', 'white'] as const

const AREA_GRADIENTS = [
  { key: 'cyan', color: '#93C5FD', topOpacity: 0.22, bottomOpacity: 0.01 },
  { key: 'emerald', color: '#6AE5BC', topOpacity: 0.20, bottomOpacity: 0.01 },
  { key: 'rose', color: '#F28295', topOpacity: 0.22, bottomOpacity: 0.02 },
  { key: 'amber', color: '#F0C67B', topOpacity: 0.18, bottomOpacity: 0.01 },
  { key: 'teal', color: '#5EEAD4', topOpacity: 0.22, bottomOpacity: 0.02 },
] as const

export type WarRoomGlowKey = (typeof GLOW_KEYS)[number]
export type WarRoomGradientKey = (typeof AREA_GRADIENTS)[number]['key']

/**
 * Shared scoped SVG `<defs>` providing subtle War-Room neon glow filters
 * (`${prefix}-glow-{cyan,emerald,rose,amber,white}`) and vertical area gradients
 * (`${prefix}-grad-{cyan,emerald,rose,amber,teal}`).
 *
 * Callers should pass a stable `useId()` prefix so multiple SVG charts on the same
 * page never collide on DOM element IDs. Apply glow selectively to hero curves,
 * exposure arcs, trigger beacons, and breached redlines only.
 */
export function WarRoomSvgDefs({ prefix }: { prefix: string }) {
  return (
    <defs>
      {GLOW_KEYS.map((key) => (
        <filter
          key={key}
          id={`${prefix}-glow-${key}`}
          x="-20%"
          y="-20%"
          width="140%"
          height="140%"
        >
          <feGaussianBlur stdDeviation="1.4" result="b" />
          <feMerge>
            <feMergeNode in="b" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      ))}
      {AREA_GRADIENTS.map((g) => (
        <linearGradient key={g.key} id={`${prefix}-grad-${g.key}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={g.color} stopOpacity={g.topOpacity} />
          <stop offset="100%" stopColor={g.color} stopOpacity={g.bottomOpacity} />
        </linearGradient>
      ))}
      <linearGradient id={`${prefix}-arc-exposure`} x1="0%" y1="0%" x2="100%" y2="0%">
        <stop offset="0%" stopColor="#93C5FD" />
        <stop offset="52%" stopColor="#5EEAD4" />
        <stop offset="100%" stopColor="#6AE5BC" />
      </linearGradient>
      <pattern
        id={`${prefix}-hatch-incomplete`}
        width="8"
        height="8"
        patternTransform="rotate(45 0 0)"
        patternUnits="userSpaceOnUse"
      >
        <line x1="0" y1="0" x2="0" y2="8" stroke="rgba(242, 130, 149, 0.22)" strokeWidth="2" />
      </pattern>
    </defs>
  )
}
