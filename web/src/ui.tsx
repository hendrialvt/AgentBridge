import type { ButtonHTMLAttributes, ReactNode } from 'react'
import { Activity, AlertCircle, ArrowUpRight, GitFork, Plus } from 'lucide-react'
import { count, counters, displayTime, human, models, efforts, outcomeLabel, type Agent, type Catalog, type Counts, type Run } from './api'

export function Button({ tone = 'secondary', className = '', ...props }:
  ButtonHTMLAttributes<HTMLButtonElement> & { tone?: 'primary' | 'secondary' | 'danger' | 'quiet' }) {
  return <button className={'button button-' + tone + ' ' + className} type="button" {...props} />
}

export function PageTop({ title, text, action }: { title: string; text: string; action?: ReactNode }) {
  return <header className="page-top"><div><h1>{title}</h1><p>{text}</p></div>{action}</header>
}

export function Panel({ title, action, children, className = '' }:
  { title: string; action?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={'panel ' + className}>
    <header className="panel-header"><h2>{title}</h2>{action}</header>{children}
  </section>
}

export function ErrorText({ children }: { children?: ReactNode }) {
  return children ? <div role="alert" className="error-message"><AlertCircle size={16} />{children}</div> : null
}

export function Blank({ children }: { children: ReactNode }) {
  return <div className="empty"><Activity size={18} />{children}</div>
}

export function Badge({ state }: { state?: string | null }) {
  const value = state || 'pending'
  const tone = ['approved', 'approve', 'available', 'running', 'completed', 'objective completed', 'passed',
    'proposal approved', 'implementation approved', 'audit passed'].includes(value.toLowerCase()) ? 'good'
    : ['error', 'blocked', 'cancelled', 'interrupted', 'unavailable'].includes(value.toLowerCase()) ? 'bad'
    : ['revision_required', 'invocation_limit', 'invocation limit reached', 'audit_findings', 'cancelling', 'uncertain'].includes(value.toLowerCase()) ? 'warning' : 'muted'
  return <span className={'badge badge-' + tone}><i />{human(value)}</span>
}

export function TokenList({ usage }: { usage?: Counts }) {
  return <dl className="token-list">
    {Object.entries(counters).map(([key, label]) => <div key={key}><dt>{label}</dt>
      <dd>{count(usage?.[key as keyof Counts])}</dd></div>)}
  </dl>
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>
}

export function ModelInput({ agent, value, change, placeholder, catalog, id = agent }: {
  agent: Agent; value: string; change: (value: string) => void; placeholder?: string; catalog?: Catalog; id?: string
}) {
  const choices = catalog?.[agent] || models[agent].map(model => ({ id: model, name: model }))
  return <>
    <input list={'models-' + id} value={value} placeholder={placeholder} onChange={e => change(e.target.value)} />
    <datalist id={'models-' + id}>{choices.map(model => <option key={model.id} value={model.id} label={model.name} />)}</datalist>
  </>
}

export function EffortSelect({ value, change, inherit }: { value: string; change: (value: string) => void; inherit?: boolean }) {
  return <select value={value} onChange={e => change(e.target.value)}>
    {inherit && <option value="">Use default</option>}
    {efforts.map(effort => <option key={effort} value={effort}>{effort}</option>)}
  </select>
}

export function RunTable({ runs, open }: { runs: Run[]; open: (id: string) => void }) {
  return runs.length ? <div className="table-scroll"><table className="data-table">
    <thead><tr><th>Assignment</th><th>Mode</th><th>Outcome</th><th>Calls</th><th>Started</th><th><span className="sr-only">Open</span></th></tr></thead>
    <tbody>{runs.map(run => <tr key={run.id}>
      <td><button type="button" className="table-title" onClick={() => open(run.id)}>{run.assignment || run.id}</button>
        <span className="row-meta"><GitFork size={12} />{run.project || 'AgentBridge'}</span></td>
      <td><span className="mode-label">{run.mode}</span></td>
      <td><Badge state={outcomeLabel(run.mode, run.result.outcome || run.state?.status)} /></td>
      <td className="numeral">{run.result.invocations ?? '—'}</td>
      <td className="time-cell">{displayTime(run.started)}</td>
      <td><Button tone="quiet" aria-label="Open run" onClick={() => open(run.id)}><ArrowUpRight size={15} /></Button></td>
    </tr>)}</tbody>
  </table></div> : <Blank>No matching runs.</Blank>
}

export function NewAssignment({ action }: { action: () => void }) {
  return <Button tone="primary" onClick={action}><Plus size={16} /> New assignment</Button>
}
