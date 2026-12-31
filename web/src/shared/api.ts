import dawn from '../assets/dawn.svg?raw'
import ceramic from '../assets/ceramic.svg?raw'
import palette from '../assets/palette.svg?raw'

export type MockMode = 'normal' | 'empty' | 'error' | 'anonymous' | 'login-error' | 'task-error'

export type UserSession = {
  authenticated: boolean
  user: {
    id: string
    name: string
    email: string
    roles?: string[]
  } | null
  csrfToken?: string
}

export type UserLLMProfile = {
  id: string
  name: string
  enabled: boolean
  baseUrl: string
  model: string
  apiKeyConfigured: boolean
}

export type UserLLMSettings = {
  profiles: UserLLMProfile[]
  defaultLlmEnabled: boolean
}

export type UserLLMSettingsUpdate = {
  name: string
  enabled: boolean
  baseUrl: string
  model: string
  apiKey?: string
}

export type WorkSession = {
  id: string
  title: string
  workspaceId: string
  archived: boolean
  status: 'completed' | 'running' | 'queued' | 'failed' | 'cancelled'
  updatedAt: string
  imageCount: number
}

export type Workspace = {
  id: string
  name: string
  isDefault: boolean
}

export type WorkspaceDeleteResult = { movedSessionCount: number }

export type Asset = {
  id: string
  name: string
  kind: 'image' | 'reference' | 'file'
  updatedAt: string
  size: string
  contentType?: string
  downloadPath?: string
}

export type Memory = {
  id: string
  kind: 'semantic'
  title: string
  detail: string
  updatedAt: string
  enabled?: boolean
}

export type WorkflowId = 'text_to_image_z_image_turbo' | 'image_edit_qwen_2509'

export type TaskState =
  | 'accepted'
  | 'planning'
  | 'awaiting_confirmation'
  | 'queued'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'cancelled'

export type TaskActivity = {
  stage: string
  phase: 'started' | 'completed'
  message: string
  occurredAt: string
  details?: string[]
}

export type ImageGenerationState = {
  status: 'running' | 'completed' | 'failed'
  promptId?: string
  startedAt?: string
  completedAt?: string
}

export type TaskOutput = {
  assetId: string
  filename: string
  downloadPath: string
}

export type Task = {
  id: string
  sessionId: string
  state: TaskState
  stage: string
  progress: number
  prompt: string
  workflow: WorkflowId | null
  createdAt: string
  intent?: string
  plan?: string[]
  activity?: TaskActivity[]
  imageGeneration?: ImageGenerationState
  responseMessage?: string
  output?: TaskOutput
  outputs?: TaskOutput[]
  error?: {
    code: string
    message: string
  }
}

export type TurnInput = {
  message: string
  workflow: WorkflowId | null
  inputAssetIds: string[]
  requireConfirmation: boolean
}

export type SessionMessageAttachment = {
  id: string
  name: string
  previewUrl: string
}

export type SessionMessage = {
  id: string
  role: string
  content: string
  createdAt: string
  taskId?: string
  attachments?: SessionMessageAttachment[]
}

export type SessionDetail = WorkSession & {
  messages: SessionMessage[]
  tasks: Task[]
}

export class ApiError extends Error {
  readonly status: number
  readonly code?: string
  readonly requestId?: string

  constructor(message: string, status = 500, code?: string, requestId?: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
  }
}

export type ApiClient = {
  getSession(): Promise<UserSession>
  getLLMSettings(): Promise<UserLLMSettings>
  createLLMProfile(settings: UserLLMSettingsUpdate): Promise<UserLLMSettings>
  updateLLMProfile(profileId: string, settings: UserLLMSettingsUpdate): Promise<UserLLMSettings>
  setLLMProfileEnabled(profileId: string, enabled: boolean): Promise<UserLLMSettings>
  deleteLLMProfile(profileId: string): Promise<void>
  testLLMProfile(profileId: string): Promise<{ model: string }>
  resetLLMSettings(): Promise<void>
  beginLogin(next?: string, options?: { switchAccount?: boolean }): Promise<boolean>
  logout(): Promise<void>
  listSessions(includeArchived?: boolean): Promise<WorkSession[]>
  listWorkspaces(): Promise<Workspace[]>
  createWorkspace(name: string): Promise<Workspace>
  renameWorkspace(workspaceId: string, name: string): Promise<Workspace>
  deleteWorkspace(workspaceId: string): Promise<WorkspaceDeleteResult>
  mergeWorkspace(workspaceId: string, targetWorkspaceId: string): Promise<WorkspaceDeleteResult>
  splitWorkspace(workspaceId: string, name: string, sessionIds: string[]): Promise<Workspace>
  updateSession(sessionId: string, changes: { title?: string; archived?: boolean }): Promise<WorkSession>
  createSession(title?: string, workspaceId?: string): Promise<WorkSession>
  getSessionDetails(sessionId: string): Promise<SessionDetail>
  listAssets(): Promise<Asset[]>
  uploadAsset(file: File, kind?: 'input' | 'file'): Promise<Asset>
  deleteAsset(assetId: string): Promise<void>
  listMemories(query?: string): Promise<Memory[]>
  createMemory(title: string, content: string): Promise<Memory>
  updateMemory(memoryId: string, changes: { title?: string; content?: string; enabled?: boolean }): Promise<Memory>
  setAllMemoriesEnabled(enabled: boolean): Promise<number>
  deleteMemory(memoryId: string): Promise<void>
  submitTurn(sessionId: string, input: TurnInput): Promise<Task>
  getTask(taskId: string): Promise<Task>
  watchTask(taskId: string, onUpdate: (task: Task) => void, signal: AbortSignal): Promise<Task | undefined>
  confirmTask(taskId: string, approved: boolean): Promise<Task>
  cancelTask(taskId: string): Promise<Task>
  downloadAsset(assetId: string): Promise<{ blob: Blob; filename: string }>
}

const sessions: WorkSession[] = [
  { id: 'ses-1042', title: '春季产品主视觉', workspaceId: 'ws-mock-stellarblade', archived: false, status: 'completed', updatedAt: '今天 10:42', imageCount: 8 },
  { id: 'ses-1039', title: '陶瓷杯场景探索', workspaceId: 'ws-mock-stellarblade', archived: false, status: 'running', updatedAt: '今天 09:18', imageCount: 4 },
  { id: 'ses-1027', title: '品牌色调参考', workspaceId: 'ws-mock-scripts', archived: false, status: 'queued', updatedAt: '昨天 16:05', imageCount: 2 },
]

const workspaces: Workspace[] = [
  { id: 'ws-mock-stellarblade', name: 'StellarBlade', isDefault: false },
  { id: 'ws-mock-scripts', name: 'Scripts', isDefault: false },
  { id: 'ws-mock-default', name: '默认工作区', isDefault: true },
]

function sampleAsset(id: string, name: string, kind: Asset['kind'], updatedAt: string, svg: string): Asset {
  return {
    id, name, kind, updatedAt,
    size: formatBytes(new Blob([svg]).size),
    contentType: 'image/svg+xml',
    downloadPath: `data:image/svg+xml,${encodeURIComponent(svg)}`,
  }
}

const assets: Asset[] = [
  sampleAsset('ast-208', '微光山湖.svg', 'image', '今天 10:44', dawn),
  sampleAsset('ast-201', '陶器与枝叶.svg', 'reference', '昨天 16:12', ceramic),
  sampleAsset('ast-194', '几何色彩.svg', 'image', '11 月 20 日', palette),
]

const memories: Memory[] = [
  { id: 'mem-31', kind: 'semantic', title: '品牌视觉偏好', detail: '自然光、留白构图，避免高饱和背景。', updatedAt: '今天 10:44' },
  { id: 'mem-24', kind: 'semantic', title: '常用画幅', detail: '产品主视觉通常使用 4:5 竖幅。', updatedAt: '昨天 16:12' },
]

const mockUser: NonNullable<UserSession['user']> = {
  id: 'user-alice',
  name: 'Alice',
  email: 'alice@example.test',
  roles: ['user'],
}

function wait<T>(value: T): Promise<T> {
  return new Promise((resolve) => window.setTimeout(() => resolve(value), 80))
}


function createMockApi(mode: MockMode = 'normal'): ApiClient {
  let authenticated = mode !== 'anonymous' && mode !== 'login-error'
  let taskSequence = 1
  const taskPolls = new Map<string, number>()
  const mockTasks = new Map<string, Task>()
  const mockSessions = [...sessions]
  const mockWorkspaces = workspaces.map((workspace) => ({ ...workspace }))
  const manuallyNamedSessions = new Set<string>()
  const mockAssets = [...assets]
  const mockMemories = [...memories]
  let mockLLMSettings: UserLLMSettings = {
    profiles: [],
    defaultLlmEnabled: true,
  }

  async function response<T>(value: T, fail = false): Promise<T> {
    await wait(undefined)
    if (mode === 'error' || (mode === 'login-error' && fail)) {
      throw new ApiError('模拟 API 暂时不可用。', 503, 'mock_unavailable')
    }
    return mode === 'empty' && Array.isArray(value) ? ([] as T) : value
  }

  async function taskResponse<T>(value: T): Promise<T> {
    await wait(undefined)
    if (mode === 'error' || mode === 'task-error') {
      throw new ApiError('模拟任务 API 暂时不可用。', 503, 'mock_task_unavailable')
    }
    return value
  }

  async function requireAuth<T>(value: T): Promise<T> {
    if (!authenticated) {
      throw new ApiError('当前会话已失效，请重新登录。', 401, 'unauthorized')
    }
    return response(value)
  }

  const api: ApiClient = {
    getLLMSettings: async () => requireAuth({ ...mockLLMSettings, profiles: mockLLMSettings.profiles.map((item) => ({ ...item })) }),
    createLLMProfile: async (settings) => {
      await requireAuth(undefined)
      if (!settings.apiKey?.trim()) {
        throw new ApiError('新建 LLM 配置时请填写 API Key。', 422, 'llm_api_key_required')
      }
      const profile: UserLLMProfile = {
        id: crypto.randomUUID(),
        name: settings.name.trim(),
        enabled: settings.enabled,
        baseUrl: settings.baseUrl.trim(),
        model: settings.model.trim(),
        apiKeyConfigured: true,
      }
      mockLLMSettings.profiles = [
        ...mockLLMSettings.profiles.map((item) => ({ ...item, enabled: settings.enabled ? false : item.enabled })),
        profile,
      ]
      return { ...mockLLMSettings, profiles: mockLLMSettings.profiles.map((item) => ({ ...item })) }
    },
    updateLLMProfile: async (profileId, settings) => {
      await requireAuth(undefined)
      const existing = mockLLMSettings.profiles.find((item) => item.id === profileId)
      if (!existing) throw new ApiError('未找到该 LLM 配置。', 404, 'llm_profile_not_found')
      mockLLMSettings.profiles = mockLLMSettings.profiles.map((item) => ({
        ...item,
        ...(item.id === profileId ? {
          name: settings.name.trim(),
          enabled: settings.enabled,
          baseUrl: settings.baseUrl.trim(),
          model: settings.model.trim(),
          apiKeyConfigured: Boolean(settings.apiKey?.trim()) || item.apiKeyConfigured,
        } : settings.enabled ? { enabled: false } : {}),
      }))
      return { ...mockLLMSettings, profiles: mockLLMSettings.profiles.map((item) => ({ ...item })) }
    },
    setLLMProfileEnabled: async (profileId, enabled) => {
      await requireAuth(undefined)
      if (!mockLLMSettings.profiles.some((item) => item.id === profileId)) {
        throw new ApiError('未找到该 LLM 配置。', 404, 'llm_profile_not_found')
      }
      mockLLMSettings.profiles = mockLLMSettings.profiles.map((item) => ({
        ...item,
        enabled: enabled ? item.id === profileId : item.id === profileId ? false : item.enabled,
      }))
      return { ...mockLLMSettings, profiles: mockLLMSettings.profiles.map((item) => ({ ...item })) }
    },
    deleteLLMProfile: async (profileId) => {
      await requireAuth(undefined)
      mockLLMSettings.profiles = mockLLMSettings.profiles.filter((item) => item.id !== profileId)
    },
    testLLMProfile: async (profileId) => {
      await requireAuth(undefined)
      const profile = mockLLMSettings.profiles.find((item) => item.id === profileId)
      if (!profile || !profile.apiKeyConfigured) {
        throw new ApiError('该 LLM 配置缺少 API Key。', 409, 'llm_not_configured')
      }
      return taskResponse({ model: profile.model })
    },
    resetLLMSettings: async () => {
      await requireAuth(undefined)
      mockLLMSettings = {
        profiles: [],
        defaultLlmEnabled: true,
      }
    },
    getSession: async () => response<UserSession>({
      authenticated,
      user: authenticated ? mockUser : null,
      ...(authenticated ? { csrfToken: 'csrf_mock_alice' } : {}),
    }),
    beginLogin: async () => {
      await response(undefined, true)
      authenticated = true
      return false
    },
    logout: async () => {
      await response(undefined)
      authenticated = false
    },
    listSessions: async (includeArchived = false) => requireAuth(
      mockSessions.filter((session) => includeArchived || !session.archived),
    ),
    listWorkspaces: async () => requireAuth(mockWorkspaces.map((workspace) => ({ ...workspace }))),
    createWorkspace: async (name) => {
      await requireAuth(undefined)
      const normalized = name.trim()
      if (!normalized) throw new ApiError('工作区名称不能为空。', 422, 'invalid_workspace_name')
      if (mockWorkspaces.some((workspace) => workspace.name === normalized)) {
        throw new ApiError('工作区名称已存在。', 409, 'workspace_name_conflict')
      }
      const workspace = { id: `ws-mock-${mockWorkspaces.length + 1}`, name: normalized, isDefault: false }
      mockWorkspaces.push(workspace)
      return workspace
    },
    renameWorkspace: async (workspaceId, name) => {
      await requireAuth(undefined)
      const workspace = mockWorkspaces.find((item) => item.id === workspaceId)
      if (!workspace) throw new ApiError('工作区不存在。', 404, 'workspace_not_found')
      const normalized = name.trim()
      if (!normalized) throw new ApiError('工作区名称不能为空。', 422, 'invalid_workspace_name')
      if (mockWorkspaces.some((item) => item.id !== workspaceId && item.name === normalized)) {
        throw new ApiError('工作区名称已存在。', 409, 'workspace_name_conflict')
      }
      workspace.name = normalized
      return { ...workspace }
    },
    deleteWorkspace: async (workspaceId) => {
      await requireAuth(undefined)
      const workspace = mockWorkspaces.find((item) => item.id === workspaceId)
      if (!workspace) throw new ApiError('工作区不存在。', 404, 'workspace_not_found')
      if (workspace.isDefault) throw new ApiError('默认工作区不能删除。', 409, 'default_workspace')
      const target = mockWorkspaces.find((item) => item.isDefault)
      if (!target) throw new ApiError('默认工作区不存在。', 409, 'default_workspace_missing')
      const moved = mockSessions.filter((item) => item.workspaceId === workspaceId)
      moved.forEach((item) => { item.workspaceId = target.id })
      mockWorkspaces.splice(mockWorkspaces.indexOf(workspace), 1)
      return { movedSessionCount: moved.length }
    },
    mergeWorkspace: async (workspaceId, targetWorkspaceId) => {
      await requireAuth(undefined)
      const source = mockWorkspaces.find((item) => item.id === workspaceId)
      const target = mockWorkspaces.find((item) => item.id === targetWorkspaceId)
      if (!source || !target) throw new ApiError('工作区不存在。', 404, 'workspace_not_found')
      if (source.isDefault || source.id === target.id) throw new ApiError('不能合并默认工作区或合并到自身。', 409, 'invalid_merge')
      const moved = mockSessions.filter((item) => item.workspaceId === workspaceId)
      moved.forEach((item) => { item.workspaceId = target.id })
      mockWorkspaces.splice(mockWorkspaces.indexOf(source), 1)
      return { movedSessionCount: moved.length }
    },
    splitWorkspace: async (workspaceId, name, sessionIds) => {
      await requireAuth(undefined)
      const source = mockWorkspaces.find((item) => item.id === workspaceId)
      if (!source) throw new ApiError('工作区不存在。', 404, 'workspace_not_found')
      const normalized = name.trim()
      if (!normalized || mockWorkspaces.some((item) => item.name === normalized)) {
        throw new ApiError('工作区名称无效或已存在。', 409, 'workspace_name_conflict')
      }
      const selected = mockSessions.filter((item) => item.workspaceId === workspaceId && sessionIds.includes(item.id))
      if (!sessionIds.length || selected.length !== sessionIds.length) {
        throw new ApiError('所选会话不属于当前工作区。', 404, 'session_not_found')
      }
      const workspace = { id: `ws-mock-${mockWorkspaces.length + 1}`, name: normalized, isDefault: false }
      mockWorkspaces.push(workspace)
      selected.forEach((item) => { item.workspaceId = workspace.id })
      return workspace
    },
    updateSession: async (sessionId, changes) => {
      await requireAuth(undefined)
      const session = mockSessions.find((item) => item.id === sessionId)
      if (!session) throw new ApiError('会话不存在。', 404, 'session_not_found')
      if (changes.title !== undefined) {
        const title = changes.title.trim()
        if (!title) throw new ApiError('会话标题不能为空。', 422, 'invalid_session_title')
        session.title = title
        manuallyNamedSessions.add(sessionId)
      }
      if (changes.archived !== undefined) session.archived = changes.archived
      session.updatedAt = '刚刚'
      return { ...session }
    },
    createSession: async (title, workspaceId) => {
      await requireAuth(undefined)
      const targetWorkspace = mockWorkspaces.find((item) => item.id === workspaceId)
        ?? mockWorkspaces.find((item) => item.isDefault)
      if (!targetWorkspace) throw new ApiError('工作区不存在。', 404, 'workspace_not_found')
      const session: WorkSession = {
        id: `ses-mock-${String(mockSessions.length + 1).padStart(3, '0')}`,
        title: title || '新建创作',
        workspaceId: targetWorkspace.id,
        archived: false,
        status: 'queued',
        updatedAt: '刚刚',
        imageCount: 0,
      }
      mockSessions.unshift(session)
      return session
    },
    getSessionDetails: async (sessionId) => {
      await requireAuth(undefined)
      const session = mockSessions.find((item) => item.id === sessionId)
      if (!session) throw new ApiError('会话不存在。', 404, 'session_not_found')
      return { ...session, messages: [], tasks: [...mockTasks.values()].filter((task) => task.sessionId === sessionId) }
    },
    listAssets: () => requireAuth(mockAssets),
    uploadAsset: async (file) => {
      await requireAuth(undefined)
      const asset: Asset = {
        id: `ast-upload-${String(mockAssets.length + 1).padStart(3, '0')}`,
        name: file.name,
        kind: 'reference',
        updatedAt: '刚刚',
        size: formatBytes(file.size),
        contentType: file.type,
        downloadPath: URL.createObjectURL(file),
      }
      mockAssets.unshift(asset)
      return asset
    },
    deleteAsset: async (assetId) => {
      await requireAuth(undefined)
      const index = mockAssets.findIndex((item) => item.id === assetId)
      if (index < 0) throw new ApiError('素材不存在。', 404, 'asset_not_found')
      mockAssets.splice(index, 1)
    },
    listMemories: async (query = '') => {
      const result = await requireAuth(mockMemories)
      const normalized = query.trim().toLocaleLowerCase()
      return result.filter((memory) => !normalized || memory.detail.toLocaleLowerCase().includes(normalized))
    },
    createMemory: async (title, content) => {
      await requireAuth(undefined)
      const detail = content.trim()
      const memory: Memory = { id: `mem-${Date.now()}`, kind: 'semantic', title: title.trim(), detail, updatedAt: new Date().toISOString(), enabled: true }
      mockMemories.unshift(memory)
      return memory
    },
    updateMemory: async (memoryId, changes) => {
      await requireAuth(undefined)
      const memory = mockMemories.find((item) => item.id === memoryId)
      if (!memory) throw new ApiError('Memory not found', 404, 'memory_not_found')
      if (changes.content !== undefined) memory.detail = changes.content.trim()
      if (changes.title !== undefined) memory.title = changes.title.trim()
      if (changes.enabled !== undefined) memory.enabled = changes.enabled
      memory.updatedAt = new Date().toISOString()
      return { ...memory }
    },
    setAllMemoriesEnabled: async (enabled) => {
      await requireAuth(undefined)
      for (const memory of mockMemories) memory.enabled = enabled
      return mockMemories.length
    },
    deleteMemory: async (memoryId) => {
      await requireAuth(undefined)
      const index = mockMemories.findIndex((item) => item.id === memoryId)
      if (index < 0) throw new ApiError('记忆不存在。', 404, 'memory_not_found')
      mockMemories.splice(index, 1)
    },
    submitTurn: async (sessionId, input) => {
      await requireAuth(undefined)
      const session = mockSessions.find((item) => item.id === sessionId)
      if (session && !manuallyNamedSessions.has(sessionId) && session.title === '新建创作') {
        session.title = input.message.slice(0, 100)
      }
      const task: Task = {
        id: `tsk-mock-${String(taskSequence++).padStart(4, '0')}`,
        sessionId,
        state: input.requireConfirmation ? 'awaiting_confirmation' : 'queued',
        stage: input.requireConfirmation ? '计划待确认' : '已入队',
        progress: input.requireConfirmation ? 0 : 10,
        prompt: input.message,
        workflow: input.workflow ?? 'text_to_image_z_image_turbo',
        createdAt: '刚刚',
        intent: input.workflow === 'image_edit_qwen_2509' ? 'image_edit' : 'text_to_image',
        plan: [
          '读取当前会话与长期记忆',
          input.workflow === 'image_edit_qwen_2509' ? '准备参考图编辑参数' : '生成文生图提示词与画幅参数',
          '提交图像工作流并保存结果资产',
        ],
        activity: [
          { stage: 'request_received', phase: 'completed', message: '请求已接收。', occurredAt: new Date().toISOString() },
          { stage: 'classify_intent', phase: 'completed', message: `意图识别：${input.workflow === 'image_edit_qwen_2509' ? '图像编辑' : '文生图'}（模型识别）。`, occurredAt: new Date().toISOString() },
          { stage: 'plan_task', phase: 'completed', message: `计划已生成：模型规划，工作流 ${input.workflow ?? 'text_to_image_z_image_turbo'}。`, occurredAt: new Date().toISOString() },
          { stage: 'review_task', phase: 'completed', message: '执行参数校验：检查通过。', occurredAt: new Date().toISOString() },
        ],
      }
      mockTasks.set(task.id, task)
      taskPolls.set(task.id, 0)
      return taskResponse(task)
    },
    getTask: async (taskId) => {
      await requireAuth(undefined)
      const task = mockTasks.get(taskId)
      if (!task) throw new ApiError('任务不存在。', 404, 'task_not_found')
      if (task.state === 'queued' || task.state === 'running') {
        const polls = (taskPolls.get(task.id) ?? 0) + 1
        taskPolls.set(task.id, polls)
        if (polls === 1) {
          task.state = 'running'
          task.stage = '生成中'
          task.progress = 35
          task.imageGeneration = task.imageGeneration ?? { status: 'running', promptId: `mock-${task.id}`, startedAt: new Date().toISOString() }
          if (!task.activity?.some((entry) => entry.stage === 'comfyui_submitted')) {
            task.activity = [...(task.activity ?? []), { stage: 'comfyui_submitted', phase: 'completed', message: '图像生成已开始。', occurredAt: new Date().toISOString() }]
          }
        } else if (polls === 2) {
          task.state = 'running'
          task.stage = '渲染结果'
          task.progress = 72
          task.imageGeneration = { ...task.imageGeneration, status: 'completed', completedAt: new Date().toISOString() }
          task.activity = [...(task.activity ?? []),
            { stage: 'call_comfyui', phase: 'completed', message: '图像生成完成。', occurredAt: new Date().toISOString() },
            { stage: 'analyze_output', phase: 'started', message: '正在检查生成图像……', occurredAt: new Date().toISOString() },
          ]
        } else if (polls >= 3) {
          task.state = 'succeeded'
          task.stage = '已完成'
          task.progress = 100
          if (!task.activity?.some((entry) => entry.stage === 'respond' && entry.phase === 'completed')) {
            task.activity = [...(task.activity ?? []),
              { stage: 'analyze_output', phase: 'completed', message: '生成图像检查完成。', occurredAt: new Date().toISOString() },
              { stage: 'respond', phase: 'completed', message: '最终回复已生成。', occurredAt: new Date().toISOString() },
            ]
          }
          task.responseMessage = '任务已完成。演示模式展示固定样图，未调用生成模型。'
          task.output = {
            assetId: `ast-result-${task.id}`,
            filename: 'imggen-result-mock.svg',
            downloadPath: `data:image/svg+xml,${encodeURIComponent(dawn)}`,
          }
        }
      }
      return taskResponse(task)
    },
    watchTask: async (taskId, onUpdate, signal) => {
      let latest: Task | undefined
      for (let attempt = 0; attempt < 120 && !signal.aborted; attempt += 1) {
        latest = await (api.getTask(taskId))
        onUpdate(latest)
        if (latest.state === 'awaiting_confirmation' || ['succeeded', 'failed', 'cancelled'].includes(latest.state)) return latest
        await new Promise((resolve) => window.setTimeout(resolve, 250))
      }
      return latest
    },
    confirmTask: async (taskId, approved) => {
      await requireAuth(undefined)
      const task = mockTasks.get(taskId)
      if (!task) throw new ApiError('任务不存在。', 404, 'task_not_found')
      if (!approved) {
        task.state = 'cancelled'
        task.stage = '已取消'
        task.progress = 0
      } else {
        task.state = 'running'
        task.stage = '生成中'
        task.progress = 35
        task.imageGeneration = { status: 'running', promptId: `mock-${task.id}`, startedAt: new Date().toISOString() }
        task.activity = [...(task.activity ?? []),
          { stage: 'confirmation_received', phase: 'completed', message: '用户已确认计划，准备开始执行。', occurredAt: new Date().toISOString() },
          { stage: 'comfyui_submitted', phase: 'completed', message: '图像生成已开始。', occurredAt: new Date().toISOString() },
        ]
        taskPolls.set(task.id, 0)
      }
      return taskResponse(task)
    },
    cancelTask: async (taskId) => {
      await requireAuth(undefined)
      const task = mockTasks.get(taskId)
      if (!task) throw new ApiError('任务不存在。', 404, 'task_not_found')
      task.state = 'cancelled'
      task.stage = '已取消'
      task.progress = 0
      return taskResponse(task)
    },
    downloadAsset: async (assetId) => {
      const task = [...mockTasks.values()].find((item) => item.output?.assetId === assetId)
      const asset = mockAssets.find((item) => item.id === assetId)
      if (!task?.output && !asset) throw new ApiError('结果资产不存在。', 404, 'asset_not_found')
      await taskResponse(undefined)
      if (asset?.downloadPath) {
        // 模拟素材来自内嵌样例或本次上传的 blob，下载与预览使用相同内容。
        const file = await fetch(asset.downloadPath)
        return { blob: await file.blob(), filename: asset.name }
      }
      if (!task?.output) throw new ApiError('asset_not_found', 404, 'asset_not_found')
      return { blob: new Blob([dawn], { type: 'image/svg+xml' }), filename: task.output.filename }
    },
  }
  return api
}

type AuthSessionResponse = {
  authenticated: boolean
  user: {
    id: string
    display_name: string
    email: string
    roles?: string[]
  } | null
  csrf_token?: string
}

type ApiLLMSettings = {
  profiles: Array<{
    id: string
    name: string
    enabled: boolean
    base_url: string
    model: string
    api_key_configured: boolean
  }>
  default_llm_enabled: boolean
}

function mapLLMSettings(payload: ApiLLMSettings): UserLLMSettings {
  return {
    profiles: payload.profiles.map((profile) => ({
      id: profile.id,
      name: profile.name,
      enabled: profile.enabled,
      baseUrl: profile.base_url,
      model: profile.model,
      apiKeyConfigured: profile.api_key_configured,
    })),
    defaultLlmEnabled: payload.default_llm_enabled,
  }
}

function mapAuthSession(payload: AuthSessionResponse): UserSession {
  return {
    authenticated: payload.authenticated,
    user: payload.user
      ? { id: payload.user.id, name: payload.user.display_name, email: payload.user.email, roles: payload.user.roles }
      : null,
    csrfToken: payload.csrf_token,
  }
}

type ApiTaskPayload = Omit<Partial<Task>, 'activity' | 'imageGeneration'> & {
  session_id?: string
  created_at?: string
  input_asset_ids?: string[]
  activity?: Array<{
    stage?: string
    phase?: string
    message?: string
    occurred_at?: string
    occurredAt?: string
    details?: unknown
  }>
  imageGeneration?: ImageGenerationState
  image_generation?: {
    status?: string
    prompt_id?: string
    started_at?: string
    completed_at?: string
  } | null
  result?: { output_images?: string[]; message?: string } | null
}

type ApiSessionPayload = {
  id: string
  title?: string
  workspace_id?: string
  archived?: boolean
  status?: string
  updated_at?: string
  image_count?: number
  recent_task?: ApiTaskPayload | null
  latest_task?: ApiTaskPayload | null
  messages?: Array<{
    id: string
    role: string
    content: string
    created_at?: string
    metadata?: {
      task_id?: string
      input_assets?: Array<{ id: string; name: string; download_path: string }>
    }
  }>
  tasks?: ApiTaskPayload[]
}

type ApiWorkspacePayload = {
  id: string
  name: string
  is_default: boolean
}

type ApiAssetPayload = {
  id: string
  kind: 'input' | 'output' | 'file'
  filename?: string | null
  content_type?: string | null
  size_bytes?: number
  created_at?: string
  download_path?: string
}

function formatBytes(bytes = 0): string {
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB']
  let value = bytes / 1024
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toFixed(value >= 10 ? 0 : 1)} ${units[unit]}`
}

function mapAsset(asset: ApiAssetPayload): Asset {
  return {
    id: asset.id,
    name: asset.filename || asset.id,
    kind: asset.kind === 'input' ? 'reference' : asset.kind === 'output' ? 'image' : 'file',
    updatedAt: asset.created_at ?? '',
    size: formatBytes(asset.size_bytes),
    contentType: asset.content_type ?? undefined,
    downloadPath: asset.download_path ?? `/api/assets/${encodeURIComponent(asset.id)}`,
  }
}

function mapSession(session: ApiSessionPayload): WorkSession {
  const latest = session.recent_task ?? session.latest_task
  const latestState = latest?.state
  const status = !latest
    ? 'queued'
    : latestState === 'succeeded' || session.status === 'succeeded'
    ? 'completed'
    : latestState === 'failed' || session.status === 'failed'
      ? 'failed'
      : latestState === 'cancelled' || session.status === 'cancelled'
        ? 'cancelled'
        : ['accepted', 'planning', 'awaiting_confirmation', 'queued', 'running'].includes(latestState ?? session.status ?? '')
          ? 'running'
          : 'queued'
  return {
    id: session.id,
    title: session.title ?? '新建创作',
    workspaceId: session.workspace_id ?? 'workspace-default',
    archived: session.archived ?? false,
    status,
    updatedAt: session.updated_at ?? '',
    imageCount: session.image_count ?? (latest?.result?.output_images?.length ?? 0),
  }
}

function mapWorkspace(workspace: ApiWorkspacePayload): Workspace {
  return { id: workspace.id, name: workspace.name, isDefault: workspace.is_default }
}

function mapTask(payload: ApiTaskPayload | { task: ApiTaskPayload }): Task {
  const task = 'task' in payload ? payload.task : payload
  const resultOutputs = (task.result?.output_images ?? []).map((downloadPath) => {
    const outputAssetId = downloadPath.match(/\/api\/assets\/([^/?#]+)/)?.[1]
    const assetId = outputAssetId ? decodeURIComponent(outputAssetId) : downloadPath
    const filename = outputAssetId ? decodeURIComponent(outputAssetId) : downloadPath.split(/[/?#]/).filter(Boolean).at(-1) ?? '生成图像'
    return { assetId, filename, downloadPath }
  })
  const outputs = task.outputs?.length
    ? task.outputs
    : resultOutputs.length
      ? resultOutputs
      : task.output
        ? [task.output]
        : []
  const output = task.output ?? outputs[0]
  const activity = task.activity?.flatMap((entry) => (
    entry.stage && (entry.phase === 'started' || entry.phase === 'completed') && entry.message
      ? [{
          stage: entry.stage,
          phase: entry.phase,
          message: entry.message,
          occurredAt: entry.occurredAt ?? entry.occurred_at ?? '',
          ...(Array.isArray(entry.details)
            ? { details: entry.details.filter((detail): detail is string => typeof detail === 'string') }
            : {}),
        } satisfies TaskActivity]
      : []
  ))
  const generationStatus = task.imageGeneration?.status ?? task.image_generation?.status
  const imageGeneration = generationStatus && ['running', 'completed', 'failed'].includes(generationStatus)
    ? {
        status: generationStatus as ImageGenerationState['status'],
        promptId: task.imageGeneration?.promptId ?? task.image_generation?.prompt_id,
        startedAt: task.imageGeneration?.startedAt ?? task.image_generation?.started_at,
        completedAt: task.imageGeneration?.completedAt ?? task.image_generation?.completed_at,
      }
    : undefined
  return {
    id: task.id ?? '',
    sessionId: task.sessionId ?? task.session_id ?? '',
    state: task.state ?? 'accepted',
    stage: task.stage ?? task.state ?? '已接收',
    progress: task.progress ?? 0,
    prompt: task.prompt ?? '',
    workflow: task.workflow ?? null,
    createdAt: task.createdAt ?? task.created_at ?? '',
    intent: task.intent,
    plan: task.plan,
    activity,
    imageGeneration,
    responseMessage: task.result?.message,
    output,
    outputs,
    error: typeof task.error === 'object' ? task.error : undefined,
  }
}

function createHttpApi(): ApiClient {
  let csrfToken: string | undefined

  function apiError(response: Response, payload: unknown): ApiError {
    const value = payload as { error?: { code?: string; message?: string; request_id?: string }; detail?: string } | null
    if (response.status === 401 && !isLocalAuthMode()) window.dispatchEvent(new Event('imggen:unauthorized'))
    return new ApiError(
      value?.error?.message ?? value?.detail ?? `请求失败（${response.status}）`,
      response.status,
      value?.error?.code,
      value?.error?.request_id,
    )
  }

  async function requestWithHeaders<T>(path: string, init: RequestInit = {}): Promise<{ data: T; headers: Headers }> {
    const method = init.method ?? 'GET'
    const headers = new Headers(init.headers)
    headers.set('Accept', 'application/json')
    if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json')
    if (method !== 'GET' && csrfToken) headers.set('X-CSRF-Token', csrfToken)

    let response: Response
    try {
      response = await fetch(path, { ...init, credentials: 'include', headers })
    } catch {
      throw new ApiError('无法连接业务服务，请确认 FastAPI 正在运行。', 503, 'api_unavailable')
    }
    if (response.status === 204) return { data: undefined as T, headers: response.headers }

    const payload = await response.json().catch(() => null)
    if (!response.ok) throw apiError(response, payload)
    return { data: payload as T, headers: response.headers }
  }

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    return (await requestWithHeaders<T>(path, init)).data
  }

  function taskIsWaitingOrDone(task: Task): boolean {
    return task.state === 'awaiting_confirmation' || ['succeeded', 'failed', 'cancelled'].includes(task.state)
  }

  async function waitForNextUpdate(signal: AbortSignal, delay: number) {
    await new Promise<void>((resolve) => {
      const timer = window.setTimeout(resolve, delay)
      signal.addEventListener('abort', () => {
        window.clearTimeout(timer)
        resolve()
      }, { once: true })
    })
  }

  async function watchTask(taskId: string, onUpdate: (task: Task) => void, signal: AbortSignal): Promise<Task | undefined> {
    let latest: Task | undefined
    let lastEventId = ''
    for (let attempt = 0; attempt < 4 && !signal.aborted; attempt += 1) {
      try {
        const headers = new Headers({ Accept: 'text/event-stream' })
        if (lastEventId) headers.set('Last-Event-ID', lastEventId)
        const response = await fetch(`/api/tasks/${encodeURIComponent(taskId)}/events`, { credentials: 'include', headers, signal })
        if (!response.ok) {
          const payload = await response.json().catch(() => null)
          throw apiError(response, payload)
        }
        if (!response.body) throw new ApiError('浏览器不支持读取任务事件流。', 501, 'sse_unavailable')
        const reader = response.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''
        while (!signal.aborted) {
          const { value, done } = await reader.read()
          if (done) break
          buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
          let boundary = buffer.indexOf('\n\n')
          while (boundary >= 0) {
            const block = buffer.slice(0, boundary)
            buffer = buffer.slice(boundary + 2)
            const lines = block.split('\n')
            for (const line of lines) {
              if (line.startsWith('id:')) lastEventId = line.slice(3).trim()
            }
            const eventData = lines
              .filter((line) => line.startsWith('data:'))
              .map((line) => line.slice(5).trimStart())
              .join('\n')
            if (eventData) {
              let streamedStage = ''
              try {
                const event = JSON.parse(eventData) as { event_type?: string; data?: { stage?: string } }
                if (event.event_type === 'progress') streamedStage = event.data?.stage ?? ''
              } catch {
                // A malformed event must not stop the task status fallback.
              }
              const currentTask = await request<ApiTaskPayload | { task: ApiTaskPayload }>(`/api/tasks/${encodeURIComponent(taskId)}`).then(mapTask)
              if (streamedStage) currentTask.stage = streamedStage
              latest = currentTask
              onUpdate(currentTask)
              if (taskIsWaitingOrDone(currentTask)) {
                await reader.cancel()
                return currentTask
              }
            }
            boundary = buffer.indexOf('\n\n')
          }
        }
        if (signal.aborted) return latest
      } catch (error) {
        if (signal.aborted) return latest
        if (error instanceof ApiError && error.status < 500) throw error
      }
      await waitForNextUpdate(signal, 500)
    }

    const deadline = Date.now() + 10 * 60 * 1000
    while (!signal.aborted && Date.now() < deadline) {
      try {
        const currentTask = await request<ApiTaskPayload | { task: ApiTaskPayload }>(`/api/tasks/${encodeURIComponent(taskId)}`).then(mapTask)
        latest = currentTask
        onUpdate(currentTask)
        if (taskIsWaitingOrDone(currentTask)) return currentTask
      } catch (error) {
        if (error instanceof ApiError && error.status < 500) throw error
      }
      await waitForNextUpdate(signal, 1500)
    }
    return latest
  }

  return {
    getLLMSettings: async () => mapLLMSettings(await request<ApiLLMSettings>('/api/settings/llm')),
    createLLMProfile: async (settings) => mapLLMSettings(await request<ApiLLMSettings>('/api/settings/llm/profiles', {
      method: 'POST',
      body: JSON.stringify({
        name: settings.name,
        enabled: settings.enabled,
        base_url: settings.baseUrl,
        model: settings.model,
        ...(settings.apiKey?.trim() ? { api_key: settings.apiKey } : {}),
      }),
    })),
    updateLLMProfile: async (profileId, settings) => mapLLMSettings(await request<ApiLLMSettings>(`/api/settings/llm/profiles/${encodeURIComponent(profileId)}`, {
      method: 'PUT',
      body: JSON.stringify({
        name: settings.name,
        enabled: settings.enabled,
        base_url: settings.baseUrl,
        model: settings.model,
        ...(settings.apiKey?.trim() ? { api_key: settings.apiKey } : {}),
      }),
    })),
    setLLMProfileEnabled: async (profileId, enabled) => mapLLMSettings(await request<ApiLLMSettings>(`/api/settings/llm/profiles/${encodeURIComponent(profileId)}/activation`, {
      method: 'PATCH',
      body: JSON.stringify({ enabled }),
    })),
    deleteLLMProfile: async (profileId) => request<void>(`/api/settings/llm/profiles/${encodeURIComponent(profileId)}`, { method: 'DELETE' }),
    testLLMProfile: async (profileId) => request<{ ok: boolean; model: string }>(`/api/settings/llm/profiles/${encodeURIComponent(profileId)}/test`, { method: 'POST' }),
    resetLLMSettings: async () => request<void>('/api/settings/llm', { method: 'DELETE' }),
    getSession: async () => {
      if (isLocalAuthMode()) {
        return {
          authenticated: true,
          user: { id: 'radmin-lan-test', name: 'Radmin LAN 测试用户', email: '', roles: ['user'] },
        }
      }
      const session = mapAuthSession(await request<AuthSessionResponse>('/auth/session'))
      csrfToken = session.csrfToken
      return session
    },
    beginLogin: async (next = '/', options) => {
      const params = new URLSearchParams()
      if (next) params.set('next', next)
      if (options?.switchAccount) params.set('switch_account', 'true')
      const query = params.toString() ? `?${params.toString()}` : ''
      window.location.assign(`/auth/login${query}`)
      return true
    },
    logout: async () => {
      if (isLocalAuthMode()) return
      await request<void>('/auth/logout', { method: 'POST' })
      csrfToken = undefined
    },
    listSessions: async (includeArchived = true) => {
      const sessions: WorkSession[] = []
      const seenCursors = new Set<string>()
      let cursor: string | null = null
      do {
        const query = new URLSearchParams({
          limit: '100',
          status: includeArchived ? 'all' : 'active',
        })
        if (cursor) query.set('cursor', cursor)
        const response = await requestWithHeaders<ApiSessionPayload[]>(`/api/sessions?${query.toString()}`)
        sessions.push(...response.data.map(mapSession))
        const nextCursor = response.headers.get('X-Next-Cursor')
        if (nextCursor && seenCursors.has(nextCursor)) {
          throw new ApiError('会话分页游标重复，已停止加载。', 502, 'invalid_session_cursor')
        }
        if (nextCursor) seenCursors.add(nextCursor)
        cursor = nextCursor
      } while (cursor)
      return sessions
    },
    listWorkspaces: async () => (await request<ApiWorkspacePayload[]>('/api/workspaces')).map(mapWorkspace),
    createWorkspace: async (name) => mapWorkspace(await request<ApiWorkspacePayload>('/api/workspaces', {
      method: 'POST',
      body: JSON.stringify({ name }),
    })),
    renameWorkspace: async (workspaceId, name) => mapWorkspace(await request<ApiWorkspacePayload>(`/api/workspaces/${encodeURIComponent(workspaceId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ name }),
    })),
    deleteWorkspace: async (workspaceId) => {
      const result = await request<{ moved_session_count: number }>(`/api/workspaces/${encodeURIComponent(workspaceId)}`, { method: 'DELETE' })
      return { movedSessionCount: result.moved_session_count }
    },
    mergeWorkspace: async (workspaceId, targetWorkspaceId) => {
      const result = await request<{ moved_session_count: number }>(`/api/workspaces/${encodeURIComponent(workspaceId)}/merge`, {
        method: 'POST',
        body: JSON.stringify({ target_workspace_id: targetWorkspaceId }),
      })
      return { movedSessionCount: result.moved_session_count }
    },
    splitWorkspace: async (workspaceId, name, sessionIds) => mapWorkspace(await request<ApiWorkspacePayload>(`/api/workspaces/${encodeURIComponent(workspaceId)}/split`, {
      method: 'POST',
      body: JSON.stringify({ name, session_ids: sessionIds }),
    })),
    updateSession: async (sessionId, changes) => mapSession(await request<ApiSessionPayload>(`/api/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    })),
    createSession: async (title, workspaceId) => mapSession(await request<ApiSessionPayload>('/api/sessions', {
      method: 'POST',
      body: JSON.stringify({ ...(title ? { title } : {}), ...(workspaceId ? { workspace_id: workspaceId } : {}) }),
    })),
    getSessionDetails: async (sessionId) => {
      const session = await request<ApiSessionPayload>(`/api/sessions/${encodeURIComponent(sessionId)}`)
      return {
        ...mapSession(session),
        messages: (session.messages ?? []).map((message) => ({
          id: message.id,
          role: message.role,
          content: message.content,
          createdAt: message.created_at ?? '',
          taskId: message.metadata?.task_id,
          ...(message.metadata?.input_assets?.length
            ? {
                attachments: message.metadata.input_assets.map((asset) => ({
                  id: asset.id,
                  name: asset.name,
                  previewUrl: asset.download_path,
                })),
              }
            : {}),
        })),
        tasks: (session.tasks ?? []).map(mapTask),
      }
    },
    listAssets: async () => {
      const assets: Asset[] = []
      let cursor: string | null = null
      do {
        const query = new URLSearchParams({ limit: '20' })
        if (cursor) query.set('cursor', cursor)
        const response = await request<{ assets: ApiAssetPayload[]; next_cursor?: string | null }>(`/api/assets?${query.toString()}`)
        assets.push(...response.assets.map(mapAsset))
        cursor = response.next_cursor ?? null
      } while (cursor)
      return assets
    },
    uploadAsset: async (file, kind = 'input') => {
      const form = new FormData()
      form.append('file', file)
      form.append('kind', kind)
      const payload = await request<{ asset: ApiAssetPayload }>('/api/assets', { method: 'POST', body: form })
      return mapAsset(payload.asset)
    },
    deleteAsset: (assetId) => request<void>(`/api/assets/${encodeURIComponent(assetId)}`, { method: 'DELETE' }),
    listMemories: async (query = '') => {
      const memories: Memory[] = []
      let cursor: string | null = null
      do {
        const params = new URLSearchParams({ kind: 'preference', limit: '100' })
        if (query.trim()) params.set('query', query.trim())
        if (cursor) params.set('cursor', cursor)
        const payload = await request<{ memories: Array<{ id: string; kind: string; title?: string; content?: string; text: string; enabled?: boolean; updated_at?: string }>; next_cursor?: string | null }>(`/api/memories?${params.toString()}`)
        memories.push(...payload.memories.filter((memory) => memory.kind === 'preference').map((memory) => ({
          id: memory.id,
          kind: 'semantic' as const,
          title: memory.title || memory.text.slice(0, 60),
          detail: memory.content || memory.text,
          updatedAt: memory.updated_at ?? '',
          enabled: memory.enabled ?? true,
        })))
        cursor = payload.next_cursor ?? null
      } while (cursor)
      return memories
    },
    createMemory: async (title, content) => {
      const payload = await request<{ memory: { id: string; kind: string; title?: string; content?: string; text: string; enabled?: boolean; updated_at?: string } }>('/api/memories', { method: 'POST', body: JSON.stringify({ title, content }) })
      const memory = payload.memory
      return { id: memory.id, kind: 'semantic', title: memory.title || memory.text.slice(0, 60), detail: memory.content || memory.text, updatedAt: memory.updated_at ?? '', enabled: memory.enabled ?? true }
    },
    updateMemory: async (memoryId, changes) => {
      const payload = await request<{ memory: { id: string; kind: string; title?: string; content?: string; text: string; enabled?: boolean; updated_at?: string } }>(`/api/memories/${encodeURIComponent(memoryId)}`, { method: 'PATCH', body: JSON.stringify(changes) })
      const memory = payload.memory
      return { id: memory.id, kind: 'semantic', title: memory.title || memory.text.slice(0, 60), detail: memory.content || memory.text, updatedAt: memory.updated_at ?? '', enabled: memory.enabled ?? true }
    },
    setAllMemoriesEnabled: async (enabled) => (await request<{ updated: number }>('/api/memories/enabled', { method: 'PATCH', body: JSON.stringify({ enabled }) })).updated,
    deleteMemory: (memoryId) => request<void>(`/api/memories/${encodeURIComponent(memoryId)}`, { method: 'DELETE' }),
    submitTurn: async (sessionId, input) => mapTask(await request<ApiTaskPayload | { task: ApiTaskPayload }>(`/api/sessions/${encodeURIComponent(sessionId)}/turns`, {
      method: 'POST',
      body: JSON.stringify({
        message: input.message,
        workflow: input.workflow,
        input_asset_ids: input.inputAssetIds,
        options: { require_confirmation: input.requireConfirmation },
      }),
    })),
    getTask: async (taskId) => mapTask(await request<ApiTaskPayload | { task: ApiTaskPayload }>(`/api/tasks/${encodeURIComponent(taskId)}`)),
    watchTask,
    confirmTask: async (taskId, approved) => mapTask(await request<ApiTaskPayload | { task: ApiTaskPayload }>(`/api/tasks/${encodeURIComponent(taskId)}/confirm`, {
      method: 'POST',
      body: JSON.stringify({ approved }),
    })),
    cancelTask: async (taskId) => mapTask(await request<ApiTaskPayload | { task: ApiTaskPayload }>(`/api/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' })),
    downloadAsset: async (assetId) => {
      let response: Response
      try {
        response = await fetch(`/api/assets/${encodeURIComponent(assetId)}`, { credentials: 'include' })
      } catch {
        throw new ApiError('无法连接资产服务。', 503, 'asset_download_failed')
      }
      if (!response.ok) throw apiError(response, await response.json().catch(() => null))
      const disposition = response.headers.get('Content-Disposition') ?? ''
      const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
      const plainName = disposition.match(/filename="?([^";]+)"?/i)?.[1]
      const filename = encodedName ? decodeURIComponent(encodedName) : plainName ?? `${assetId}`
      return { blob: await response.blob(), filename }
    },
  }
}

function createOidcMockApi(): ApiClient {
  const mock = createMockApi()
  let csrfToken: string | undefined

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers)
    headers.set('Accept', 'application/json')
    if (init.method && init.method !== 'GET' && csrfToken) headers.set('X-CSRF-Token', csrfToken)
    let response: Response
    try {
      response = await fetch(path, { ...init, credentials: 'include', headers })
    } catch {
      throw new ApiError('无法连接登录服务，请检查 FastAPI 是否运行。', 503, 'auth_unavailable')
    }
    if (response.status === 204) return undefined as T
    const payload = await response.json().catch(() => null) as AuthSessionResponse | {
      error?: { code?: string; message?: string }
    } | null
    if (!response.ok) {
      const error = payload && 'error' in payload ? payload.error : undefined
      throw new ApiError(error?.message ?? `认证请求失败（${response.status}）`, response.status, error?.code)
    }
    return payload as T
  }

  return {
    ...mock,
    getSession: async () => {
      const session = mapAuthSession(await request<AuthSessionResponse>('/auth/session'))
      csrfToken = session.csrfToken
      return session
    },
    beginLogin: async (next = '/', options) => {
      const params = new URLSearchParams({ next })
      if (options?.switchAccount) params.set('switch_account', 'true')
      window.location.assign(`/auth/login?${params.toString()}`)
      return true
    },
    logout: async () => {
      await request<void>('/auth/logout', { method: 'POST' })
      csrfToken = undefined
    },
  }
}

export function isOidcMode(): boolean {
  const params = new URLSearchParams(window.location.search)
  return import.meta.env.VITE_AUTH_MODE === 'oidc' || params.get('auth') === 'oidc'
}

export function isLocalAuthMode(): boolean {
  return import.meta.env.VITE_AUTH_MODE === 'local'
}

export function isRealApiMode(): boolean {
  const params = new URLSearchParams(window.location.search)
  return import.meta.env.VITE_API_MODE === 'real' || params.get('api') === 'real'
}

export function getApiClient(): ApiClient {
  const params = new URLSearchParams(window.location.search)
  const mode = params.get('mock')
  if (isRealApiMode()) return createHttpApi()
  if (isOidcMode()) return createOidcMockApi()
  if (mode === 'empty' || mode === 'error' || mode === 'anonymous' || mode === 'login-error' || mode === 'task-error') return createMockApi(mode)
  return createMockApi()
}
