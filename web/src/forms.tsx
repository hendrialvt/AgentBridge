import { useRef, useState, type FormEvent } from 'react'
import { ArrowRight, CircleHelp, FlaskConical, FolderGit2, Plus, RefreshCw, Save, ShieldCheck, Trash2 } from 'lucide-react'
import { api, useLoad, efforts, models, type Catalog, type Detail, type Effort, type EngineConfig,
  type ExecutionBackend, type ExecutionBinding, type Job, type Mode, type Policy, type Project, type Settings, type ThreadEntry } from './api'
import { authorizeChange } from './conversation'
import { Blank, Button, EffortSelect, ErrorText, Field, ModelInput, PageTop, Panel } from './ui'

const lines = (value: string) => value.split(/\r?\n/).map(line => line.trim()).filter(Boolean)
const initialProject: Project = { repository: '', working_directories: ['.'], allowed_paths: [],
  instructions: '', verification: [] }

export function ProjectsPage() {
  const { data, error } = useLoad<Record<string, Project>>('/projects')
  const archive = useLoad<string[]>('/archived-projects')
  const [archived, setArchived] = useState<string[]>()
  const [saved, setSaved] = useState<Record<string, Project>>({})
  const [selection, setSelection] = useState('')
  const [draft, setDraft] = useState<Project>(initialProject)
  const [name, setName] = useState('')
  const [feedback, setFeedback] = useState({ error: '', success: '' })
  const [busy, setBusy] = useState(false)
  const [pathDraft, setPathDraft] = useState({ working: '.', allowed: '' })
  const projects = { ...data, ...saved }
  const archivedNames = archived ?? archive.data ?? []
  const open = (id: string) => {
    const value = projects[id] || initialProject
    setSelection(id)
    setName(id)
    setDraft(structuredClone(value))
    setPathDraft({ working: value.working_directories.join('\n'), allowed: value.allowed_paths.join('\n') })
    setFeedback({ error: '', success: '' })
  }
  const edit = <K extends keyof Project>(key: K, value: Project[K]) =>
    setDraft(current => ({ ...current, [key]: value }))
  const save = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setFeedback({ error: '', success: '' })
    try {
      const value = await api<Project>('/projects/' + encodeURIComponent(name), 'PUT', {
        ...draft, working_directories: lines(pathDraft.working), allowed_paths: lines(pathDraft.allowed),
        antigravity_model: draft.antigravity_model || null, codex_model: draft.codex_model || null,
        codex_reasoning_effort: draft.codex_reasoning_effort || null,
      })
      setSaved(current => ({ ...current, [name]: value }))
      setSelection(name)
      setFeedback({ error: '', success: 'Project configuration saved.' })
    } catch (reason) { setFeedback({ error: (reason as Error).message, success: '' }) }
    finally { setBusy(false) }
  }
  return <>
    <PageTop title="Projects" text="Configure local repositories, source scope, and verification." />
    <ErrorText>{error}</ErrorText>
    <div className="project-layout">
      <Panel title="Registered projects" action={<Button tone="quiet" onClick={() => open('')} aria-label="New project"><Plus size={16} /></Button>}>
        <div className="project-list">
          <button type="button" className={selection === '' ? 'selected' : ''} onClick={() => open('')}>
            <Plus size={16} /> New project
          </button>
          {Object.entries(projects).map(([id, project]) =>
            <button type="button" className={selection === id ? 'selected' : ''} key={id} onClick={() => open(id)}>
              <FolderGit2 size={16} /><span><strong>{id}{archivedNames.includes(id) ? ' · Archived' : ''}</strong><small title={project.repository}>{project.repository}</small></span>
            </button>)}
        </div>
      </Panel>
      <form className="stack" onSubmit={save}>
        <Panel title={selection ? 'Edit ' + selection : 'Register repository'}>
          <div className="panel-body form-grid">
            <Field label="Project name"><input required value={name} disabled={Boolean(selection)} onChange={e => setName(e.target.value)} /></Field>
            <Field label="Repository path"><input className="mono" required value={draft.repository}
              placeholder="C:\\Projects\\my-repository" onChange={e => edit('repository', e.target.value)} /></Field>
            <Field label="Working directories" hint="One repository-relative directory per line. The first is the agent starting directory.">
              <textarea rows={3} value={pathDraft.working} onChange={e => setPathDraft(old => ({ ...old, working: e.target.value }))} />
            </Field>
            <Field label="Allowed source paths" hint="One path per line. Use a trailing slash for a subtree.">
              <textarea rows={3} required value={pathDraft.allowed} onChange={e => setPathDraft(old => ({ ...old, allowed: e.target.value }))} />
            </Field>
            <div className="full"><Field label="Project instructions"><textarea rows={4} value={draft.instructions}
              onChange={e => edit('instructions', e.target.value)} /></Field></div>
          </div>
        </Panel>
        <Panel title="Verification commands" action={<Button onClick={() => edit('verification',
          [...draft.verification, { cwd: '.', argv: [], timeout_seconds: 120 }])}><Plus size={14} /> Add command</Button>}>
          <div className="panel-body stack">
            {draft.verification.length === 0 && <Blank>DEVELOP requires at least one verification command.</Blank>}
            {draft.verification.map((command, index) => {
              const update = (value: typeof command) => edit('verification', draft.verification.map((old, i) => i === index ? value : old))
              return <div className="command-form form-grid" key={index}>
                <div className="full command-title"><strong>Command {index + 1}</strong><Button tone="quiet"
                  onClick={() => edit('verification', draft.verification.filter((_, i) => i !== index))}
                  aria-label={'Remove command ' + (index + 1)}><Trash2 size={15} /></Button></div>
                <Field label="Working directory"><input required value={command.cwd} onChange={e => update({ ...command, cwd: e.target.value })} /></Field>
                <Field label="Timeout in seconds"><input type="number" min={1} max={86400} required value={command.timeout_seconds}
                  onChange={e => update({ ...command, timeout_seconds: e.target.valueAsNumber })} /></Field>
                <div className="full"><Field label="Arguments" hint="Enter the absolute executable path first, then one argument per line. No shell or inline evaluation.">
                  <textarea className="mono" rows={4} required value={command.argv.join('\n')}
                    onChange={e => update({ ...command, argv: e.target.value.split(/\r?\n/) })} />
                </Field></div>
              </div>
            })}
          </div>
        </Panel>
        <Panel title="Default models">
          <div className="panel-body form-grid three">
            <Field label="Antigravity"><ModelInput agent="antigravity" value={draft.antigravity_model || ''} placeholder="Use dashboard default"
              change={value => edit('antigravity_model', value)} /></Field>
            <Field label="Codex"><ModelInput agent="codex" value={draft.codex_model || ''} placeholder="Use dashboard default"
              change={value => edit('codex_model', value)} /></Field>
            <Field label="Reviewer reasoning"><EffortSelect inherit value={draft.codex_reasoning_effort || ''}
              change={value => edit('codex_reasoning_effort', value as Effort)} /></Field>
          </div>
        </Panel>
        <ErrorText>{feedback.error}</ErrorText>
        <div className="form-actions"><span role="status">{feedback.success || 'Saving a project does not authorize a run.'}</span>
          {selection && <Button disabled={busy} onClick={async () => {
            setBusy(true)
            try { setArchived(await api<string[]>('/archived-projects/' + encodeURIComponent(selection), 'PUT',
              { archived: !archivedNames.includes(selection) })) }
            catch (reason) { setFeedback({ error: (reason as Error).message, success: '' }) }
            finally { setBusy(false) }
          }}>{archivedNames.includes(selection) ? 'Restore project' : 'Archive project'}</Button>}
          <Button type="submit" tone="primary" disabled={busy}><Save size={15} /> {busy ? 'Validating…' : 'Save project'}</Button></div>
      </form>
      {selection && <div className="project-memory"><ProjectMemory key={selection} name={selection} /></div>}
    </div>
  </>
}

type Memory = { owner: Partial<Record<'decisions' | 'conventions' | 'specifications', string[]>>;
  recorded: { objective?: string; outcome?: string; tasks?: Record<string, { status: string }>; manager_recommendations?: string[]
    blocker?: { message: string } | string[] | null; last_verification?: { artifact: string; exit_codes: (number | null)[] } | null } }

function ProjectMemory({ name }: { name: string }) {
  const path = '/projects/' + encodeURIComponent(name) + '/memory'
  const { data, error } = useLoad<Memory>(path)
  return <Panel title="Project memory">
    <ErrorText>{error}</ErrorText>
    {data && <MemoryEditor path={path} data={data} />}
  </Panel>
}

function MemoryEditor({ path, data }: { path: string; data: Memory }) {
  const fields = { decisions: 'Approved architecture decisions', conventions: 'Accepted conventions', specifications: 'Relevant specifications' } as const
  const [values, setValues] = useState({ decisions: data.owner.decisions?.join('\n') || '',
    conventions: data.owner.conventions?.join('\n') || '', specifications: data.owner.specifications?.join('\n') || '' })
  const [error, setError] = useState('')
  const [status, setStatus] = useState('')
  const save = async () => {
    setError(''); setStatus('')
    try { await api(path, 'PUT', Object.fromEntries(Object.entries(values).map(([key, value]) => [key, lines(value)])))
      setStatus('Owner records saved.') }
    catch (err) { setError((err as Error).message) }
  }
  return <div className="panel-body stack">
    {Object.keys(fields).map(key => {
      const field = key as keyof typeof fields
      return <Field key={field} label={fields[field]} hint="One record per line.">
        <textarea rows={2} value={values[field]} onChange={e => setValues(old => ({ ...old, [field]: e.target.value }))} />
      </Field>
    })}
    <ErrorText>{error}</ErrorText>
    <Button onClick={() => void save()}><Save size={15} /> Save owner records</Button><span role="status">{status}</span>
    {data.recorded.objective && <div className="notice"><div><strong>Previous session</strong><p>{data.recorded.objective}</p>
      {data.recorded.outcome && <p>{data.recorded.outcome.replaceAll('_', ' ')}</p>}
      {Object.entries(data.recorded.tasks || {}).map(([id, task]) => <p key={id}>{id} · {task.status}</p>)}
      {data.recorded.last_verification && <p>Last verification · {data.recorded.last_verification.artifact} · Exit codes {data.recorded.last_verification.exit_codes.map(code => code ?? 'unknown').join(', ')}</p>}
      {data.recorded.blocker && (Array.isArray(data.recorded.blocker)
        ? data.recorded.blocker.map(item => <p className="warning-text" key={item}>{item}</p>)
        : <p className="warning-text">{data.recorded.blocker.message}</p>)}
      {data.recorded.manager_recommendations?.map((item, i) => <p key={i}>Manager recommendation · {item}</p>)}</div></div>}
  </div>
}

const defaultPolicy: Policy = {
  max_tasks: 3, max_invocations: 12, max_cycles: 2, implementation_models: models.antigravity.slice(0, 2),
  reviewer_efforts: ['low', 'medium'], manager_model: 'gpt-6.2-sol', manager_effort: 'medium',
  minimum_profile: 'STANDARD', checkpoints: false, disposable_confirmed: false,
}

export function Workspace({ open, reuse, studio }: { open: (id: string) => void; reuse?: Detail
  studio?: { id: string; project: string | null; objective: string } }) {
  const projects = useLoad<Record<string, Project>>('/projects')
  const archived = useLoad<string[]>('/archived-projects')
  const profiles = useLoad<Record<string, string>>('/profiles')
  const settings = useLoad<Settings>('/settings')
  const discovered = useLoad<Catalog>('/models')
  type Isolation = { available: boolean; message: string; checks: Record<string, string>; execution: ExecutionBinding }
  const [backend, setBackend] = useState<ExecutionBackend>(reuse?.session?.execution?.backend || 'appcontainer')
  const isolation = useLoad<Isolation>('/autonomous?backend=' + backend)
  const [checkedIsolation, setCheckedIsolation] = useState<Isolation>()
  const [checkingIsolation, setCheckingIsolation] = useState(false)
  const [catalog, setCatalog] = useState<Catalog>()
  const [refreshing, setRefreshing] = useState(false)
  const [mode, setMode] = useState<Mode>(studio?.project ? 'collaborate' : reuse?.mode || 'discuss')
  const [project, setProject] = useState(studio?.project || reuse?.project || '')
  const [assignment, setAssignment] = useState(studio?.objective || reuse?.assignment || '')
  const [criteria, setCriteria] = useState(Object.values(reuse?.session?.criteria || {}).join('\n'))
  const [policy, setPolicy] = useState<Policy>(reuse?.session?.policy
    ? { ...reuse.session.policy, checkpoints: false, disposable_confirmed: false } : defaultPolicy)
  const [agy, setAgy] = useState('')
  const [codex, setCodex] = useState('')
  const [effort, setEffort] = useState('')
  const [cycles, setCycles] = useState('')
  const [profile, setProfile] = useState('STANDARD')
  const [base, setBase] = useState('')
  const [ceiling, setCeiling] = useState(String(reuse?.session?.collaboration?.invocation_ceiling ?? ''))
  const [discussFirst, setDiscussFirst] = useState(false)
  const [authorized, setAuthorized] = useState(false)
  const [busy, setBusy] = useState(false)
  const submitting = useRef(false)
  const request = useRef<{ body: string; id: string } | undefined>(undefined)
  const [error, setError] = useState('')
  const change = <T,>(setter: (value: T) => void, value: T) => {
    setter(value)
    setAuthorized(false)
  }
  const setPolicyValue = <K extends keyof Policy>(key: K, value: Policy[K]) => {
    const next = { ...policy, [key]: value }
    setAuthorized(old => authorizeChange(old, policy, next))
    setPolicy(next)
  }
  const refresh = async () => {
    setRefreshing(true); setError('')
    try { setCatalog(await api<Catalog>('/models/refresh', 'POST')) }
    catch (reason) { setError((reason as Error).message) }
    finally { setRefreshing(false) }
  }
  const submit = async (preview: boolean) => {
    if (submitting.current) return
    submitting.current = true
    setBusy(true)
    setError('')
    try {
      const submission = {
        assignment, mode, project: mode === 'discuss' ? null : project || null,
        antigravity_model: agy || null, codex_model: codex || null, codex_reasoning_effort: effort || null,
        max_review_cycles: cycles ? Number(cycles) : null, review_profile: profile,
        base_ref: mode === 'audit' ? base || null : null, dry_run: preview, authorized: preview ? false : authorized,
        criteria: planned || collaborate ? lines(criteria) : null, policy: planned ? policy : null,
        invocation_ceiling: collaborate && ceiling ? Number(ceiling) : null,
        discuss_first: collaborate && discussFirst,
        execution_backend: mode === 'autonomous' ? backend : null,
      }
      if (studio) {
        const body = JSON.stringify(submission)
        if (request.current?.body !== body) request.current = { body, id: crypto.randomUUID().replaceAll('-', '') }
        const entry = await api<ThreadEntry>('/conversations/' + studio.id + '/runs', 'POST',
          { request_id: request.current.id, submission })
        open(entry.run_id)
      } else {
        const job = await api<Job>('/runs', 'POST', submission)
        open(job.id)
      }
    } catch (reason) { setError((reason as Error).message) }
    finally { submitting.current = false; setBusy(false) }
  }
  const current = mode === 'discuss' ? undefined : projects.data?.[project]
  const autonomous = mode === 'autonomous'
  const assisted = mode === 'assisted'
  const collaborate = mode === 'collaborate'
  const planned = autonomous || assisted
  const readiness = [checkedIsolation, isolation.data].find(status => status?.execution.backend === backend)
  const available = catalog || discovered.data
  const limits = collaborate ? ceiling || 'No ceiling' : planned ? policy.max_invocations : mode === 'audit' ? 1 : Number(cycles || settings.data?.engine.max_review_cycles || 1) * 2
  const ready = Boolean(assignment.trim() && (mode === 'discuss' || (current && !archived.data?.includes(project))) &&
    (!(planned || collaborate) || lines(criteria).length) &&
    (!planned || (policy.checkpoints && (!autonomous || policy.disposable_confirmed))))
  return <>
    {!studio && <PageTop title="Advanced execution" text="Prepare an assignment and choose how the agents should collaborate." />}
    <ErrorText>{error || projects.error || profiles.error || settings.error}</ErrorText>
    <div className="workspace-layout">
      <div className="stack">
        <Panel title="Assignment">
          <div className="panel-body stack">
            <div className="form-grid">
              <Field label="Operating mode"><select value={mode} onChange={e => change(setMode, e.target.value as Mode)}>
                {!studio?.project && <option value="discuss">DISCUSS · Advisory proposal</option>}<option value="develop">DEVELOP · Scoped Git worktree</option>
                <option value="audit">AUDIT · Independent review</option><option value="assisted">ASSISTED · Manager plan and owner-authorized tasks</option>
                <option value="collaborate">COLLABORATE · Supervised engineering conversation</option>
                <option value="autonomous">AUTONOMOUS · Objective and tasks</option>
              </select></Field>
              <Field label="Project"><select value={mode === 'discuss' ? '' : project} disabled={mode === 'discuss' || Boolean(studio)}
                onChange={e => change(setProject, e.target.value)}>
                <option value="">{mode === 'discuss' ? 'AgentBridge workspace' : 'Choose a registered project'}</option>
                {Object.keys(projects.data || {}).filter(name => !archived.data?.includes(name)).map(name => <option key={name}>{name}</option>)}
              </select></Field>
            </div>
            {mode === 'audit' && <Field label="Diff base" hint="Optional commit or Git ref. Defaults to HEAD.">
              <input className="mono" value={base} onChange={e => change(setBase, e.target.value)} /></Field>}
            <Field label={planned || collaborate ? 'Engineering objective' : 'Owner assignment'}><textarea className="assignment-input" rows={9} value={assignment} maxLength={12000}
              placeholder="Describe the task, desired behavior, and acceptance criteria."
              onChange={e => change(setAssignment, e.target.value)} /></Field>
            {(planned || collaborate) && <Field label="Acceptance criteria" hint="One criterion per line. Registered project instructions and project memory provide context.">
              <textarea rows={4} value={criteria} onChange={e => change(setCriteria, e.target.value)} />
            </Field>}
          </div>
        </Panel>
        {current && <Panel title="Registered scope and verification">
          <div className="panel-body stack">
            <div><strong>Repository</strong><div className="mono">{current.repository}</div></div>
            <div><strong>Authorized source paths</strong>
              <ul className="criteria-list">{current.allowed_paths.map(path => <li key={path}><code>{path}</code></li>)}</ul></div>
            <div><strong>Verification</strong>
              {current.verification.length ? <ul className="criteria-list">{current.verification.map((command, index) =>
                <li key={index}><code>{JSON.stringify(command.argv)}</code> · {command.cwd} · {command.timeout_seconds}s</li>)}</ul>
                : <p className="muted">No verification commands configured.</p>}</div>
          </div>
        </Panel>}
        <Panel title="Models and review" action={<Button disabled={refreshing} onClick={() => void refresh()}>
          <RefreshCw size={14} /> {refreshing ? 'Refreshing…' : 'Refresh model lists'}</Button>}>
          <div className="panel-body form-grid">
            {mode !== 'audit' && !planned && <Field label="Antigravity model"><ModelInput agent="antigravity" catalog={available} value={agy} change={value => change(setAgy, value)}
              placeholder={current?.antigravity_model || settings.data?.engine.antigravity_model} /></Field>}
            <Field label="Codex reviewer model"><ModelInput agent="codex" catalog={available} value={codex} change={value => change(setCodex, value)}
              placeholder={current?.codex_model || settings.data?.engine.codex_model} /></Field>
            {!planned && <Field label="Reviewer reasoning"><EffortSelect inherit value={effort} change={value => change(setEffort, value)} /></Field>}
            {!planned && <Field label="Review profile"><select value={profile} onChange={e => change(setProfile, e.target.value)}>
              {['PRACTICAL', 'STANDARD', 'STRICT'].map(value => <option key={value}>{value}</option>)}
            </select></Field>}
            {mode !== 'audit' && !planned && !collaborate && <Field label="Maximum review cycles"><select value={cycles} onChange={e => change(setCycles, e.target.value)}>
              <option value="">Use default</option><option value="1">1 review cycle</option><option value="2">2 review cycles</option>
            </select></Field>}
          </div>
        </Panel>
        {planned && <PolicyEditor policy={policy} edit={setPolicyValue} catalog={available} autonomous={autonomous}
          reviewer={codex || current?.codex_model || settings.data?.engine.codex_model || 'gpt-6.2-sol'} />}
      </div>
      <div className="stack">
        <Panel title="Execution">
          <div className="panel-body stack">
            <div className="limit-display"><span>Agent invocation limit</span><strong>{limits}</strong></div>
            {collaborate && <>
              <Field label="Session invocation ceiling" hint="Optional. Leave blank to authorize each turn without a session ceiling.">
                <input type="number" min={1} max={1000000} value={ceiling} onChange={e => change(setCeiling, e.target.value)} />
              </Field>
              <label className="authorize"><input type="checkbox" checked={discussFirst} onChange={e => change(setDiscussFirst, e.target.checked)} />Discuss with Codex first</label>
            </>}
            {autonomous && <Field label="Execution backend">
              <select value={backend} onChange={e => {
                setCheckedIsolation(undefined)
                change(setBackend, e.target.value as ExecutionBackend)
              }}>
                <option value="appcontainer">Restricted AppContainer</option>
                <option value="native-cli">Native CLI candidate</option>
              </select>
            </Field>}
            {autonomous
              ? <div className="notice" role="status"><ShieldCheck size={17} aria-hidden="true" /><span>
                <strong>{readiness?.available ? 'Runtime ready'
                  : readiness || isolation.error ? 'Live AUTONOMOUS unavailable' : 'Checking isolation'}</strong>
                <br />{isolation.error ? 'The dashboard could not check isolation readiness. You can still run a dry run.'
                  : readiness?.message || 'Waiting for the local server to check runtime readiness.'}
              </span></div>
              : <div className="notice"><ShieldCheck size={17} /><span>{collaborate
                ? 'Live collaboration pauses for owner approval before each new provider call. The desktop-account CLIs may access unrelated files, credentials and the network. Git checks control accepted changes.'
                : assisted
                ? 'Uses the desktop-account CLIs. Worktrees and Git checks limit accepted edits. Unrelated files and provider credentials may remain accessible, tools may reach the network, and detached processes may survive cancellation.'
                : mode === 'develop'
                ? 'Changes stay in a Git worktree. Antigravity filesystem confinement is not established.'
                : 'A dry run validates the setup without calling either agent.'}</span></div>}
            {autonomous && readiness && <>
              <dl>{Object.entries({ codex: 'Codex authentication', antigravity: 'Antigravity authentication',
                isolation: 'Isolation', snapshots: 'Snapshot transport', verification: 'Verification' }).map(([key, label]) =>
                <div key={key}><dt>{label}</dt><dd>{readiness.checks[key]}</dd></div>)}</dl>
              {backend === 'appcontainer' && <Button disabled={checkingIsolation} onClick={async () => {
                setCheckingIsolation(true)
                setError('')
                try { setCheckedIsolation(await api<Isolation>('/autonomous/check-auth', 'POST')) }
                catch (reason) { setError((reason as Error).message) }
                finally { setCheckingIsolation(false) }
              }}>{checkingIsolation ? 'Checking sign-in…' : 'Check provider sign-in'}</Button>}
            </>}
            <label className="authorize"><input type="checkbox" checked={authorized} onChange={e => setAuthorized(e.target.checked)} />
              <span>{collaborate ? 'Authorize the first provider turn.' : assisted ? 'I accept these limits and authorize one Manager planning call.' : 'Authorize live agent calls for this assignment.'}</span></label>
            <Button disabled={busy || !ready} onClick={() => void submit(true)}><FlaskConical size={16} /> Dry run</Button>
            <Button tone="primary" disabled={busy || !ready || !authorized ||
              (autonomous && (!readiness?.available || Boolean(isolation.error)))} onClick={() => void submit(false)}>
              {busy ? 'Submitting…' : assisted ? 'Generate Manager plan' : 'Start execution'} <ArrowRight size={16} /></Button>
          </div>
        </Panel>
        <div className="notice profile-note"><CircleHelp size={17} /><span>{profiles.data?.[profile] || 'Review guidance is applied by the controller.'}</span></div>
      </div>
    </div>
  </>
}

function PolicyEditor({ policy, edit, catalog, reviewer, autonomous }: { policy: Policy; catalog?: Catalog; reviewer: string; autonomous: boolean;
  edit: <K extends keyof Policy>(key: K, value: Policy[K]) => void }) {
  const [search, setSearch] = useState('')
  const choices = catalog?.antigravity || models.antigravity.map(model => ({ id: model, name: model }))
  const allowedEfforts = catalog?.codex?.find(model => model.id === reviewer)?.efforts || efforts
  const toggle = <T,>(values: T[], item: T) => values.includes(item) ? values.filter(value => value !== item) : [...values, item]
  return <Panel title="Operating policy"><div className="panel-body form-grid">
    <Field label="Maximum tasks"><input type="number" min={1} max={6} value={policy.max_tasks}
      onChange={e => edit('max_tasks', e.target.valueAsNumber)} /></Field>
    <Field label="Session invocation allowance"><input type="number" min={4} max={26} value={policy.max_invocations}
      onChange={e => edit('max_invocations', e.target.valueAsNumber)} /></Field>
    <Field label="Review cycles per task"><select value={policy.max_cycles} onChange={e => edit('max_cycles', Number(e.target.value))}>
      <option value="1">1</option><option value="2">2</option></select></Field>
    <Field label="Minimum review profile"><select value={policy.minimum_profile} onChange={e => edit('minimum_profile', e.target.value)}>
      {['PRACTICAL', 'STANDARD', 'STRICT'].map(value => <option key={value}>{value}</option>)}</select></Field>
    <Field label="Manager model"><ModelInput agent="codex" id="manager" catalog={catalog} value={policy.manager_model}
      change={value => edit('manager_model', value)} /></Field>
    <Field label="Manager reasoning"><EffortSelect value={policy.manager_effort} change={value => edit('manager_effort', value as Effort)} /></Field>
    <fieldset className="full model-choices"><legend>Authorized implementation models</legend>
      <input aria-label="Search implementation models" placeholder="Search models" value={search} onChange={e => setSearch(e.target.value)} />
      <div>{choices.filter(model => (model.name + ' ' + model.id).toLowerCase().includes(search.toLowerCase())).map(model =>
        <label key={model.id} className="authorize"><input type="checkbox" checked={policy.implementation_models.includes(model.id)}
          onChange={() => edit('implementation_models', toggle(policy.implementation_models, model.id))} />{model.name}</label>)}</div>
    </fieldset>
    <fieldset className="full model-choices"><legend>Authorized reviewer reasoning</legend><div>
      {allowedEfforts.map(value => <label key={value} className="authorize"><input type="checkbox" checked={policy.reviewer_efforts.includes(value)}
        onChange={() => edit('reviewer_efforts', toggle(policy.reviewer_efforts, value))} />{value}</label>)}</div></fieldset>
    <label className="authorize full"><input type="checkbox" checked={policy.checkpoints}
      onChange={e => edit('checkpoints', e.target.checked)} />Allow approved local checkpoints on the session branch.</label>
    {autonomous && <label className="authorize full"><input type="checkbox" checked={policy.disposable_confirmed}
      onChange={e => edit('disposable_confirmed', e.target.checked)} />Confirm this is a disposable project with no sensitive data.</label>}
  </div></Panel>
}

export function SettingsPage() {
  const { data, error } = useLoad<Settings>('/settings')
  if (!data) return <><PageTop title="Settings" text="Manage dashboard defaults and local storage." />
    {error ? <ErrorText>{error}</ErrorText> : <Blank>Loading settings…</Blank>}</>
  return <SettingsEditor original={data} />
}

function SettingsEditor({ original }: { original: Settings }) {
  const [draft, setDraft] = useState(original)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const update = <K extends keyof EngineConfig>(key: K, value: EngineConfig[K]) =>
    setDraft(old => ({ ...old, engine: { ...old.engine, [key]: value } }))
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true); setError(''); setMessage('')
    try { setDraft(await api<Settings>('/settings', 'PUT', draft)); setMessage('Dashboard settings saved.') }
    catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }
  return <>
    <PageTop title="Settings" text="Manage dashboard defaults and local storage." />
    <form className="stack" onSubmit={submit}>
      <Panel title="Agent executables"><div className="panel-body form-grid">
        <Field label="Antigravity executable"><input className="mono" required value={draft.engine.antigravity_executable}
          onChange={e => update('antigravity_executable', e.target.value)} /></Field>
        <Field label="Codex executable"><input className="mono" required value={draft.engine.codex_executable}
          onChange={e => update('codex_executable', e.target.value)} /></Field>
      </div></Panel>
      <Panel title="Execution defaults"><div className="panel-body form-grid three">
        <Field label="Antigravity model"><ModelInput agent="antigravity" value={draft.engine.antigravity_model}
          change={value => update('antigravity_model', value)} /></Field>
        <Field label="Codex model"><ModelInput agent="codex" value={draft.engine.codex_model}
          change={value => update('codex_model', value)} /></Field>
        <Field label="Reviewer reasoning"><EffortSelect value={draft.engine.codex_reasoning_effort}
          change={value => update('codex_reasoning_effort', value as Effort)} /></Field>
        <Field label="Default review cycles"><select value={draft.engine.max_review_cycles}
          onChange={e => update('max_review_cycles', Number(e.target.value))}><option>1</option><option>2</option></select></Field>
        <Field label="Invocation timeout (seconds)"><input type="number" min={1} required value={draft.engine.timeout_seconds}
          onChange={e => update('timeout_seconds', e.target.valueAsNumber)} /></Field>
      </div></Panel>
      <Panel title="Storage"><div className="panel-body form-grid">
        <Field label="Run history subfolder" hint="Optional folder name inside runs/. Existing history stays readable.">
          <input value={draft.history_folder} onChange={e => setDraft(old => ({ ...old, history_folder: e.target.value }))} />
        </Field>
        <Field label="Worktree subfolder" hint="Optional folder name inside worktrees/. Existing worktrees stay in place.">
          <input value={draft.worktree_folder} onChange={e => setDraft(old => ({ ...old, worktree_folder: e.target.value }))} />
        </Field>
      </div></Panel>
      <ErrorText>{error}</ErrorText>
      <div className="form-actions"><span role="status">{message || 'These defaults apply to runs launched from the dashboard.'}</span>
        <Button type="submit" tone="primary" disabled={busy}><Save size={15} /> Save settings</Button></div>
    </form>
  </>
}
