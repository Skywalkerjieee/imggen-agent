import { useImperativeHandle, useRef, type Ref, useState, type FormEvent } from 'react'
import { Check, LoaderCircle, Paperclip, Sparkles, X } from 'lucide-react'
import { isRealApiMode, type Asset, type SessionMessageAttachment, type WorkflowId } from '../shared/api'
import { ReferenceAssetPicker, type LightboxTarget, type ThemeId } from '../features/assets/AssetComponents'
import { type WorkflowUiState } from './studioModel'

type SelectedReference = { asset: Asset; previewUrl: string }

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

export function WorkflowComposer({
  ref,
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
  ref: Ref<{ insert: (text: string) => void }>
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
  const input = useRef<HTMLTextAreaElement>(null)
  useImperativeHandle(ref, () => ({
    insert(text) {
      setMessage((draft) => draft.trim() ? (draft + '\n' + text).slice(0, 2000) : text)
      input.current?.focus()
    },
  }), [])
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
          ref={input}
          id="creative-prompt"
          name="prompt"
          data-testid="prompt-input"
          className="prompt-input"
          placeholder="描述画面、风格和光线，或告诉我如何修改参考图…"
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
      selectedAssets={referenceAssets.map(({ asset, previewUrl }) => ({ id: asset.id, name: asset.name, src: previewUrl || asset.downloadPath || '' }))}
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
