import { displayTime } from '../../shared/displayTime'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { BrainCircuit, CircleAlert, Pencil, Plus, Search, Trash2, X } from 'lucide-react'
import type { Memory } from '../../shared/api'
import { EmptyState } from '../../shared/EmptyState'

export function MemoryManager({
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
          <time>{displayTime(memory.updatedAt)}</time>
          <label className="memory-toggle" title={memory.enabled === false ? '启用记忆' : '禁用记忆'}><input type="checkbox" aria-label={`${memory.enabled === false ? '启用' : '禁用'}记忆 ${memory.title}`} checked={memory.enabled !== false} disabled={busy || busyId === memory.id} onChange={() => void toggleMemory(memory)} /><span /></label>
          <button className="download-icon-button" type="button" aria-label={`编辑记忆 ${memory.title}`} title="编辑记忆" disabled={busy || busyId === memory.id} onClick={() => { setEditor({ id: memory.id, title: memory.title, content: memory.detail }); setError(null) }}><Pencil size={15} aria-hidden="true" /></button>
          <button className="download-icon-button danger-action" type="button" aria-label={`删除记忆 ${memory.title}`} title="删除记忆" disabled={busy || busyId === memory.id} onClick={() => void removeMemory(memory)}><Trash2 size={15} aria-hidden="true" /></button>
        </div>
      ))}</div> : <EmptyState label={query.trim() ? '没有匹配的记忆' : '还没有保存的记忆'} />}
      {selectedMemory && <div className="workspace-dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setSelectedMemory(null) }}><section className="memory-detail-dialog" role="dialog" aria-modal="true" aria-labelledby="memory-detail-title"><div className="memory-detail-header"><h2 id="memory-detail-title">{selectedMemory.title}</h2><button className="icon-button" type="button" aria-label="关闭详情" onClick={() => setSelectedMemory(null)}><X size={18} aria-hidden="true" /></button></div><p>{selectedMemory.detail}</p><small>更新于 {displayTime(selectedMemory.updatedAt)}</small></section></div>}
    </div>
  )
}
