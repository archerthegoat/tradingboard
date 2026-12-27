export function price(value: number | null | undefined): string {
  if (value == null) return '—'
  return value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export function percent(value: number | null | undefined): string {
  if (value == null) return '—'
  const normalized = Math.abs(value) < 0.005 ? 0 : value
  return `${normalized > 0 ? '+' : ''}${normalized.toFixed(2)}%`
}

type Unit = '' | '%' | 'pp'

export function reading(value: number | null | undefined, unit: Unit): string {
  if (value == null) return '—'
  const digits = Math.abs(value) >= 1000 ? 0 : Math.abs(value) >= 10 ? 2 : 3
  const text = value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  return unit === '%' ? `${text}%` : unit === 'pp' ? `${text} pp` : text
}

/** A percent change, or a difference; yields and spreads differ in percentage points. */
export function delta(value: number | null | undefined, mode: 'pct' | 'diff', unit: Unit): string {
  if (value == null) return '—'
  if (mode === 'pct') return percent(value)
  const normalized = Math.abs(value) < 0.005 ? 0 : value
  const text = `${normalized > 0 ? '+' : ''}${normalized.toFixed(2)}`
  return unit === '' ? text : `${text} pp`
}

/** Dollar amounts in millions with a sign, e.g. +28.2M. */
export function money(value: number | null | undefined): string {
  if (value == null) return '—'
  const m = value / 1e6
  return `${m > 0 ? '+' : ''}${m.toFixed(Math.abs(m) >= 100 ? 0 : 1)}M`
}

export function ratio(value: number | null | undefined): string {
  return value == null ? '—' : `${value.toFixed(2)}×`
}

/** Rose for a move toward risk-off, emerald toward risk-on, muted slate when the reading has no direction. */
export function riskColor(value: number | null | undefined, riskOff: 'up' | 'down' | null): string {
  if (value == null || value === 0 || riskOff == null) return 'text-muted-foreground'
  return value > 0 === (riskOff === 'up') ? 'text-neg' : 'text-pos'
}

export function changeColor(value: number | null | undefined): string {
  if (value == null || value === 0) return 'text-muted-foreground'
  return value > 0 ? 'text-pos' : 'text-neg'
}
