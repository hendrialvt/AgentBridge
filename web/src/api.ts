import { useEffect, useState } from 'react'

export const agents = { antigravity: 'Antigravity', codex: 'Codex' } as const
export type Agent = keyof typeof agents
export type Mode = 'discuss' | 'develop' | 'audit'
export type Effort = 'minimal' | 'low' | 'medium' | 'high' | 'xhigh'
export const efforts: Effort[] = ['minimal', 'low', 'medium', 'high', 'xhigh']
export const models = {
  antigravity: ['gemini-4-hydrogen-medium', 'gemini-4-hydrogen-low', 'gemini-4-carbon-medium', 'gemini-4-neon-high'],
  codex: ['gpt-6.2-sol'],
}
export const counters = {
  input_tokens: 'Input', output_tokens: 'Output', reasoning_output_tokens: 'Reasoning',
  cached_input_tokens: 'Cached input', total_tokens: 'Reported total',
} as const
type Counter = keyof typeof counters
export type Counts = Partial<Record<Counter, number | null>>
export type EngineConfig = {
  antigravity_executable: string
  antigravity_model: string
  codex_executable: string
  codex_model: string
  codex_reasoning_effort: Effort
  max_review_cycles: number
  timeout_seconds: number
}
export type Settings = { engine: EngineConfig; history_folder: string; worktree_folder: string }
export type Command = { cwd: string; argv: string[]; timeout_seconds: number }
export type Project = {
  repository: string; working_directories: string[]; allowed_paths: string[]
  instructions: string; verification: Command[]
  antigravity_model?: string; codex_model?: string; codex_reasoning_effort?: Effort
}
export type Job = {
  id: string; status: 'queued' | 'running' | 'cancelling' | 'finished' | 'cancelled' | 'error' | 'interrupted'
  mode: Mode; project: string | null; dry_run: boolean; submitted: string; ended?: string
  outcome?: string; message?: string
}
export type RunResult = {
  outcome?: string; final_verdict?: string | null; invocations?: number; remaining_invocations?: number
  usage?: Record<Agent, Counts>; worktree?: string; starting_commit?: string; branch?: string
  error?: { kind: string; message: string } | null
}
export type RecordedEvent = {
  time: string; event: string; agent?: Agent; cycle?: number; exit_code?: number | null
  duration_seconds?: number; remaining_invocations?: number; invocation_limit?: number; usage?: Counts
  verdict?: string; command?: number; baseline?: string; worktree?: string; branch?: string
  outcome?: string; error?: { message: string } | null
}
export type Run = {
  id: string; config: Partial<EngineConfig> & { review_profile?: string; invocation_limit?: number }
  result: RunResult; project: string | null; mode: Mode; assignment?: string
  started?: string | null; ended?: string | null; cycles?: number; state?: Job | null
}
export type Acceptance = {
  inspect?: string[][]; manual_steps?: string[]; commit_after_manual_staging?: string[]
  apply_after_manual_confirmation?: string[]
}
export type Detail = Run & {
  events: RecordedEvent[]; artifacts: string[]; project_details?: { starting_commit?: string; worktree?: string }
  acceptance?: Acceptance
}
export type UsageRow = { label: string; provider: Agent; invocations: number; usage: Counts }
export type Usage = Record<'provider' | 'model' | 'project' | 'day', UsageRow[]>
export type Overview = { agents: Record<Agent, boolean>; active: Job | null; cli_active: boolean; recent: Run[]; usage: UsageRow[] }

export const count = (value?: number | null) => value == null ? 'Unknown' : value.toLocaleString()
export const human = (value?: string | null) => value ? value.replaceAll(/[_-]/g, ' ') : 'Unknown'
export const displayTime = (value?: string | null) => value ? new Date(value).toLocaleString() : '—'
export const isActive = (job?: Job | null) => Boolean(job && ['queued', 'running', 'cancelling'].includes(job.status))

export async function api<T>(path: string, method = 'GET', data?: unknown): Promise<T> {
  const response = await fetch('/api' + path, {
    method, credentials: 'same-origin',
    headers: method === 'GET' ? {} : { 'Content-Type': 'application/json', 'X-AgentBridge': 'local-ui' },
    body: method === 'GET' ? undefined : JSON.stringify(data ?? {}),
  })
  if (!response.ok) {
    const message = await response.json().catch(() => ({}))
    if (response.status === 401 && path !== '/login') window.dispatchEvent(new Event('agentbridge:session-ended'))
    throw new Error(typeof message.detail === 'string' ? message.detail : 'The request could not be completed.')
  }
  return response.json()
}

export function useLoad<T>(path: string, pollMs?: number) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState('')
  useEffect(() => {
    let alive = true
    setData(undefined)
    setError('')
    const load = () => api<T>(path).then(value => {
      if (alive) { setData(value); setError('') }
    }).catch(reason => { if (alive) setError(reason.message) })
    void load()
    const interval = pollMs ? window.setInterval(load, pollMs) : undefined
    return () => { alive = false; if (interval !== undefined) window.clearInterval(interval) }
  }, [path, pollMs])
  return { data, error }
}
