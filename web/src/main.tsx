import { useEffect, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { Activity, ArrowRight, CircleDot, FolderGit2, GitBranch, History, LayoutDashboard,
  LockKeyhole, LogOut, PanelLeft, Settings, SquareTerminal, TrendingUp } from 'lucide-react'
import { api, isActive, useLoad, type Detail, type Overview, type Project, type ThreadSummary } from './api'
import { ProjectsPage, SettingsPage, Workspace } from './forms'
import { HistoryPage, OverviewPage, RunPage, UsagePage } from './runs'
import { Blank, Button, ErrorText, Field, NewAssignment, PageTop, Panel } from './ui'
import { Chat, NewChat, ThreadNavigation } from './studio'
import './style.css'

const navigation = [
  ['projects', 'Projects', FolderGit2], ['live', 'Activity', Activity],
  ['history', 'History', History], ['usage', 'Usage', TrendingUp], ['settings', 'Settings', Settings],
  ['workspace', 'Advanced execution', SquareTerminal], ['overview', 'Overview', LayoutDashboard],
] as const
type Page = typeof navigation[number][0] | 'chat'

function Brand() {
  return <div className="brand"><span className="brand-mark"><GitBranch size={21} strokeWidth={2.1} /></span>
    <div><strong>AgentBridge Studio</strong></div></div>
}

function Login({ signedIn }: { signedIn: () => void }) {
  const [key, setKey] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const login = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true); setError('')
    try { await api('/login', 'POST', { key }); setKey(''); signedIn() }
    catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }
  return <main className="login">
    <div className="login-box">
      <Brand />
      <div><h1>Sign in</h1><p>Use the local access key generated when Studio starts.</p></div>
      <form onSubmit={login} className="stack">
        <Field label="Local access key"><input type="password" autoComplete="current-password"
          required value={key} onChange={e => setKey(e.target.value)} /></Field>
        <ErrorText>{error}</ErrorText>
        <Button type="submit" tone="primary" disabled={busy}><LockKeyhole size={15} /> {busy ? 'Signing in…' : 'Sign in'}</Button>
      </form>
      <p className="key-location"><code>.agentbridge-web/access-key</code></p>
    </div>
  </main>
}

function readRoute() {
  const [name, id, project] = window.location.hash.replace('#', '').split('/')
  const page: Page = navigation.some(item => item[0] === name) ? name as Page : 'chat'
  const valid = page === 'chat' ? /^[a-f0-9]{32}$/ : /^\d{8}T\d{6}Z-[a-f0-9]{32}$/
  return { page, id: valid.test(id || '') ? id : undefined, project: id === 'new' ? project : undefined }
}

function Dashboard({ signedOut }: { signedOut: () => void }) {
  const [route, setRoute] = useState(readRoute)
  const [draft, setDraft] = useState<Detail>()
  const [revision, setRevision] = useState(0)
  const [sidebarOpen, setSidebarOpen] = useState(() => !window.matchMedia('(max-width: 760px)').matches)
  const threads = useLoad<ThreadSummary[]>('/conversations?r=' + revision)
  const archive = useLoad<string[]>('/archived-projects?r=' + revision)
  const projects = useLoad<Record<string, Project>>('/projects?r=' + revision)
  useEffect(() => {
    let previous = readRoute().page
    const update = () => {
      const next = readRoute()
      if (previous === 'projects') setRevision(value => value + 1)
      previous = next.page
      setRoute(next)
    }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  const go = (page: Page, id?: string) => { window.location.hash = page + (id ? '/' + id : '') }
  const changed = () => setRevision(value => value + 1)
  const closeOnMobile = () => { if (window.matchMedia('(max-width: 760px)').matches) setSidebarOpen(false) }
  const projectArchived = (name: string) => Boolean(archive.data?.includes(name))
  const activeProjects = Object.keys(projects.data || {}).filter(name => !projectArchived(name)).sort()
  const selectedProject = activeProjects.find(name => encodeURIComponent(name) === route.project)
  const reuse = (detail: Detail) => { setDraft(detail); go('workspace') }
  const workspace = () => { setDraft(undefined); go('workspace') }
  const end = async () => {
    try { await api('/logout', 'POST') }
    finally { signedOut() }
  }
  const title = route.page === 'chat' ? 'Chat' : navigation.find(item => item[0] === route.page)?.[1]
  let view
  switch (route.page) {
    case 'chat': view = route.id ? <Chat key={route.id} id={route.id} projectArchived={projectArchived} changed={changed} />
      : <NewChat key={selectedProject || 'new'} projects={activeProjects}
        selected={selectedProject} open={id => { changed(); go('chat', id) }} />; break
    case 'projects': view = <ProjectsPage />; break
    case 'workspace': view = <Workspace key={draft?.id || 'blank'} reuse={draft} open={id => go('live', id)} />; break
    case 'live': view = route.id ? <RunPage id={route.id} live back={() => go('history')} reuse={reuse} />
      : <CurrentExecution open={id => go('live', id)} workspace={workspace} />; break
    case 'history': view = route.id ? <RunPage id={route.id} live={false} back={() => go('history')} reuse={reuse} />
      : <HistoryPage open={id => go('history', id)} />; break
    case 'usage': view = <UsagePage />; break
    case 'settings': view = <SettingsPage />; break
    default: view = <OverviewPage open={id => go('history', id)} openLive={id => go('live', id)}
      workspace={workspace} history={() => go('history')} />
  }
  return <div className={'shell' + (sidebarOpen ? ' sidebar-open' : ' sidebar-closed')}>
    {sidebarOpen && <button className="sidebar-scrim" aria-label="Close sidebar" onClick={() => setSidebarOpen(false)} />}
    <aside className="sidebar" id="studio-sidebar" hidden={!sidebarOpen}>
      <a href="#chat" className="brand-link" aria-label="AgentBridge Studio chat" onClick={closeOnMobile}><Brand /></a>
      <ThreadNavigation threads={threads.data || []} projects={projects.data || {}} archived={archive.data || []}
        selected={route.page === 'chat' ? route.id : undefined} close={closeOnMobile} />
      <ErrorText>{threads.error || projects.error || archive.error}</ErrorText>
      <nav aria-label="Studio">
        {navigation.map(([name, label, Icon]) => <a href={'#' + name} key={name}
          className={name === route.page ? 'selected' : ''} aria-current={name === route.page ? 'page' : undefined}
          aria-label={label} title={label} onClick={closeOnMobile}>
          <Icon size={18} strokeWidth={1.8} /><span>{label}</span>
        </a>)}
      </nav>
      <div className="sidebar-bottom"><span className="local-label"><CircleDot size={15} /> Local session</span>
        <Button tone="quiet" aria-label="Sign out" title="Sign out" onClick={() => void end()}><LogOut size={16} /></Button></div>
    </aside>
    <div className="body">
      <header className="topbar"><span>
        <Button tone="quiet" aria-label={sidebarOpen ? 'Collapse sidebar' : 'Open sidebar'} aria-expanded={sidebarOpen}
          aria-controls="studio-sidebar" onClick={() => setSidebarOpen(open => !open)}><PanelLeft size={19} /></Button>
        <strong>{title}</strong></span>
        <span className="top-version">v0.7.2.1</span></header>
      <main className={'content' + (route.page === 'chat' ? ' chat-content' : '')} id="main-content">{view}</main>
    </div>
  </div>
}

function CurrentExecution({ open, workspace }: { open: (id: string) => void; workspace: () => void }) {
  const { data, error } = useLoad<Overview>('/overview', 2500)
  return <>
    <PageTop title="Live execution" text="Monitor the active local run." action={<NewAssignment action={workspace} />} />
    <ErrorText>{error}</ErrorText>
    {data?.active && isActive(data.active)
      ? <Panel title="Active run"><div className="panel-body"><Button onClick={() => open(data.active!.id)}>
        Open {data.active.mode} run <ArrowRight size={15} /></Button></div></Panel>
      : <Panel title="Execution"><Blank>{data ? 'No dashboard run is active.' : 'Checking execution status…'}</Blank></Panel>}
  </>
}

function App() {
  const [session, setSession] = useState<'loading' | 'signed-in' | 'signed-out'>('loading')
  useEffect(() => {
    const end = () => setSession('signed-out')
    window.addEventListener('agentbridge:session-ended', end)
    void api('/session').then(() => setSession('signed-in')).catch(end)
    return () => window.removeEventListener('agentbridge:session-ended', end)
  }, [])
  if (session === 'loading') return <main className="login"><Blank>Opening AgentBridge Studio…</Blank></main>
  return session === 'signed-in' ? <Dashboard signedOut={() => setSession('signed-out')} />
    : <Login signedIn={() => setSession('signed-in')} />
}

createRoot(document.getElementById('root')!).render(<App />)
