import {
  Archive,
  BrainCircuit,
  Images,
  LayoutDashboard,
  Settings,
  type LucideIcon,
} from 'lucide-react'
import {
  type Asset,
  type Memory,
  type Task,
  type UserSession,
  type Workspace,
  type WorkSession,
} from '../shared/api'

export type RouteId = 'workspace' | 'sessions' | 'assets' | 'memory' | 'settings'
export type Route = { id: RouteId; path: string; label: string; group: string; icon: LucideIcon }

export const routes: Route[] = [
  { id: 'workspace', path: '/', label: '创作工作区', group: '工作区', icon: LayoutDashboard },
  { id: 'sessions', path: '/sessions', label: '任务记录', group: '工作区', icon: Archive },
  { id: 'assets', path: '/assets', label: '素材库', group: '资源', icon: Images },
  { id: 'memory', path: '/memory', label: '长期记忆', group: '资源', icon: BrainCircuit },
  { id: 'settings', path: '/settings', label: '设置', group: '系统', icon: Settings },
]

export type PagePayload = {
  user: UserSession['user']
  workspaces?: Workspace[]
  sessions?: WorkSession[]
  assets?: Asset[]
  memories?: Memory[]
}

export type LoadState =
  | { locationKey: string; retry: number; status: 'loading' }
  | { locationKey: string; retry: number; status: 'error'; message: string }
  | { locationKey: string; retry: number; status: 'ready'; data: PagePayload }

export type WorkflowUiState =
  | { status: 'idle' }
  | { status: 'submitting' }
  | { status: 'confirmation'; task: Task }
  | { status: 'processing'; task: Task }
  | { status: 'succeeded'; task: Task; downloadReady: boolean; downloadError?: string }
  | { status: 'cancelled'; task: Task }
  | { status: 'error'; message: string; task?: Task }

export function taskOutputs(task: Task): NonNullable<Task['outputs']> {
  return task.outputs?.length ? task.outputs : task.output ? [task.output] : []
}
