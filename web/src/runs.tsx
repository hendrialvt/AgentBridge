import { useEffect, useState } from 'react'
import { Activity, ArrowLeft, ArrowRight, Check, CircleStop, Clock3, Code2, Copy, Cpu, GitFork, ListChecks, Search, Sparkles, Terminal } from 'lucide-react'
import { agents, api, count, counters, displayTime, human, isActive, useLoad,
  type Counts, type Detail, type Overview, type RecordedEvent, type Run, type Usage, type UsageRow } from './api'
import { Badge, Blank, Button, ErrorText, NewAssignment, PageTop, Panel, RunTable, TokenList } from './ui'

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
  const runs = (data || []).filter(run => (!mode || run.mode === mode) &&
    [run.assignment, run.project, run.result.outcome, run.id].some(value => value?.toLowerCase().includes(search.toLowerCase())))
  return <>
    <PageTop title="History" text="Inspect recorded assignments, agent responses, verification, and changes." />
    <ErrorText>{error}</ErrorText>
    <Panel title="Runs" action={<span className="panel-note">{runs.length} shown</span>}>
      <div className="table-filters">
        <label><Search size={16} /><input aria-label="Search runs" placeholder="Search assignments or projects" value={search}
          onChange={e => setSearch(e.target.value)} /></label>
        <select aria-label="Filter by mode" value={mode} onChange={e => setMode(e.target.value)}>
          <option value="">All modes</option><option value="discuss">DISCUSS</option><option value="develop">DEVELOP</option><option value="audit">AUDIT</option>
        </select>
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

type Finding = { severity: string; blocking: boolean; description: string; recommended_correction: string }
type Review = { verdict: string; summary: string; findings: Finding[] }
type Verification = { argv: string[]; cwd: string; exit_code: number | null; duration_seconds: number; stdout: string; stderr: string; error?: { message: string } }
type AgentRecord = { text?: string | null; error?: { message: string }; duration_seconds?: number; usage?: Counts }
type Change = { path: string; kinds: string[]; allowed: boolean }

function Artifact({ id, name }: { id: string; name: string }) {
  const { data, error } = useLoad<unknown>('/runs/' + id + '/artifacts/' + name)
  if (error) return <ErrorText>{error}</ErrorText>
  if (data === undefined) return <Blank>Loading artifact…</Blank>
  if (name.endsWith('.patch')) {
    const diff = data as { text: string; truncated: boolean }
    return <div>
      {diff.truncated && <p className="warning-text">Preview truncated. The full diff remains in the run folder.</p>}
      {diff.text ? <pre className="diff-view">{diff.text.split('\n').map((line, i) =>
        <span key={i} className={line.startsWith('+') && !line.startsWith('+++') ? 'diff-add'
          : line.startsWith('-') && !line.startsWith('---') ? 'diff-remove' : line.startsWith('@@') ? 'diff-hunk' : ''}>{line || ' '}{'\n'}</span>)}</pre>
        : <Blank>No changes in this snapshot.</Blank>}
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
    return <div className="artifact-body stack"><div><Badge state={review.verdict} /><p className="agent-copy">{review.summary}</p></div>
      {review.findings.map((finding, i) => <article className="finding" key={i}>
        <div><strong>{finding.severity}</strong><Badge state={finding.blocking ? 'blocked' : 'non-blocking'} /></div>
        <p>{finding.description}</p><p className="muted">Recommended correction · {finding.recommended_correction}</p>
      </article>)}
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
    <p className="muted">Agent response · {agent.duration_seconds ?? 'Unknown'} s</p>
    {agent.error && <ErrorText>{agent.error.message}</ErrorText>}
    {agent.text ? <p className="agent-copy">{agent.text}</p> : <p className="muted">No final response recorded.</p>}
    <TokenList usage={agent.usage} />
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

export function RunPage({ id, live, back }: { id: string; live: boolean; back: () => void }) {
  const [detail, setDetail] = useState<Detail>()
  const [error, setError] = useState('')
  const [tab, setTab] = useState('summary')
  const [cancelling, setCancelling] = useState(false)
  useEffect(() => {
    let alive = true
    let feed: EventSource | undefined
    setDetail(undefined); setTab('summary'); setError('')
    const path = '/runs/' + id
    const refresh = async () => {
      try {
        const value = await api<Detail>(path)
        if (alive) setDetail(value)
        return value
      } catch (reason) { if (alive) setError((reason as Error).message) }
    }
    void refresh().then(value => {
      if (!alive || !value || (!live && !isActive(value.state)) || (value.state && !isActive(value.state)) || (!value.state && value.result.outcome)) return
      feed = new EventSource('/api' + path + '/events')
      feed.addEventListener('record', () => void refresh())
      feed.addEventListener('done', () => { feed?.close(); void refresh() })
      feed.onerror = () => { void refresh() }
    })
    return () => { alive = false; feed?.close() }
  }, [id, live])
  if (!detail) return <><PageTop title={live ? 'Live execution' : 'Run details'} text="Read recorded run activity." />
    {error ? <ErrorText>{error}</ErrorText> : <Blank>Loading run…</Blank>}</>
  const active = isActive(detail.state)
  const last = [...detail.events].reverse().find(event => event.agent)
  const files = (prefix: string) => detail.artifacts.filter(name => name.startsWith(prefix))
  const agentRecords = detail.artifacts.filter(name => /^0[1-4]-(antigravity|codex)\.json$/.test(name))
  const usage = detail.result.usage
  const outcome = detail.result.outcome || detail.state?.status || 'unfinished'
  const elapsed = detail.started && detail.ended ? Math.max(0, Math.round((Date.parse(detail.ended) - Date.parse(detail.started)) / 1000)) : null
  const cancel = async () => {
    setCancelling(true)
    try {
      const state = await api<Detail['state']>('/runs/' + id + '/cancel', 'POST')
      setDetail(old => old ? { ...old, state } : old)
    } catch (reason) { setError((reason as Error).message) }
    finally { setCancelling(false) }
  }
  return <>
    <Button tone="quiet" onClick={back}><ArrowLeft size={15} /> Back to history</Button>
    <PageTop title={live ? 'Live execution' : 'Run details'} text={detail.assignment || id}
      action={active ? <Button tone="danger" disabled={cancelling || detail.state?.status === 'cancelling'} onClick={() => void cancel()}>
        <CircleStop size={16} /> {detail.state?.status === 'cancelling' ? 'Cancelling' : 'Cancel execution'}</Button> : <Badge state={outcome} />} />
    <ErrorText>{error || detail.result.error?.message || detail.state?.message}</ErrorText>
    <div className="run-stats">
      <div><span>Mode and project</span><strong>{detail.mode.toUpperCase()}</strong><small>{detail.project || 'AgentBridge'}</small></div>
      <div><span>{active ? 'Latest agent' : 'Review cycles'}</span><strong>{active && last?.agent ? agents[last.agent] : detail.cycles ?? '—'}</strong>
        <small>{active ? 'Cycle ' + (last?.cycle ?? '—') : detail.config.review_profile || 'Profile not recorded'}</small></div>
      <div><span>Invocation allowance</span><strong>{detail.result.remaining_invocations
        ?? [...detail.events].reverse().find(event => event.remaining_invocations !== undefined)?.remaining_invocations
        ?? detail.config.invocation_limit ?? '—'}</strong><small>calls remaining</small></div>
      <div><span>Final verdict</span><strong>{human(detail.result.final_verdict)}</strong><small>{elapsed == null ? 'Duration unavailable' : elapsed + ' s elapsed'}</small></div>
    </div>
    <div className="tabs" aria-label="Run sections">
      {['summary', 'timeline', 'agents', 'verification', 'findings', 'changes', 'acceptance'].map(name =>
        <button key={name} type="button" aria-pressed={tab === name} onClick={() => setTab(name)}>{name}</button>)}
    </div>
    {tab === 'summary' && <div className="stack">
      <Panel title="Execution context"><dl className="metadata">
        <div><dt>Started</dt><dd>{displayTime(detail.started)}</dd></div>
        <div><dt>Models</dt><dd>{[detail.config.antigravity_model, detail.config.codex_model].filter(Boolean).join(' · ') || '—'}</dd></div>
        <div><dt>Starting commit</dt><dd><code>{detail.result.starting_commit || detail.project_details?.starting_commit || '—'}</code></dd></div>
        <div><dt>Worktree</dt><dd><code>{detail.result.worktree || detail.project_details?.worktree || '—'}</code></dd></div>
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
      <div className="tabs within" aria-label="Group usage">{(['provider', 'model', 'project', 'day'] as const).map(item =>
        <button key={item} type="button" aria-pressed={group === item} onClick={() => setGroup(item)}>{item}</button>)}</div>
      <UsageTable rows={rows} />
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
