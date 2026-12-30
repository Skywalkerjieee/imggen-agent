import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { ChevronDown, Activity, CircleAlert, ImageOff, X } from 'lucide-react'
import { type Asset, type SessionMessage, type SessionMessageAttachment, type Task } from '../shared/api'
import { type LightboxTarget } from '../features/assets/AssetComponents'
import { type WorkflowUiState, taskOutputs } from './studioModel'

export function UserMessageBubble({
  message,
  assets,
  onViewImage,
  dataTestId,
}: {
  message: SessionMessage
  assets: Asset[]
  onViewImage: (target: LightboxTarget) => void
  dataTestId?: string
}) {
  const availableAssetIds = new Set(assets.map((asset) => asset.id))
  return (
    <div className="user-message" data-testid={dataTestId}>
      {message.attachments?.length ? (
        <div className="message-attachments" aria-label="已发送的参考图">
          {message.attachments.map((attachment) => {
            const missing = !availableAssetIds.has(attachment.id)
            return <div className={`message-attachment${missing ? ' is-missing' : ''}`} key={attachment.id} title={attachment.name}>
              {missing ? <div className="missing-image-notice"><ImageOff size={18} aria-hidden="true" /><span>图像不存在</span></div> : <MessageAttachmentPreview attachment={attachment} onViewImage={onViewImage} />}
              <small>{attachment.name}</small>
            </div>
          })}
        </div>
      ) : null}
      <div className="user-message-bubble">
        <span className="user-message-text">{message.content}</span>
      </div>
    </div>
  )
}

function MessageAttachmentPreview({ attachment, onViewImage }: { attachment: SessionMessageAttachment; onViewImage: (target: LightboxTarget) => void }) {
  const [failed, setFailed] = useState(false)
  if (failed) return <div className="missing-image-notice"><ImageOff size={18} aria-hidden="true" /><span>图像不存在</span></div>
  return <button type="button" aria-label={`放大查看 ${attachment.name}`} onClick={() => onViewImage({ src: attachment.previewUrl, alt: attachment.name })}>
    <img src={attachment.previewUrl} alt={attachment.name} onError={() => setFailed(true)} />
  </button>
}

const MarkdownBody = lazy(() => import('./MarkdownBody'))

export function AssistantMarkdownMessage({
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
    if (scroller && scroller.dataset.followLatest !== 'false') scroller.scrollTop = scroller.scrollHeight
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
        <Suspense fallback={<span>{visibleContent}</span>}><MarkdownBody content={visibleContent} /></Suspense>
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

export function TaskActivityTrace({ task }: { task: Task }) {
  const entries = task.activity ?? []
  if (!entries.length) return null
  const latestIndex = entries.length - 1
  return (
    <details className="workflow-message task-activity-trace" data-testid="task-activity"
      key={task.id} open={task.state === 'failed' || task.state === 'awaiting_confirmation'}>
      <summary>
        <Activity size={16} aria-hidden="true" />
        <strong>执行过程</strong>
        <span>{task.state === 'succeeded' ? `已完成 · ${entries.length} 条记录` : entries[latestIndex].message}</span>
        <ChevronDown size={16} aria-hidden="true" />
      </summary>
      <ol>
        {entries.map((entry, index) => {
          const live = entry.phase === 'started' && index === latestIndex
          return (
            <li data-stage={entry.stage} data-phase={entry.phase} className={live ? 'is-live' : 'is-complete'} key={`${entry.stage}-${entry.phase}-${entry.occurredAt}-${index}`}>
              <span className="task-activity-dot" aria-hidden="true" />
              <div className="task-activity-copy"><span>{entry.message}</span>
                {entry.details?.map((detail, detailIndex) => <p className="task-activity-detail" key={`${detailIndex}-${detail.slice(0, 24)}`}>{detail}</p>)}
              </div>
            </li>
          )
        })}
      </ol>
    </details>
  )
}

function taskPlanMarkdown(task: Task): string {
  const plan = task.plan?.length ? task.plan : ['理解用户需求', '检查上下文并准备执行']
  return `**计划待确认**\n\n> 用户请求：${task.prompt}\n\n计划已生成，具体如下：\n\n${plan.map((step) => `- ${step}`).join('\n')}`
}

export function WorkflowTaskPanel({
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
