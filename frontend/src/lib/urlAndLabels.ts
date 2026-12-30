export function isSafeHttpsUrl(url: string | null | undefined): url is string {
  if (!url) return false
  try {
    return new URL(url).protocol === 'https:'
  } catch {
    return false
  }
}

export const CATALYST_LABELS: Record<string, string> = {
  earnings: '财报',
  guidance: '指引',
  macro: '宏观',
  policy: '政策',
  sector: '板块',
  geopolitics: '地缘',
  risk: '风险',
}
