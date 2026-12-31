import type { WorkSession } from './api'

export const sessionLabels: Record<WorkSession['status'], string> = {
  completed: '已完成',
  running: '执行中',
  queued: '排队中',
  cancelled: '已取消',
  failed: '执行失败',
}
