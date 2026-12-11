import { useEffect, useRef, useState } from 'react'
import { Activity, ArrowLeft, ArrowRight, Check, CircleStop, Clock3, Code2, Copy, Cpu, GitFork, ListChecks, Search, Sparkles, Terminal } from 'lucide-react'
import { agents, api, count, counters, displayTime, human, isActive, outcomeLabel, useLoad,
  type Counts, type Detail, type Message, type Overview, type RecordedEvent, type Run, type TeamGoal, type Usage, type UsageRow } from './api'
import { acceptEvent, markdownBlocks, safeInline, splitDiff } from './conversation'
import { Badge, Blank, Button, ErrorText, Field, NewAssignment, PageTop, Panel, RunTable, TokenList } from './ui'

export function OverviewPage({ open, openLive, workspace, history }: {
  open: (id: string) => void; openLive: (id: string) => void; workspace: () => void; history: () => void
}) {
  const { data, error } = useLoad<Overview>('/overview', 4500)
  const active = data?.active
  return <>
    <PageTop title="Overview" text="Monitor local agents, engineering runs, and recorded usage."
      action={<NewAssignment action={workspace} />} />
    <ErrorText>{error}</ErrorText>
    <div className="overview-grid">
      <Panel title="Execution" className="execution-card" action={<Activity size={16} />}>
        <div className="panel-body execution-body">
          <div><Badge state={active?.status || (data?.cli_active ? 'running' : 'idle')} />
            <h3>{active ? human(active.mode) + ' run' : data?.cli_active ? 'CLI run active' : 'No active run'}</h3>
            <p>{active ? active.project || 'AgentBridge' : data?.cli_active ? 'Managed from the local terminal.' : 'Start a run from the workspace.'}</p></div>
          {active ? <Button onClick={() => openLive(active.id)}>Open live execution <ArrowRight size={14} /></Button>
            : <Button onClick={workspace}>Open workspace <ArrowRight size={14} /></Button>}
        </div>
      </Panel>
      <Panel title="Agent availability" action={<Cpu size={16} />}>
        <div className="agent-list">
          {Object.entries(agents).map(([agent, label]) => <div className="agent-line" key={agent}>
            <span className={'agent-icon ' + agent}>{agent === 'antigravity' ? <Sparkles size={17} /> : <Terminal size={17} />}</span>
            <div><strong>{label}</strong><small>{data?.agents[agent as keyof typeof agents] ? 'Executable detected' : 'Local CLI'}</small></div>
            <Badge state={data ? data.agents[agent as keyof typeof agents] ? 'available' : 'unavailable' : 'checking'} />
          </div>)}
        </div>
      </Panel>
    </div>
    <div className="overview-grid">
      {Object.entries(agents).map(([agent, label]) => {
        const row = data?.usage.find(item => item.provider === agent)
        return <Panel key={agent} title={label + ' usage'} action={<span className="panel-note">{row?.invocations ?? 0} calls</span>}>
          <TokenList usage={row?.usage} />
        </Panel>
      })}
    </div>
    <Panel title="Recent assignments" action={<Button tone="quiet" onClick={history}>View history <ArrowRight size={14} /></Button>}>
      <RunTable runs={data?.recent || []} open={open} />
    </Panel>
  </>
}

export function HistoryPage({ open }: { open: (id: string) => void }) {
  const { data, error } = useLoad<Run[]>('/runs')
  const [search, setSearch] = useState('')
  const [mode, setMode] = useState('')
  const [project, setProject] = useState('')
  const [outcome, setOutcome] = useState('')
  const [model, setModel] = useState('')
  const runs = (data || []).filter(run => (!mode || run.mode === mode) &&
    (!project || run.project === project) && (!outcome || run.result.outcome === outcome) &&
    (!model || [run.config.antigravity_model, run.config.codex_model, ...(run.models || [])].includes(model)) &&
    [run.assignment, run.project, run.result.outcome, run.id].some(value => value?.toLowerCase().includes(search.toLowerCase())))
  const options = (items: (string | null | undefined)[]) => [...new Set(items.filter((item): item is string => Boolean(item)))].sort()
  return <>
    <PageTop title="History" text="Inspect recorded assignments, agent responses, verification, and changes." />
    <ErrorText>{error}</ErrorText>
    <Panel title="Runs" action={<span className="panel-note">{runs.length} shown</span>}>
      <div className="table-filters">
        <label><Search size={16} /><input aria-label="Search runs" placeholder="Search assignments or projects" value={search}
          onChange={e => setSearch(e.target.value)} /></label>
        <select aria-label="Filter by mode" value={mode} onChange={e => setMode(e.target.value)}>
          <option value="">All modes</option><option value="discuss">DISCUSS</option><option value="develop">DEVELOP</option>
          <option value="audit">AUDIT</option><option value="assisted">ASSISTED</option><option value="collaborate">COLLABORATE</option><option value="autonomous">AUTONOMOUS</option>
        </select>
        <select aria-label="Filter by project" value={project} onChange={e => setProject(e.target.value)}>
          <option value="">All projects</option>{options((data || []).map(run => run.project)).map(value => <option key={value}>{value}</option>)}</select>
        <select aria-label="Filter by outcome" value={outcome} onChange={e => setOutcome(e.target.value)}>
          <option value="">All outcomes</option>{options((data || []).map(run => run.result.outcome)).map(value =>
            <option key={value} value={value}>{human(value)}</option>)}</select>
        <select aria-label="Filter by model" value={model} onChange={e => setModel(e.target.value)}>
          <option value="">All models</option>{options((data || []).flatMap(run => [
            run.config.antigravity_model, run.config.codex_model, ...(run.models || []),
          ])).map(value => <option key={value}>{value}</option>)}</select>
      </div>
      <RunTable runs={runs} open={open} />
    </Panel>
  </>
}

const labels: Record<string, string> = {
  run_started: 'Run started', project_selected: 'Project selected', worktree_created: 'Worktree created',
  agent_started: 'Agent started', agent_finished: 'Agent finished', verification_started: 'Verification started',
  verification_finished: 'Verification finished', review_validated: 'Review schema validated',
  review_rejected: 'Review rejected', run_finished: 'Run finished',
  plan_validated: 'Plan validated', task_state: 'Task state updated', assessment_validated: 'Assessment schema validated',
  plan_rejected: 'Manager plan rejected', plan_repair_authorized: 'Manager plan repair authorized',
  session_resumed: 'Session resumed by owner',
  worker_interrupted: 'Worker interrupted',
}

function Timeline({ events }: { events: RecordedEvent[] }) {
  return events.length ? <ol className="timeline">{events.map((event, index) => {
    const agent = event.agent && agents[event.agent]
    const fields = [
      agent, event.cycle && 'Cycle ' + event.cycle, event.command && 'Command ' + event.command,
      event.remaining_invocations != null && event.remaining_invocations + ' calls remaining',
      event.exit_code != null && 'Exit ' + event.exit_code,
      event.duration_seconds != null && event.duration_seconds + ' s',
      event.verdict && human(event.verdict),
    ].filter(Boolean)
    return <li key={index}>
      <span className={'timeline-mark ' + (event.agent || 'controller')} />
      <div><strong>{labels[event.event] || human(event.event)}</strong>
        <p>{fields.join(' · ') || (event.outcome && human(event.outcome)) || 'Controller event'}</p>
        {event.error && <p className="warning-text">{event.error.message}</p>}
        {event.usage && <p className="mono">Input {count(event.usage.input_tokens)} · Output {count(event.usage.output_tokens)}</p>}
      </div><time dateTime={event.time}>{displayTime(event.time)}</time>
    </li>
  })}</ol> : <Blank>No events recorded yet.</Blank>
}

type Finding = { severity: string; blocking: boolean; blocking_basis?: string; description: string; recommended_correction: string }
type Review = { verdict: string; summary: string; findings: Finding[] }
type Verification = { argv: string[]; cwd: string; exit_code: number | null; duration_seconds: number; stdout: string; stderr: string; error?: { message: string } }
type AgentRecord = { text?: string | null; error?: { kind?: string; message: string }; exit_code?: number | null; duration_seconds?: number; usage?: Counts;
  diagnostics?: { cwd?: string; argv?: string[]; stdout?: string; stderr?: string; truncated?: boolean
    protocol?: { expected: string; received: string } } }
type Change = { path: string; kinds: string[]; allowed: boolean }

function Artifact({ id, name }: { id: string; name: string }) {
  const { data, error } = useLoad<unknown>('/runs/' + id + '/artifacts/' + name)
  const [diffView, setDiffView] = useState<'unified' | 'split'>('unified')
  if (error) return <ErrorText>{error}</ErrorText>
  if (data === undefined) return <Blank>Loading artifact…</Blank>
  if (name.endsWith('.patch')) {
    const diff = data as { text: string; truncated: boolean }
    return <div>
      <div className="diff-toolbar"><span>Recorded, scoped diff. Private content may be redacted.{diff.truncated && ' Preview truncated.'}</span>
        <div className="tabs"><button type="button" aria-pressed={diffView === 'unified'} onClick={() => setDiffView('unified')}>Unified</button>
          <button type="button" aria-pressed={diffView === 'split'} onClick={() => setDiffView('split')}>Side by side</button></div></div>
      {diff.text && diffView === 'split' && <div className="split-diff">{splitDiff(diff.text).map((row, i) =>
        row.header ? <div className="diff-hunk split-header mono" key={i}>{row.header}</div>
        : <div className="split-row" key={i}><code className={row.changed && row.old ? 'diff-remove' : ''}>
          <span>{row.old?.number}</span>{row.old?.text}</code><code className={row.changed && row.next ? 'diff-add' : ''}>
          <span>{row.next?.number}</span>{row.next?.text}</code></div>)}</div>}
      {diff.text && diffView === 'unified' && <pre className="diff-view">{diff.text.split('\n').map((line, i) =>
        <span key={i} className={line.startsWith('+') && !line.startsWith('+++') ? 'diff-add'
          : line.startsWith('-') && !line.startsWith('---') ? 'diff-remove' : line.startsWith('@@') ? 'diff-hunk' : ''}>{line || ' '}{'\n'}</span>)}</pre>
        }{!diff.text && <Blank>No changes in this snapshot.</Blank>}
    </div>
  }
  if (name.startsWith('changes-')) {
    const changes = data as Change[]
    return changes.length ? <ul className="change-list">{changes.map(change =>
      <li key={change.path}><Code2 size={15} /><code>{change.path}</code><span>{change.kinds.join(', ')}</span>
        <Badge state={change.allowed ? 'in scope' : 'blocked'} /></li>)}</ul> : <Blank>No changed files.</Blank>
  }
  if (name.startsWith('review-')) {
    const review = data as Review
    return <div className="artifact-body stack"><div><Badge state={review.verdict} /><p className="agent-copy">{review.summary}</p>
      <p className="muted">Cycle {name.match(/([12])\.json$/)?.[1] || '—'} · {name}</p></div>
      {review.findings.map((finding, i) => <details className="finding" key={i}>
        <summary><strong>{finding.severity}</strong> · {finding.description}<Badge state={finding.blocking ? 'blocked' : 'non-blocking'} /></summary>
        {finding.blocking_basis && <p>Review basis · {finding.blocking_basis}</p>}
        <p className="muted">Recommended correction · {finding.recommended_correction}</p>
      </details>)}
      {!review.findings.length && <p className="muted">No findings recorded.</p>}</div>
  }
  if (name.startsWith('verification-')) {
    return <div className="artifact-body stack">{(data as Verification[]).map((record, i) =>
      <article className="finding" key={i}><div><strong>Command {i + 1}</strong>
        <Badge state={record.exit_code === 0 && !record.error ? 'passed' : 'error'} /></div>
        <p className="mono">{record.argv.join(' ')}</p><p className="muted">Directory {record.cwd} · Exit {record.exit_code ?? 'unknown'} · {record.duration_seconds} s</p>
        {record.error && <ErrorText>{record.error.message}</ErrorText>}
        {record.stdout && <pre className="log-block">{record.stdout}</pre>}
        {record.stderr && <pre className="log-block">{record.stderr}</pre>}
      </article>)}</div>
  }
  const agent = data as AgentRecord
  return <div className="artifact-body stack">
    <p className="muted">{agent.error?.kind === 'invalid_team_message' ? 'Response rejected by the discussion protocol'
      : agent.error ? 'Invocation failed' : 'Agent response'} · Exit code {agent.exit_code ?? 'unknown'} · {agent.duration_seconds ?? 'Unknown'} s</p>
    {agent.error && <ErrorText>{agent.error.message}</ErrorText>}
    {!agent.error && agent.text ? <p className="agent-copy">{agent.text}</p> : <p className="muted">No final response recorded.</p>}
    {agent.text && agent.error?.kind === 'invalid_team_message' && <details><summary>Rejected control response</summary>
      <pre className="log-block">{agent.text}</pre></details>}
    <TokenList usage={agent.usage} />
    {agent.diagnostics?.protocol && <details><summary>Discussion protocol diagnostics</summary>
      <p>Expected controls and controller snapshot</p><pre className="log-block">{agent.diagnostics.protocol.expected}</pre>
      <p>Received controls</p><pre className="log-block">{agent.diagnostics.protocol.received}</pre>
    </details>}
    {agent.diagnostics?.argv && <details>
      <summary>Sanitized CLI diagnostics</summary>
      <p>Working directory</p><pre className="log-block">{agent.diagnostics.cwd}</pre>
      <p>Command arguments</p><pre className="log-block">{JSON.stringify(agent.diagnostics.argv, null, 2)}</pre>
      <p>Standard output{agent.diagnostics.truncated ? ' or error output was truncated' : ''}</p>
      <pre className="log-block">{agent.diagnostics.stdout || '(empty)'}</pre>
      <p>Standard error</p><pre className="log-block">{agent.diagnostics.stderr || '(empty)'}</pre>
    </details>}
  </div>
}

function ArtifactGroup({ id, title, files }: { id: string; title: string; files: string[] }) {
  const [selected, setSelected] = useState('')
  const name = files.includes(selected) ? selected : files.at(-1)
  return <Panel title={title} action={name ? <select aria-label={title + ' snapshot'} value={name} onChange={e => setSelected(e.target.value)}>
    {files.map(file => <option key={file} value={file}>{file}</option>)}
  </select> : undefined}>{name ? <Artifact id={id} name={name} /> : <Blank>No {title.toLowerCase()} recorded.</Blank>}</Panel>
}

function AcceptanceCommands({ acceptance }: { acceptance?: Detail['acceptance'] }) {
  const [copyState, setCopyState] = useState('')
  if (!acceptance?.inspect?.length) return <Panel title="Manual acceptance"><Blank>No development worktree recorded.</Blank></Panel>
  const command = (argv: string[]) => '& ' + argv.map(arg => "'" + arg.replaceAll("'", "''") + "'").join(' ')
  const scripts = [
    ...acceptance.inspect, acceptance.commit_after_manual_staging, acceptance.apply_after_manual_confirmation,
  ].filter((entry): entry is string[] => Boolean(entry)).map(command)
  return <Panel title="Manual acceptance" action={<Button onClick={() => void navigator.clipboard.writeText(scripts.join('\r\n'))
    .then(() => setCopyState('Copied')).catch(() => setCopyState('Select and copy the commands below.'))}>
    {copyState === 'Copied' ? <Check size={14} /> : <Copy size={14} />} Copy commands</Button>}>
    <div className="panel-body stack"><ol className="manual-steps">{acceptance.manual_steps?.map(step => <li key={step}>{step}</li>)}</ol>
      <pre className="log-block">{scripts.join('\n')}</pre><span role="status" className="muted">{copyState}</span></div>
  </Panel>
}

const participants = { owner: 'Owner', manager: 'Manager', antigravity: 'Antigravity', codex: 'Codex', controller: 'Controller' }

function inline(text: string) {
  return safeInline(text).map((part, key) => part.kind === 'code' ? <code key={key}>{part.value}</code>
    : part.kind === 'strong' ? <strong key={key}>{part.value}</strong> : <span key={key}>{part.value}</span>)
}

function CodeMessage({ value, language }: { value: string; language: string }) {
  const [status, setStatus] = useState('')
  return <figure className="chat-code"><figcaption><span>{language || 'Code'}</span>
    <Button tone="quiet" onClick={() => void navigator.clipboard.writeText(value)
      .then(() => setStatus('Copied')).catch(() => setStatus('Copy failed'))}><Copy size={13} /> {status || 'Copy'}</Button>
  </figcaption><pre><code>{value}</code></pre></figure>
}

export function SafeMessage({ text }: { text: string }) {
  return <div className="agent-copy">{markdownBlocks(text).map((block, key) => {
    if (block.kind === 'code') return <CodeMessage key={key} {...block} />
    if (block.kind === 'list') {
      const Tag = block.ordered ? 'ol' : 'ul'
      return <Tag key={key}>{block.items.map((item, index) => <li key={index}>{inline(item)}</li>)}</Tag>
    }
    const Tag = block.kind === 'heading' ? 'h3' : block.kind === 'quote' ? 'blockquote' : 'p'
    return <Tag key={key}>{inline(block.value)}</Tag>
  })}</div>
}

function messageContent(message: Message): { text?: string | null; findings?: Finding[] } {
  if (message.error && message.participant !== 'controller') return {}
  const plain = { text: message.text }
  if (!message.text || message.participant === 'owner' || message.participant === 'controller') return plain
  try {
    const data = JSON.parse(message.text)
    if (typeof data?.summary === 'string' && ['intent', 'verdict', 'disposition'].some(field => field in data)) {
      const findings = Array.isArray(data.findings) ? data.findings.filter((finding: Partial<Finding> | null) =>
        finding && typeof finding.description === 'string' && typeof finding.blocking === 'boolean') : undefined
      return { text: data.summary, findings }
    }
  } catch { /* Prose responses are rendered directly. */ }
  return plain
}

function Conversation({ messages, running, embedded }: { messages: Message[]; running?: RecordedEvent; embedded?: boolean }) {
  const content = <>
    {messages.length === 0 && !running && <Blank>No conversation recorded yet.</Blank>}
    <ol className="conversation-list">{messages.map(message => {
      const controller = message.participant === 'controller'
      const label = labels[message.event || ''] || human(message.event)
      const { text, findings } = messageContent(message)
      const note = [message.task, message.status, message.outcome && human(message.outcome),
        message.event === 'verification_finished' ? message.exit_code === 0 ? 'Passed' : 'Failed' : null,
        message.verdict && human(message.verdict),
        message.cycle ? 'Cycle ' + message.cycle : null, message.duration_seconds != null ? message.duration_seconds + ' s' : null]
        .filter(Boolean).join(' · ')
      return <li key={message.id} className={'conversation-item participant-' + message.participant}>
        <header><strong>{participants[message.participant]}{message.error?.kind === 'invalid_team_message' ? ' response rejected'
          : message.error && !controller ? ' invocation failed' : ''}</strong>{message.model && <code>{message.model}</code>}
          {message.role && message.role !== 'manager' && <span>{message.role}</span>}<time>{displayTime(message.time)}</time></header>
        {controller && <p>{label}</p>}{note && <p className="muted">{note}</p>}
        {text && !message.error && <SafeMessage text={text} />}
        {findings?.length ? <ul className="criteria-list">{findings.map((finding, index) =>
          <li key={index}><strong>{finding.blocking ? 'Blocking' : 'Advisory'}</strong> · {finding.description}</li>)}</ul> : null}
        {message.error && <p className="warning-text">{message.error.message}</p>}
        {message.unvalidated_text && <details><summary>Unvalidated engineering response</summary>
          <SafeMessage text={message.unvalidated_text} /></details>}
        {message.usage && <details><summary>Provider-reported tokens</summary><TokenList usage={message.usage} /></details>}
        {message.reported_session_usage && <details><summary>Provider reading for resumed conversation</summary>
          <TokenList usage={message.reported_session_usage} /></details>}
        {message.prompt_bytes != null && !embedded && <small>AgentBridge prompt · {count(message.prompt_bytes)} bytes</small>}
      </li>
    })}
    {running && <li className="conversation-item participant-controller"><strong>{running.role === 'manager' ? 'Manager'
      : running.agent ? agents[running.agent] : 'Controller'}</strong><p className="muted">Running{running.task ? ' · ' + running.task : ''}…</p></li>}
    </ol>
  </>
  return embedded ? content : <Panel title="Conversation" action={<Clock3 size={16} />}>{content}</Panel>
}

function SessionPlan({ detail, authorize, submitting }: { detail: Detail; authorize: (task: string) => void; submitting: boolean }) {
  const session = detail.session
  if (!session) return <Panel title="Session plan"><Blank>Waiting for the session to initialize.</Blank></Panel>
  const pending = Object.values(session.tasks).filter(task => task.status === 'pending').length
  const rejected = detail.mode === 'assisted' && !session.plan && detail.result.error
    ? detail.conversation?.filter(message => message.participant === 'manager' && message.text).at(-1) : undefined
  const next = session.plan?.tasks.find(task => session.tasks[task.id]?.status === 'pending' &&
    task.dependencies.every(id => session.tasks[id]?.status === 'completed'))
  const canAuthorize = detail.mode === 'assisted' && Boolean(session.checkpoint) && !isActive(detail.state) &&
    !detail.state?.dry_run && !session.assessment && !Object.values(session.tasks).some(task => task.status === 'running')
  return <div className="stack">
    <Panel title="Objective and plan" action={<Badge state={session.outcome ? outcomeLabel(detail.mode, session.outcome) : 'running'} />}>
      <div className="panel-body stack">
        <SafeMessage text={session.objective} />
        <ul className="criteria-list">{Object.entries(session.criteria).map(([id, item]) => <li key={id}><code>{id}</code> {item}</li>)}</ul>
        <p className="muted">{session.plan ? 'Manager plan · ' + session.plan.summary : 'No AI-generated plan has been recorded.'}</p>
        <p>{Object.values(session.tasks).filter(task => task.status === 'completed').length} completed ·
          {' '}{Object.values(session.tasks).filter(task => task.status === 'pending').length} pending ·
          {' '}{session.calls.length} calls used · {session.remaining_invocations} remaining</p>
        {detail.result.outcome === 'objective_completed' && <Badge state="awaiting owner acceptance" />}
        {(detail.result.worktree || detail.project_details?.worktree) && <p className="mono">
          {detail.result.worktree || detail.project_details?.worktree}<br />{detail.result.branch || detail.project_details?.branch}
        </p>}
      </div>
    </Panel>
    {rejected && <Panel title="Rejected Manager response"><div className="panel-body stack">
      <ErrorText>{detail.result.error?.message}</ErrorText>
      {session.calls.length === 1 && session.remaining_invocations < 4 &&
        <p>Repair requires one call plus three reserved for implementation, review, and final assessment.</p>}
      <pre className="diff-view">{rejected.text}</pre>
    </div></Panel>}
    <div className="overview-grid">{(['antigravity', 'codex'] as const).map(provider => {
      const calls = session.calls.filter(call => call.provider === provider)
      const usage = Object.fromEntries(Object.keys(counters).map(key => {
        const field = key as keyof Counts
        const known = calls.map(call => call.usage?.[field])
        return [key, known.length && known.every(value => value != null) ? known.reduce<number>((sum, value) => sum + (value ?? 0), 0) : null]
      }))
      return <Panel key={provider} title={agents[provider] + ' usage'} action={<span className="panel-note">{calls.length} calls</span>}>
        <TokenList usage={usage} />
      </Panel>
    })}</div>
    {session.plan?.tasks.map(task => {
      const executed = session.tasks[task.id]
      return <Panel key={task.id} title={task.id + ' · ' + task.title} action={<Badge state={executed?.status} />}>
        <div className="panel-body stack"><SafeMessage text={task.description} />
          <p className="muted">Depends on {task.dependencies.join(', ') || 'none'} · Criteria {task.criteria.join(', ')}</p>
          {detail.mode === 'assisted' && <p>Authorized paths · <code>{task.paths.join(', ')}</code></p>}
          <p>Manager recommendation · {task.model} · {task.effort} · {task.profile}</p>
          <p>Enforced review · {task.effective_profile}</p>
          <p className="muted">{task.review_profile_reason || 'Profile retained from the saved plan.'}</p>
          {executed?.reason && <p className="warning-text">{outcomeLabel(detail.mode, executed.reason)}</p>}
          {executed?.checkpoint && <p className="mono">Checkpoint {executed.checkpoint}</p>}
          {canAuthorize && next?.id === task.id && <>
            <p>Runs this task with its allowed review cycles. The last task includes the final Manager assessment.</p>
            <Button tone="primary" disabled={submitting || session.remaining_invocations < 2 * pending + 1}
              onClick={() => authorize(task.id)}>Authorize this task</Button>
          </>}
        </div>
      </Panel>
    })}
    {session.assessment && <Panel title="Manager final assessment"><div className="panel-body stack">
      <Badge state={session.assessment.verdict} /><SafeMessage text={session.assessment.summary} />
      {session.assessment.blockers.map(item => <p className="warning-text" key={item}>{item}</p>)}
      {session.assessment.recommendations.map(item => <p className="muted" key={item}>Recommendation · {item}</p>)}
    </div></Panel>}
  </div>
}

export function RunPage({ id, live, back, reuse, embedded }: {
  id: string; live: boolean; back: () => void; reuse: (detail: Detail) => void
  embedded?: { project: string | null }
}) {
  const [detail, setDetail] = useState<Detail>()
  const [error, setError] = useState('')
  const [tab, setTab] = useState('conversation')
  const [cancelling, setCancelling] = useState(false)
  const [authorizing, setAuthorizing] = useState(false)
  const [ownerInstruction, setOwnerInstruction] = useState('')
  const [newCeiling, setNewCeiling] = useState('')
  const [teamGoal, setTeamGoal] = useState<TeamGoal | ''>('')
  const [revision, setRevision] = useState(0)
  const [showTechnical, setShowTechnical] = useState(false)
  const submitting = useRef(false)
  const [clock, setClock] = useState(Date.now())
  useEffect(() => {
    if (!isActive(detail?.state)) return
    const timer = window.setInterval(() => setClock(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [detail?.state?.status])
  useEffect(() => {
    let alive = true
    let feed: EventSource | undefined
    setDetail(undefined); setTab('conversation'); setError('')
    let cursor = 0
    let requested = 0, applied = 0
    const path = '/runs/' + id
    const refresh = async () => {
      const sequence = ++requested
      try {
        const value = await api<Detail>(path)
        if (alive && sequence >= applied) { applied = sequence; setDetail(value); setError('') }
        return value
      } catch (reason) { if (alive && sequence >= applied) setError((reason as Error).message) }
    }
    void refresh().then(value => {
      if (alive && value?.mode === 'assisted' && value.session && !isActive(value.state)) setTab('plan')
      if (!alive || !value || (!live && !isActive(value.state)) || (value.state && !isActive(value.state)) || (!value.state && value.result.outcome)) return
      feed = new EventSource('/api' + path + '/events')
      feed.addEventListener('record', (event: MessageEvent) => {
        const next = acceptEvent(cursor, event.lastEventId)
        if (next > cursor) { cursor = next; void refresh() }
      })
      feed.addEventListener('done', () => {
        feed?.close()
        void refresh().then(final => { if (alive && final?.mode === 'assisted') setTab('plan') })
      })
      feed.onerror = () => { void refresh() }
    })
    return () => { alive = false; feed?.close() }
  }, [id, live, revision])
  if (!detail) return <>
    {!embedded && <PageTop title={live ? 'Live execution' : 'Run details'} text="Read recorded run activity." />}
    {error ? <ErrorText>{error}</ErrorText> : <Blank>Loading run…</Blank>}
  </>
  const active = isActive(detail.state)
  const last = [...detail.events].reverse().find(event => event.agent)
  const files = (prefix: string) => detail.artifacts.filter(name => name.startsWith(prefix))
  const agentRecords = detail.artifacts.filter(name => /^\d{2,}-(antigravity|codex)\.json$/.test(name))
  const usage = detail.result.usage
  const outcome = outcomeLabel(detail.mode, detail.result.error?.kind || detail.result.outcome || detail.state?.status)
  const running = active && last?.event === 'agent_started' ? last : undefined
  const collaboration = detail.session?.collaboration
  const team = detail.team
  const offer = detail.collaboration_offer
  const calls = detail.session?.calls.length ?? 0
  const requiresInstruction = ['stalled', 'awaiting_clarification', 'collaboration_blocked'].includes(detail.result.outcome || '')
  const turnNames: Record<string, string> = { implement: 'Antigravity implementation', review: 'Codex independent review',
    diagnose: 'Codex verification diagnosis', discuss_codex: 'Codex discussion', discuss_antigravity: 'Antigravity discussion' }
  const elapsed = detail.started && (active || detail.ended)
    ? Math.max(0, Math.round(((active ? clock : Date.parse(detail.ended!)) - Date.parse(detail.started)) / 1000)) : null
  const cancel = async () => {
    setCancelling(true)
    try {
      const state = await api<Detail['state']>('/runs/' + id + '/cancel', 'POST')
      setDetail(old => old ? { ...old, state } : old)
    } catch (reason) { setError((reason as Error).message) }
    finally { setCancelling(false) }
  }
  const reload = () => {
    if (embedded) setRevision(value => value + 1)
    else { window.location.hash = 'live/' + id; window.location.reload() }
  }
  const authorize = async (task?: string, continuation?: NonNullable<Detail['continuation']>) => {
    if (submitting.current) return
    submitting.current = true
    setAuthorizing(true); setError('')
    try {
      const endpoint = continuation ? '/tasks/continue' : task ? '/tasks/authorize' : '/plan/repair'
      await api('/runs/' + id + endpoint, 'POST', { task, ...continuation, authorized: true })
      reload()
    } catch (reason) { setError((reason as Error).message) }
    finally { submitting.current = false; setAuthorizing(false) }
  }
  const authorizeCollaboration = async (turn: string, ordinal: number) => {
    if (submitting.current) return
    submitting.current = true
    setAuthorizing(true); setError('')
    try {
      await api('/runs/' + id + '/collaboration/authorize', 'POST', { turn, ordinal, authorized: true,
        instruction: turn === 'stop' ? null : ownerInstruction.trim() || null,
        invocation_ceiling: turn !== 'stop' && newCeiling ? Number(newCeiling) : null })
      setOwnerInstruction('')
      setNewCeiling('')
      reload()
    } catch (reason) { setError((reason as Error).message) }
    finally { submitting.current = false; setAuthorizing(false) }
  }
  const authorizeTeam = async (action: 'continue' | 'pause' | 'stop') => {
    if (!team || submitting.current) return
    submitting.current = true
    setAuthorizing(true); setError('')
    try {
      await api('/runs/' + id + '/team/authorize', 'POST', {
        action, revision: team.revision, authorized: action === 'continue',
        instruction: action === 'continue' ? ownerInstruction.trim() || null : null,
        goal: action === 'continue' ? teamGoal || null : null,
        invocation_ceiling: action === 'continue' && newCeiling ? Number(newCeiling) : null,
      })
      setOwnerInstruction(''); setNewCeiling(''); setTeamGoal('')
      setRevision(value => value + 1)
    } catch (reason) { setError((reason as Error).message) }
    finally { submitting.current = false; setAuthorizing(false) }
  }
  const teamRemaining = team?.invocation_ceiling == null ? null : team.invocation_ceiling - team.invocations
  const teamPanel = team && <Panel title={team.conclusion ? 'Discussion conclusion' : 'Team discussion'}>
    <div className="panel-body stack">
      {!active && (detail.state?.status === 'interrupted'
        ? <p>The worker was interrupted. Any uncertain call stays recorded.</p> : team.reason && <p>{team.reason}</p>)}
      {team.conclusion && <SafeMessage text={team.conclusion.summary} />}
      <p>{team.invocations} provider {team.invocations === 1 ? 'call' : 'calls'}
        {teamRemaining !== null ? ` · ${teamRemaining} remaining` : ' · No total ceiling'}</p>
      {!!team.differences.length && <div><strong>Material differences</strong><ul className="criteria-list">
        {team.differences.map(issue => <li key={issue}>{issue}</li>)}</ul></div>}
      {!!team.open_questions.length && <div><strong>Open questions</strong><ul className="criteria-list">
        {team.open_questions.map(issue => <li key={issue}>{issue}</li>)}</ul></div>}
      {!team.conclusion && team.proposal && <details><summary>{team.proposal.superseded ? 'Previous proposal' : 'Current proposal'}
        {team.agreements.length ? ' · ' + team.agreements.map(agent => agents[agent]).join(' and ') + ' support' : ''}</summary>
        <SafeMessage text={team.proposal.summary} /></details>}
      {detail.can_team_step && <>
        <p><strong>Next partner · {agents[team.next_speaker]}</strong> · One discussion call</p>
        <Field label={team.needs_input ? 'Owner direction required' : 'Clarify or resolve a design choice'}>
          <textarea value={ownerInstruction} onChange={e => setOwnerInstruction(e.target.value)} maxLength={2000} rows={2} />
        </Field>
        <details><summary>Adjust goal or allowance</summary><div className="form-grid">
          <Field label="Discussion goal" hint="Add an owner direction to change the goal.">
            <select value={teamGoal} onChange={e => setTeamGoal(e.target.value as TeamGoal | '')}>
              <option value="">Keep current goal</option><option value="consensus">Reach a shared conclusion</option>
              <option value="deliverable">Provide the requested deliverable</option>
            </select>
          </Field>
          <Field label="New total allowance"><input type="number" min={team.invocations + 1} max={1000000}
            placeholder={String(team.invocation_ceiling ?? 'No ceiling')} value={newCeiling} onChange={e => setNewCeiling(e.target.value)} /></Field>
        </div></details>
        <div className="run-actions">
          <Button tone="primary" disabled={authorizing || ((team.needs_input || teamGoal) && !ownerInstruction.trim()) ||
            (newCeiling ? !Number.isInteger(Number(newCeiling)) || Number(newCeiling) <= team.invocations || Number(newCeiling) > 1000000
              : teamRemaining === 0)}
            onClick={() => void authorizeTeam('continue')}>Authorize {agents[team.next_speaker]}</Button>
          {team.outcome !== 'discussion_paused' && <Button disabled={authorizing} onClick={() => void authorizeTeam('pause')}>Pause discussion</Button>}
          <Button disabled={authorizing} onClick={() => void authorizeTeam('stop')}>Stop discussion</Button>
        </div>
      </>}
    </div>
  </Panel>
  const remaining = collaboration?.invocation_ceiling === null ? 'No ceiling' : detail.session?.remaining_invocations
    ?? detail.result.remaining_invocations ?? [...detail.events].reverse().find(event => event.remaining_invocations !== undefined)?.remaining_invocations
  const cancelButton = <Button tone="danger" disabled={cancelling || detail.state?.status === 'cancelling'} onClick={() => void cancel()}>
    <CircleStop size={16} /> {detail.state?.status === 'cancelling' ? 'Cancelling' : team ? 'Cancel discussion' : 'Cancel execution'}</Button>
  const actions = <div className="run-actions">
    {!embedded && detail.assignment && <Button onClick={() => reuse(detail)}>Reuse assignment</Button>}
    {detail.can_repair_plan && <Button disabled={authorizing} onClick={() => {
      if (window.confirm('Authorize one additional Codex Manager call to repair this plan?')) void authorize()
    }}>Repair Manager plan</Button>}
    {detail.continuation && <Button disabled={authorizing} onClick={() => {
      const offer = detail.continuation!
      if (window.confirm(`Authorize cycle ${offer.cycle} for ${offer.task} with ${offer.extra_invocations} additional calls ` +
        `(total allowance ${offer.invocation_limit})? The recorded review and file scope will be reused.`)) void authorize(undefined, offer)
    }}>Continue revision · {detail.continuation.extra_invocations} additional calls</Button>}
    {detail.mode === 'autonomous' && detail.session?.checkpoint && ['cancelled', 'interrupted'].includes(detail.state?.status || '') &&
      <Button onClick={() => {
        if (window.confirm('Authorize remaining work under the original policy? Prior invocations still count.'))
          void api('/runs/' + id + '/resume', 'POST', { authorized: true }).then(reload)
            .catch(reason => setError(reason.message))
      }}>Resume authorized session</Button>}
  </div>
  const collaborationEvidence = collaboration && <Panel title={offer ? 'Next turn requires authorization' : 'Collaboration evidence'}>
    <div className="panel-body stack">
      {collaboration.reason && <p>{collaboration.reason}</p>}
      {offer && <p><strong>{turnNames[offer.turn] || offer.turn}</strong> · {embedded?.project || detail.project}
        {remaining != null && <> · {typeof remaining === 'number' ? remaining + ' calls remaining' : remaining}</>}</p>}
      {offer && <p className="muted">Uses the recorded project scope and the desktop account. The CLI can have access outside the worktree. Git checks limit accepted changes.</p>}
      <p>{collaboration.review_profile} review · {collaboration.review_profile_reason}</p>
      <ul>{Object.entries(detail.session!.criteria).map(([key, value]) => <li key={key}><code>{key}</code> {value}</li>)}</ul>
      {!!collaboration.changed_paths.length && <p>Changed files · {collaboration.changed_paths.join(', ')}</p>}
      {collaboration.verification && <p>Verification · {collaboration.verification.passed ? 'Passed' : 'Failed'}</p>}
      {collaboration.review && <>
        <p>{collaboration.review.summary}</p>
        {collaboration.review.findings.map((finding, index) => <p key={index}>
          {finding.blocking ? 'Blocking' : 'Advisory'} · {finding.description}</p>)}
      </>}
      {collaboration.completion && <p>Approved checkpoint · <code>{collaboration.completion.checkpoint}</code></p>}
      {offer && <>
        <Field label={requiresInstruction ? 'Direction required to continue' : 'Additional instructions'}>
          <textarea value={ownerInstruction} onChange={e => setOwnerInstruction(e.target.value)} maxLength={2000} rows={3} />
        </Field>
        {collaboration.invocation_ceiling !== null && <Field label="Increase total ceiling (optional)">
          <input type="number" min={collaboration.invocation_ceiling + 1} max={1000000} value={newCeiling}
            onChange={e => setNewCeiling(e.target.value)} />
        </Field>}
        <Button tone="primary" disabled={authorizing || (requiresInstruction && !ownerInstruction.trim()) ||
          (collaboration.invocation_ceiling !== null && offer.ordinal > collaboration.invocation_ceiling && !newCeiling)}
          onClick={() => { if (window.confirm('Authorize one provider call under the recorded scope' +
            (newCeiling ? ` and increase the total invocation ceiling to ${newCeiling}` : '') + '?'))
            void authorizeCollaboration(offer.turn, offer.ordinal) }}>
          Authorize {turnNames[offer.turn] || offer.turn}</Button>
      </>}
      {!active && collaboration.anchor && !['stopped', 'objective_completed'].includes(detail.result.outcome || '') &&
        <Button disabled={authorizing} onClick={() => void authorizeCollaboration('stop', calls + 1)}>Stop collaboration</Button>}
    </div></Panel>
  if (embedded) {
    const lastEvent = detail.events.at(-1)
    const reviewing = running?.role === 'reviewer' || running?.agent === 'codex' && ['develop', 'audit'].includes(detail.mode)
    const implementing = ['implement', 'engineer'].includes(running?.role || '') ||
      (running?.agent === 'antigravity' && detail.mode === 'develop')
    const phase = active && team && detail.state?.status === 'running' ? (running ? 'Discussing' : 'Awaiting partner')
      : detail.state?.status === 'running'
      ? lastEvent?.event === 'verification_started' ? 'Verifying'
        : reviewing ? 'Reviewing' : implementing ? 'Implementing'
          : running?.role === 'manager' ? 'Planning' : running ? 'Discussing' : 'Running'
      : active ? detail.state?.status : offer ? 'Awaiting authorization' : outcome
    return <section className="thread-run">
      <div className="thread-run-status"><Badge state={phase} />{active && cancelButton}</div>
      <ErrorText>{error || detail.result.error?.message || detail.state?.message}</ErrorText>
      <Conversation embedded messages={(detail.conversation || []).filter(message => message.id !== 'owner'
        && (message.participant !== 'controller' || ['verification_started', 'verification_finished', 'review_validated',
          'collaboration_paused', 'collaboration_completed', 'task_checkpoint'].includes(message.event || '')))}
        running={running} />
      {actions}
      {collaborationEvidence}
      {teamPanel}
      {detail.mode === 'assisted' && detail.session && <details open={!active}><summary>Manager plan and task authorization</summary>
        <p className="muted">{embedded.project} · {remaining ?? 'Unknown'} calls remaining. The registered worktree scope applies.
          Desktop-account tools can access files outside that scope.</p>
        <SessionPlan detail={detail} authorize={task => void authorize(task)} submitting={authorizing} /></details>}
      <details className="technical-link" onToggle={event => setShowTechnical(event.currentTarget.open)}><summary>Technical details</summary>
        {showTechnical && agentRecords.length > 0 && <ArtifactGroup id={id} title="Provider invocations" files={agentRecords} />}
        <a href={'#live/' + id}>Open activity, raw responses and execution evidence</a>
      </details>
    </section>
  }
  return <>
    <Button tone="quiet" onClick={back}><ArrowLeft size={15} /> Back to history</Button>
    <PageTop title={live ? 'Live execution' : 'Run details'} text={detail.assignment || id}
      action={active ? <Button tone="danger" disabled={cancelling || detail.state?.status === 'cancelling'} onClick={() => void cancel()}>
        <CircleStop size={16} /> {detail.state?.status === 'cancelling' ? 'Cancelling' : 'Cancel execution'}</Button> : <Badge state={outcome} />} />
    <ErrorText>{error || detail.result.error?.message || detail.state?.message}</ErrorText>
    {actions}
    <div className="run-stats">
      <div><span>Mode and project</span><strong>{detail.mode.toUpperCase()}</strong><small>{detail.project || 'AgentBridge'}</small></div>
      <div><span>{active ? 'Current agent' : collaboration ? 'Provider calls' : detail.session ? 'Recorded tasks' : 'Review cycles'}</span>
        <strong>{running?.role === 'manager' ? 'Manager' : running?.agent ? agents[running.agent]
          : collaboration ? calls : detail.session ? Object.keys(detail.session.tasks).length : detail.cycles ?? '—'}</strong>
        <small>{active ? [last?.task, last?.cycle && 'Cycle ' + last.cycle].filter(Boolean).join(' · ') || 'Waiting'
          : detail.config.review_profile || 'Profile not recorded'}</small></div>
      <div><span>Invocation allowance</span><strong>{collaboration?.invocation_ceiling === null ? 'No ceiling' : detail.session?.remaining_invocations ?? detail.result.remaining_invocations
        ?? [...detail.events].reverse().find(event => event.remaining_invocations !== undefined)?.remaining_invocations
        ?? detail.config.invocation_limit ?? '—'}</strong><small>calls remaining</small></div>
      <div><span>{detail.result.final_verdict ? 'Final verdict' : 'Latest review'}</span>
        <strong>{human(detail.result.final_verdict || detail.result.latest_review)}</strong><small>{elapsed == null ? 'Duration unavailable' : elapsed + ' s elapsed'}</small></div>
    </div>
    <div className="tabs" aria-label="Run sections">
      {['conversation', ...(['autonomous', 'assisted'].includes(detail.mode) ? ['plan'] : []), 'summary', 'timeline', 'agents', 'verification', 'findings', 'changes', 'acceptance'].map(name =>
        <button key={name} type="button" aria-pressed={tab === name} onClick={() => setTab(name)}>{name}</button>)}
    </div>
    {tab === 'conversation' && <>
      <Conversation messages={detail.conversation || []} running={running} />
      {collaborationEvidence}
      {teamPanel}
    </>}
    {tab === 'plan' && <SessionPlan detail={detail} authorize={task => void authorize(task)} submitting={authorizing} />}
    {tab === 'summary' && <div className="stack">
      <Panel title="Execution context"><dl className="metadata">
        <div><dt>Started</dt><dd>{displayTime(detail.started)}</dd></div>
        <div><dt>Models</dt><dd>{[detail.config.antigravity_model, detail.config.codex_model].filter(Boolean).join(' · ') || '—'}</dd></div>
        <div><dt>Starting commit</dt><dd><code>{detail.result.starting_commit || detail.project_details?.starting_commit || '—'}</code></dd></div>
        <div><dt>Worktree</dt><dd><code>{detail.result.worktree || detail.project_details?.worktree || '—'}</code></dd></div>
        <div><dt>Branch</dt><dd><code>{detail.result.branch || detail.project_details?.branch || '—'}</code></dd></div>
      </dl></Panel>
      {usage && <div className="overview-grid"><Panel title="Antigravity tokens"><TokenList usage={usage.antigravity} /></Panel>
        <Panel title="Codex tokens"><TokenList usage={usage.codex} /></Panel></div>}
      <Panel title="Communication timeline" action={<Clock3 size={16} />}><Timeline events={detail.events} /></Panel>
    </div>}
    {tab === 'timeline' && <Panel title="Communication timeline"><Timeline events={detail.events} /></Panel>}
    {tab === 'agents' && <ArtifactGroup key="agent" id={id} title="Agent-generated responses" files={agentRecords} />}
    {tab === 'verification' && <ArtifactGroup key="verify" id={id} title="Controller verification" files={files('verification-')} />}
    {tab === 'findings' && <ArtifactGroup key="findings" id={id} title="Structured reviewer findings" files={files('review-')} />}
    {tab === 'changes' && <div className="stack"><ArtifactGroup id={id} title="Changed-file inventory" files={files('changes-')} />
      <ArtifactGroup id={id} title="Git diff" files={[...files('diff-'), ...files('staged-diff-')]} /></div>}
    {tab === 'acceptance' && <AcceptanceCommands acceptance={detail.acceptance} />}
  </>
}

export function UsagePage() {
  const { data, error } = useLoad<Usage>('/usage')
  const [group, setGroup] = useState<keyof Usage>('provider')
  const rows = data?.[group] || []
  const total = data?.provider.reduce((n, row) => n + row.invocations, 0) || 0
  return <>
    <PageTop title="Usage" text="Review recorded invocation and token counts by provider, model, project, or day." />
    <ErrorText>{error}</ErrorText>
    <div className="overview-grid">
      <Panel title="Recorded invocations" action={<ListChecks size={16} />}><div className="panel-body metric-value">{count(total)}</div></Panel>
      <Panel title="Usage by provider" action={<Activity size={16} />}><div className="panel-body stack">
        {(['antigravity', 'codex'] as const).map(agent => <div className="usage-line" key={agent}>
          <div><span>{agents[agent]}</span><strong>{data?.provider.find(row => row.provider === agent)?.invocations || 0} calls</strong></div>
          <progress aria-label={agents[agent] + ' invocations'} max={Math.max(1, total)}
            value={data?.provider.find(row => row.provider === agent)?.invocations || 0} />
        </div>)}
      </div></Panel>
    </div>
    <Panel title="Recorded tokens" action={<span className="panel-note">Days use UTC</span>}>
      <div className="tabs within" aria-label="Group usage">{(['provider', 'role', 'model', 'project', 'day'] as const).map(item =>
        <button key={item} type="button" aria-pressed={group === item} onClick={() => setGroup(item)}>{item}</button>)}</div>
      <UsageTable rows={rows} />
      {group === 'day' && rows.length > 0 && <div className="daily-bars panel-body">
        {rows.map(row => <div key={row.label + row.provider}><span>{row.label} · {agents[row.provider]}</span>
          <progress aria-label={row.label + ' ' + row.provider + ' calls'} max={Math.max(...rows.map(item => item.invocations), 1)}
            value={row.invocations} /><small>{row.invocations} calls</small></div>)}</div>}
      <p className="table-note"><GitFork size={14} /> Unknown indicates incomplete provider telemetry. Cached input and reasoning are shown separately and are never added to reported totals.</p>
    </Panel>
  </>
}

function UsageTable({ rows }: { rows: UsageRow[] }) {
  return rows.length ? <div className="table-scroll"><table className="data-table usage-table">
    <thead><tr><th>Group</th><th>Provider</th><th>Calls</th>
      {Object.entries(counters).map(([key, label]) => <th key={key}>{label}</th>)}</tr></thead>
    <tbody>{rows.map(row => <tr key={row.label + '/' + row.provider}>
      <td>{row.label === row.provider ? agents[row.provider] : row.label}</td><td>{agents[row.provider]}</td>
      <td>{row.invocations}</td>{Object.keys(counters).map(key => <td className="numeral" key={key}>
        {count(row.usage[key as keyof Counts])}</td>)}
    </tr>)}</tbody>
  </table></div> : <Blank>No agent invocations recorded.</Blank>
}
