import { displayTime } from '../../shared/displayTime'
import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Check, CircleAlert, Download, Images, LoaderCircle, Plus, SlidersHorizontal, Trash2, Upload, X, ZoomIn, ZoomOut } from 'lucide-react'
import { createPortal } from 'react-dom'
import type { Asset } from '../../shared/api'
import { EmptyState } from '../../shared/EmptyState'

export type ThemeId = 'dark' | 'light'
export type LightboxTarget = { src: string; alt: string; selection?: { selected: boolean; disabled?: boolean; onToggle: () => void } }
function isImageAsset(asset: Asset) {
  return asset.contentType?.startsWith('image/') === true || /\.(png|jpe?g|webp|gif|avif)$/i.test(asset.name)
}

export function ImageLightbox({ target, onClose }: { target: LightboxTarget; onClose: () => void }) {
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
      <div className="image-lightbox-stage" onClick={(event) => { if (event.target === event.currentTarget) onClose() }} onWheel={(event) => { event.preventDefault(); changeScale(event.deltaY > 0 ? 0.9 : 1.1) }}>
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

export function ReferenceAssetPicker({
  theme,
  assets,
  selectedAssetIds,
  selectedAssets,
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
  selectedAssets: Array<{ id: string; name: string; src: string }>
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
        {selectedAssets.length > 0 && <div className="reference-picker-selected" role="group" aria-label="已选参考图" data-testid="reference-picker-selected">
          {selectedAssets.map((asset) => <button className="reference-picker-selected-item" type="button" key={asset.id} aria-label={`放大查看已选参考图 ${asset.name}`} onClick={() => onViewImage({ src: asset.src, alt: asset.name })}>
            <img src={asset.src} alt="" /><span>{asset.name}</span>
          </button>)}
        </div>}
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

export function AssetLibrary({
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
                  <div className="asset-card-copy"><strong title={asset.name}>{asset.name}</strong><small>{asset.size || '图片'} · {displayTime(asset.updatedAt) || '刚刚'}</small></div>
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
