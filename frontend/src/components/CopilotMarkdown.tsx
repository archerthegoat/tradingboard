import { Children, cloneElement, isValidElement, type ReactElement, type ReactNode, useMemo } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { cn } from '@/lib/utils'

export type CopilotMarkdownProps = {
  content: string
  onSelectSymbol?: (symbol: string) => void
  className?: string
}

const TOKEN_RE = /(\[tb_data_hash:[a-f0-9]+\]|\$[A-Z][A-Z0-9.-]{0,5}\b)/gi
const TICKER_PREFIX_RE = /^\$([A-Z][A-Z0-9.-]{0,5})$/
const SAFE_HREF_RE = /^https?:\/\//i
const TICKER_HREF_RE = /^#ticker:([A-Z][A-Z0-9.-]{0,5})$/i

function decorateTextNode(text: string, onSelectSymbol?: (symbol: string) => void): ReactNode {
  if (!text.includes('tb_data_hash:') && (!onSelectSymbol || !text.includes('$'))) {
    return text
  }

  const parts: ReactNode[] = []
  TOKEN_RE.lastIndex = 0
  let lastIndex = 0
  let match = TOKEN_RE.exec(text)
  let keyIdx = 0

  while (match !== null) {
    if (match.index > lastIndex) {
      parts.push(text.slice(lastIndex, match.index))
    }
    const token = match[0]
    if (token.toLowerCase().startsWith('[tb_data_hash:')) {
      parts.push(
        <code
          key={`cit-${keyIdx++}`}
          data-testid="tb-citation-pill"
          className="mx-0.5 inline-flex items-center rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 font-mono text-xs text-info"
        >
          {token}
        </code>,
      )
    } else if (onSelectSymbol && TICKER_PREFIX_RE.test(token)) {
      const sym = token.slice(1).toUpperCase()
      parts.push(
        <button
          key={`sym-${keyIdx++}`}
          type="button"
          onClick={() => onSelectSymbol(sym)}
          aria-label={`检视标的 ${sym}`}
          className="mx-0.5 inline-flex items-center rounded border border-border-strong bg-surface-elevated px-1.5 py-0.5 font-mono text-xs font-medium text-info transition-colors hover:bg-hover hover:text-primary"
        >
          {sym}
        </button>,
      )
    } else {
      parts.push(token)
    }
    lastIndex = TOKEN_RE.lastIndex
    match = TOKEN_RE.exec(text)
  }

  if (lastIndex < text.length) {
    parts.push(text.slice(lastIndex))
  }

  return parts.length === 1 ? parts[0] : parts
}

const SKIP_DECORATE_TAGS = new Set(['code', 'pre', 'a', 'button'])

function shouldSkipDecorateElement(
  el: ReactElement<{ children?: ReactNode; href?: unknown; node?: { tagName?: string } }>,
): boolean {
  if (typeof el.type === 'string' && SKIP_DECORATE_TAGS.has(el.type)) return true
  if (el.props.href !== undefined) return true
  const mdTag = el.props.node?.tagName
  if (mdTag && SKIP_DECORATE_TAGS.has(mdTag)) return true
  return false
}

function decorateChildren(children: ReactNode, onSelectSymbol?: (symbol: string) => void): ReactNode {
  return Children.map(children, (child) => {
    if (typeof child === 'string') {
      return decorateTextNode(child, onSelectSymbol)
    }
    if (isValidElement<{ children?: ReactNode; href?: unknown; node?: { tagName?: string } }>(child)) {
      if (shouldSkipDecorateElement(child)) {
        return child
      }
      if (child.props.children !== undefined) {
        return cloneElement(
          child,
          undefined,
          decorateChildren(child.props.children, onSelectSymbol),
        )
      }
    }
    return child
  })
}

/**
 * Safe GFM Markdown renderer for Copilot briefs & multi-turn responses.
 * Uses `react-markdown` + `remark-gfm` with zero `rehype-raw` and zero `dangerouslySetInnerHTML`.
 * Preserves a >=12px typographic floor with 14px CJK+Latin reading prose and tabular GFM tables.
 */
export function CopilotMarkdown({ content, onSelectSymbol, className }: CopilotMarkdownProps) {
  const components = useMemo<Components>(
    () => ({
      h1: ({ children }) => (
        <h3 className="pt-1.5 text-[15px] font-semibold tracking-tight text-primary">
          {decorateChildren(children, onSelectSymbol)}
        </h3>
      ),
      h2: ({ children }) => (
        <h3 className="pt-1.5 text-[15px] font-semibold tracking-tight text-primary">
          {decorateChildren(children, onSelectSymbol)}
        </h3>
      ),
      h3: ({ children }) => (
        <h4 className="pt-1 text-[14px] font-semibold text-primary">
          {decorateChildren(children, onSelectSymbol)}
        </h4>
      ),
      h4: ({ children }) => (
        <h4 className="pt-1 text-[14px] font-semibold text-secondary">
          {decorateChildren(children, onSelectSymbol)}
        </h4>
      ),
      p: ({ children }) => (
        <p className="text-[14px] leading-relaxed text-primary">
          {decorateChildren(children, onSelectSymbol)}
        </p>
      ),
      ul: ({ children }) => (
        <ul className="list-disc space-y-1 pl-5 text-[14px] leading-relaxed text-primary">{children}</ul>
      ),
      ol: ({ children }) => (
        <ol className="list-decimal space-y-1 pl-5 text-[14px] leading-relaxed text-primary">{children}</ol>
      ),
      li: ({ children }) => (
        <li className="leading-relaxed">{decorateChildren(children, onSelectSymbol)}</li>
      ),
      blockquote: ({ children }) => (
        <blockquote className="border-l-2 border-border-strong pl-3 text-[14px] leading-relaxed text-secondary">
          {decorateChildren(children, onSelectSymbol)}
        </blockquote>
      ),
      hr: () => <hr className="my-2 border-border" />,
      strong: ({ children }) => (
        <strong className="font-semibold text-primary">{decorateChildren(children, onSelectSymbol)}</strong>
      ),
      em: ({ children }) => (
        <em className="italic text-secondary">{decorateChildren(children, onSelectSymbol)}</em>
      ),
      del: ({ children }) => (
        <del className="line-through text-muted">{decorateChildren(children, onSelectSymbol)}</del>
      ),
      pre: ({ children }) => (
        <pre className="my-2 overflow-x-auto rounded-md border border-border bg-canvas p-3 font-mono text-xs leading-relaxed text-primary">
          {children}
        </pre>
      ),
      code: ({ className: codeClassName, children }) => {
        const isFencedBlock = Boolean(codeClassName && /\blanguage-/.test(codeClassName))
        if (isFencedBlock) {
          return <code className={cn('font-mono text-xs text-primary', codeClassName)}>{children}</code>
        }
        return (
          <code className="rounded border border-border bg-canvas px-1.5 py-0.5 font-mono text-xs text-primary [pre_&]:border-0 [pre_&]:bg-transparent [pre_&]:p-0">
            {children}
          </code>
        )
      },
      a: ({ href, children }) => {
        if (href && onSelectSymbol) {
          const tickerMatch = TICKER_HREF_RE.exec(href.trim())
          if (tickerMatch?.[1]) {
            const sym = tickerMatch[1].toUpperCase()
            return (
              <button
                type="button"
                onClick={() => onSelectSymbol(sym)}
                aria-label={`检视标的 ${sym}`}
                className="mx-0.5 inline-flex items-center rounded border border-border-strong bg-surface-elevated px-1.5 py-0.5 font-mono text-xs font-medium text-info transition-colors hover:bg-hover hover:text-primary"
              >
                {children}
              </button>
            )
          }
        }
        if (href && SAFE_HREF_RE.test(href.trim())) {
          return (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-info underline decoration-border-strong underline-offset-2 hover:text-primary"
            >
              {children}
            </a>
          )
        }
        return <span className="text-secondary">{children}</span>
      },
      table: ({ children }) => (
        <div className="my-2.5 w-full max-w-full overflow-x-auto rounded-xl border border-white/10 bg-white/[0.025]">
          <table className="w-full min-w-[340px] border-collapse text-table tabular-nums">{children}</table>
        </div>
      ),
      thead: ({ children }) => (
        <thead className="bg-surface-elevated/55 text-xs text-secondary">{children}</thead>
      ),
      tbody: ({ children }) => <tbody className="divide-y divide-white/[0.07]">{children}</tbody>,
      tr: ({ children }) => <tr className="border-b border-white/[0.07] transition-colors last:border-b-0 hover:bg-white/[0.03]">{children}</tr>,
      th: ({ children }) => (
        <th className="px-2.5 py-2 text-left font-medium whitespace-nowrap">
          {decorateChildren(children, onSelectSymbol)}
        </th>
      ),
      td: ({ children }) => (
        <td className="max-w-[220px] break-words px-2.5 py-2 align-top leading-snug text-primary">
          {decorateChildren(children, onSelectSymbol)}
        </td>
      ),
    }),
    [onSelectSymbol],
  )

  return (
    <div className={cn('space-y-2 text-[14px] leading-relaxed text-primary', className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {content}
      </ReactMarkdown>
    </div>
  )
}
