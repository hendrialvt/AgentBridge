import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowUp, FolderGit2, MessageSquare, Pencil, Plus } from 'lucide-react'
import { api, displayTime, recipients, useLoad, type Project, type Recipient, type TeamGoal, type Thread, type ThreadEntry,
  type ThreadSummary } from './api'
import { mentionRecipient } from './conversation'
import { Workspace } from './forms'
import { RunPage, SafeMessage } from './runs'
import { Badge, Button, ErrorText, Field } from './ui'

export function ThreadNavigation({ threads, projects, archived, selected, close }: {
  threads: ThreadSummary[]; projects: Record<string, Project>; archived: string[]; selected?: string; close: () => void
}) {
  const threadLink = (thread: ThreadSummary) => <a href={'#chat/' + thread.id} key={thread.id}
    aria-current={selected === thread.id ? 'page' : undefined} title={thread.title} onClick={close}>{thread.title}</a>
  const names = Object.keys(projects).filter(name => !archived.includes(name)).sort()
  const active = threads.filter(thread => !thread.archived && !archived.includes(thread.project || ''))
  const hidden = threads.filter(thread => !active.includes(thread))
  return <div className="thread-nav">
    <a className="new-chat" href="#chat" onClick={close}><Plus size={16} /> New chat</a>
    <details open><summary><MessageSquare size={15} /> General</summary>
      {active.filter(thread => thread.project === null).map(threadLink)}
    </details>
    {names.map(name => <details key={name} open={active.some(thread => thread.id === selected && thread.project === name) || undefined}>
      <summary><FolderGit2 size={15} /> {name}</summary>
      {active.filter(thread => thread.project === name).map(threadLink)}
      <a href={'#chat/new/' + encodeURIComponent(name)} onClick={close}>New project chat</a>
    </details>)}
    {hidden.length > 0 && <details open={hidden.some(thread => thread.id === selected) || undefined}>
      <summary>Archived conversations</summary>{hidden.map(threadLink)}
    </details>}
  </div>
}

export function NewChat({ projects, selected, open }: { projects: string[]; selected?: string; open: (id: string) => void }) {
  const [project, setProject] = useState(selected || '')
  const [title, setTitle] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submitting = useRef(false)
  const create = async (event: FormEvent) => {
    event.preventDefault()
    if (submitting.current) return
    submitting.current = true
    setBusy(true); setError('')
    try {
      const thread = await api<Thread>('/conversations', 'POST', {
        title: title.trim() || 'New conversation', project: project || null,
      })
      open(thread.id)
    } catch (reason) { setError((reason as Error).message) }
    finally { submitting.current = false; setBusy(false) }
  }
  return <div className="studio-start">
    <MessageSquare size={23} />
    <h1>New conversation</h1>
    <p>Discuss an idea with Codex, Antigravity, or both. Choose a project to keep its conversations and engineering runs together.</p>
    <form className="stack" onSubmit={create}>
      <Field label="Project context"><select value={project} onChange={e => setProject(e.target.value)}>
        <option value="">General</option>{projects.map(name => <option key={name}>{name}</option>)}
      </select></Field>
      <Field label="Title"><input value={title} maxLength={100} placeholder="New conversation" onChange={e => setTitle(e.target.value)} /></Field>
      <ErrorText>{error}</ErrorText>
      <Button tone="primary" type="submit" disabled={busy}>Open chat</Button>
    </form>
  </div>
}

type Pending = { request_id: string; message: string; recipient: Recipient
  team_goal?: TeamGoal | null; invocation_ceiling?: number | null }

function loadPending(id: string): Pending | null {
  try { return JSON.parse(sessionStorage.getItem('studio-pending-' + id) || 'null') as Pending | null }
  catch { return null }
}

function savePending(id: string, pending: Pending | null) {
  const key = 'studio-pending-' + id
  try {
    if (pending) sessionStorage.setItem(key, JSON.stringify(pending))
    else sessionStorage.removeItem(key)
  } catch { /* The server still deduplicates requests submitted with the same ID. */ }
}

export function Chat({ id, projectArchived, changed }: { id: string; projectArchived: (name: string) => boolean; changed: () => void }) {
  const { data, error } = useLoad<Thread>('/conversations/' + id)
  if (!data) return error ? <ErrorText>{error}</ErrorText> : <p role="status">Opening conversation…</p>
  return <ChatThread key={id} initial={data} projectArchived={Boolean(data.project && projectArchived(data.project))} changed={changed} />
}

function ChatThread({ initial, projectArchived, changed }: { initial: Thread; projectArchived: boolean; changed: () => void }) {
  const [thread, setThread] = useState(initial)
  const [editing, setEditing] = useState(false)
  const [title, setTitle] = useState(thread.title)
  const [advanced, setAdvanced] = useState(false)
  const [editingRequest, setEditingRequest] = useState(false)
  const pending = useRef(loadPending(thread.id))
  if (pending.current && initial.entries.some(entry => entry.request_id === pending.current?.request_id)) pending.current = null
  const [draft, setDraft] = useState(pending.current?.message || '')
  const [recipient, setRecipient] = useState<Recipient>(pending.current?.recipient || 'codex')
  const [teamGoal, setTeamGoal] = useState<TeamGoal | ''>(pending.current?.team_goal || '')
  const [ceiling, setCeiling] = useState(String(pending.current?.invocation_ceiling ?? ''))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submitting = useRef(false)
  const end = useRef<HTMLDivElement>(null)
  const actualRecipient = mentionRecipient(draft) || recipient
  const path = '/conversations/' + thread.id
  const locked = thread.archived || projectArchived
  const participating = new Set<string>()
  for (const entry of thread.entries) {
    if (entry.kind === 'discussion') {
      if (entry.recipient !== 'team') participating.add(recipients[entry.recipient])
      else { participating.add('Antigravity'); participating.add('Codex') }
    }
  }
  useEffect(() => {
    if (!pending.current) savePending(initial.id, null)
  }, [initial.id])
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [thread.entries.length])
  const update = async (values: { title?: string; archived?: boolean }) => {
    setEditingRequest(true); setError('')
    try { setThread(await api<Thread>(path, 'PATCH', values)); setEditing(false); changed() }
    catch (reason) { setError((reason as Error).message) }
    finally { setEditingRequest(false) }
  }
  const linked = async () => {
    try { setThread(await api<Thread>(path)); changed() }
    catch (reason) { setError((reason as Error).message) }
  }
  const send = async () => {
    const message = draft.trim()
    if (submitting.current || !message || locked) return
    const invocationCeiling = actualRecipient === 'team' && ceiling ? Number(ceiling) : null
    const goal = actualRecipient === 'team' && teamGoal ? teamGoal : null
    if (invocationCeiling !== null && (!Number.isInteger(invocationCeiling) || invocationCeiling < 1 || invocationCeiling > 1000000)) {
      setError('Enter a whole-number allowance from 1 to 1,000,000.')
      return
    }
    submitting.current = true
    const request = pending.current?.message === message && pending.current.recipient === actualRecipient
      && (pending.current.team_goal ?? null) === goal && (pending.current.invocation_ceiling ?? null) === invocationCeiling
      ? pending.current : { message, recipient: actualRecipient, team_goal: goal, invocation_ceiling: invocationCeiling,
        request_id: crypto.randomUUID().replaceAll('-', '') }
    pending.current = request
    savePending(thread.id, request)
    setError(''); setBusy(true)
    try {
      const entry = await api<ThreadEntry>(path + '/messages', 'POST', request)
      setThread(current => current.entries.some(row => row.request_id === entry.request_id) ? current
        : { ...current, updated_at: entry.time, entries: [...current.entries, entry] })
      pending.current = null
      savePending(thread.id, null)
      setDraft(''); changed()
    } catch (reason) { setError((reason as Error).message) }
    finally { submitting.current = false; setBusy(false) }
  }
  return <div className="studio-thread">
    <header className="thread-heading">
      <div>{editing ? <form className="thread-title-form" onSubmit={e => { e.preventDefault(); void update({ title }) }}>
        <Field label="Conversation title"><input autoFocus required maxLength={100} value={title} onChange={e => setTitle(e.target.value)} /></Field>
        <Button type="submit" disabled={editingRequest}>Save title</Button><Button tone="quiet" onClick={() => setEditing(false)}>Cancel</Button>
      </form> : <h1>{thread.title}</h1>}
      <p>{thread.project || 'General'}{participating.size > 0 && ' · ' + [...participating].join(' and ')}</p></div>
      <div className="thread-tools">
        <Button tone="quiet" title="Rename conversation" aria-label="Rename conversation" onClick={() => {
          setTitle(thread.title); setEditing(true)
        }}><Pencil size={16} /></Button>
        <Button tone="quiet" disabled={editingRequest} onClick={() => void update({ archived: !thread.archived })}>
          {thread.archived ? 'Restore chat' : 'Archive chat'}</Button>
      </div>
    </header>
    {thread.entries.length === 0 && <div className="thread-idle"><Badge state="Idle" /><p>Start with a question or engineering proposal.</p></div>}
    {thread.entries.map(entry => <div className="thread-turn" key={entry.request_id}>
      <article className="thread-owner"><header><strong>You</strong><span>{entry.kind === 'discussion' ? recipients[entry.recipient] : entry.mode.toUpperCase()}</span>
        <time>{displayTime(entry.time)}</time></header><SafeMessage text={entry.text} /></article>
      <RunPage id={entry.run_id} live back={() => {}} reuse={() => {}}
        embedded={{ project: thread.project }} />
    </div>)}
    <div ref={end} />
    {locked ? <p className="thread-idle">{projectArchived ? 'This project is archived. Restore it in Projects to send new messages.'
      : 'This conversation is archived. Restore it to send new messages.'}</p>
      : advanced ? <section className="thread-advanced">
        <div className="thread-run-status"><h2>Authorize an engineering objective</h2>
          <Button onClick={() => setAdvanced(false)}>Back to chat</Button></div>
        <Workspace studio={{ id: thread.id, project: thread.project, objective: draft.trim() ||
          thread.entries.filter(entry => entry.kind === 'discussion').at(-1)?.text || '' }}
          open={() => { setAdvanced(false); void linked() }} />
      </section> : <form className="studio-composer" onSubmit={event => { event.preventDefault(); void send() }}>
        <ErrorText>{error}</ErrorText>
        <textarea aria-label="Message" placeholder="Ask a question or discuss an approach…" rows={3} maxLength={6000} value={draft}
          onChange={e => setDraft(e.target.value)} disabled={busy} onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing &&
                !window.matchMedia('(pointer: coarse)').matches) {
              event.preventDefault()
              void send()
            }
          }} />
        <div className="composer-tools">
          <label><span>To</span><select value={actualRecipient} disabled={Boolean(mentionRecipient(draft)) || busy}
            onChange={e => setRecipient(e.target.value as Recipient)}>
            {Object.entries(recipients).map(([key, value]) => <option value={key} key={key}>{value}</option>)}
          </select></label>
          <span className="muted">{thread.project || 'General'}</span>
          {thread.project ? <Button tone="quiet" disabled={busy} onClick={() => setAdvanced(true)}>Engineering objective</Button>
            : <a href="#workspace">Advanced execution</a>}
          <Button tone="primary" type="submit" disabled={busy || !draft.trim()} aria-label="Send message" title="Send message">
            <ArrowUp size={17} /> {busy ? 'Sending…' : 'Send'}</Button>
        </div>
        {actualRecipient === 'team' && <details className="team-options"><summary>Team discussion options</summary>
          <div className="form-grid">
            <Field label="Discussion goal"><select value={teamGoal} disabled={busy} onChange={e => setTeamGoal(e.target.value as TeamGoal | '')}>
              <option value="">Follow the request</option><option value="consensus">Reach a shared conclusion</option>
              <option value="deliverable">Provide the requested deliverable</option>
            </select></Field>
            <Field label="Optional total invocation allowance"><input type="number" min={1} max={1000000}
              placeholder="No ceiling" value={ceiling} disabled={busy} onChange={e => setCeiling(e.target.value)} /></Field>
          </div></details>}
        <p className="composer-note">Send authorizes {actualRecipient === 'team'
          ? ceiling === '1' ? 'one discussion call. Further turns require approval' : 'up to two discussion calls. Further turns require approval'
          : 'one discussion call'}.
          {actualRecipient !== 'codex' && ' Antigravity uses plan mode with native terminal sandboxing. Desktop-account file access remains possible.'}
          {' '}Use @Codex, @Antigravity or @Team to address a message.</p>
      </form>}
    {(locked || advanced) && <ErrorText>{error}</ErrorText>}
  </div>
}
