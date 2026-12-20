import { memo, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Check, Copy } from 'lucide-react'
import { marked, type MarkedToken, type Token } from 'marked'
import { t } from '../../locale'
import './assistant-text.css'

// Only render known React nodes. Model HTML stays inert and remote images never auto-load.
const entities: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" }
function text(raw: string) {
  return raw.replace(/&(amp|lt|gt|quot|#39);/g, (_, name: string) => entities[name])
}

export function CopyText({ value, label = t('复制', 'Copy') }: { value: string; label?: string }) {
  const [status, setStatus] = useState<'copied' | 'manual'>()
  useEffect(() => {
    if (!status) return
    const timer = setTimeout(() => setStatus(undefined), 1800)
    return () => clearTimeout(timer)
  }, [status, value])
  return <button type="button" title={label} onClick={async () => {
    try { await navigator.clipboard.writeText(value); setStatus('copied') }
    catch { setStatus('manual') }
  }}>
    {status === 'copied' ? <Check/> : <Copy/>}
    {status === 'manual' ? t('请手动选择', 'Select manually') : status ? t('已复制', 'Copied') : label}
  </button>
}

function CodeBlock({ value, lang }: { value: string; lang?: string }) {
  return <div className="rf-code">
    <div>
      <span>{lang?.split(/\s/)[0] || t('代码', 'Code')}</span>
      <CopyText value={value}/>
    </div>
    <pre><code>{value}</code></pre>
  </div>
}

function safeLink(href: string) {
  try {
    const url = new URL(href)
    if (['https:', 'http:'].includes(url.protocol) && !url.username && !url.password) return url.href
  } catch { /* Relative paths never point into the workspace. */ }
}

function render(tokens: Token[], depth = 0, offset = 0): ReactNode[] {
  if (depth > 24) return [tokens.map(token => token.raw).join('')]
  const next = (children: Token[]) => render(children, depth + 1)
  return tokens.map((token, index) => {
    const key = offset + index
    const node = token as MarkedToken
    switch (node.type) {
      case 'space': case 'def': return null
      case 'html': return node.raw
      case 'text': return 'tokens' in node && node.tokens ? next(node.tokens) : text(node.text)
      case 'escape': return text(node.text)
      case 'br': return <br key={key}/>
      case 'hr': return <hr key={key}/>
      case 'paragraph': return <p key={key}>{next(node.tokens)}</p>
      case 'heading': {
        const Heading = node.depth === 1 ? 'h2' : node.depth === 2 ? 'h3' : 'h4'
        return <Heading key={key}>{next(node.tokens)}</Heading>
      }
      case 'strong': return <strong key={key}>{next(node.tokens)}</strong>
      case 'em': return <em key={key}>{next(node.tokens)}</em>
      case 'del': return <del key={key}>{next(node.tokens)}</del>
      case 'codespan': return <code key={key}>{text(node.text)}</code>
      case 'code': return <CodeBlock key={key} value={node.text} lang={node.lang}/>
      case 'blockquote': return <blockquote key={key}>{next(node.tokens)}</blockquote>
      case 'image': return text(node.text)
      case 'link': {
        const href = safeLink(node.href)
        return href ? <a key={key} href={href} target="_blank" rel="noopener noreferrer">{next(node.tokens)}</a>
          : <span key={key}>{next(node.tokens)}</span>
      }
      case 'list': {
        const items = node.items.map((item, i) => <li key={i}>
          {item.task && <input type="checkbox" disabled checked={!!item.checked}/>}
          {next(item.tokens)}
        </li>)
        return node.ordered ? <ol key={key} start={Number(node.start)}>{items}</ol> : <ul key={key}>{items}</ul>
      }
      case 'table': return <div key={key} className="rf-table-scroll"><table style={node.header.length > 2 ? { minWidth: `${node.header.length * 7}em` } : undefined}>
        <thead><tr>{node.header.map((cell, j) => <th key={j} scope="col" style={{textAlign: cell.align ?? undefined}}>{next(cell.tokens)}</th>)}</tr></thead>
        <tbody>{node.rows.map((row, i) => <tr key={i}>{row.map((cell, j) =>
          <td key={j} style={{textAlign: cell.align ?? undefined}}>{next(cell.tokens)}</td>)}</tr>)}</tbody>
      </table></div>
      default: return token.raw
    }
  })
}

const options = { gfm: true, breaks: true }

// Close common unfinished inline spans for display only. Never rewrite code blocks,
// completed text, or link destinations in the stored/copied answer.
function previewParagraph(raw: string) {
  const line = raw.slice(raw.lastIndexOf('\n') + 1)
  if (!line || line.includes('\\') || line.includes('](')) return raw
  if ((line.match(/`/g)?.length ?? 0) % 2) return raw + '`'
  if ((line.match(/\*\*/g)?.length ?? 0) % 2) {
    if (line.endsWith('**')) return raw.slice(0, -2)
    return raw.trimEnd() + (line.endsWith('*') ? '*' : '**')
  }
  return raw
}

// Keep closed blocks and re-lex only the trailing block(s). Use actual lexer boundaries
// so blank lines inside a fenced code block or a nested list never split that block.
function createRenderer() {
  let prefix = ''
  let blocks: ReactNode[] = []
  return (value: string, streaming: boolean) => {
    // Final parsing resolves reference definitions anywhere in the document.
    if (!streaming || !value.startsWith(prefix)) { prefix = ''; blocks = [] }
    const tail = value.slice(prefix.length)
    const tokens = marked.lexer(tail, options)
    const last = tokens[tokens.length - 1]
    if (streaming && last?.type === 'paragraph') {
      const preview = previewParagraph(last.raw)
      if (preview !== last.raw) last.tokens = marked.Lexer.lexInline(preview, options)
    }
    const nodes = render(tokens, 0, blocks.length)
    const body = [...blocks, ...nodes]
    if (streaming) {
      let offset = 0
      let boundary = 0
      let count = 0
      for (let i = 0; i < tokens.length - 1; ++i) {
        offset += tokens[i].raw.length
        if (tokens[i].type === 'space' && tokens[i].raw.includes('\n\n')) {
          boundary = offset
          count = i + 1
        }
      }
      if (count && !tail.includes('\r') && !Object.keys(tokens.links).length) {
        prefix += tail.slice(0, boundary)
        blocks = body.slice(0, blocks.length + count)
      }
    }
    return body
  }
}

export const AssistantText = memo(function AssistantText({ value, streaming = false }: { value: string; streaming?: boolean }) {
  const markdown = useMemo(createRenderer, [])
  let body: ReactNode
  try { body = markdown(value, streaming) }
  catch { body = <p>{value}</p> }
  return <div className="rf-markdown">{body}</div>
})
