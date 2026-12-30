import { useCallback, useEffect, useRef, useState, type MouseEvent } from 'react'
import { createPortal } from 'react-dom'
import { getApiClient, isRealApiMode, isOidcMode, type SessionMessage, type SessionMessageAttachment, type Task, type WorkflowId, type WorkSession } from '../shared/api'
import { LoginPage } from '../features/auth/LoginPage'
import { MemoryManager } from '../features/memory/MemoryManager'
import { SessionList } from '../features/sessions/SessionList'
import { SettingsPage } from '../features/settings/SettingsPage'
import { AssetLibrary, ImageLightbox, type LightboxTarget, type ThemeId } from '../features/assets/AssetComponents'
import { WorkspaceHome } from './WorkspaceHome'
import { routes, type LoadState, type PagePayload, type WorkflowUiState } from './studioModel'
import './App.css'

type AppLocation = { pathname: string; search: string }

function getCurrentLocation(): AppLocation {
  return { pathname: window.location.pathname, search: window.location.search }
}

const api = getApiClient()

function taskUiState(task: Task): WorkflowUiState {
  if (task.state === 'awaiting_confirmation') return { status: 'confirmation', task }
  if (task.state === 'succeeded') return { status: 'succeeded', task, downloadReady: false }
  if (task.state === 'cancelled') return { status: 'cancelled', task }
  if (task.state === 'failed') return { status: 'error', message: task.error?.message ?? '任务执行失败。', task }
  return { status: 'processing', task }
}

function appendSessionMessage(messages: SessionMessage[], message: SessionMessage): SessionMessage[] {
  if (messages.some((item) => item.id === message.id || (
    item.taskId === message.taskId && item.role === message.role && item.content === message.content
  ))) return messages
  return [...messages, message]
}

function mergeSessionMessages(serverMessages: SessionMessage[], localMessages: SessionMessage[]): SessionMessage[] {
  return serverMessages.map((message) => {
    if (!message.taskId) return message
    const local = localMessages.find((item) => (
      item.taskId === message.taskId
      && item.role === message.role
      && item.content === message.content
      && item.attachments?.length
    ))
    return local ? { ...message, attachments: local.attachments } : message
  })
}

function App() {
  const [location, setLocation] = useState<AppLocation>(getCurrentLocation)
  const [retry, setRetry] = useState(0)
  const [loginError, setLoginError] = useState<string | null>(null)
  const [isLoggingIn, setIsLoggingIn] = useState(false)
  const [workflowState, setWorkflowState] = useState<WorkflowUiState>({ status: 'idle' })
  const [sessionMessages, setSessionMessages] = useState<SessionMessage[]>([])
  const [sessionTasks, setSessionTasks] = useState<Task[]>([])
  const [lastImageTask, setLastImageTask] = useState<Task | null>(null)
  const [streamingResponseTaskId, setStreamingResponseTaskId] = useState<string | null>(null)
  const [lightboxTarget, setLightboxTarget] = useState<LightboxTarget | null>(null)
  const [downloadFeedback, setDownloadFeedback] = useState<{ ready: boolean; error?: string }>({ ready: false })
  const [theme, setTheme] = useState<ThemeId>(() => window.localStorage.getItem('imggen-theme') === 'light' ? 'light' : 'dark')
  const closeImageLightbox = useCallback(() => setLightboxTarget(null), [])
  const handleResponseStreamComplete = useCallback((taskId: string) => {
    setStreamingResponseTaskId((current) => current === taskId ? null : current)
  }, [])
  const cancelledTaskIds = useRef(new Set<string>())
  const taskWatchController = useRef<AbortController | null>(null)
  const pendingSessionRef = useRef<WorkSession | null>(null)
  const pendingWorkspaceIdRef = useRef<string | undefined>(undefined)
  const localTaskSessionRef = useRef<{ sessionId: string; taskId: string } | null>(null)
  const pathname = location.pathname
  const locationKey = `${location.pathname}${location.search}`
  const [loadState, setLoadState] = useState<LoadState>({ locationKey, retry: 0, status: 'loading' })
  const pageState: LoadState = loadState.locationKey === locationKey && loadState.retry === retry
    ? loadState
    : { locationKey, retry, status: 'loading' }
  const activeRoute = routes.find((route) => route.path === pathname)
  const nextPath = new URLSearchParams(location.search).get('next') || '/'

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    window.localStorage.setItem('imggen-theme', theme)
  }, [theme])

  useEffect(() => {
    const handlePopState = () => {
      setLocation(getCurrentLocation())
      setRetry(0)
    }
    window.addEventListener('popstate', handlePopState)
    return () => window.removeEventListener('popstate', handlePopState)
  }, [])

  useEffect(() => {
    const handleUnauthorized = () => {
      if (window.location.pathname === '/login') return
      const current = `${window.location.pathname}${window.location.search}`
      const query = new URLSearchParams({ next: current })
      if (isOidcMode()) query.set('auth', 'oidc')
      const redirect = `/login?${query.toString()}`
      window.history.replaceState({}, '', redirect)
      setLocation(getCurrentLocation())
    }
    window.addEventListener('imggen:unauthorized', handleUnauthorized)
    return () => window.removeEventListener('imggen:unauthorized', handleUnauthorized)
  }, [])

  useEffect(() => {
    if (pathname === '/login') return undefined
    let cancelled = false
    async function loadPage() {
      try {
        const session = await api.getSession()
        if (!session.authenticated) {
          const returnParams = new URLSearchParams(location.search)
          returnParams.delete('mock')
          const returnQuery = returnParams.toString()
          const returnTo = `${pathname}${returnQuery ? `?${returnQuery}` : ''}`
          const query = new URLSearchParams({ next: returnTo })
          if (isOidcMode()) query.set('auth', 'oidc')
          const redirect = `/login?${query.toString()}`
          window.history.replaceState({}, '', redirect)
          if (!cancelled) {
            setLocation(getCurrentLocation())
            setLoginError(null)
          }
          return
        }
        const [sessions, workspaces, assets, memories] = await Promise.all([
          api.listSessions(true),
          api.listWorkspaces(),
          api.listAssets(),
          api.listMemories(),
        ])
        const data: Omit<PagePayload, 'user'> = { sessions, workspaces, assets, memories }

        if (!cancelled) {
          setLoadState({ locationKey, retry, status: 'ready', data: { user: session.user, ...data } })
        }
      } catch (error) {
        if (!cancelled) {
          setLoadState({
            locationKey,
            retry,
            status: 'error',
            message: error instanceof Error ? error.message : '请求失败，请稍后重试。',
          })
        }
      }
    }

    void loadPage()
    return () => { cancelled = true }
  }, [location.search, locationKey, pathname, retry])

  const selectedSessionId = new URLSearchParams(location.search).get('session')
    || (pageState.status === 'ready' ? pageState.data.sessions?.find((session) => !session.archived)?.id ?? '' : '')

  useEffect(() => {
    if (!isRealApiMode() || pathname !== '/' || pageState.status !== 'ready' || !selectedSessionId) return undefined
    let cancelled = false
    const controller = new AbortController()
    if (localTaskSessionRef.current?.sessionId !== selectedSessionId) taskWatchController.current?.abort()
    void api.getSessionDetails(selectedSessionId).then((detail) => {
      if (cancelled) return
      setSessionMessages((current) => mergeSessionMessages(detail.messages, current))
      setSessionTasks(detail.tasks)
      const latestImage = detail.tasks.findLast((task) => task.state === 'succeeded' && task.output)
      setLastImageTask(latestImage ?? null)
      setDownloadFeedback({ ready: false })
      if (localTaskSessionRef.current?.sessionId === selectedSessionId) return
      const latest = detail.tasks.at(-1)
      setWorkflowState(latest ? taskUiState(latest) : { status: 'idle' })
      if (!latest) return
      if (!['awaiting_confirmation', 'succeeded', 'failed', 'cancelled'].includes(latest.state)) {
        taskWatchController.current = controller
        void api.watchTask(latest.id, (task) => {
          if (cancelled) return
          setWorkflowState(taskUiState(task))
          if (task.state === 'succeeded' && task.output) {
            setLastImageTask(task)
            setDownloadFeedback({ ready: false })
          }
        }, controller.signal).then((task) => {
          if (cancelled || !task) return
          setWorkflowState(taskUiState(task))
          if (task.state === 'succeeded') {
            if (task.output) {
              setLastImageTask(task)
              setDownloadFeedback({ ready: false })
            }
            void api.getSessionDetails(selectedSessionId).then((current) => {
              if (!cancelled) setSessionMessages((messages) => mergeSessionMessages(current.messages, messages))
            }).catch(() => undefined)
          }
        }).catch((error) => {
          if (!cancelled) setWorkflowState({ status: 'error', message: error instanceof Error ? error.message : '任务状态恢复失败。' })
        })
      }
    }).catch((error) => {
      if (!cancelled) setWorkflowState({ status: 'error', message: error instanceof Error ? error.message : '无法读取会话记录。' })
    })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [locationKey, pageState.status, pathname, selectedSessionId])

  function updateLocation(path: string, replace = false) {
    const target = new URL(path, window.location.origin)
    if (target.pathname !== '/') setStreamingResponseTaskId(null)
    const currentParams = new URLSearchParams(window.location.search)
    for (const key of ['api', 'auth']) {
      if (!target.searchParams.has(key) && currentParams.has(key)) target.searchParams.set(key, currentParams.get(key) ?? '')
    }
    const nextLocation = `${target.pathname}${target.search}`
    if (`${window.location.pathname}${window.location.search}` === nextLocation) return
    if (replace) window.history.replaceState({}, '', nextLocation)
    else window.history.pushState({}, '', nextLocation)
    setLocation({ pathname: target.pathname, search: target.search })
    setRetry(0)
  }

  function navigate(event: MouseEvent<HTMLAnchorElement>, path: string) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    updateLocation(path)
  }

  function handleSelectSession(sessionId: string) {
    if (sessionId === selectedSessionId) {
      if (pathname !== '/') updateLocation(`/?session=${encodeURIComponent(sessionId)}`)
      return
    }
    taskWatchController.current?.abort()
    pendingSessionRef.current = null
    localTaskSessionRef.current = null
    setStreamingResponseTaskId(null)
    setWorkflowState({ status: 'idle' })
    setSessionMessages([])
    setSessionTasks([])
    setLastImageTask(null)
    updateLocation(`/?session=${encodeURIComponent(sessionId)}`)
  }

  function rememberSessionTask(task: Task) {
    setSessionTasks((current) => [...current.filter((item) => item.id !== task.id), task]
      .sort((left, right) => left.createdAt.localeCompare(right.createdAt)))
  }

  async function handleLogin(switchAccount = false) {
    setIsLoggingIn(true)
    setLoginError(null)
    try {
      const returnTarget = new URL(nextPath, window.location.origin)
      const currentParams = new URLSearchParams(window.location.search)
      for (const key of ['api', 'auth']) {
        if (!returnTarget.searchParams.has(key) && currentParams.has(key)) returnTarget.searchParams.set(key, currentParams.get(key) ?? '')
      }
      const redirecting = await api.beginLogin(`${returnTarget.pathname}${returnTarget.search}`, { switchAccount })
      if (!redirecting) updateLocation(`${returnTarget.pathname}${returnTarget.search}`)
    } catch (error) {
      setLoginError(error instanceof Error ? error.message : '登录失败，请稍后重试。')
    } finally {
      setIsLoggingIn(false)
    }
  }

  async function handleLogout() {
    try {
      await api.logout()
      pendingSessionRef.current = null
      localTaskSessionRef.current = null
      setLoginError(null)
      updateLocation(isOidcMode() ? '/login?next=%2F&auth=oidc' : '/login?next=%2F')
    } catch (error) {
      setLoginError(error instanceof Error ? error.message : '退出登录失败，请稍后重试。')
    }
  }

  async function watchTask(taskId: string, fallbackTask: Task) {
    taskWatchController.current?.abort()
    const controller = new AbortController()
    taskWatchController.current = controller
    const finalTask = await api.watchTask(taskId, (latest) => {
      if (cancelledTaskIds.current.has(taskId)) return
      const task = {
        ...fallbackTask,
        ...latest,
        prompt: latest.prompt || fallbackTask.prompt,
        plan: latest.plan ?? fallbackTask.plan,
        workflow: latest.workflow ?? fallbackTask.workflow,
        activity: latest.activity ?? fallbackTask.activity,
        imageGeneration: latest.imageGeneration ?? fallbackTask.imageGeneration,
      }
      if (task.state === 'succeeded') setStreamingResponseTaskId(task.id)
      setWorkflowState(taskUiState(task))
      rememberSessionTask(task)
      if (task.state === 'succeeded' && task.output) {
        setLastImageTask(task)
        setDownloadFeedback({ ready: false })
      }
    }, controller.signal)
    if (finalTask && !cancelledTaskIds.current.has(taskId) && !controller.signal.aborted) {
      const completedTask = { ...fallbackTask, ...finalTask }
      if (finalTask.state === 'succeeded') setStreamingResponseTaskId(completedTask.id)
      setWorkflowState(taskUiState(completedTask))
      rememberSessionTask(completedTask)
      if (finalTask.state === 'succeeded') {
        if (completedTask.output) {
          setLastImageTask(completedTask)
          setDownloadFeedback({ ready: false })
        }
        if (completedTask.responseMessage) {
          setSessionMessages((current) => appendSessionMessage(current, {
            id: `local-assistant-${completedTask.id}`,
            role: 'assistant',
            content: completedTask.responseMessage ?? '',
            createdAt: new Date().toISOString(),
            taskId: completedTask.id,
          }))
        }
        if (isRealApiMode() && completedTask.sessionId) {
          try {
            const detail = await api.getSessionDetails(completedTask.sessionId)
            setSessionMessages((current) => mergeSessionMessages(detail.messages, current))
          } catch {
            // Keep the local result message if the history refresh is temporarily unavailable.
          }
        }
        const assets = await api.listAssets()
        setLoadState((current) => current.status === 'ready'
          ? { ...current, data: { ...current.data, assets } }
          : current)
      }
    }
  }

  async function handleSubmitTurn(
    sessionId: string,
    message: string,
    workflow: WorkflowId,
    inputAssetIds: string[],
    requireConfirmation: boolean,
    attachments: SessionMessageAttachment[] = [],
  ) {
    setStreamingResponseTaskId(null)
    setWorkflowState({ status: 'submitting' })
    let createdSession: WorkSession | null = null
    try {
      let targetSessionId = sessionId
      if (!targetSessionId) {
        createdSession = pendingSessionRef.current ?? await api.createSession(
          message.slice(0, 100), pendingWorkspaceIdRef.current,
        )
        pendingSessionRef.current = createdSession
        pendingWorkspaceIdRef.current = undefined
        targetSessionId = createdSession.id
      }
      const task = await api.submitTurn(targetSessionId, {
        message,
        workflow: isRealApiMode() ? null : workflow,
        inputAssetIds,
        requireConfirmation,
      })
      cancelledTaskIds.current.delete(task.id)
      localTaskSessionRef.current = { sessionId: targetSessionId, taskId: task.id }
      const submittedSession = createdSession
      if (submittedSession) {
        pendingSessionRef.current = null
        setLoadState((current) => current.status === 'ready'
          ? { ...current, data: { ...current.data, sessions: [submittedSession, ...(current.data.sessions ?? [])] } }
          : current)
        updateLocation(`/?session=${encodeURIComponent(submittedSession.id)}`)
      }
      setSessionMessages((current) => appendSessionMessage(current, {
        id: `local-user-${task.id}`,
        role: 'user',
        content: task.prompt || message,
        createdAt: task.createdAt || new Date().toISOString(),
        taskId: task.id,
        ...(attachments.length ? { attachments } : {}),
      }))
      void api.getSessionDetails(targetSessionId).then((detail) => {
        setLoadState((current) => current.status === 'ready'
          ? {
              ...current,
              data: {
                ...current.data,
                sessions: (current.data.sessions ?? []).map((session) => session.id === detail.id
                  ? { ...session, title: detail.title, updatedAt: detail.updatedAt }
                  : session),
              },
            }
          : current)
      }).catch(() => undefined)
      rememberSessionTask(task)
      if (task.state === 'awaiting_confirmation') {
        setWorkflowState({ status: 'confirmation', task })
      } else {
        setWorkflowState({ status: 'processing', task })
        void watchTask(task.id, task).catch((error) => {
          setWorkflowState({ status: 'error', message: error instanceof Error ? error.message : '任务状态读取失败。' })
        })
      }
      return true
    } catch (error) {
      setWorkflowState({ status: 'error', message: error instanceof Error ? error.message : '提交任务失败，请稍后重试。' })
      return false
    }
  }

  async function handleConfirmTask() {
    if (workflowState.status !== 'confirmation') return
    try {
      const task = await api.confirmTask(workflowState.task.id, true)
      setWorkflowState({ status: 'processing', task })
      await watchTask(task.id, { ...workflowState.task, ...task })
    } catch (error) {
      setWorkflowState({ status: 'error', message: error instanceof Error ? error.message : '确认任务失败，请稍后重试。' })
    }
  }

  async function handleCancelTask() {
    if (workflowState.status !== 'confirmation' && workflowState.status !== 'processing') return
    cancelledTaskIds.current.add(workflowState.task.id)
    taskWatchController.current?.abort()
    try {
      const task = await api.cancelTask(workflowState.task.id)
      setWorkflowState({ status: 'cancelled', task })
    } catch (error) {
      setWorkflowState({ status: 'error', message: error instanceof Error ? error.message : '取消任务失败，请稍后重试。' })
    }
  }

  async function handleDownloadResult() {
    if (!lastImageTask?.output) return
    try {
      const { blob, filename } = await api.downloadAsset(lastImageTask.output.assetId)
      const url = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = filename
      document.body.append(anchor)
      anchor.click()
      anchor.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      setDownloadFeedback({ ready: true })
    } catch (error) {
      setDownloadFeedback({ ready: false, error: error instanceof Error ? error.message : '下载失败，请重试。' })
    }
  }

  async function handleDownloadAsset(assetId: string) {
    const { blob, filename } = await api.downloadAsset(assetId)
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    document.body.append(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  async function handleUploadAsset(file: File) {
    const asset = await api.uploadAsset(file, 'input')
    setLoadState((current) => current.status === 'ready'
      ? { ...current, data: { ...current.data, assets: [asset, ...(current.data.assets ?? []).filter((item) => item.id !== asset.id)] } }
      : current)
    return asset
  }

  async function handleDeleteAsset(assetId: string) {
    await api.deleteAsset(assetId)
    setLoadState((current) => current.status === 'ready'
      ? { ...current, data: { ...current.data, assets: (current.data.assets ?? []).filter((asset) => asset.id !== assetId) } }
      : current)
  }

  async function handleDeleteMemory(memoryId: string) {
    await api.deleteMemory(memoryId)
    setLoadState((current) => current.status === 'ready'
      ? { ...current, data: { ...current.data, memories: (current.data.memories ?? []).filter((memory) => memory.id !== memoryId) } }
      : current)
  }

  async function handleCreateMemory(title: string, content: string) {
    const memory = await api.createMemory(title, content)
    setLoadState((current) => current.status === 'ready'
      ? { ...current, data: { ...current.data, memories: [memory, ...(current.data.memories ?? []).filter((item) => item.id !== memory.id)] } }
      : current)
    return memory
  }

  async function handleUpdateMemory(memoryId: string, changes: { title?: string; content?: string; enabled?: boolean }) {
    const memory = await api.updateMemory(memoryId, changes)
    setLoadState((current) => current.status === 'ready'
      ? { ...current, data: { ...current.data, memories: (current.data.memories ?? []).map((item) => item.id === memory.id ? memory : item) } }
      : current)
    return memory
  }

  async function handleSetAllMemoriesEnabled(enabled: boolean) {
    const updated = await api.setAllMemoriesEnabled(enabled)
    setLoadState((current) => current.status === 'ready'
      ? { ...current, data: { ...current.data, memories: (current.data.memories ?? []).map((memory) => ({ ...memory, enabled })) } }
      : current)
    return updated
  }

  async function handleSearchMemories(query: string) {
    return api.listMemories(query)
  }

  async function refreshWorkspaceData() {
    const [workspaces, sessions] = await Promise.all([api.listWorkspaces(), api.listSessions(true)])
    setLoadState((current) => current.status === 'ready'
      ? { ...current, data: { ...current.data, workspaces, sessions } }
      : current)
  }

  async function handleCreateWorkspace(name: string) {
    const workspace = await api.createWorkspace(name)
    await refreshWorkspaceData()
    return workspace
  }

  async function handleRenameWorkspace(workspaceId: string, name: string) {
    const workspace = await api.renameWorkspace(workspaceId, name)
    await refreshWorkspaceData()
    return workspace
  }

  async function handleDeleteWorkspace(workspaceId: string) {
    const result = await api.deleteWorkspace(workspaceId)
    await refreshWorkspaceData()
    return result.movedSessionCount
  }

  async function handleMergeWorkspace(workspaceId: string, targetWorkspaceId: string) {
    const result = await api.mergeWorkspace(workspaceId, targetWorkspaceId)
    await refreshWorkspaceData()
    return result.movedSessionCount
  }

  async function handleSplitWorkspace(workspaceId: string, name: string, sessionIds: string[]) {
    const workspace = await api.splitWorkspace(workspaceId, name, sessionIds)
    await refreshWorkspaceData()
    return workspace
  }

  async function handleUpdateSession(sessionId: string, changes: { title?: string; archived?: boolean }) {
    const session = await api.updateSession(sessionId, changes)
    await refreshWorkspaceData()
    if (changes.archived && pathname === '/' && sessionId === selectedSessionId) {
      setSessionMessages([])
      setSessionTasks([])
      setLastImageTask(null)
      setWorkflowState({ status: 'idle' })
      updateLocation('/')
    }
    return session
  }

  async function handleNewSession(workspaceId?: string) {
    pendingSessionRef.current = null
    pendingWorkspaceIdRef.current = workspaceId
    localTaskSessionRef.current = null
    setStreamingResponseTaskId(null)
    taskWatchController.current?.abort()
    try {
      const session = await api.createSession(undefined, workspaceId)
      pendingWorkspaceIdRef.current = undefined
      setWorkflowState({ status: 'idle' })
      setSessionMessages([])
      setSessionTasks([])
      setLastImageTask(null)
      setLoadState((current) => current.status === 'ready'
        ? { ...current, data: { ...current.data, sessions: [session, ...(current.data.sessions ?? [])] } }
        : current)
      updateLocation(`/?session=${encodeURIComponent(session.id)}`)
    } catch (error) {
      setWorkflowState({ status: 'error', message: error instanceof Error ? error.message : '无法创建新会话。' })
    }
  }

  if (pathname === '/login') {
    return (
      <LoginPage
        error={loginError}
        loading={isLoggingIn}
        showAccountSwitch={isOidcMode()}
        onLogin={() => void handleLogin()}
        onSwitchAccount={() => void handleLogin(true)}
      />
    )
  }

  const pageTitle = activeRoute?.label ?? '页面不存在'
  const pageData = pageState.status === 'ready'
    ? pageState.data
    : { user: null, workspaces: [], sessions: [], assets: [], memories: [] }
  function renderPage() {
    if (pageState.status !== 'ready') return null
    const { sessions = [], assets = [], memories = [] } = pageState.data
    switch (activeRoute?.id) {
      case 'settings':
        return <SettingsPage api={api} theme={theme} onThemeChange={setTheme} />
      case 'sessions':
        return <div className="page-body" data-testid="session-list">
          <SessionList sessions={sessions} onUpdateSession={handleUpdateSession} />
        </div>
      case 'assets':
        return <AssetLibrary assets={assets} isRealApi={isRealApiMode()}
          onDeleteAsset={handleDeleteAsset} onDownloadAsset={handleDownloadAsset}
          onUploadAsset={handleUploadAsset} onViewImage={setLightboxTarget} />
      case 'memory':
        return <MemoryManager memories={memories} isRealApi={isRealApiMode()}
          onCreate={handleCreateMemory} onUpdate={handleUpdateMemory}
          onDelete={handleDeleteMemory} onSetAllEnabled={handleSetAllMemoriesEnabled}
          onSearch={handleSearchMemories} />
      default:
        return null
    }
  }

  return (
    <div className="app-shell is-workspace" data-theme={theme} data-testid="app-shell">
      <WorkspaceHome
        theme={theme}
        activeRoute={activeRoute}
        assets={pageData.assets ?? []}
        memories={pageData.memories ?? []}
        workspaces={pageData.workspaces ?? []}
        navigate={navigate}
        onCancelTask={handleCancelTask}
        onConfirmTask={handleConfirmTask}
        onDownloadResult={handleDownloadResult}
        onDownloadAsset={handleDownloadAsset}
        onUploadAsset={handleUploadAsset}
        onViewImage={setLightboxTarget}
        onLogout={handleLogout}
        onRetryPage={() => setRetry((value) => value + 1)}
        onRetryWorkflow={() => setWorkflowState({ status: 'idle' })}
        onSubmitTurn={handleSubmitTurn}
        lastImageTask={lastImageTask}
        downloadFeedback={downloadFeedback}
        pageState={pageState}
        pageTitle={pageTitle}
        routeContent={renderPage()}
        sessions={pageData.sessions ?? []}
        sessionMessages={sessionMessages}
        sessionTasks={sessionTasks}
        userName={pageData.user?.name ?? '创作者'}
        workflowState={workflowState}
        streamingResponseTaskId={streamingResponseTaskId}
        onResponseStreamComplete={handleResponseStreamComplete}
        selectedSessionId={selectedSessionId ?? ''}
        onSelectSession={handleSelectSession}
        onNewTask={(workspaceId) => void handleNewSession(workspaceId)}
        onCreateWorkspace={handleCreateWorkspace}
        onRenameWorkspace={handleRenameWorkspace}
        onDeleteWorkspace={handleDeleteWorkspace}
        onMergeWorkspace={handleMergeWorkspace}
        onSplitWorkspace={handleSplitWorkspace}
        onUpdateSession={handleUpdateSession}
      />
      {lightboxTarget && createPortal(
        <ImageLightbox key={lightboxTarget.src + lightboxTarget.alt} target={lightboxTarget} onClose={closeImageLightbox} />,
        document.body,
      )}
    </div>
  )
}


export default App
