import { sessionLabels } from '../shared/sessionLabels'
import {
  Fragment,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react'
import {
  CircleAlert,
  Download,
  Expand,
  ImageOff,
  Images,
  LoaderCircle,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Layers3,
  ArrowUpRight,
} from 'lucide-react'
import {
  isRealApiMode,
  type Asset,
  type Memory,
  type SessionMessage,
  type SessionMessageAttachment,
  type Task,
  type WorkflowId,
  type Workspace,
  type WorkSession,
} from '../shared/api'
import { type LightboxTarget, type ThemeId } from '../features/assets/AssetComponents'
import { type Route, type LoadState, type WorkflowUiState, taskOutputs } from './studioModel'
import { AssistantMarkdownMessage, UserMessageBubble, TaskActivityTrace, WorkflowTaskPanel } from './Messages'
import { CreativeWorkspaceSidebar } from './CreativeWorkspaceSidebar'
import { WorkflowComposer } from './WorkflowComposer'

type WorkspaceAsset = Asset & { unavailable?: boolean }

const ideas = [
  ['山湖插画', '创作一幅复古旅行海报风格的插画，青绿色群山环绕湖泊，一叶白帆驶向金色落日，纸张颗粒质感。'],
  ['产品摄影', '为白色陶瓷杯拍摄一张春日主视觉，窗边柔光，橄榄枝的影子落在浅色桌面上，右侧留白。'],
  ['城市夜景', '绘制雨后的城市夜景，低机位，霓虹灯倒映在街道的水洼里，电影感，蓝橙色调。'],
]

function SessionState({ state, session }: { state: WorkflowUiState; session?: WorkSession }) {
  const status = state.status === 'idle' ? session?.status : state.status
  const labels = {
    ...sessionLabels,
    submitting: '规划中',
    confirmation: '待确认',
    processing: state.status === 'processing' && state.task.state === 'queued' ? '排队中' : '执行中',
    succeeded: sessionLabels.completed,
    error: sessionLabels.failed,
  }
  return (
    <span className="session-state">
      <span className={`conversation-status ${status ?? 'queued'}`} aria-hidden="true" />
      {status ? labels[status] : '新任务'}
    </span>
  )
}

export function WorkspaceHome({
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
  const isRoutePage = activeRoute?.id !== 'workspace'
  const [studioOpen, setStudioOpen] = useState(desktop)
  const [libraryOpen, setLibraryOpen] = useState(false)
  const [rightOpen, setRightOpen] = isRoutePage
    ? [libraryOpen, setLibraryOpen] as const
    : [studioOpen, setStudioOpen] as const
  const composer = useRef<{ insert: (text: string) => void }>(null)
  const [sessionChoice, setSessionChoice] = useState(selectedSessionParam || sessions[0]?.id || '')
  const [composerRevision, setComposerRevision] = useState(0)
  const [selection, selectAsset] = useState<{ source: string; id: string }>()
  const source = JSON.stringify([selectedSessionParam, lastImageTask?.id, lastImageTask?.output?.assetId])
  const previewAssetId = selection?.source === source ? selection.id : lastImageTask?.output?.assetId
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
  const sessionFileMap = new Map<string, WorkspaceAsset>()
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
        downloadPath: undefined,
        unavailable: true,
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
  const followLatestRef = useRef(true)
  const [failedAssetIds, setFailedAssetIds] = useState<Set<string>>(() => new Set())
  const showBackdrop = leftOpen || rightOpen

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
    followLatestRef.current = true
    if (conversationScrollRef.current) conversationScrollRef.current.dataset.followLatest = 'true'
  }, [selectedSessionId])

  useEffect(() => {
    const conversation = conversationScrollRef.current
    if (conversation && followLatestRef.current) conversation.scrollTop = conversation.scrollHeight
  }, [activeTask, sessionMessages, workflowState.status])

  function markAssetUnavailable(assetId: string) {
    setFailedAssetIds((current) => new Set(current).add(assetId))
  }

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
    if (!window.matchMedia('(min-width: 1101px)').matches) setLeftOpen(false)
  }

  return (
    <div
      className={`agent-workspace${leftOpen ? '' : ' left-is-closed'}${rightOpen ? '' : ' right-is-closed'}`}
      data-testid="workspace-overview"
      style={{ '--left-width': `${leftWidth}px`, '--right-width': `${rightWidth}px` } as CSSProperties}
    >
      <header className="workspace-topbar">
        <button className="panel-toggle" type="button" aria-label={leftOpen ? '收起会话栏' : '展开会话栏'} title={leftOpen ? '收起会话栏' : '展开会话栏'} onClick={() => { if (!desktop) setRightOpen(false); setLeftOpen((value) => !value) }}>
          {leftOpen ? <PanelLeftClose size={17} /> : <PanelLeftOpen size={17} />}
        </button>
        <div className="workspace-brand"><span className="brand-mark" aria-hidden="true"><Layers3 size={18} /></span><strong>ImgGen Agent</strong><span className="workspace-divider">/</span><span>{pageTitle}</span></div>
        <div className="workspace-top-actions">
          <span className="workspace-environment"><span className="environment-dot" /> {isRealApiMode() ? '创作模式' : '演示模式'}</span>
          <button className="panel-toggle" type="button" aria-label={rightOpen ? '收起结果栏' : '展开结果栏'} title={rightOpen ? '收起结果栏' : '展开结果栏'} onClick={() => { if (!desktop) setLeftOpen(false); setRightOpen((value) => !value) }}>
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
          if (!window.matchMedia('(min-width: 1101px)').matches) setLeftOpen(false)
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
              <div><h1>{pageTitle ?? activeRoute?.label ?? '页面不存在'}</h1></div>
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
              <div><h1>{selectedSession?.title ?? '新建创作'}</h1></div>
              <SessionState state={workflowState} session={selectedSession} />
            </header>
            <div className="conversation-scroll" ref={conversationScrollRef} data-follow-latest="true" onScroll={(event) => {
              const element = event.currentTarget
              followLatestRef.current = element.scrollHeight - element.scrollTop - element.clientHeight < 56
              element.dataset.followLatest = String(followLatestRef.current)
            }}>
                  {historyMessages.map((message, index) => {
                    if (message.role === 'user') return <UserMessageBubble key={message.id} message={message} assets={assets} onViewImage={onViewImage} />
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
                <section className="studio-start" aria-label="创作灵感">
                  <div className="studio-panorama" aria-hidden="true" />
                  <h2>今天想创作什么？</h2>
                  <p>描述心中的画面，或添加参考图开始编辑。</p>
                  <div className="studio-ideas">
                    {ideas.map(([label, prompt]) => (
                      <button key={label} type="button" onClick={() => composer.current?.insert(prompt)}>
                        {label}<ArrowUpRight size={15} />
                      </button>
                    ))}
                  </div>
                </section>
                  ) : workflowState.status !== 'idle' ? (
                <>
                      {activeTask && <UserMessageBubble
                        dataTestId="active-user-message"
                        assets={assets}
                        onViewImage={onViewImage}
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
              ref={composer}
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
        <div className="asset-sidebar-heading"><h2>创作结果</h2><span className="asset-count">{sessionFiles.length} 张</span></div>
        <section className="preview-section" aria-labelledby="preview-title">
          <div className="panel-section-heading"><h3 id="preview-title">预览</h3><span>{selectedPreview?.name ?? '等待选择图像'}</span></div>
          <div className={`preview-canvas${selectedPreview ? ' has-result' : ''}`}>
            {selectedPreview && (selectedPreview.unavailable || failedAssetIds.has(selectedPreview.id)) ? (
              <div className="asset-unavailable" role="status"><ImageOff size={25} aria-hidden="true" /><strong>图像不存在</strong><small>{selectedPreview.name}</small></div>
            ) : selectedPreview && previewCanRender ? (
              <>
                <img className="result-preview-image" data-testid="result-preview-image" src={selectedPreview.downloadPath} alt={selectedPreview.name} onError={() => markAssetUnavailable(selectedPreview.id)} />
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
                          <button className="asset-list-open" type="button" aria-label={`预览 ${asset.name}`} aria-pressed={previewAssetId === asset.id} onClick={() => selectAsset({ source, id: asset.id })}>
                            <span className={`asset-list-thumb${asset.unavailable || failedAssetIds.has(asset.id) ? ' is-unavailable' : ''}`}>
                              {asset.unavailable || failedAssetIds.has(asset.id) ? <ImageOff size={16} aria-hidden="true" /> : <Images size={15} aria-hidden="true" />}
                              {asset.downloadPath && !asset.unavailable && !failedAssetIds.has(asset.id) && <img src={asset.downloadPath} alt="" onError={() => markAssetUnavailable(asset.id)} />}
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
