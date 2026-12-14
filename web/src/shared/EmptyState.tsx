import { Images } from 'lucide-react'

export function EmptyState({ label }: { label: string }) {
  return <div className="empty-state" role="status"><span><Images size={20} aria-hidden="true" /></span><strong>{label}</strong></div>
}
