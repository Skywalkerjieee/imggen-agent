import { Fragment, useCallback, useEffect, useRef, useState, type CSSProperties, type FormEvent, type MouseEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react'
import {
  Archive,
  BrainCircuit,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Clock3,
  Download,
  Expand,
  Folder,
  FolderPlus,
  Images,
  LogIn,
  LogOut,
  LayoutDashboard,
  LoaderCircle,
  MoreHorizontal,
  Moon,
  Paperclip,
  Pencil,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  PlugZap,
  RotateCcw,
  Save,
  Search,
  Settings,
  Sparkles,
  SlidersHorizontal,
  Sun,
  Trash2,
  Upload,
  UserRound,
  X,
  ZoomIn,
  ZoomOut,
  type LucideIcon,
} from 'lucide-react'
import { createPortal } from 'react-dom'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {
  getApiClient,
  isRealApiMode,
  isOidcMode,
  isLocalAuthMode,
  type Asset,
  type Memory,
  type SessionMessage,
  type SessionMessageAttachment,
  type Task,
  type UserSession,
  type UserLLMProfile,
  type WorkflowId,
  type UserLLMSettings,
  type Workspace,
  type WorkSession,
} from '../shared/api'
import './App.css'

type RouteId = 'workspace' | 'sessions' | 'assets' | 'memory' | 'settings'
type Route = { id: RouteId; path: string; label: string; group: string; icon: LucideIcon }
type ThemeId = 'dark' | 'light'
type LightboxTarget = {
  src: string
  alt: string
  selection?: { selected: boolean; disabled?: boolean; onToggle: () => void }
}
type SelectedReference = { asset: Asset; previewUrl: string }

const routes: Route[] = [
  { id: 'workspace', path: '/', label: '创作工作区', group: '工作区', icon: LayoutDashboard },
  { id: 'sessions', path: '/sessions', label: '任务记录', group: '工作区', icon: Archive },
  { id: 'assets', path: '/assets', label: '素材库', group: '资源', icon: Images },
  { id: 'memory', path: '/memory', label: '长期记忆', group: '资源', icon: BrainCircuit },
  { id: 'settings', path: '/settings', label: '设置', group: '系统', icon: Settings },
]

type PagePayload = {
  user: UserSession['user']
  workspaces?: Workspace[]
  sessions?: WorkSession[]
  assets?: Asset[]
  memories?: Memory[]
}

type LoadState =
  | { locationKey: string; retry: number; status: 'loading' }
  | { locationKey: string; retry: number; status: 'error'; message: string }
  | { locationKey: string; retry: number; status: 'ready'; data: PagePayload }

type AppLocation = { pathname: string; search: string }

type WorkflowUiState =
  | { status: 'idle' }
  | { status: 'submitting' }
  | { status: 'confirmation'; task: Task }
  | { status: 'processing'; task: Task }
  | { status: 'succeeded'; task: Task; downloadReady: boolean; downloadError?: string }
  | { status: 'cancelled'; task: Task }
  | { status: 'error'; message: string; task?: Task }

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

async function createImageThumbnail(file: File): Promise<string> {
  const sourceUrl = URL.createObjectURL(file)
  try {
    const image = new Image()
    image.src = sourceUrl
    await image.decode()
    const maxEdge = 112
    const scale = Math.min(1, maxEdge / Math.max(image.naturalWidth, image.naturalHeight))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale))
    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale))
    const context = canvas.getContext('2d')
    if (!context) throw new Error('无法生成参考图缩略图。')
    context.drawImage(image, 0, 0, canvas.width, canvas.height)
    return canvas.toDataURL('image/webp', 0.76)
  } finally {
    URL.revokeObjectURL(sourceUrl)
  }
}

function UserMessageBubble({
  message,
  dataTestId,
}: {
  message: SessionMessage
  dataTestId?: string
}) {
  return (
    <div className="user-message" data-testid={dataTestId}>
      <div className="user-message-bubble">
        <span className="user-message-text">{message.content}</span>
        {message.attachments?.length ? (
          <div className="message-attachments" aria-label="已发送的参考图">
            {message.attachments.map((attachment) => (
              <div className="message-attachment" key={attachment.id} title={attachment.name}>
                <img src={attachment.previewUrl} alt={attachment.name} />
                <small>{attachment.name}</small>
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  )
}

function MarkdownBody({ content }: { content: string }) {
  return <ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown>
}

function AssistantMarkdownMessage({
  content,
  stream = false,
  onStreamComplete,
  output,
  outputs,
  onViewImage,
  dataTestId,
}: {
  content: string
  stream?: boolean
  onStreamComplete?: () => void
  output?: Task['output']
  outputs?: Task['outputs']
  onViewImage?: (target: LightboxTarget) => void
  dataTestId?: string
}) {
  const [visibleLength, setVisibleLength] = useState(stream ? 0 : content.length)
  const messageRef = useRef<HTMLElement>(null)
  const streamCompletedRef = useRef(false)

  useEffect(() => {
    if (!stream || !content.length) return undefined
    const step = Math.max(1, Math.ceil(content.length / 220))
    const timer = window.setInterval(() => {
      setVisibleLength((current) => {
        if (current >= content.length) {
          window.clearInterval(timer)
          return current
        }
        return Math.min(content.length, current + step)
      })
    }, 20)
    return () => window.clearInterval(timer)
  }, [content, stream])

  useEffect(() => {
    if (!stream) return
    const scroller = messageRef.current?.closest('.conversation-scroll') as HTMLElement | null
    if (scroller) scroller.scrollTop = scroller.scrollHeight
  }, [stream, visibleLength])

  useEffect(() => {
    if (!stream || visibleLength < content.length || streamCompletedRef.current) return
    streamCompletedRef.current = true
    onStreamComplete?.()
  }, [content.length, onStreamComplete, stream, visibleLength])

  const visibleContent = stream ? content.slice(0, visibleLength) : content
  const streaming = stream && visibleLength < content.length
  return (
    <article className="assistant-message" data-testid={dataTestId} ref={messageRef} aria-live={stream ? 'polite' : undefined}>
      <div className="assistant-markdown">
        <MarkdownBody content={visibleContent} />
        {streaming && <span className="streaming-cursor" aria-hidden="true" />}
        {(!stream || visibleLength >= content.length) && (outputs?.length ? outputs : output ? [output] : []).map((image) => (
          <button className="inline-result-image" type="button" key={`${image.assetId}-${image.downloadPath}`} aria-label={`放大 ${image.filename}`} onClick={() => onViewImage?.({ src: image.downloadPath, alt: image.filename })}>
            <img src={image.downloadPath} alt={image.filename} />
          </button>
        ))}
      </div>
    </article>
  )
}

function taskOutputs(task: Task): NonNullable<Task['outputs']> {
  return task.outputs?.length ? task.outputs : task.output ? [task.output] : []
}

function isImageTask(task: Task): boolean {
  return taskOutputs(task).length > 0 || task.workflow === 'text_to_image_z_image_turbo' || task.workflow === 'image_edit_qwen_2509'
}

function taskActivityText(task: Task): string {
  const stageLabels: Record<string, string> = {
    classify_intent: '正在理解你的需求……',
    retrieve_context: '正在检索相关上下文……',
    analyze_reference_images: '正在检查参考图像……',
    plan_task: '正在计划……',
    review_task: '正在校验执行参数……',
    approval_gate: '正在等待计划确认……',
    call_comfyui: '正在生成图像……',
    analyze_output: '正在检查图像……',
    reflect_output: '正在修订生成方案……',
    save_memory: '正在整理会话记录……',
    respond: '正在生成回复……',
  }
  if (stageLabels[task.stage]) return stageLabels[task.stage]
  if (task.state === 'accepted' || task.state === 'planning') return '正在计划……'
  if (task.state === 'queued') return isImageTask(task) ? '计划已确认，正在等待图像生成……' : '计划已确认，正在准备回复……'
  if (task.state === 'running') return isImageTask(task) ? '正在生成图像……' : '正在组织回复……'
  return task.stage || '正在处理……'
}

function TaskActivityTrace({ task }: { task: Task }) {
  const entries = task.activity ?? []
  if (!entries.length) return null
  const latestIndex = entries.length - 1
  return (
    <section className="workflow-message task-activity-trace" data-testid="task-activity" aria-label="执行过程">
      <span className="task-activity-heading">执行过程</span>
      <ol>
        {entries.map((entry, index) => {
          const live = entry.phase === 'started' && index === latestIndex
          return (
            <li className={live ? 'is-live' : 'is-complete'} key={`${entry.stage}-${entry.phase}-${entry.occurredAt}-${index}`}>
              <span className="task-activity-dot" aria-hidden="true" />
              <div className="task-activity-copy"><span>{entry.message}</span>
                {entry.details?.map((detail, detailIndex) => <p className="task-activity-detail" key={`${detailIndex}-${detail.slice(0, 24)}`}>{detail}</p>)}
              </div>
            </li>
          )
        })}
      </ol>
    </section>
  )
}

function taskPlanMarkdown(task: Task): string {
  const plan = task.plan?.length ? task.plan : ['理解用户需求', '检查上下文并准备执行']
  return `**计划待确认**\n\n> 用户请求：${task.prompt}\n\n计划已生成，具体如下：\n\n${plan.map((step) => `- ${step}`).join('\n')}`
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
        nextPath={nextPath}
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
  const routeContent: ReactNode = activeRoute && activeRoute.id !== 'workspace' && pageState.status === 'ready' ? (
    <PageView
      route={activeRoute}
      data={pageState.data}
      navigate={navigate}
      workflowState={workflowState}
      onSubmitTurn={handleSubmitTurn}
      onConfirmTask={() => void handleConfirmTask()}
      onCancelTask={() => void handleCancelTask()}
      onRetryWorkflow={() => setWorkflowState({ status: 'idle' })}
      onDownloadResult={() => void handleDownloadResult()}
      onDownloadAsset={handleDownloadAsset}
      onDeleteAsset={handleDeleteAsset}
      onDeleteMemory={handleDeleteMemory}
      onCreateMemory={handleCreateMemory}
      onUpdateMemory={handleUpdateMemory}
      onSetAllMemoriesEnabled={handleSetAllMemoriesEnabled}
      onSearchMemories={handleSearchMemories}
      onUploadAsset={handleUploadAsset}
      onViewImage={setLightboxTarget}
      onLogout={() => void handleLogout()}
      theme={theme}
      onThemeChange={setTheme}
      selectedSessionId={selectedSessionId ?? ''}
      onSelectSession={handleSelectSession}
      onNewTask={(workspaceId) => void handleNewSession(workspaceId)}
      onCreateWorkspace={handleCreateWorkspace}
      onRenameWorkspace={handleRenameWorkspace}
      onDeleteWorkspace={handleDeleteWorkspace}
      onMergeWorkspace={handleMergeWorkspace}
      onSplitWorkspace={handleSplitWorkspace}
      onUpdateSession={handleUpdateSession}
      isRealApi={isRealApiMode()}
    />
  ) : null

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
        routeContent={routeContent}
        sessions={pageData.sessions ?? []}
        sessionMessages={sessionMessages}
        sessionTasks={sessionTasks}
        userName={pageData.user?.name ?? 'Alice'}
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


function CreativeWorkspaceSidebar({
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
            <button className="sidebar-tool-button" type="button" aria-label="搜索任务" title="搜索任务"><Search size={15} aria-hidden="true" /></button>
            <button className="sidebar-tool-button" type="button" aria-label="筛选任务" title="筛选任务"><SlidersHorizontal size={15} aria-hidden="true" /></button>
            <button className="sidebar-tool-button" type="button" aria-label="新建工作区" title="新建工作区" onClick={() => openDialog({ kind: 'create' })}><FolderPlus size={15} aria-hidden="true" /></button>
            <button className="sidebar-tool-button" type="button" aria-label="新建会话" title="新建会话" onClick={() => onNewTask(newSessionWorkspaceId)}><Plus size={15} aria-hidden="true" /></button>
          </div>
        </div>
        <div className="workspace-tree" aria-label="工作区项目">
          {workspaceItems.map((workspace) => {
            const expanded = expandedProjects[workspace.id] !== false
            const workspaceSessions = sessions.filter((session) => session.workspaceId === workspace.id && !session.archived)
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
                          <span className="conversation-item-copy"><strong>{session.title}</strong><small>{session.imageCount} 张图片 · {session.updatedAt}</small></span>
                        </button>
                        <button className="sidebar-tool-button session-menu-trigger" type="button" aria-label={`管理会话 ${session.title}`} title={`管理会话 ${session.title}`} aria-expanded={sessionMenuId === session.id} onClick={(event) => toggleSessionMenu(event, session.id)}><MoreHorizontal size={14} aria-hidden="true" /></button>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )
          })}
          {!sessions.some((session) => !session.archived) && <p className="sidebar-empty">还没有任务会话</p>}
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
          <span className="account-copy"><strong>{userName}</strong><small>{isRealApiMode() ? '真实 API / BFF' : isOidcMode() ? 'OIDC 登录 / Mock 业务' : 'Mock API'}</small></span>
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

function LoginPage({
  error,
  loading,
  nextPath,
  showAccountSwitch,
  onLogin,
  onSwitchAccount,
}: {
  error: string | null
  loading: boolean
  nextPath: string
  showAccountSwitch: boolean
  onLogin: () => void
  onSwitchAccount: () => void
}) {
  return (
    <main className="login-page" data-testid="login-page">
      <section className="login-panel" aria-labelledby="login-title">
        <div className="login-brand">
          <span className="brand-mark" aria-hidden="true"><span>IG</span></span>
          <span className="brand-name">ImgGen Agent</span>
        </div>
        <div className="login-copy">
          <p className="eyebrow">IMGGEN AGENT / ACCESS</p>
          <h1 id="login-title">登录工作台</h1>
          <p>使用受邀的 OIDC 账号继续。登录后将返回 <code>{nextPath}</code>。</p>
        </div>
        {error && <div className="login-error" role="alert"><CircleAlert size={17} aria-hidden="true" /><span>{error}</span></div>}
        <button className="login-action" type="button" onClick={onLogin} disabled={loading} data-testid="oidc-login-button">
          {loading ? <LoaderCircle className="spin" size={17} aria-hidden="true" /> : <LogIn size={17} aria-hidden="true" />}
          <span>{loading ? '正在连接身份提供方…' : '使用 OIDC 登录'}</span>
        </button>
        {showAccountSwitch && (
          <button
            className="login-switch-account"
            type="button"
            onClick={onSwitchAccount}
            disabled={loading}
            data-testid="oidc-switch-account-button"
          >
            <UserRound size={16} aria-hidden="true" />
            <span>更换账号</span>
          </button>
        )}
        <p className="login-note">会话由服务端 Cookie 维护，浏览器不会保存长期 bearer token。</p>
      </section>
    </main>
  )
}

function isImageAsset(asset: Asset) {
  return asset.contentType?.startsWith('image/') === true || /\.(png|jpe?g|webp|gif|avif)$/i.test(asset.name)
}

function ImageLightbox({ target, onClose }: { target: LightboxTarget; onClose: () => void }) {
  const [scale, setScale] = useState(1)
  const [offset, setOffset] = useState({ x: 0, y: 0 })
  const [referenceSelected, setReferenceSelected] = useState(target.selection?.selected ?? false)
  const drag = useRef<{ pointerId: number; startX: number; startY: number; originX: number; originY: number } | null>(null)
  const closeRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    closeRef.current?.focus()
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener('keydown', closeOnEscape)
    }
  }, [onClose])

  function changeScale(factor: number) {
    setScale((current) => Math.min(5, Math.max(0.5, current * factor)))
  }

  return (
    <div className="image-lightbox" role="dialog" aria-modal="true" aria-label={`图像预览：${target.alt}`} data-testid="image-lightbox">
      <div className="image-lightbox-toolbar">
        <div className="image-lightbox-zoom-controls">
          <button type="button" aria-label="缩小图像" title="缩小图像" onClick={() => changeScale(0.85)}><ZoomOut size={18} aria-hidden="true" /></button>
          <span aria-live="polite">{Math.round(scale * 100)}%</span>
          <button type="button" aria-label="放大图像" title="放大图像" onClick={() => changeScale(1.18)}><ZoomIn size={18} aria-hidden="true" /></button>
        </div>
        {target.selection && <button
          className="image-lightbox-selection"
          type="button"
          aria-label={referenceSelected ? '从参考图中移除' : '添加为参考图'}
          aria-pressed={referenceSelected}
          disabled={target.selection.disabled && !referenceSelected}
          title={target.selection.disabled && !referenceSelected ? '最多选择 3 张参考图' : undefined}
          onClick={() => {
            target.selection?.onToggle()
            setReferenceSelected((selected) => !selected)
          }}
        >{referenceSelected ? <Check size={16} aria-hidden="true" /> : <Plus size={16} aria-hidden="true" />}<span>{referenceSelected ? '已选为参考图' : '添加为参考图'}</span></button>}
        <button ref={closeRef} className="image-lightbox-close" type="button" aria-label="关闭图像预览" title="关闭" onClick={onClose}><X size={21} aria-hidden="true" /></button>
      </div>
      <div className="image-lightbox-stage" onWheel={(event) => { event.preventDefault(); changeScale(event.deltaY > 0 ? 0.9 : 1.1) }}>
        <img
          src={target.src}
          alt={target.alt}
          draggable={false}
          style={{ transform: `translate(${offset.x}px, ${offset.y}px) scale(${scale})` }}
          onPointerDown={(event) => {
            if (event.button !== 0) return
            event.currentTarget.setPointerCapture(event.pointerId)
            drag.current = { pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, originX: offset.x, originY: offset.y }
          }}
          onPointerMove={(event) => {
            if (drag.current?.pointerId !== event.pointerId) return
            setOffset({ x: drag.current.originX + event.clientX - drag.current.startX, y: drag.current.originY + event.clientY - drag.current.startY })
          }}
          onPointerUp={(event) => {
            if (drag.current?.pointerId === event.pointerId) drag.current = null
          }}
          onPointerCancel={() => { drag.current = null }}
        />
      </div>
    </div>
  )
}

function ReferenceAssetPicker({
  theme,
  assets,
  selectedAssetIds,
  uploading,
  error,
  onClose,
  onToggle,
  onUpload,
  onViewImage,
}: {
  theme: ThemeId
  assets: Asset[]
  selectedAssetIds: string[]
  uploading: boolean
  error: string | null
  onClose: () => void
  onToggle: (asset: Asset) => void
  onUpload: (file: File) => Promise<void>
  onViewImage: (target: LightboxTarget) => void
}) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const imageAssets = assets.filter((asset) => isImageAsset(asset) && asset.downloadPath)
  const selectedIds = new Set(selectedAssetIds)

  useEffect(() => {
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    closeRef.current?.focus()
    return () => { document.body.style.overflow = previousOverflow }
  }, [])

  return createPortal(
    <div className="reference-picker-backdrop" data-theme={theme} onMouseDown={(event) => {
      if (event.target === event.currentTarget) onClose()
    }}>
      <section
        className="reference-picker-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="reference-picker-title"
        data-testid="reference-picker"
        onKeyDown={(event) => {
          if (event.key === 'Escape') onClose()
        }}
      >
        <header className="reference-picker-heading">
          <div><h2 id="reference-picker-title">添加参考图</h2><p>可选择最多 3 张图像</p></div>
          <button ref={closeRef} className="download-icon-button" type="button" aria-label="关闭参考图选择" onClick={onClose}><X size={17} aria-hidden="true" /></button>
        </header>
        <div className="reference-picker-toolbar">
          <button className="secondary-action reference-picker-upload" type="button" disabled={uploading || selectedAssetIds.length >= 3} onClick={() => fileInputRef.current?.click()}>
            {uploading ? <LoaderCircle className="spin" size={15} aria-hidden="true" /> : <Upload size={15} aria-hidden="true" />}
            <span>{uploading ? '上传中…' : '本地上传'}</span>
          </button>
          <input
            ref={fileInputRef}
            className="reference-picker-file-input"
            data-testid="reference-upload-input"
            type="file"
            accept="image/png,image/jpeg,image/webp"
            disabled={uploading || selectedAssetIds.length >= 3}
            onChange={(event) => {
              const file = event.currentTarget.files?.[0]
              if (file) void onUpload(file)
              event.currentTarget.value = ''
            }}
          />
          <span>或从素材库选择</span>
          <span className="reference-picker-count">已选 {selectedAssetIds.length}/3</span>
        </div>
        {error && <p className="reference-picker-error" role="alert">{error}</p>}
        {imageAssets.length ? <div className="reference-picker-grid">
          {imageAssets.map((asset) => {
            const selected = selectedIds.has(asset.id)
            const disabled = !selected && selectedAssetIds.length >= 3
            return <article className={`reference-picker-card${selected ? ' is-selected' : ''}`} key={asset.id} data-testid="reference-picker-card">
              <div className="reference-picker-image-wrap">
                <button className="reference-picker-image" type="button" aria-label={`放大查看 ${asset.name}`} onClick={() => {
                  if (!asset.downloadPath) return
                  onViewImage({
                    src: asset.downloadPath,
                    alt: asset.name,
                    selection: {
                      selected,
                      disabled,
                      onToggle: () => onToggle(asset),
                    },
                  })
                }}>
                  <img src={asset.downloadPath} alt="" loading="lazy" />
                </button>
                <button
                  className={`reference-picker-selection-mark${selected ? ' is-selected' : ''}${disabled ? ' is-disabled' : ''}`}
                  type="button"
                  aria-label={selected ? `取消选择 ${asset.name} 作为参考图` : `选择 ${asset.name} 作为参考图`}
                  aria-pressed={selected}
                  disabled={disabled}
                  onClick={() => onToggle(asset)}
                >
                  {selected ? <Check size={13} strokeWidth={2.5} /> : null}
                </button>
              </div>
              <div className="reference-picker-card-copy"><strong title={asset.name}>{asset.name}</strong><small>{asset.kind === 'reference' ? '用户上传' : asset.kind === 'image' ? '已生成' : '图像素材'}</small></div>
              <button className="reference-picker-select" type="button" aria-pressed={selected} aria-label={selected ? `移除参考图 ${asset.name}` : `选择参考图 ${asset.name}`} disabled={disabled} onClick={() => onToggle(asset)}>
                {selected ? <Check size={14} aria-hidden="true" /> : <Plus size={14} aria-hidden="true" />}
                <span>{selected ? '已选择' : '选择'}</span>
              </button>
            </article>
          })}
        </div> : <p className="reference-picker-empty">素材库中还没有可用图像，可从本地上传。</p>}
        <footer className="reference-picker-footer">
          <button className="primary-action" type="button" data-testid="reference-picker-done" onClick={onClose}>完成</button>
        </footer>
      </section>
    </div>,
    document.body,
  )
}

function AssetLibrary({
  assets,
  isRealApi,
  onDeleteAsset,
  onDownloadAsset,
  onUploadAsset,
  onViewImage,
}: {
  assets: Asset[]
  isRealApi: boolean
  onDeleteAsset: (assetId: string) => Promise<void>
  onDownloadAsset: (assetId: string) => Promise<void>
  onUploadAsset: (file: File) => Promise<Asset>
  onViewImage: (target: LightboxTarget) => void
}) {
  const [cardSize, setCardSize] = useState(() => Number(window.localStorage.getItem('imggen-asset-card-size')) || 196)
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const imageAssets = assets.filter(isImageAsset)
  const uploadedAssets = imageAssets.filter((asset) => asset.kind === 'reference')
  const generatedAssets = imageAssets.filter((asset) => asset.kind === 'image')
  const otherAssets = assets.filter((asset) => !isImageAsset(asset))

  function updateCardSize(value: number) {
    setCardSize(value)
    window.localStorage.setItem('imggen-asset-card-size', String(value))
  }

  async function upload(file?: File) {
    if (!file) return
    setError(null)
    setUploading(true)
    try {
      await onUploadAsset(file)
    } catch (uploadError) {
      setError(uploadError instanceof Error ? uploadError.message : '素材上传失败。')
    } finally {
      setUploading(false)
    }
  }

  function renderGroup(title: string, groupAssets: Asset[], testId: string) {
    return (
      <section className="asset-group" aria-label={title} data-testid={testId}>
        <div className="asset-group-heading"><h2>{title}</h2><span>{groupAssets.length}</span></div>
        {groupAssets.length ? (
          <div className="asset-card-grid" style={{ '--asset-card-size': `${cardSize}px` } as CSSProperties}>
            {groupAssets.map((asset) => {
              const canPreview = Boolean(asset.downloadPath) && isImageAsset(asset)
              return (
                <article className="asset-card record-row" key={asset.id} data-testid="asset-card">
                  <button className="asset-card-image-button" type="button" aria-label={`查看 ${asset.name}`} disabled={!canPreview} onClick={() => {
                    if (asset.downloadPath) onViewImage({ src: asset.downloadPath, alt: asset.name })
                  }}>
                    <span className="asset-card-image"><Images className="asset-card-placeholder" size={24} aria-hidden="true" />
                      {canPreview && <img src={asset.downloadPath} alt={asset.name} onError={(event) => { event.currentTarget.style.display = 'none' }} />}
                    </span>
                  </button>
                  <div className="asset-card-copy"><strong title={asset.name}>{asset.name}</strong><small>{asset.size || '图片'} · {asset.updatedAt || '刚刚'}</small></div>
                  <div className="asset-card-actions">
                    <button className="download-icon-button" type="button" aria-label={`下载 ${asset.name}`} title={`下载 ${asset.name}`} onClick={() => void onDownloadAsset(asset.id).catch((downloadError: unknown) => setError(downloadError instanceof Error ? downloadError.message : '下载失败。'))}><Download size={14} aria-hidden="true" /></button>
                    <button className="download-icon-button danger-action" type="button" aria-label={`删除 ${asset.name}`} title={`删除 ${asset.name}`} onClick={() => {
                      if (!window.confirm(`确定删除“${asset.name}”吗？`)) return
                      void onDeleteAsset(asset.id).catch((deleteError: unknown) => setError(deleteError instanceof Error ? deleteError.message : '删除失败。'))
                    }}><Trash2 size={14} aria-hidden="true" /></button>
                  </div>
                </article>
              )
            })}
          </div>
        ) : <p className="asset-group-empty">此分类暂无图像</p>}
      </section>
    )
  }

  return (
    <div className="page-body asset-library" data-testid="asset-list">
      <header className="asset-library-toolbar">
        <div className="list-summary">共 {assets.length} 个文件 <span>{isRealApi ? '真实数据' : '模拟数据'}</span></div>
        <div className="asset-library-actions">
          <label className="secondary-action asset-upload-action">
            {uploading ? <LoaderCircle className="spin" size={15} aria-hidden="true" /> : <Upload size={15} aria-hidden="true" />}
            <span>{uploading ? '上传中' : '添加图像'}</span>
            <input type="file" accept="image/png,image/jpeg,image/webp" disabled={uploading} onChange={(event) => { void upload(event.currentTarget.files?.[0]); event.currentTarget.value = '' }} />
          </label>
          <label className="asset-size-control"><SlidersHorizontal size={15} aria-hidden="true" /><span>缩略图</span><input aria-label="缩略图大小" type="range" min="148" max="260" step="28" value={cardSize} onChange={(event) => updateCardSize(Number(event.target.value))} /></label>
        </div>
      </header>
      {error && <div className="error-panel" role="alert"><CircleAlert size={16} aria-hidden="true" /><span>{error}</span></div>}
      {renderGroup('用户上传图像', uploadedAssets, 'uploaded-assets')}
      {renderGroup('生成图像', generatedAssets, 'generated-assets')}
      {otherAssets.length > 0 && renderGroup('其他文件', otherAssets, 'other-assets')}
      {!assets.length && <EmptyState label="素材库为空" />}
    </div>
  )
}

function PageView({
  route,
  data,
  navigate,
  workflowState,
  onSubmitTurn,
  onConfirmTask,
  onCancelTask,
  onRetryWorkflow,
  onDownloadResult,
  onDownloadAsset,
  onDeleteAsset,
  onDeleteMemory,
  onCreateMemory,
  onUpdateMemory,
  onSetAllMemoriesEnabled,
  onSearchMemories,
  onUploadAsset,
  onViewImage,
  onLogout,
  theme,
  onThemeChange,
  selectedSessionId,
  onSelectSession,
  onNewTask,
  onCreateWorkspace,
  onRenameWorkspace,
  onDeleteWorkspace,
  onMergeWorkspace,
  onSplitWorkspace,
  onUpdateSession,
  isRealApi,
}: {
  route: Route
  data: PagePayload
  navigate: (event: MouseEvent<HTMLAnchorElement>, path: string) => void
  workflowState: WorkflowUiState
  onSubmitTurn: (sessionId: string, message: string, workflow: WorkflowId, inputAssetIds: string[], requireConfirmation: boolean, attachments?: SessionMessageAttachment[]) => Promise<boolean>
  onConfirmTask: () => void
  onCancelTask: () => void
  onRetryWorkflow: () => void
  onDownloadResult: () => void
  onDownloadAsset: (assetId: string) => Promise<void>
  onDeleteAsset: (assetId: string) => Promise<void>
  onDeleteMemory: (memoryId: string) => Promise<void>
  onCreateMemory: (title: string, content: string) => Promise<Memory>
  onUpdateMemory: (memoryId: string, changes: { title?: string; content?: string; enabled?: boolean }) => Promise<Memory>
  onSetAllMemoriesEnabled: (enabled: boolean) => Promise<number>
  onSearchMemories: (query: string) => Promise<Memory[]>
  onUploadAsset: (file: File) => Promise<Asset>
  onViewImage: (target: LightboxTarget) => void
  onLogout: () => void
  theme: ThemeId
  onThemeChange: (theme: ThemeId) => void
  selectedSessionId: string
  onSelectSession: (sessionId: string) => void
  onNewTask: (workspaceId?: string) => void
  onCreateWorkspace: (name: string) => Promise<Workspace>
  onRenameWorkspace: (workspaceId: string, name: string) => Promise<Workspace>
  onDeleteWorkspace: (workspaceId: string) => Promise<number>
  onMergeWorkspace: (workspaceId: string, targetWorkspaceId: string) => Promise<number>
  onSplitWorkspace: (workspaceId: string, name: string, sessionIds: string[]) => Promise<Workspace>
  onUpdateSession: (sessionId: string, changes: { title?: string; archived?: boolean }) => Promise<WorkSession>
  isRealApi: boolean
}) {
  const [actionError, setActionError] = useState<string | null>(null)
  if (route.id === 'workspace') {
    return (
      <WorkspaceHome
        theme={theme}
        assets={data.assets ?? []}
        memories={data.memories ?? []}
        workspaces={data.workspaces ?? []}
        navigate={navigate}
        onCancelTask={onCancelTask}
        onConfirmTask={onConfirmTask}
        onDownloadResult={onDownloadResult}
        onDownloadAsset={onDownloadAsset}
        onUploadAsset={onUploadAsset}
        onViewImage={onViewImage}
        onLogout={onLogout}
        onRetryWorkflow={onRetryWorkflow}
        onSubmitTurn={onSubmitTurn}
        sessions={data.sessions ?? []}
        sessionMessages={[]}
        sessionTasks={[]}
        userName={data.user?.name ?? '创作者'}
        workflowState={workflowState}
        selectedSessionId={selectedSessionId}
        onSelectSession={onSelectSession}
        onNewTask={onNewTask}
        onCreateWorkspace={onCreateWorkspace}
        onRenameWorkspace={onRenameWorkspace}
        onDeleteWorkspace={onDeleteWorkspace}
        onMergeWorkspace={onMergeWorkspace}
        onSplitWorkspace={onSplitWorkspace}
        onUpdateSession={onUpdateSession}
      />
    )
  }

  if (route.id === 'settings') {
    return <SettingsPage theme={theme} onThemeChange={onThemeChange} />
  }

  if (route.id === 'sessions') {
    const sessions = data.sessions ?? []
    return <div className="page-body" data-testid="session-list"><SessionList sessions={sessions} onUpdateSession={onUpdateSession} /></div>
  }

  if (route.id === 'assets') {
    return (
      <AssetLibrary
        assets={data.assets ?? []}
        isRealApi={isRealApi}
        onDeleteAsset={onDeleteAsset}
        onDownloadAsset={onDownloadAsset}
        onUploadAsset={onUploadAsset}
        onViewImage={onViewImage}
      />
    )
  }

  if (route.id === 'memory') {
    return <MemoryManager memories={data.memories ?? []} isRealApi={isRealApi} onCreate={onCreateMemory} onUpdate={onUpdateMemory} onDelete={onDeleteMemory} onSetAllEnabled={onSetAllMemoriesEnabled} onSearch={onSearchMemories} />
  }

  const memories = (data.memories ?? []).filter((memory) => memory.kind === 'semantic')
  return (
    <div className="page-body" data-testid="memory-list">
      <div className="list-summary">共 {memories.length} 条语义偏好 <span>{isRealApi ? '真实数据' : '模拟数据'}</span></div>
      {actionError && <div className="error-panel" role="alert"><CircleAlert size={16} aria-hidden="true" /><span>{actionError}</span></div>}
      {memories.length ? <div className="record-list">{memories.map((memory) => (
        <div className="record-row memory-row" key={memory.id}>
          <span className="memory-icon"><BrainCircuit size={18} aria-hidden="true" /></span>
          <div className="record-main"><strong>{memory.title}</strong><small>{memory.detail}</small><span className="memory-kind-label">语义偏好</span></div>
          <time>{memory.updatedAt}</time>
          <button className="download-icon-button danger-action" type="button" aria-label={`删除记忆 ${memory.title}`} title={`删除记忆 ${memory.title}`} onClick={() => {
            if (!window.confirm(`确定删除记忆“${memory.title}”吗？`)) return
            void onDeleteMemory(memory.id).catch((error: unknown) => setActionError(error instanceof Error ? error.message : '删除失败。'))
          }}><Trash2 size={15} aria-hidden="true" /></button>
        </div>
      ))}</div> : <EmptyState label="还没有保存的记忆" />}
    </div>
  )
}

function MemoryManager({
  memories,
  isRealApi,
  onCreate,
  onUpdate,
  onDelete,
  onSetAllEnabled,
  onSearch,
}: {
  memories: Memory[]
  isRealApi: boolean
  onCreate: (title: string, content: string) => Promise<Memory>
  onUpdate: (memoryId: string, changes: { title?: string; content?: string; enabled?: boolean }) => Promise<Memory>
  onDelete: (memoryId: string) => Promise<void>
  onSetAllEnabled: (enabled: boolean) => Promise<number>
  onSearch: (query: string) => Promise<Memory[]>
}) {
  const semanticMemories = memories.filter((memory) => memory.kind === 'semantic')
  const [searchResults, setSearchResults] = useState<{ query: string; memories: Memory[] } | null>(null)
  const [query, setQuery] = useState('')
  const [editor, setEditor] = useState<{ id: string | null; title: string; content: string } | null>(null)
  const [selectedMemory, setSelectedMemory] = useState<Memory | null>(null)
  const [busy, setBusy] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<string | null>(null)
  const searchHandler = useRef(onSearch)
  const searchRequest = useRef(0)
  const items = query.trim() && searchResults?.query === query.trim() ? searchResults.memories : query.trim() ? [] : semanticMemories

  useEffect(() => { searchHandler.current = onSearch }, [onSearch])
  useEffect(() => {
    const requestId = ++searchRequest.current
    const timer = window.setTimeout(() => {
      if (!query.trim()) return
      void searchHandler.current(query.trim()).then((result) => {
        if (searchRequest.current === requestId) setSearchResults({ query: query.trim(), memories: result.filter((memory) => memory.kind === 'semantic') })
      }).catch((reason: unknown) => {
        if (searchRequest.current !== requestId) return
        setError(reason instanceof Error ? reason.message : '查询失败。')
      })
    }, 220)
    return () => {
      window.clearTimeout(timer)
      searchRequest.current += 1
    }
  }, [query])

  async function saveMemory(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!editor?.title.trim() || !editor.content.trim()) return
    setBusy(true)
    setError(null)
    setFeedback(null)
    try {
      if (editor.id) {
        const updated = await onUpdate(editor.id, { title: editor.title.trim(), content: editor.content.trim() })
        setSearchResults((current) => current
          ? { ...current, memories: current.memories.map((item) => item.id === updated.id ? updated : item) }
          : null)
        setFeedback('记忆已更新。')
      } else {
        const created = await onCreate(editor.title.trim(), editor.content.trim())
        if (query.trim() && `${created.title} ${created.detail}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())) {
          setSearchResults((current) => current?.query === query.trim()
            ? { ...current, memories: [created, ...current.memories.filter((item) => item.id !== created.id)] }
            : current)
        }
        setFeedback('记忆已新增。')
      }
      setEditor(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '保存失败。')
    } finally {
      setBusy(false)
    }
  }

  async function toggleMemory(memory: Memory) {
    setBusyId(memory.id)
    setError(null)
    try {
      const updated = await onUpdate(memory.id, { enabled: memory.enabled === false })
      setSearchResults((current) => current ? { ...current, memories: current.memories.map((item) => item.id === updated.id ? updated : item) } : null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '更新状态失败。')
    } finally {
      setBusyId(null)
    }
  }

  async function setAllEnabled(enabled: boolean) {
    setBusy(true)
    setError(null)
    setFeedback(null)
    try {
      const updated = await onSetAllEnabled(enabled)
      setSearchResults((current) => current ? { ...current, memories: current.memories.map((item) => ({ ...item, enabled })) } : null)
      setFeedback(`已${enabled ? '启用' : '禁用'} ${updated} 条记忆。`)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '批量更新失败。')
    } finally {
      setBusy(false)
    }
  }

  async function removeMemory(memory: Memory) {
    if (!window.confirm(`确定删除记忆“${memory.title}”吗？`)) return
    setBusyId(memory.id)
    setError(null)
    try {
      await onDelete(memory.id)
      setSearchResults((current) => current ? { ...current, memories: current.memories.filter((item) => item.id !== memory.id) } : null)
      setFeedback('记忆已删除。')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '删除失败。')
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="page-body memory-manager" data-testid="memory-list">
      <div className="memory-toolbar">
        <label className="memory-search"><Search size={16} aria-hidden="true" /><input aria-label="查询长期记忆" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索记忆内容" /></label>
        <span className="memory-count">共 {items.length} 条</span>
        <button className="secondary-action" type="button" onClick={() => { setEditor({ id: null, title: '', content: '' }); setError(null) }}><Plus size={15} aria-hidden="true" />新增记忆</button>
        <span className="memory-toolbar-divider" />
        <button className="memory-text-action" type="button" disabled={busy || !semanticMemories.length} onClick={() => void setAllEnabled(true)}>全部启用</button>
        <button className="memory-text-action" type="button" disabled={busy || !semanticMemories.length} onClick={() => void setAllEnabled(false)}>全部禁用</button>
        <span className="memory-data-label">{isRealApi ? '真实数据' : '模拟数据'}</span>
      </div>
      {editor && <form className="memory-editor" onSubmit={(event) => void saveMemory(event)}>
        <label htmlFor="memory-editor-title">{editor.id ? '编辑记忆' : '新增长期记忆'}</label>
        <input id="memory-editor-title" autoFocus maxLength={200} value={editor.title} onChange={(event) => setEditor({ ...editor, title: event.target.value })} placeholder="记忆标题" />
        <textarea id="memory-editor-content" maxLength={10000} value={editor.content} onChange={(event) => setEditor({ ...editor, content: event.target.value })} placeholder="描述需要长期保留的偏好或规则" />
        <div className="memory-editor-footer"><span>{editor.content.length}/10000</span><button className="secondary-action" type="button" disabled={busy} onClick={() => setEditor(null)}>取消</button><button className="primary-action" type="submit" disabled={busy || !editor.title.trim() || !editor.content.trim()}>{busy ? '保存中…' : '保存'}</button></div>
      </form>}
      {error && <div className="error-panel" role="alert"><CircleAlert size={16} aria-hidden="true" /><span>{error}</span></div>}
      {feedback && <div className="memory-feedback" role="status">{feedback}</div>}
      {items.length ? <div className="record-list">{items.map((memory) => (
        <div className={`record-row memory-row${memory.enabled === false ? ' is-disabled' : ''}`} key={memory.id}>
          <span className="memory-icon"><BrainCircuit size={18} aria-hidden="true" /></span>
          <button className="memory-record-main" type="button" onClick={() => setSelectedMemory(memory)} aria-label={`查看记忆 ${memory.title}`}><strong>{memory.title}</strong><small>{memory.detail}</small><span className="memory-kind-label">语义偏好</span></button>
          <time>{memory.updatedAt}</time>
          <label className="memory-toggle" title={memory.enabled === false ? '启用记忆' : '禁用记忆'}><input type="checkbox" aria-label={`${memory.enabled === false ? '启用' : '禁用'}记忆 ${memory.title}`} checked={memory.enabled !== false} disabled={busy || busyId === memory.id} onChange={() => void toggleMemory(memory)} /><span /></label>
          <button className="download-icon-button" type="button" aria-label={`编辑记忆 ${memory.title}`} title="编辑记忆" disabled={busy || busyId === memory.id} onClick={() => { setEditor({ id: memory.id, title: memory.title, content: memory.detail }); setError(null) }}><Pencil size={15} aria-hidden="true" /></button>
          <button className="download-icon-button danger-action" type="button" aria-label={`删除记忆 ${memory.title}`} title="删除记忆" disabled={busy || busyId === memory.id} onClick={() => void removeMemory(memory)}><Trash2 size={15} aria-hidden="true" /></button>
        </div>
      ))}</div> : <EmptyState label={query.trim() ? '没有匹配的记忆' : '还没有保存的记忆'} />}
      {selectedMemory && <div className="workspace-dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setSelectedMemory(null) }}><section className="memory-detail-dialog" role="dialog" aria-modal="true" aria-labelledby="memory-detail-title"><div className="memory-detail-header"><h2 id="memory-detail-title">{selectedMemory.title}</h2><button className="icon-button" type="button" aria-label="关闭详情" onClick={() => setSelectedMemory(null)}><X size={18} aria-hidden="true" /></button></div><p>{selectedMemory.detail}</p><small>更新于 {selectedMemory.updatedAt}</small></section></div>}
    </div>
  )
}

function LLMSettingsPanel() {
  const [settings, setSettings] = useState<UserLLMSettings | null>(null)
  const [editingId, setEditingId] = useState<string | null | undefined>(undefined)
  const [name, setName] = useState('')
  const [enabled, setEnabled] = useState(false)
  const [baseUrl, setBaseUrl] = useState('')
  const [model, setModel] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [busyProfileId, setBusyProfileId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [feedback, setFeedback] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)

  const applySettings = useCallback((next: UserLLMSettings) => {
    setSettings(next)
    if (!next.profiles.length) {
      setEditingId(null)
      setName('')
      setEnabled(true)
      setBaseUrl('https://api.deepseek.com')
      setModel('deepseek-chat')
    } else {
      setEditingId(undefined)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    void api.getLLMSettings().then((settings) => {
      if (cancelled) return
      applySettings(settings)
    }).catch((error: unknown) => {
      if (!cancelled) setFeedback({ kind: 'error', text: error instanceof Error ? error.message : '无法读取 LLM 设置。' })
    }).finally(() => {
      if (!cancelled) setLoading(false)
    })
    return () => { cancelled = true }
  }, [applySettings])

  function startCreate() {
    setName('')
    setEnabled(false)
    setBaseUrl('https://api.deepseek.com')
    setModel('deepseek-chat')
    setApiKey('')
    setFeedback(null)
    setEditingId(null)
  }

  function startEdit(profile: UserLLMProfile) {
    setName(profile.name)
    setEnabled(profile.enabled)
    setBaseUrl(profile.baseUrl)
    setModel(profile.model)
    setApiKey('')
    setFeedback(null)
    setEditingId(profile.id)
  }

  function closeEditor() {
    setFeedback(null)
    setApiKey('')
    setEditingId(settings?.profiles.length ? undefined : null)
  }

  async function saveSettings() {
    setBusy(true)
    setFeedback(null)
    try {
      const values = { name, enabled, baseUrl, model, ...(apiKey.trim() ? { apiKey } : {}) }
      const saved = editingId === null
        ? await api.createLLMProfile(values)
        : await api.updateLLMProfile(editingId!, values)
      setSettings(saved)
      setApiKey('')
      setEditingId(undefined)
      setFeedback({ kind: 'success', text: 'LLM 配置已保存。' })
    } catch (error) {
      setFeedback({ kind: 'error', text: error instanceof Error ? error.message : '保存 LLM 设置失败。' })
    } finally {
      setBusy(false)
    }
  }

  async function resetSettings() {
    if (!window.confirm('确定删除全部自定义 LLM 配置吗？')) return
    setBusy(true)
    setFeedback(null)
    try {
      await api.resetLLMSettings()
      const settings = await api.getLLMSettings()
      applySettings(settings)
      setApiKey('')
      setFeedback({ kind: 'success', text: '已删除全部自定义 LLM 配置。' })
    } catch (error) {
      setFeedback({ kind: 'error', text: error instanceof Error ? error.message : '恢复默认配置失败。' })
    } finally {
      setBusy(false)
    }
  }

  async function toggleProfile(profile: UserLLMProfile, nextEnabled: boolean) {
    setBusyProfileId(profile.id)
    setFeedback(null)
    try {
      setSettings(await api.setLLMProfileEnabled(profile.id, nextEnabled))
      setFeedback({ kind: 'success', text: nextEnabled ? `已启用 ${profile.name}。` : '已停用自定义 LLM，将使用服务默认配置。' })
    } catch (error) {
      setFeedback({ kind: 'error', text: error instanceof Error ? error.message : '更新启用状态失败。' })
    } finally {
      setBusyProfileId(null)
    }
  }

  async function testProfile(profile: UserLLMProfile) {
    setBusyProfileId(profile.id)
    setFeedback(null)
    try {
      const result = await api.testLLMProfile(profile.id)
      setFeedback({ kind: 'success', text: `${profile.name} 连接成功，模型：${result.model}` })
    } catch (error) {
      setFeedback({ kind: 'error', text: error instanceof Error ? error.message : `${profile.name} 连接失败。` })
    } finally {
      setBusyProfileId(null)
    }
  }

  async function deleteProfile(profile: UserLLMProfile) {
    if (!window.confirm(`确定删除 LLM 配置“${profile.name}”吗？`)) return
    setBusyProfileId(profile.id)
    setFeedback(null)
    try {
      await api.deleteLLMProfile(profile.id)
      const next = await api.getLLMSettings()
      applySettings(next)
      setFeedback({ kind: 'success', text: `已删除 ${profile.name}。` })
    } catch (error) {
      setFeedback({ kind: 'error', text: error instanceof Error ? error.message : '删除 LLM 配置失败。' })
    } finally {
      setBusyProfileId(null)
    }
  }

  const editingProfile = settings?.profiles.find((profile) => profile.id === editingId)
  const showingEditor = editingId !== undefined
  const activeProfile = settings?.profiles.find((profile) => profile.enabled)

  return (
    <section className='settings-section' aria-labelledby='llm-settings-title'>
      <div className='settings-heading'>
        <div>
          <p className='settings-kicker'>模型服务</p>
          <h2 id='llm-settings-title'>自定义 LLM</h2>
        </div>
        {activeProfile
          ? <span className='settings-current'>当前使用：{activeProfile.name}</span>
          : <span className='settings-current'>{settings?.defaultLlmEnabled ? '当前使用服务默认模型' : '尚未启用模型配置'}</span>}
      </div>
      {loading ? <p className='llm-default-note'>正在读取 LLM 配置……</p> : null}
      {!loading && settings?.profiles.length ? (
        <div className='llm-profile-list' aria-busy={busy || Boolean(busyProfileId)}>
          <div className='llm-profile-toolbar'>
            <span>{settings.profiles.length} 个配置</span>
            <button className='theme-option llm-action-primary' type='button' disabled={busy || Boolean(busyProfileId)} onClick={startCreate}><Plus size={15} aria-hidden='true' /><span>新建配置</span></button>
          </div>
          {settings.profiles.map((profile) => (
            <article className={`llm-profile-row${profile.enabled ? ' is-enabled' : ''}`} key={profile.id}>
              <label className='llm-profile-toggle'>
                <input type='checkbox' checked={profile.enabled} disabled={busy || Boolean(busyProfileId)} onChange={(event) => void toggleProfile(profile, event.target.checked)} />
                <span className='llm-profile-copy'><strong>{profile.name}</strong><small>{profile.model} · {profile.baseUrl}</small></span>
              </label>
              <span className={`llm-profile-state${profile.enabled ? ' is-enabled' : ''}`}>{profile.enabled ? '使用中' : '已停用'}</span>
              <div className='llm-profile-actions'>
                <button className='theme-option' type='button' disabled={busy || Boolean(busyProfileId)} onClick={() => void testProfile(profile)} title={`测试 ${profile.name} 的连接`}><PlugZap size={14} aria-hidden='true' /><span>测试连接</span></button>
                <button className='theme-option llm-icon-action' type='button' disabled={busy || Boolean(busyProfileId)} onClick={() => startEdit(profile)} aria-label={`编辑 ${profile.name}`} title='编辑'><Pencil size={14} aria-hidden='true' /></button>
                <button className='theme-option llm-icon-action is-danger' type='button' disabled={busy || Boolean(busyProfileId)} onClick={() => void deleteProfile(profile)} aria-label={`删除 ${profile.name}`} title='删除'><Trash2 size={14} aria-hidden='true' /></button>
              </div>
            </article>
          ))}
        </div>
      ) : null}
      {!loading && showingEditor ? (
        <div className='llm-editor' aria-busy={busy}>
          <div className='llm-editor-heading'><h3>{editingId === null ? '新建 LLM 配置' : '编辑 LLM 配置'}</h3>{settings?.profiles.length ? <button className='llm-icon-button' type='button' aria-label='关闭' title='关闭' onClick={closeEditor}><X size={16} aria-hidden='true' /></button> : null}</div>
          <div className='llm-settings-form'>
            <label className='llm-field'><span>配置名称</span><input type='text' value={name} onChange={(event) => setName(event.target.value)} placeholder='例如：DeepSeek' disabled={busy} /></label>
            <label className='llm-field'><span>API 转发地址（Base URL）</span><input type='url' value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} placeholder='https://api.deepseek.com' disabled={busy} /></label>
            <label className='llm-field'><span>模型名称</span><input type='text' value={model} onChange={(event) => setModel(event.target.value)} placeholder='deepseek-chat' disabled={busy} /><small>参考图像分析会使用当前启用的模型，所选模型需要支持图片输入。</small></label>
            <label className='llm-field'><span>API Key</span><input type='password' value={apiKey} onChange={(event) => setApiKey(event.target.value)} autoComplete='new-password' placeholder={editingProfile?.apiKeyConfigured ? '已保存，留空则保持不变' : '输入服务商 API Key'} disabled={busy} /><small>密钥在服务端加密保存，不会在页面读取时回显。</small></label>
            <label className='llm-enabled-option'><input type='checkbox' checked={enabled} onChange={(event) => setEnabled(event.target.checked)} disabled={busy} /><span>保存后启用此配置</span></label>
            <div className='llm-settings-actions'>
              <button className='theme-option llm-action-primary' type='button' disabled={busy || !name.trim() || !baseUrl.trim() || !model.trim() || (editingId === null && !apiKey.trim())} onClick={() => void saveSettings()}>{busy ? <LoaderCircle size={15} className='spin' aria-hidden='true' /> : <Save size={15} aria-hidden='true' />}<span>保存配置</span></button>
              {settings?.profiles.length ? <button className='theme-option' type='button' disabled={busy} onClick={closeEditor}><X size={14} aria-hidden='true' /><span>取消</span></button> : null}
            </div>
          </div>
        </div>
      ) : null}
      {feedback && <p className={`llm-feedback is-${feedback.kind}`} role='status'>{feedback.text}</p>}
      <p className='llm-default-note'>
        {settings?.defaultLlmEnabled
          ? '停用所有自定义配置后将使用服务默认模型。'
          : '停用所有自定义配置后将使用服务默认配置；当前服务未启用默认 LLM。'}
      </p>
      {settings?.profiles.length && !showingEditor ? <button className='llm-reset-all' type='button' disabled={busy || Boolean(busyProfileId)} onClick={() => void resetSettings()}><RotateCcw size={13} aria-hidden='true' />删除全部自定义配置</button> : null}
    </section>
  )
}

function SettingsPage({ theme, onThemeChange }: { theme: ThemeId; onThemeChange: (theme: ThemeId) => void }) {
  return (
    <div className="page-body settings-page" data-testid="settings-page">
      <section className="settings-section" aria-labelledby="appearance-title">
        <div className="settings-heading">
          <div>
            <p className="settings-kicker">外观</p>
            <h2 id="appearance-title">主题</h2>
          </div>
          <span className="settings-current">当前：{theme === 'dark' ? '深色' : '浅色'}</span>
        </div>
        <div className="theme-switcher" role="radiogroup" aria-label="主题">
          <button className={`theme-option${theme === 'dark' ? ' is-active' : ''}`} type="button" role="radio" aria-checked={theme === 'dark'} data-testid="theme-dark" onClick={() => onThemeChange('dark')}>
            <Moon size={17} aria-hidden="true" />
            <span>深色</span>
          </button>
          <button className={`theme-option${theme === 'light' ? ' is-active' : ''}`} type="button" role="radio" aria-checked={theme === 'light'} data-testid="theme-light" onClick={() => onThemeChange('light')}>
            <Sun size={17} aria-hidden="true" />
            <span>浅色</span>
          </button>
        </div>
      </section>
      <LLMSettingsPanel />
    </div>
  )
}

function WorkspaceHome({
  theme,
  activeRoute,
  assets,
  memories,
  workspaces,
  navigate,
  onCancelTask,
  onConfirmTask,
  onDownloadResult,
  onDownloadAsset,
  onUploadAsset,
  onViewImage,
  onLogout,
  onRetryWorkflow,
  lastImageTask = null,
  downloadFeedback = { ready: false },
  onSubmitTurn,
  onRetryPage,
  pageState,
  pageTitle,
  routeContent,
  sessions,
  sessionMessages,
  sessionTasks,
  userName,
  workflowState,
  streamingResponseTaskId,
  onResponseStreamComplete,
  selectedSessionId: selectedSessionParam,
  onSelectSession,
  onNewTask,
  onCreateWorkspace,
  onRenameWorkspace,
  onDeleteWorkspace,
  onMergeWorkspace,
  onSplitWorkspace,
  onUpdateSession,
}: {
  theme: ThemeId
  activeRoute?: Route
  assets: Asset[]
  memories: Memory[]
  workspaces: Workspace[]
  navigate: (event: MouseEvent<HTMLAnchorElement>, path: string) => void
  onCancelTask: () => void
  onConfirmTask: () => void
  onDownloadResult: () => void
  onDownloadAsset: (assetId: string) => Promise<void>
  onUploadAsset: (file: File) => Promise<Asset>
  onViewImage: (target: LightboxTarget) => void
  onLogout: () => void
  onRetryWorkflow: () => void
  onSubmitTurn: (sessionId: string, message: string, workflow: WorkflowId, inputAssetIds: string[], requireConfirmation: boolean, attachments?: SessionMessageAttachment[]) => Promise<boolean>
  lastImageTask?: Task | null
  downloadFeedback?: { ready: boolean; error?: string }
  onRetryPage?: () => void
  pageState?: LoadState
  pageTitle?: string
  routeContent?: ReactNode
  sessions: WorkSession[]
  sessionMessages: SessionMessage[]
  sessionTasks: Task[]
  userName: string
  workflowState: WorkflowUiState
  streamingResponseTaskId?: string | null
  onResponseStreamComplete?: (taskId: string) => void
  selectedSessionId: string
  onSelectSession: (sessionId: string) => void
  onNewTask: (workspaceId?: string) => void
  onCreateWorkspace: (name: string) => Promise<Workspace>
  onRenameWorkspace: (workspaceId: string, name: string) => Promise<Workspace>
  onDeleteWorkspace: (workspaceId: string) => Promise<number>
  onMergeWorkspace: (workspaceId: string, targetWorkspaceId: string) => Promise<number>
  onSplitWorkspace: (workspaceId: string, name: string, sessionIds: string[]) => Promise<Workspace>
  onUpdateSession: (sessionId: string, changes: { title?: string; archived?: boolean }) => Promise<WorkSession>
}) {
  const desktop = window.matchMedia('(min-width: 1101px)').matches
  const [leftOpen, setLeftOpen] = useState(desktop)
  const [rightOpen, setRightOpen] = useState(desktop)
  const [sessionChoice, setSessionChoice] = useState(selectedSessionParam || sessions[0]?.id || '')
  const [composerRevision, setComposerRevision] = useState(0)
  const [previewAssetId, setPreviewAssetId] = useState<string | null>(null)
  const [leftWidth, setLeftWidth] = useState(276)
  const [rightWidth, setRightWidth] = useState(320)
  const resizeSide = useRef<'left' | 'right' | null>(null)
  const selectedSessionId = sessions.some((session) => session.id === selectedSessionParam)
    ? selectedSessionParam
    : sessions.some((session) => session.id === sessionChoice) ? sessionChoice : sessions[0]?.id ?? ''
  const selectedSession = sessions.find((session) => session.id === selectedSessionId)
  const activeTask = 'task' in workflowState ? workflowState.task : null
  const activeTaskUserMessage = activeTask
    ? sessionMessages.find((message) => message.taskId === activeTask.id && message.role === 'user')
    : undefined
  const activeTaskAssistantMessage = activeTask?.responseMessage && !sessionMessages.some((message) => message.taskId === activeTask.id && message.role === 'assistant')
    ? sessionMessages.findLast((message) => message.role === 'assistant' && message.content === activeTask.responseMessage)
    : undefined
  const historyMessages = sessionMessages.filter((message) => (
    (!activeTask || message.taskId !== activeTask.id)
    && message.id !== activeTaskUserMessage?.id
    && message.id !== activeTaskAssistantMessage?.id
  ))
  const sessionFileMap = new Map<string, Asset>()
  for (const message of sessionMessages) {
    for (const attachment of message.attachments ?? []) {
      const existing = assets.find((asset) => asset.id === attachment.id)
      sessionFileMap.set(attachment.id, existing ?? {
        id: attachment.id,
        name: attachment.name,
        kind: 'reference',
        updatedAt: message.createdAt,
        size: '',
        contentType: 'image/*',
        downloadPath: attachment.previewUrl,
      })
    }
  }
  for (const task of sessionTasks) {
    for (const output of taskOutputs(task)) {
      const existing = assets.find((asset) => asset.id === output.assetId)
      sessionFileMap.set(output.assetId, existing ?? {
        id: output.assetId,
        name: output.filename,
        kind: 'image',
        updatedAt: task.createdAt,
        size: '',
        contentType: 'image/*',
        downloadPath: output.downloadPath,
      })
    }
  }
  const sessionFiles = [...sessionFileMap.values()]
  const selectedPreview = sessionFiles.find((asset) => asset.id === previewAssetId)
    ?? (lastImageTask?.output ? sessionFileMap.get(lastImageTask.output.assetId) : undefined)
  const previewCanRender = Boolean(selectedPreview?.downloadPath) && (
    isRealApiMode() || selectedPreview?.downloadPath?.startsWith('blob:') || selectedPreview?.downloadPath?.startsWith('data:')
  )
  const conversationScrollRef = useRef<HTMLDivElement>(null)
  const showBackdrop = leftOpen || rightOpen
  const isRoutePage = !activeRoute || activeRoute.id !== 'workspace'

  useEffect(() => {
    setPreviewAssetId(lastImageTask?.output?.assetId ?? null)
  }, [lastImageTask?.id, lastImageTask?.output?.assetId])

  useEffect(() => {
    function handlePointerMove(event: PointerEvent) {
      if (!resizeSide.current || !window.matchMedia('(min-width: 1101px)').matches) return
      if (resizeSide.current === 'left') setLeftWidth(Math.min(420, Math.max(220, event.clientX)))
      else setRightWidth(Math.min(460, Math.max(240, window.innerWidth - event.clientX)))
    }
    function handlePointerUp() {
      resizeSide.current = null
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
    }
    window.addEventListener('pointermove', handlePointerMove)
    window.addEventListener('pointerup', handlePointerUp)
    return () => {
      window.removeEventListener('pointermove', handlePointerMove)
      window.removeEventListener('pointerup', handlePointerUp)
    }
  }, [])

  useEffect(() => {
    const conversation = conversationScrollRef.current
    if (conversation) conversation.scrollTop = conversation.scrollHeight
  }, [activeTask?.id, sessionMessages, workflowState.status])

  function beginResize(side: 'left' | 'right', event: ReactPointerEvent<HTMLDivElement>) {
    if (!window.matchMedia('(min-width: 1101px)').matches) return
    event.preventDefault()
    resizeSide.current = side
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
  }

  function startNewTask(workspaceId?: string) {
    onRetryWorkflow()
    setComposerRevision((value) => value + 1)
    onNewTask(workspaceId ?? selectedSession?.workspaceId)
    if (!window.matchMedia('(min-width: 1001px)').matches) setLeftOpen(false)
  }

  return (
    <div
      className={`agent-workspace${leftOpen ? '' : ' left-is-closed'}${rightOpen ? '' : ' right-is-closed'}`}
      data-testid="workspace-overview"
      style={{ '--left-width': `${leftWidth}px`, '--right-width': `${rightWidth}px` } as CSSProperties}
    >
      <header className="workspace-topbar">
        <button className="panel-toggle" type="button" aria-label={leftOpen ? '收起会话栏' : '展开会话栏'} title={leftOpen ? '收起会话栏' : '展开会话栏'} onClick={() => setLeftOpen((value) => !value)}>
          {leftOpen ? <PanelLeftClose size={17} /> : <PanelLeftOpen size={17} />}
        </button>
        <div className="workspace-brand"><span className="brand-mark" aria-hidden="true"><span>IG</span></span><strong>ImgGen Agent</strong><span className="workspace-divider">/</span><span>创作工作区</span></div>
        <div className="workspace-top-actions">
          <span className="workspace-environment"><span className="environment-dot" />本地开发</span>
          <button className="panel-toggle" type="button" aria-label={rightOpen ? '收起结果栏' : '展开结果栏'} title={rightOpen ? '收起结果栏' : '展开结果栏'} onClick={() => setRightOpen((value) => !value)}>
            {rightOpen ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}
          </button>
        </div>
      </header>

      {showBackdrop && <button className="workspace-backdrop" type="button" aria-label="关闭侧栏" onClick={() => { setLeftOpen(false); setRightOpen(false) }} />}

      <CreativeWorkspaceSidebar
        theme={theme}
        workspaces={workspaces}
        sessions={sessions}
        assetCount={assets.length}
        memoryCount={memories.length}
        userName={userName}
        activeRoute={activeRoute?.id}
        selectedSessionId={selectedSessionId}
        onNewTask={startNewTask}
        onCreateWorkspace={onCreateWorkspace}
        onRenameWorkspace={onRenameWorkspace}
        onDeleteWorkspace={onDeleteWorkspace}
        onMergeWorkspace={onMergeWorkspace}
        onSplitWorkspace={onSplitWorkspace}
        onUpdateSession={onUpdateSession}
        onSelectSession={(sessionId) => {
          setSessionChoice(sessionId)
          onSelectSession(sessionId)
          if (!window.matchMedia('(min-width: 1001px)').matches) setLeftOpen(false)
        }}
        onNavigate={(event, path) => {
          navigate(event, path)
          if (event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey && window.matchMedia('(max-width: 1100px)').matches) {
            setLeftOpen(false)
          }
        }}
        onLogout={onLogout}
        isOpen={leftOpen}
      />

      {leftOpen && <div className="workspace-resize-handle workspace-resize-handle-left" role="separator" aria-label="调整左侧栏宽度" onPointerDown={(event) => beginResize('left', event)} />}

      <main className={`workspace-center${isRoutePage ? ' route-center' : ''}`}>
        {isRoutePage ? (
          <div className="route-page-content" data-testid={`route-${activeRoute?.id ?? 'not-found'}`}>
            <header className="route-page-heading">
              <div><p>工作台</p><h1>{pageTitle ?? activeRoute?.label ?? '页面不存在'}</h1></div>
              <span>{activeRoute?.group ?? '导航'}</span>
            </header>
            {pageState?.status === 'loading' ? (
              <div className="state-panel" role="status"><LoaderCircle className="spin" size={18} aria-hidden="true" /><span>正在加载页面…</span></div>
            ) : pageState?.status === 'error' ? (
              <div className="error-panel" role="alert"><CircleAlert size={18} aria-hidden="true" /><span>{pageState.message}</span><button className="secondary-action" type="button" onClick={onRetryPage}>重试</button></div>
            ) : routeContent ?? (
              <div className="state-panel" role="status"><CircleAlert size={18} aria-hidden="true" /><div><strong>页面不存在</strong><p>返回创作工作区继续操作。</p></div><a className="secondary-action" href="/" onClick={(event) => navigate(event, '/')}>返回工作区</a></div>
            )}
          </div>
        ) : (
          <>
            <header className="conversation-header">
              <div><h1>{selectedSession?.title ?? '新建创作'}</h1><p>图像创作 · {selectedSession?.id ?? '尚未选择会话'}</p></div>
              <span className="session-state"><span className={`conversation-status ${selectedSession?.status ?? 'queued'}`} />{selectedSession ? statusLabel(selectedSession.status) : '新任务'}</span>
            </header>
            <div className="conversation-scroll" ref={conversationScrollRef}>
                  {historyMessages.map((message, index) => {
                    if (message.role === 'user') return <UserMessageBubble key={message.id} message={message} />
                    const messageTask = message.taskId
                      ? sessionTasks.find((task) => task.id === message.taskId)
                      : undefined
                    const traceAlreadyShown = message.taskId
                      ? historyMessages.slice(0, index).some((item) => item.role === 'assistant' && item.taskId === message.taskId)
                      : false
                    return (
                      <Fragment key={message.id}>
                        {messageTask && !traceAlreadyShown ? <TaskActivityTrace task={messageTask} /> : null}
                        <AssistantMarkdownMessage
                          content={message.content}
                          outputs={messageTask ? taskOutputs(messageTask) : []}
                          onViewImage={onViewImage}
                        />
                      </Fragment>
                    )
                  })}
                  {workflowState.status === 'idle' && !historyMessages.length ? (
                <div className="assistant-intro"><span className="assistant-mark"><Sparkles size={17} aria-hidden="true" /></span><div><strong>准备开始创作</strong><p>描述你想生成或编辑的图像，任务计划会显示在这里。</p></div></div>
                  ) : workflowState.status !== 'idle' ? (
                <>
                      {activeTask && <UserMessageBubble
                        dataTestId="active-user-message"
                        message={activeTaskUserMessage ?? {
                          id: `active-user-${activeTask.id}`,
                          role: 'user',
                          content: activeTask.prompt,
                          createdAt: activeTask.createdAt,
                          taskId: activeTask.id,
                        }}
                      />}
                      <WorkflowTaskPanel
                        state={workflowState}
                        streamResponse={Boolean(activeTask?.id && streamingResponseTaskId === activeTask.id)}
                        onStreamComplete={onResponseStreamComplete}
                        onCancel={onCancelTask}
                        onRetry={onRetryWorkflow}
                        onViewImage={onViewImage}
                      />
                </>
                  ) : null}
            </div>
            <WorkflowComposer
              key={composerRevision}
              theme={theme}
              sessionId={selectedSessionId}
              assets={assets}
              workflowState={workflowState}
              onSubmitTurn={onSubmitTurn}
              onUploadAsset={onUploadAsset}
              onViewImage={onViewImage}
              onConfirm={onConfirmTask}
              onCancel={onCancelTask}
            />
          </>
        )}
      </main>

      {rightOpen && <div className="workspace-resize-handle workspace-resize-handle-right" role="separator" aria-label="调整右侧栏宽度" onPointerDown={(event) => beginResize('right', event)} />}

      <aside className={`asset-sidebar${rightOpen ? ' is-open' : ''}`} aria-label="创作结果">
        <div className="asset-sidebar-heading"><div><p>输出面板</p><h2>创作内容</h2></div><span className="asset-count">{sessionFiles.length} 个图像</span></div>
        <section className="preview-section" aria-labelledby="preview-title">
          <div className="panel-section-heading"><h3 id="preview-title">预览</h3><span>{selectedPreview?.name ?? '等待选择图像'}</span></div>
          <div className={`preview-canvas${selectedPreview ? ' has-result' : ''}`}>
            {selectedPreview && previewCanRender ? (
              <>
                <img className="result-preview-image" data-testid="result-preview-image" src={selectedPreview.downloadPath} alt={selectedPreview.name} />
                <button className="preview-expand-button" type="button" aria-label="放大预览" title="放大预览" onClick={() => selectedPreview.downloadPath && onViewImage({ src: selectedPreview.downloadPath, alt: selectedPreview.name })}><Expand size={16} aria-hidden="true" /></button>
              </>
            ) : selectedPreview ? (
              <><Images size={32} aria-hidden="true" /><strong>模拟图像预览</strong><small>{selectedPreview.name}</small></>
            ) : (
              <><span className="preview-grid-mark"><Images size={28} aria-hidden="true" /></span><strong>结果将在这里展示</strong><small>选择当前会话中的图像查看</small></>
            )}
          </div>
        </section>
        <section className="files-section" aria-labelledby="files-title">
          <div className="panel-section-heading"><h3 id="files-title">文件</h3><span>{sessionFiles.length}</span></div>
          {sessionFiles.length ? (
            <>
              {(['reference', 'image'] as const).map((kind) => {
                const group = sessionFiles.filter((asset) => asset.kind === kind)
                if (!group.length) return null
                const heading = kind === 'reference' ? '用户上传图像' : '生成图像'
                return (
                  <section className="session-file-group" key={kind} aria-label={heading}>
                    <h4>{heading} <span>{group.length}</span></h4>
                    <div className="asset-list">
                      {group.map((asset) => (
                        <div className={`asset-list-item${previewAssetId === asset.id ? ' is-selected' : ''}`} key={asset.id}>
                          <button className="asset-list-open" type="button" aria-label={`预览 ${asset.name}`} aria-pressed={previewAssetId === asset.id} onClick={() => setPreviewAssetId(asset.id)}>
                            <span className="asset-list-thumb"><Images size={15} aria-hidden="true" />
                              {asset.downloadPath && <img src={asset.downloadPath} alt="" onError={(event) => { event.currentTarget.style.display = 'none' }} />}
                            </span>
                            <span className="asset-list-copy"><strong>{asset.name}</strong><small>{asset.size || heading}</small></span>
                          </button>
                          <button className="download-icon-button" type="button" aria-label={`下载 ${asset.name}`} title={`下载 ${asset.name}`} data-testid={asset.id === lastImageTask?.output?.assetId ? 'download-result' : undefined} onClick={() => {
                            if (asset.id === lastImageTask?.output?.assetId) onDownloadResult()
                            else void onDownloadAsset(asset.id)
                          }}><Download size={14} aria-hidden="true" /></button>
                        </div>
                      ))}
                    </div>
                  </section>
                )
              })}
              {downloadFeedback.ready && <p className="download-feedback" role="status">图像已下载。</p>}
              {downloadFeedback.error && <p className="download-feedback download-error" role="alert">下载失败：{downloadFeedback.error}</p>}
            </>
          ) : <p className="sidebar-empty">暂时没有文件</p>}
        </section>
      </aside>
    </div>
  )
}

function WorkflowComposer({
  theme,
  sessionId,
  assets,
  workflowState,
  onSubmitTurn,
  onUploadAsset,
  onViewImage,
  onConfirm,
  onCancel,
}: {
  theme: ThemeId
  sessionId: string
  assets: Asset[]
  workflowState: WorkflowUiState
  onSubmitTurn: (sessionId: string, message: string, workflow: WorkflowId, inputAssetIds: string[], requireConfirmation: boolean, attachments?: SessionMessageAttachment[]) => Promise<boolean>
  onUploadAsset: (file: File) => Promise<Asset>
  onViewImage: (target: LightboxTarget) => void
  onConfirm: () => void
  onCancel: () => void
}) {
  const [message, setMessage] = useState('')
  const [requireConfirmation, setRequireConfirmation] = useState(true)
  const [referenceAssets, setReferenceAssets] = useState<SelectedReference[]>([])
  const [referencePickerOpen, setReferencePickerOpen] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const busy = workflowState.status === 'submitting' || workflowState.status === 'confirmation' || workflowState.status === 'processing'

  async function selectReference(file?: File) {
    if (!file) return
    setUploading(true)
    setUploadError(null)
    try {
      const asset = await onUploadAsset(file)
      const previewUrl = await createImageThumbnail(file)
      setReferenceAssets((current) => current.length < 3
        ? [...current.filter((item) => item.asset.id !== asset.id), { asset, previewUrl }]
        : current)
    } catch (error) {
      setUploadError(error instanceof Error ? error.message : '参考图上传失败。')
    } finally {
      setUploading(false)
    }
  }

  function toggleReference(asset: Asset) {
    setUploadError(null)
    const selected = referenceAssets.some((item) => item.asset.id === asset.id)
    if (!selected && referenceAssets.length >= 3) {
      setUploadError('最多选择 3 张参考图。')
      return
    }
    setReferenceAssets((current) => {
      if (current.some((item) => item.asset.id === asset.id)) {
        return current.filter((item) => item.asset.id !== asset.id)
      }
      if (current.length >= 3) return current
      return [...current, { asset, previewUrl: asset.downloadPath ?? '' }]
    })
  }

  function viewReference(reference: SelectedReference) {
    const selected = referenceAssets.some((item) => item.asset.id === reference.asset.id)
    onViewImage({
      src: reference.previewUrl || reference.asset.downloadPath || '',
      alt: reference.asset.name,
      selection: {
        selected,
        disabled: !selected && referenceAssets.length >= 3,
        onToggle: () => toggleReference(reference.asset),
      },
    })
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const prompt = (event.currentTarget.querySelector<HTMLTextAreaElement>('.prompt-input')?.value ?? message).trim()
    if (!prompt || uploading || (!sessionId && !isRealApiMode())) return
    setSubmitError(null)
    try {
      const attachments = referenceAssets.map(({ asset, previewUrl }) => ({ id: asset.id, name: asset.name, previewUrl: previewUrl || asset.downloadPath || '' }))
      const inputAssetIds = referenceAssets.map(({ asset }) => asset.id)
      const accepted = await onSubmitTurn(sessionId, prompt, inputAssetIds.length ? 'image_edit_qwen_2509' : 'text_to_image_z_image_turbo', inputAssetIds, requireConfirmation, attachments)
      if (accepted) {
        setMessage('')
        setReferenceAssets([])
        setReferencePickerOpen(false)
      }
    } catch (error) {
      setSubmitError(error instanceof Error ? error.message : '提交失败，请重试。')
    }
  }

  return (
    <>
    <section className={`creative-panel${workflowState.status === 'confirmation' ? ' is-confirming' : ''}`} aria-labelledby="creative-title" data-testid="creative-composer">
      <div className="creative-heading">
        <span className="creative-icon"><Sparkles size={18} aria-hidden="true" /></span>
        <div><h2 id="creative-title">开始创作</h2><p>描述目标，检查计划后再提交图像任务。</p></div>
      </div>

      {workflowState.status === 'confirmation' && (
        <div className="composer-confirmation" data-testid="composer-confirmation" role="group" aria-label="确认任务计划">
          <div className="composer-confirmation-copy">
            <span className="status-pulse" aria-hidden="true" />
            <div><strong>计划已生成</strong><p>请检查上方计划，确认后开始执行。</p></div>
          </div>
          <div className="composer-confirmation-actions">
            <button className="secondary-action" type="button" data-testid="cancel-task" onClick={onCancel}><X size={15} aria-hidden="true" />取消</button>
            <button className="primary-action" type="button" data-testid="confirm-task" onClick={onConfirm}><Check size={15} aria-hidden="true" />确认并开始</button>
          </div>
        </div>
      )}

      <form className="creative-form" onSubmit={submit}>
        <label className="field-label" htmlFor="creative-prompt">创作指令</label>
        {referenceAssets.length > 0 && <div className="reference-attachments" data-testid="reference-attachment-preview" role="group" aria-label="当前消息参考图">
          {referenceAssets.map((reference) => <div className="reference-attachment" title={reference.asset.name} key={reference.asset.id}>
            <button className="reference-attachment-image" type="button" aria-label={`放大查看 ${reference.asset.name}`} onClick={() => viewReference(reference)}><img src={reference.previewUrl || reference.asset.downloadPath} alt={reference.asset.name} /></button>
            <button className="reference-attachment-remove" type="button" aria-label={`移除参考图 ${reference.asset.name}`} title="移除参考图" disabled={busy} onClick={() => toggleReference(reference.asset)}><X size={13} aria-hidden="true" /></button>
            <span>{reference.asset.name}</span>
          </div>)}
        </div>}
        <textarea
          id="creative-prompt"
          name="prompt"
          data-testid="prompt-input"
          className="prompt-input"
          placeholder="例如：为一款白色陶瓷杯生成自然光下的春日产品主视觉"
          value={message}
          onChange={(event) => setMessage(event.target.value)}
          onKeyDown={(event) => {
            if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
            event.preventDefault()
            const form = event.currentTarget.form
            window.setTimeout(() => form?.requestSubmit(), 0)
          }}
          maxLength={2000}
          required
        />
        {uploadError && <p className="upload-error" role="alert">{uploadError}</p>}
        {submitError && <p className="upload-error" role="alert">{submitError}</p>}
        <div className="composer-footer">
          <div className="composer-tools">
            <button className="reference-upload" type="button" title="从素材库选择或上传参考图" data-testid="add-reference" disabled={busy} onClick={() => { setUploadError(null); setReferencePickerOpen(true) }}>
              <Paperclip size={15} aria-hidden="true" /><span>添加参考图{referenceAssets.length ? ` · ${referenceAssets.length}/3` : ''}</span>
            </button>
            <label className="confirmation-toggle">
              <input data-testid="confirmation-toggle" type="checkbox" checked={requireConfirmation} onChange={(event) => setRequireConfirmation(event.target.checked)} disabled={busy} />
              <span>提交前确认计划</span>
            </label>
          </div>
          <button className="primary-action composer-submit" data-testid="submit-task" type="submit" disabled={busy || uploading || !message.trim() || (!sessionId && !isRealApiMode())}>
            {workflowState.status === 'submitting' ? <LoaderCircle className="spin" size={15} aria-hidden="true" /> : <Sparkles size={15} aria-hidden="true" />}
            {workflowState.status === 'submitting' ? '正在生成计划…' : '生成计划'}
          </button>
        </div>
      </form>

    </section>
    {referencePickerOpen && <ReferenceAssetPicker
      theme={theme}
      assets={assets}
      selectedAssetIds={referenceAssets.map((item) => item.asset.id)}
      uploading={uploading}
      error={uploadError}
      onClose={() => setReferencePickerOpen(false)}
      onToggle={toggleReference}
      onUpload={selectReference}
      onViewImage={onViewImage}
    />}
    </>
  )
}

function WorkflowTaskPanel({
  state,
  streamResponse,
  onStreamComplete,
  onCancel,
  onRetry,
  onViewImage,
}: {
  state: WorkflowUiState
  streamResponse?: boolean
  onStreamComplete?: (taskId: string) => void
  onCancel: () => void
  onRetry: () => void
  onViewImage: (target: LightboxTarget) => void
}) {
  if (state.status === 'idle') return null
  if (state.status === 'submitting') {
    return <div className="workflow-message agent-status-line is-live" role="status" data-testid="task-submitting"><span className="status-pulse" aria-hidden="true" /><span>正在计划……</span></div>
  }
  if (state.status === 'error') {
    return (
      <>
        {state.task ? <TaskActivityTrace task={state.task} /> : null}
        <div className="workflow-message workflow-error" role="alert" data-testid="task-error">
          <CircleAlert size={17} aria-hidden="true" /><div><strong>任务暂时无法继续</strong><p>{state.message}</p></div>
          <button className="secondary-action" type="button" onClick={onRetry}>重新开始</button>
        </div>
      </>
    )
  }
  if (state.status === 'cancelled') {
    return (
      <div className="workflow-message workflow-cancelled" role="status" data-testid="task-cancelled">
        <X size={17} aria-hidden="true" /><div><strong>任务已取消</strong><p>本次任务没有继续执行。</p></div>
        <button className="secondary-action" type="button" onClick={onRetry}>新建任务</button>
      </div>
    )
  }

  const task = state.task
  if (state.status === 'confirmation') {
    return (
      <>
        <TaskActivityTrace task={task} />
        <AssistantMarkdownMessage content={taskPlanMarkdown(task)} dataTestId="task-plan" />
      </>
    )
  }
  if (state.status === 'succeeded') {
    const outputs = taskOutputs(task)
    const content = outputs.length
      ? `${task.responseMessage?.trim() || '任务已完成。'}\n\n已生成 ${outputs.length > 1 ? `**${outputs.length} 张图像**。` : `**${outputs[0].filename}**。`}`
      : task.responseMessage?.trim() || '任务已完成。'
    return (
      <>
        <TaskActivityTrace task={task} />
        <AssistantMarkdownMessage
          key={`${task.id}-${content}`}
          content={content}
          stream={streamResponse}
          onStreamComplete={() => onStreamComplete?.(task.id)}
          outputs={outputs}
          onViewImage={onViewImage}
          dataTestId={outputs.length ? 'task-result' : 'assistant-response'}
        />
      </>
    )
  }

  const showGenerationProgress = task.imageGeneration?.status === 'running'
  return (
    <>
      <TaskActivityTrace task={task} />
      <section className="workflow-message workflow-progress" role="status" data-testid="task-progress">
        {!task.activity?.length && <div className="agent-status-line is-live"><span className="status-pulse" aria-hidden="true" /><span>{taskActivityText(task)}</span></div>}
        {showGenerationProgress && (
          <div className="image-generation-progress">
            <div className="progress-meta"><span>图像生成中</span><span>ComfyUI</span></div>
            <div className="task-progress-bar is-indeterminate" role="progressbar" aria-label="图像生成进度" aria-valuetext="图像正在生成"><span /></div>
          </div>
        )}
        <button className="workflow-cancel-button" type="button" data-testid="cancel-task" onClick={onCancel}><X size={13} aria-hidden="true" />取消任务</button>
      </section>
    </>
  )
}

function SessionList({
  sessions,
  onUpdateSession,
}: {
  sessions: WorkSession[]
  onUpdateSession: (sessionId: string, changes: { title?: string; archived?: boolean }) => Promise<WorkSession>
}) {
  const [showArchived, setShowArchived] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const filteredSessions = sessions.filter((session) => session.archived === showArchived)

  async function renameSession(session: WorkSession) {
    const title = window.prompt('修改会话标题', session.title)
    if (title === null || !title.trim()) return
    try {
      await onUpdateSession(session.id, { title: title.trim() })
      setError(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '修改标题失败。')
    }
  }

  async function archiveSession(session: WorkSession) {
    try {
      await onUpdateSession(session.id, { archived: !session.archived })
      setError(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '会话归档操作失败。')
    }
  }

  return (
    <>
      <header className="session-list-toolbar">
        <div className="session-list-filter" role="group" aria-label="会话状态筛选">
          <button type="button" aria-pressed={!showArchived} onClick={() => setShowArchived(false)}>活跃 <span>{sessions.filter((session) => !session.archived).length}</span></button>
          <button type="button" aria-pressed={showArchived} onClick={() => setShowArchived(true)}>已归档 <span>{sessions.filter((session) => session.archived).length}</span></button>
        </div>
      </header>
      {error && <div className="error-panel" role="alert"><CircleAlert size={16} aria-hidden="true" /><span>{error}</span></div>}
      {filteredSessions.length ? <div className="record-list">
        {filteredSessions.map((session) => (
          <div className="record-row" key={session.id}>
            <span className={`session-icon ${session.status}`}>
              {session.status === 'completed' ? <CheckCircle2 size={18} aria-hidden="true" /> : <Clock3 size={18} aria-hidden="true" />}
            </span>
            <div className="record-main"><strong>{session.title}</strong><small>{session.imageCount} 张图片 · {session.id}</small></div>
            <span className={`status-label ${session.status}`}>{statusLabel(session.status)}</span>
            <time>{session.updatedAt}</time>
            <button className="download-icon-button" type="button" aria-label={`重命名会话 ${session.title}`} title="重命名会话" onClick={() => void renameSession(session)}><Pencil size={15} aria-hidden="true" /></button>
            <button className="download-icon-button" type="button" aria-label={`${session.archived ? '恢复' : '归档'}会话 ${session.title}`} title={session.archived ? '恢复会话' : '归档会话'} onClick={() => void archiveSession(session)}><Archive size={15} aria-hidden="true" /></button>
          </div>
        ))}
      </div> : <EmptyState label={showArchived ? '还没有归档会话' : '还没有活跃会话'} />}
    </>
  )
}

function statusLabel(status: WorkSession['status']) {
  if (status === 'completed') return '已完成'
  if (status === 'running') return '生成中'
  return '排队中'
}

function EmptyState({ label }: { label: string }) {
  return <div className="empty-state" role="status"><span><Images size={20} aria-hidden="true" /></span><strong>{label}</strong></div>
}

export default App
