import { useEffect, useState } from 'react'

export const agents = { antigravity: 'Antigravity', codex: 'Codex' } as const
export type Agent = keyof typeof agents
export type Recipient = Agent | 'team'
export const recipients = { ...agents, team: 'Team' } as const
export type Mode = 'discuss' | 'develop' | 'audit' | 'autonomous' | 'assisted' | 'collaborate'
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
  outcome?: string; final_verdict?: string | null; latest_review?: string | null; invocations?: number; remaining_invocations?: number
  usage?: Record<Agent, Counts>; worktree?: string; starting_commit?: string; branch?: string
  error?: { kind: string; message: string } | null
}
export type RecordedEvent = {
  time: string; event: string; agent?: Agent; cycle?: number; exit_code?: number | null
  duration_seconds?: number; remaining_invocations?: number; invocation_limit?: number; usage?: Counts
  verdict?: string; command?: number; baseline?: string; worktree?: string; branch?: string
  outcome?: string; error?: { message: string } | null
  role?: string; model?: string; task?: string; status?: string
  prompt_bytes?: number
}
export type Catalog = Partial<Record<Agent, { id: string; name: string; efforts?: Effort[] }[]>>
export type Policy = {
  max_tasks: number; max_invocations: number; max_cycles: number; implementation_models: string[]
  reviewer_efforts: Effort[]; manager_model: string; manager_effort: Effort
  minimum_profile: string; checkpoints: boolean; disposable_confirmed: boolean
}
export type ExecutionBackend = 'appcontainer' | 'native-cli'
export type ExecutionBinding = { backend: ExecutionBackend; policy: string }
export type CollaborationTurn = { turn: string; ordinal: number }
export type Collaboration = {
  next_turn: string; invocation_ceiling: number | null; review_profile: string; review_profile_reason: string
  anchor: string | null; reason?: string; changed_paths: string[]
  verification?: { passed: boolean; checks: { exit_code: number | null; output: string }[] } | null
  review?: { verdict: string; summary: string; findings: { description: string; blocking: boolean; severity: string; blocking_basis?: string }[] } | null
  completion?: { summary: string; criteria_met: string[]; checkpoint: string }
}

export type Session = {
  execution?: ExecutionBinding
  collaboration?: Collaboration
  objective: string; criteria: Record<string, string>; policy: Policy; checkpoint: string | null
  plan: { summary: string; disposition: string; tasks: {
    id: string; title: string; description: string; dependencies: string[]; criteria: string[]; paths: string[]
    model: string; effort: Effort; profile: string; effective_profile: string; review_profile_reason?: string
  }[] } | null
  tasks: Record<string, { status: string; baseline?: string; checkpoint?: string; reason?: string }>
  calls: { ordinal: number; role: string; provider: Agent; model: string; status: string; task?: string; usage?: Counts }[]
  remaining_invocations: number; current_task: string | null; outcome: string | null
  assessment?: { verdict: string; summary: string; blockers: string[]; recommendations: string[] } | null
}
export type Message = Partial<RecordedEvent> & {
  id: string; participant: 'owner' | 'controller' | 'manager' | Agent; text?: string | null; time?: string | null
  unvalidated_text?: string
  error?: { kind?: string; message: string } | null
  reported_session_usage?: Counts | null
}
export type Run = {
  id: string; config: Partial<EngineConfig> & { review_profile?: string; invocation_limit?: number }
  result: RunResult; project: string | null; mode: Mode; assignment?: string
  started?: string | null; ended?: string | null; cycles?: number; state?: Job | null; models?: string[]
}
export type Acceptance = {
  inspect?: string[][]; manual_steps?: string[]; commit_after_manual_staging?: string[]
  apply_after_manual_confirmation?: string[]
}
export type Detail = Run & {
  events: RecordedEvent[]; artifacts: string[]; conversation?: Message[]; session?: Session | null
  project_details?: { starting_commit?: string; worktree?: string; branch?: string }
  acceptance?: Acceptance
  can_repair_plan?: boolean
  continuation?: { task: string; cycle: number; extra_invocations: number; invocation_limit: number } | null
  collaboration_offer?: CollaborationTurn | null
  team?: TeamDiscussion | null
  can_team_step?: boolean
}
export type TeamGoal = 'consensus' | 'deliverable'
export type TeamDiscussion = {
  goal: TeamGoal | null; revision: number; next_speaker: Agent; invocation_ceiling: number | null; invocations: number
  proposal: { id: number; author: Agent; summary: string; superseded?: boolean } | null
  agreements: Agent[]; open_questions: string[]; differences: string[]; needs_input: boolean; in_flight: boolean
  outcome: string; reason: string | null; conclusion: { summary: string; differences: string[]; reason: string } | null
}
export type ThreadSummary = {
  id: string; title: string; project: string | null; archived: boolean; created_at: string; updated_at: string
}
export type ThreadEntry = { request_id: string; run_id: string; time: string; text: string }
  & ({ kind: 'discussion'; recipient: Recipient } | { kind: 'execution'; mode: Mode })
export type Thread = ThreadSummary & { entries: ThreadEntry[] }
export type UsageRow = { label: string; provider: Agent; invocations: number; usage: Counts }
export type Usage = Record<'provider' | 'role' | 'model' | 'project' | 'day', UsageRow[]>
export type Overview = { agents: Record<Agent, boolean>; active: Job | null; cli_active: boolean; recent: Run[]; usage: UsageRow[] }

export const count = (value?: number | null) => value == null ? 'Unknown' : value.toLocaleString()
export const human = (value?: string | null) => value ? value.replaceAll(/[_-]/g, ' ') : 'Unknown'
export const displayTime = (value?: string | null) => value ? new Date(value).toLocaleString() : '—'
export const isActive = (job?: Job | null) => Boolean(job && ['queued', 'running', 'cancelling'].includes(job.status))

export function outcomeLabel(mode: Mode, outcome?: string) {
  if (outcome === 'approved') return { discuss: 'Proposal approved', develop: 'Implementation approved',
    audit: 'Audit passed', autonomous: 'Implementation approved', assisted: 'Implementation approved', collaborate: 'Implementation approved' }[mode]
  if (outcome === 'awaiting_task') return 'Awaiting task authorization'
  if (outcome === 'objective_completed') return 'Objective completed'
  if (outcome === 'discussion_completed') return 'Discussion completed'
  if (outcome === 'discussion_concluded') return 'Discussion concluded'
  if (outcome === 'awaiting_authorization') return 'Awaiting authorization'
  if (outcome === 'awaiting_owner') return 'Awaiting owner input'
  if (['discussion_stalled', 'discussion_paused'].includes(outcome || '')) return 'Discussion paused'
  if (outcome === 'discussion_stopped') return 'Discussion stopped'
  if (outcome === 'discussion_blocked') return 'Discussion blocked'
  if (outcome === 'invalid_team_message') return 'Partner response rejected'
  if (outcome === 'invocation_limit') return 'Invocation limit reached'
  if (outcome === 'insufficient_allowance') return 'Insufficient allowance for the next complete cycle'
  if (outcome === 'review_cycle_limit') return 'Review cycle limit reached'
  if (outcome === 'awaiting_turn') return 'Awaiting owner authorization'
  if (['invalid_partner_message', 'partner_message_rejected'].includes(outcome || '')) return 'Partner response rejected'
  if (outcome === 'stalled') return 'Paused for lack of progress'
  if (outcome === 'awaiting_clarification') return 'Awaiting owner clarification'
  if (outcome === 'collaboration_blocked') return 'Paused on a blocker'
  if (outcome === 'quota_exhausted') return 'Provider quota exhausted'
  if (outcome === 'provider_unavailable') return 'Provider unavailable'
  if (outcome === 'revision_required') return 'Revision required'
  if (outcome === 'verification_failed') return 'Verification failed'
  if (['execution_failed', 'malformed_output', 'permission_denied', 'authentication_failed', 'quota_exhausted', 'timeout'].includes(outcome || ''))
    return 'Provider execution failed'
  return outcome || 'unfinished'
}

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
