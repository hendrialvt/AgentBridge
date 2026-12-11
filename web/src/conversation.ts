export type Inline = { kind: 'text' | 'strong' | 'code'; value: string }

// Only formatting tokens are parsed. HTML, image and link syntax stays plain text.
export function safeInline(input: string): Inline[] {
  return input.split(/(`[^`]+?`|\*\*[^*]+?\*\*)/g).filter(Boolean).map(value =>
    value.startsWith('`') && value.endsWith('`') && value.length > 2
      ? { kind: 'code', value: value.slice(1, -1) }
      : value.startsWith('**') && value.endsWith('**') && value.length > 4
        ? { kind: 'strong', value: value.slice(2, -2) } : { kind: 'text', value })
}

export function mentionRecipient(input: string) {
  const mention = /^\s*@(\w+)\b/i.exec(input)?.[1]?.toLowerCase()
  return mention === 'codex' || mention === 'antigravity' || mention === 'team' ? mention : undefined
}

type MarkdownBlock =
  | { kind: 'code'; language: string; value: string }
  | { kind: 'heading' | 'paragraph' | 'quote'; value: string }
  | { kind: 'list'; ordered: boolean; items: string[] }

export function markdownBlocks(input: string): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = []
  let fence: { kind: 'code'; language: string; value: string } | undefined
  let fenceLines: string[] = []
  for (const line of input.split(/\r?\n/)) {
    if (fence) {
      if (/^\s*```\s*$/.test(line)) {
        fence.value = fenceLines.join('\n')
        fence = undefined
      } else fenceLines.push(line)
      continue
    }
    const opening = /^\s*```([\w+-]*)\s*$/.exec(line)
    if (opening) {
      fence = { kind: 'code', language: opening[1], value: '' }
      fenceLines = []
      blocks.push(fence)
      continue
    }
    if (!line.trim()) {
      if (blocks.at(-1)?.kind === 'list') blocks.push({ kind: 'paragraph', value: '' })
      continue
    }
    const list = /^\s*(?:([-*+])|(\d+\.))\s+(.+)$/.exec(line)
    const previous = blocks.at(-1)
    if (list) {
      const ordered = Boolean(list[2])
      if (previous?.kind === 'list' && previous.ordered === ordered) previous.items.push(list[3])
      else blocks.push({ kind: 'list', ordered, items: [list[3]] })
    } else if (/^#{1,6}\s/.test(line)) blocks.push({ kind: 'heading', value: line.replace(/^#+\s+/, '') })
    else if (/^>\s?/.test(line)) blocks.push({ kind: 'quote', value: line.replace(/^>\s?/, '') })
    else blocks.push({ kind: 'paragraph', value: line })
  }
  if (fence) fence.value = fenceLines.join('\n')
  return blocks.filter(block => block.kind !== 'paragraph' || block.value)
}

export function acceptEvent(last: number, id: string) {
  const ordinal = Number(id)
  return Number.isSafeInteger(ordinal) && ordinal > last ? ordinal : last
}

export function authorizeChange<T>(confirmed: boolean, current: T, next: T) {
  return confirmed && JSON.stringify(current) === JSON.stringify(next)
}

type Line = { text: string; number?: number }
export type DiffRow = { header?: string; old?: Line; next?: Line; changed?: boolean }

export function splitDiff(text: string): DiffRow[] {
  const result: DiffRow[] = []
  let removals: Line[] = []
  let additions: Line[] = []
  let left = 0, right = 0
  const flush = () => {
    for (let i = 0; i < Math.max(removals.length, additions.length); i++)
      result.push({ old: removals[i], next: additions[i], changed: true })
    removals = []; additions = []
  }
  for (const line of text.split(/\r?\n/)) {
    const hunk = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/)
    if (hunk) { flush(); left = Number(hunk[1]); right = Number(hunk[2]); result.push({ header: line }) }
    else if (line.startsWith('-') && !line.startsWith('--- ') && left > 0) removals.push({ text: line.slice(1), number: left++ })
    else if (line.startsWith('+') && !line.startsWith('+++ ') && right > 0) additions.push({ text: line.slice(1), number: right++ })
    else {
      flush()
      if (line.startsWith(' ') && (left > 0 || right > 0))
        result.push({ old: { text: line.slice(1), number: left++ }, next: { text: line.slice(1), number: right++ } })
      else if (line) {
        if (line.startsWith('diff --git ')) { left = 0; right = 0 }
        result.push({ header: line })
      }
    }
  }
  flush()
  return result
}
