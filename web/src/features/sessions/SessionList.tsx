import { useState } from 'react'
import { Archive, CheckCircle2, Clock3, CircleAlert, Pencil } from 'lucide-react'
import type { WorkSession } from '../../shared/api'
import { EmptyState } from '../../shared/EmptyState'

function statusLabel(status: WorkSession['status']) {
  if (status === 'completed') return '已完成'
  if (status === 'running') return '生成中'
  return '排队中'
}
export function SessionList({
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
