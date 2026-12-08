export type Inline = { kind: 'text' | 'strong' | 'code'; value: string }

// Only formatting tokens are parsed. HTML, image and link syntax stays plain text.
export function safeInline(input: string): Inline[] {
  return input.split(/(`[^`]+?`|\*\*[^*]+?\*\*)/g).filter(Boolean).map(value =>
    value.startsWith('`') && value.endsWith('`') && value.length > 2
      ? { kind: 'code', value: value.slice(1, -1) }
      : value.startsWith('**') && value.endsWith('**') && value.length > 4
        ? { kind: 'strong', value: value.slice(2, -2) } : { kind: 'text', value })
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
