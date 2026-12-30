import { sessionLabels } from '../shared/sessionLabels'
import { displayTime } from '../shared/displayTime'
import { useEffect, useState, type FormEvent, type MouseEvent } from 'react'
import {
  ChevronDown,
  ChevronRight,
  Folder,
  FolderPlus,
  LogOut,
  MoreHorizontal,
  Plus,
  Search,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { createPortal } from 'react-dom'
import { isRealApiMode, isOidcMode, isLocalAuthMode, type Workspace, type WorkSession } from '../shared/api'
import { type ThemeId } from '../features/assets/AssetComponents'
import { type RouteId, routes } from './studioModel'

export function CreativeWorkspaceSidebar({
  theme,
  workspaces,
  sessions,
  assetCount,
  memoryCount,
  userName,
  activeRoute,
  selectedSessionId,
  onNewTask,
  onSelectSession,
  onCreateWorkspace,
  onRenameWorkspace,
  onDeleteWorkspace,
  onMergeWorkspace,
  onSplitWorkspace,
  onUpdateSession,
  onNavigate,
  onLogout,
  isOpen,
}: {
  theme: ThemeId
  workspaces: Workspace[]
  sessions: WorkSession[]
  assetCount: number
  memoryCount: number
  userName: string
  activeRoute?: RouteId
  selectedSessionId: string
  onNewTask: (workspaceId?: string) => void
  onSelectSession: (sessionId: string) => void
  onCreateWorkspace: (name: string) => Promise<Workspace>
  onRenameWorkspace: (workspaceId: string, name: string) => Promise<Workspace>
  onDeleteWorkspace: (workspaceId: string) => Promise<number>
  onMergeWorkspace: (workspaceId: string, targetWorkspaceId: string) => Promise<number>
  onSplitWorkspace: (workspaceId: string, name: string, sessionIds: string[]) => Promise<Workspace>
  onUpdateSession: (sessionId: string, changes: { title?: string; archived?: boolean }) => Promise<WorkSession>
  onNavigate: (event: MouseEvent<HTMLAnchorElement>, path: string) => void
  onLogout: () => void
  isOpen: boolean
}) {
  type DialogState = { kind: 'create' } | { kind: 'rename' | 'merge' | 'split'; workspaceId: string }
  type ContextMenuPosition = { top: number; left: number }
  const [searchOpen, setSearchOpen] = useState(false)
  const [filterOpen, setFilterOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('')
  const visibleSessions = sessions.filter((session) =>
    !session.archived && (!filter || session.status === filter)
    && session.title.toLowerCase().includes(query.trim().toLowerCase()))
  const [expandedProjects, setExpandedProjects] = useState<Record<string, boolean>>({})
  const [workspaceMenuId, setWorkspaceMenuId] = useState<string | null>(null)
  const [workspaceMenuPosition, setWorkspaceMenuPosition] = useState<ContextMenuPosition | null>(null)
  const [sessionMenuId, setSessionMenuId] = useState<string | null>(null)
  const [sessionMenuPosition, setSessionMenuPosition] = useState<ContextMenuPosition | null>(null)
  const [dialog, setDialog] = useState<DialogState | null>(null)
  const [dialogName, setDialogName] = useState('')
  const [mergeTargetId, setMergeTargetId] = useState('')
  const [splitSessionIds, setSplitSessionIds] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const workspaceItems = [...workspaces].sort((a, b) => Number(a.isDefault) - Number(b.isDefault))
  const targetWorkspace = selectedSessionId
    ? sessions.find((session) => session.id === selectedSessionId)?.workspaceId
    : undefined
  const newSessionWorkspaceId = targetWorkspace ?? workspaceItems.find((workspace) => workspace.isDefault)?.id
  const dialogWorkspace = dialog && dialog.kind !== 'create'
    ? workspaces.find((workspace) => workspace.id === dialog.workspaceId)
    : undefined
  const splitSessions = dialogWorkspace
    ? sessions.filter((session) => session.workspaceId === dialogWorkspace.id && !session.archived)
    : []
  const workspaceMenu = workspaceMenuId
    ? workspaces.find((workspace) => workspace.id === workspaceMenuId)
    : undefined
  const sessionMenu = sessionMenuId
    ? sessions.find((session) => session.id === sessionMenuId)
    : undefined

  function closeContextMenus() {
    setWorkspaceMenuId(null)
    setWorkspaceMenuPosition(null)
    setSessionMenuId(null)
    setSessionMenuPosition(null)
  }

  function contextMenuPosition(trigger: HTMLButtonElement, estimatedHeight: number): ContextMenuPosition {
    const rect = trigger.getBoundingClientRect()
    const gutter = 8
    const menuWidth = 166
    const below = rect.bottom + 4
    const top = below + estimatedHeight <= window.innerHeight - gutter
      ? below
      : Math.max(gutter, rect.top - estimatedHeight - 4)
    const left = Math.max(gutter, Math.min(rect.right - menuWidth, window.innerWidth - menuWidth - gutter))
    return { top, left }
  }

  function toggleWorkspaceMenu(event: MouseEvent<HTMLButtonElement>, workspaceId: string) {
    if (workspaceMenuId === workspaceId) {
      closeContextMenus()
      return
    }
    setSessionMenuId(null)
    setSessionMenuPosition(null)
    setWorkspaceMenuId(workspaceId)
    setWorkspaceMenuPosition(contextMenuPosition(event.currentTarget, 174))
  }

  function toggleSessionMenu(event: MouseEvent<HTMLButtonElement>, sessionId: string) {
    if (sessionMenuId === sessionId) {
      closeContextMenus()
      return
    }
    setWorkspaceMenuId(null)
    setWorkspaceMenuPosition(null)
    setSessionMenuId(sessionId)
    setSessionMenuPosition(contextMenuPosition(event.currentTarget, 74))
  }

  useEffect(() => {
    if (!workspaceMenuId && !sessionMenuId) return
    const closeForLayoutChange = () => closeContextMenus()
    window.addEventListener('resize', closeForLayoutChange)
    window.addEventListener('scroll', closeForLayoutChange)
    return () => {
      window.removeEventListener('resize', closeForLayoutChange)
      window.removeEventListener('scroll', closeForLayoutChange)
    }
  }, [workspaceMenuId, sessionMenuId])

  function openDialog(next: DialogState) {
    setDialog(next)
    setActionError(null)
    setDialogName(next.kind === 'rename' ? workspaces.find((item) => item.id === next.workspaceId)?.name ?? '' : '')
    setMergeTargetId(workspaces.find((item) => item.id !== (next.kind === 'create' ? '' : next.workspaceId))?.id ?? '')
    setSplitSessionIds([])
    closeContextMenus()
  }

  async function submitDialog(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!dialog) return
    setBusy(true)
    setActionError(null)
    try {
      if (dialog.kind === 'create') await onCreateWorkspace(dialogName)
      else if (dialog.kind === 'rename') await onRenameWorkspace(dialog.workspaceId, dialogName)
      else if (dialog.kind === 'merge') await onMergeWorkspace(dialog.workspaceId, mergeTargetId)
      else await onSplitWorkspace(dialog.workspaceId, dialogName, splitSessionIds)
      setDialog(null)
    } catch (error) {
      setActionError(error instanceof Error ? error.message : '工作区操作失败。')
    } finally {
      setBusy(false)
    }
  }

  async function deleteWorkspace(workspace: Workspace) {
    if (workspace.isDefault) return
    const count = sessions.filter((session) => session.workspaceId === workspace.id).length
    const destination = workspaces.find((item) => item.isDefault)?.name ?? '默认工作区'
    if (!window.confirm(`删除“${workspace.name}”？其中 ${count} 个会话将移至“${destination}”，不会删除对话内容。`)) return
    closeContextMenus()
    try {
      await onDeleteWorkspace(workspace.id)
      setActionError(null)
    } catch (error) {
      setActionError(error instanceof Error ? error.message : '删除工作区失败。')
    }
  }

  async function updateConversation(session: WorkSession, changes: { title?: string; archived?: boolean }) {
    closeContextMenus()
    if (changes.title === undefined) {
      try {
        await onUpdateSession(session.id, changes)
      } catch (error) {
        setActionError(error instanceof Error ? error.message : '会话操作失败。')
      }
      return
    }
    const title = window.prompt('修改会话标题', session.title)
    if (title === null || !title.trim()) return
    try {
      await onUpdateSession(session.id, { title: title.trim() })
    } catch (error) {
      setActionError(error instanceof Error ? error.message : '修改会话标题失败。')
    }
  }

  return (
    <aside className={`conversation-sidebar${isOpen ? ' is-open' : ''}`} aria-label="工作区导航">
      <div className="workspace-sidebar-content">
        <div className="workspace-sidebar-toolbar">
          <strong>工作区</strong>
          <div>
            <button className="sidebar-tool-button" type="button" aria-label="搜索任务" title="搜索任务" aria-expanded={searchOpen} onClick={() => { setSearchOpen(!searchOpen); setQuery('') }}><Search size={15} aria-hidden="true" /></button>
            <button className="sidebar-tool-button" type="button" aria-label="筛选任务" title="筛选任务" aria-expanded={filterOpen} onClick={() => { setFilterOpen(!filterOpen); setFilter('') }}><SlidersHorizontal size={15} aria-hidden="true" /></button>
            <button className="sidebar-tool-button" type="button" aria-label="新建工作区" title="新建工作区" onClick={() => openDialog({ kind: 'create' })}><FolderPlus size={15} aria-hidden="true" /></button>
            <button className="sidebar-tool-button" type="button" aria-label="新建会话" title="新建会话" onClick={() => { setQuery(''); setFilter(''); onNewTask(newSessionWorkspaceId) }}><Plus size={15} aria-hidden="true" /></button>
          </div>
        </div>
        {searchOpen && <input className="session-query" autoFocus type="search" aria-label="搜索会话标题"
          placeholder="搜索会话标题" value={query} onChange={(event) => setQuery(event.target.value)} />}
        {filterOpen && <select className="session-query" aria-label="按任务状态筛选" value={filter} onChange={(event) => setFilter(event.target.value)}>
          <option value="">全部状态</option>
          {Object.entries(sessionLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>}
        <div className="workspace-tree" aria-label="工作区项目">
          {workspaceItems.map((workspace) => {
            const expanded = expandedProjects[workspace.id] !== false
            const workspaceSessions = visibleSessions.filter((session) => session.workspaceId === workspace.id)
            if ((query || filter) && !workspaceSessions.length) return null
            return (
              <section className="workspace-tree-group" key={workspace.id}>
                <div className="workspace-folder-row">
                  <button className="workspace-tree-folder" type="button" aria-expanded={expanded} onClick={() => setExpandedProjects((current) => ({ ...current, [workspace.id]: !expanded }))}>
                  {expanded ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronRight size={13} aria-hidden="true" />}
                  <Folder size={15} aria-hidden="true" />
                    <span>{workspace.name}</span>
                  </button>
                  <button className="sidebar-tool-button workspace-menu-trigger" type="button" aria-label={`管理工作区 ${workspace.name}`} title={`管理工作区 ${workspace.name}`} aria-expanded={workspaceMenuId === workspace.id} onClick={(event) => toggleWorkspaceMenu(event, workspace.id)}><MoreHorizontal size={15} aria-hidden="true" /></button>
                </div>
                {expanded && workspaceSessions.length > 0 && (
                  <div className="workspace-conversation-list">
                    {workspaceSessions.map((session) => (
                      <div className="workspace-session-row" key={session.id}>
                        <button className={`conversation-item workspace-conversation${session.id === selectedSessionId ? ' is-active' : ''}`} type="button" aria-pressed={session.id === selectedSessionId} onClick={() => onSelectSession(session.id)}>
                          <span className={`conversation-status ${session.status}`} aria-hidden="true" />
                          <span className="conversation-item-copy"><strong>{session.title}</strong><small>{session.imageCount > 0 && `${session.imageCount} 张图片 · `}{displayTime(session.updatedAt)}</small></span>
                        </button>
                        <button className="sidebar-tool-button session-menu-trigger" type="button" aria-label={`管理会话 ${session.title}`} title={`管理会话 ${session.title}`} aria-expanded={sessionMenuId === session.id} onClick={(event) => toggleSessionMenu(event, session.id)}><MoreHorizontal size={14} aria-hidden="true" /></button>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )
          })}
          {!visibleSessions.length && <p className="sidebar-empty">{query || filter ? '没有匹配的会话' : '还没有任务会话'}</p>}
        </div>
        {workspaceMenu && workspaceMenuPosition && createPortal(
          <div className="workspace-context-menu is-portal" data-theme={theme} role="menu" style={workspaceMenuPosition}>
            <button type="button" role="menuitem" onClick={() => openDialog({ kind: 'rename', workspaceId: workspaceMenu.id })}>重命名工作区</button>
            <button type="button" role="menuitem" onClick={() => openDialog({ kind: 'merge', workspaceId: workspaceMenu.id })} disabled={workspaceMenu.isDefault}>合并到…</button>
            <button type="button" role="menuitem" onClick={() => openDialog({ kind: 'split', workspaceId: workspaceMenu.id })}>拆分会话…</button>
            <button type="button" role="menuitem" onClick={() => { closeContextMenus(); onNewTask(workspaceMenu.id) }}>在此新建会话</button>
            <button type="button" role="menuitem" className="danger-menu-item" onClick={() => void deleteWorkspace(workspaceMenu)} disabled={workspaceMenu.isDefault}>删除工作区…</button>
          </div>,
          document.body,
        )}
        {sessionMenu && sessionMenuPosition && createPortal(
          <div className="workspace-context-menu session-context-menu is-portal" data-theme={theme} role="menu" style={sessionMenuPosition}>
            <button type="button" role="menuitem" onClick={() => void updateConversation(sessionMenu, { title: sessionMenu.title })}>重命名会话</button>
            <button type="button" role="menuitem" onClick={() => void updateConversation(sessionMenu, { archived: true })}>归档会话</button>
          </div>,
          document.body,
        )}
        {actionError && <p className="sidebar-action-error" role="alert">{actionError}</p>}
        <div className="sidebar-section-title"><span>任务记录</span><a className={activeRoute === 'sessions' ? 'is-active' : ''} aria-current={activeRoute === 'sessions' ? 'page' : undefined} href="/sessions" onClick={(event) => onNavigate(event, '/sessions')}>全部</a></div>
        <nav className="workspace-nav" aria-label="主导航">
          {routes.filter((route) => route.id !== 'workspace' && route.id !== 'sessions').map(({ id, path, label, icon: Icon }) => (
            <a className={activeRoute === id ? 'is-active' : ''} aria-current={activeRoute === id ? 'page' : undefined} aria-label={label} title={label} href={path} key={id} onClick={(event) => onNavigate(event, path)}>
              <Icon size={16} aria-hidden="true" /><span>{label}</span>
              {id === 'assets' && <small>{assetCount}</small>}
              {id === 'memory' && <small>{memoryCount}</small>}
            </a>
          ))}
        </nav>
        <div className="workspace-account" data-local-auth={isLocalAuthMode() ? 'true' : 'false'}>
          <span className="account-avatar" aria-hidden="true">{userName.slice(0, 1).toUpperCase()}</span>
          <span className="account-copy"><strong>{userName}</strong><small>{isRealApiMode() ? '创作账号' : isOidcMode() ? 'OIDC 登录 / Mock 业务' : '演示账号'}</small></span>
          <button className="panel-toggle" type="button" aria-label="退出登录" title="退出登录" onClick={onLogout}><LogOut size={16} aria-hidden="true" /></button>
        </div>
      </div>
      {dialog && <div className="workspace-dialog-backdrop">
        <section className="workspace-dialog" role="dialog" aria-modal="true" aria-labelledby="workspace-dialog-title">
          <header><h2 id="workspace-dialog-title">{dialog.kind === 'create' ? '新建工作区' : dialog.kind === 'rename' ? '重命名工作区' : dialog.kind === 'merge' ? '合并工作区' : '拆分会话'}</h2><button className="download-icon-button" type="button" aria-label="关闭" onClick={() => setDialog(null)}><X size={16} aria-hidden="true" /></button></header>
          <form onSubmit={(event) => void submitDialog(event)}>
            {dialog.kind === 'merge' ? <label className="workspace-dialog-field"><span>合并到</span><select value={mergeTargetId} onChange={(event) => setMergeTargetId(event.target.value)} required>
              {workspaceItems.filter((item) => item.id !== dialog.workspaceId).map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}
            </select></label> : <label className="workspace-dialog-field"><span>{dialog.kind === 'split' ? '新工作区名称' : '工作区名称'}</span><input autoFocus value={dialogName} onChange={(event) => setDialogName(event.target.value)} maxLength={120} required /></label>}
            {dialog.kind === 'split' && <fieldset className="workspace-split-list"><legend>选择要移动的会话</legend>{splitSessions.length ? splitSessions.map((session) => <label key={session.id}><input type="checkbox" checked={splitSessionIds.includes(session.id)} onChange={(event) => setSplitSessionIds((current) => event.target.checked ? [...current, session.id] : current.filter((id) => id !== session.id))} /><span>{session.title}</span></label>) : <p>此工作区没有可拆分的活跃会话。</p>}</fieldset>}
            {dialog.kind === 'merge' && <p className="workspace-dialog-note">“{dialogWorkspace?.name}”中的会话将整体移入目标工作区，源工作区随后删除。</p>}
            {actionError && <p className="workspace-dialog-error" role="alert">{actionError}</p>}
            <footer><button className="secondary-action" type="button" onClick={() => setDialog(null)} disabled={busy}>取消</button><button className="primary-action" type="submit" disabled={busy || (dialog.kind === 'split' && !splitSessionIds.length)}>{busy ? '处理中…' : dialog.kind === 'merge' ? '合并' : dialog.kind === 'split' ? '创建并移动' : '保存'}</button></footer>
          </form>
        </section>
      </div>}
    </aside>
  )
}
