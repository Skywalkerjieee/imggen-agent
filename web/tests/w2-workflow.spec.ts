import { expect, test } from '@playwright/test'

async function enterPrompt(page: import('@playwright/test').Page, prompt = '生成一张自然光下的春日陶瓷杯主视觉') {
  await page.getByTestId('prompt-input').fill(prompt)
  await page.getByTestId('submit-task').click()
}

async function openOutputPanelIfCollapsed(page: import('@playwright/test').Page) {
  const isOpen = await page.locator('.asset-sidebar').evaluate((element) => element.classList.contains('is-open'))
  if (!isOpen) await page.locator('.workspace-top-actions .panel-toggle').click()
}

test('creates a plan, confirms the task, tracks progress, and downloads the mock result', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByTestId('creative-composer')).toBeVisible()
  const assetRequests: string[] = []
  page.on('request', (request) => {
    if (new URL(request.url()).pathname.startsWith('/api/assets/')) assetRequests.push(request.url())
  })
  await enterPrompt(page)

  const plan = page.getByTestId('task-plan')
  await expect(plan).toBeVisible()
  await expect(page.locator('.session-state')).toHaveText('待确认')
  await expect(plan).toContainText('计划待确认')
  await expect(plan).toContainText('读取当前会话与长期记忆')
  await expect(plan).toContainText('生成一张自然光下的春日陶瓷杯主视觉')
  const activity = page.getByTestId('task-activity')
  await expect(activity).toContainText('意图识别：文生图')
  await expect(activity).toContainText('计划已生成')
  const review = activity.locator('li[data-stage="review_task"][data-phase="completed"] .task-activity-copy span')
  await expect(review).toBeVisible()
  await expect(review).toHaveText(/\S/)
  const confirmation = page.getByTestId('composer-confirmation')
  await expect(confirmation).toBeVisible()
  await expect(confirmation).toContainText('计划已生成')
  await expect(page.getByTestId('creative-composer').getByTestId('confirm-task')).toBeVisible()

  await page.getByTestId('confirm-task').click()
  const generationProgress = page.locator('.task-progress-bar')
  if (test.info().project.name === 'desktop-chromium') {
    await expect(generationProgress).toBeVisible()
    await expect(generationProgress).toHaveAttribute('aria-valuetext', '图像正在生成')
    await expect(generationProgress).not.toHaveAttribute('aria-valuenow', /.+/)
  }
  const result = page.getByTestId('task-result')
  await expect(result).toBeVisible({ timeout: 8000 })
  await expect(result).toContainText('任务已完成')
  await expect(page.locator('.session-state')).toHaveText('已完成')
  await expect(result).toContainText('imggen-result-mock.svg')
  const preview = result.getByRole('img', { name: 'imggen-result-mock.svg' })
  await expect(preview).toBeVisible()
  await preview.evaluate((image: HTMLImageElement) => image.decode())
  expect(assetRequests).toEqual([])
  await expect(page.getByTestId('task-activity')).toContainText('图像生成已开始')
  await expect(page.getByTestId('task-activity')).toContainText('最终回复已生成')
  const trace = page.getByTestId('task-activity')
  await expect(trace.locator('ol')).toBeHidden()
  await trace.locator('summary').click()
  await expect(trace.locator('ol')).toBeVisible()
  await trace.locator('summary').click()
  await expect(generationProgress).toHaveCount(0)

  await openOutputPanelIfCollapsed(page)
  const download = page.waitForEvent('download')
  await page.getByTestId('download-result').click()
  expect((await download).suggestedFilename()).toBe('imggen-result-mock.svg')
  await expect(page.getByRole('status')).toContainText('图像已下载。')
})

test('short user messages use a compact right-aligned bubble', async ({ page }) => {
  await page.goto('/')
  await enterPrompt(page, '你好')

  const bubble = page.getByTestId('active-user-message').locator('.user-message-bubble')
  const composer = page.getByTestId('creative-composer')
  const [bubbleBox, composerBox] = await Promise.all([bubble.boundingBox(), composer.boundingBox()])
  expect(bubbleBox).not.toBeNull()
  expect(composerBox).not.toBeNull()
  expect(Math.abs((bubbleBox!.x + bubbleBox!.width) - (composerBox!.x + composerBox!.width))).toBeLessThanOrEqual(1)
  expect(bubbleBox!.width).toBeLessThan(composerBox!.width * 0.5)
})

test('cancels a plan and does not show a result', async ({ page }) => {
  await page.goto('/')
  await enterPrompt(page)
  await expect(page.getByTestId('task-plan')).toBeVisible()
  await page.getByTestId('cancel-task').click()

  await expect(page.getByTestId('task-cancelled')).toContainText('任务已取消')
  await expect(page.getByTestId('task-result')).toHaveCount(0)
  const sidebar = page.locator('.conversation-sidebar')
  const sidebarIsOpen = await sidebar.evaluate((element) => element.classList.contains('is-open'))
  if (!sidebarIsOpen) await page.locator('.workspace-topbar .panel-toggle').first().click()
  await page.locator('.conversation-sidebar .workspace-sidebar-toolbar .sidebar-tool-button[aria-label="新建会话"]').click()
  await expect(page.getByTestId('task-cancelled')).toHaveCount(0)
  await expect(page.getByTestId('prompt-input')).toHaveValue('')
})

test('can skip confirmation and submit directly to task processing', async ({ page }) => {
  await page.goto('/')
  await page.getByTestId('confirmation-toggle').uncheck()
  await enterPrompt(page)

  await expect(page.getByTestId('task-result')).toBeVisible({ timeout: 8000 })
  await expect(page.getByTestId('task-plan')).toHaveCount(0)
  await expect(page.getByTestId('task-result')).toContainText('任务已完成')
})

test('composer delegates workflow selection and indexes conversations directly under projects', async ({ page }) => {
  test.skip(test.info().project.name === 'mobile-chromium', 'task tree is collapsed behind the mobile sidebar')
  await page.goto('/')
  await expect(page.getByTestId('workflow-select')).toHaveCount(0)
  await expect(page.getByTestId('reference-select')).toHaveCount(0)
  await expect(page.getByTestId('session-select')).toHaveCount(0)
  const workspaceTree = page.locator('.conversation-sidebar .workspace-tree')
  await expect(workspaceTree).toBeVisible()
  const firstConversation = page.locator('.conversation-sidebar .workspace-conversation-list .workspace-conversation').first()
  await firstConversation.click()
  await expect(firstConversation).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('.conversation-sidebar .workspace-round-list')).toHaveCount(0)

  await enterPrompt(page, '保留杯子形状，将背景改成浅绿色春日庭院')
  await expect(page.getByTestId('task-plan')).toContainText('计划待确认')
})

test('task API failures are visible and recoverable', async ({ page }) => {
  await page.goto('/?mock=task-error')
  await enterPrompt(page)

  const error = page.getByTestId('task-error')
  await expect(error).toBeVisible()
  await expect(error).toContainText('模拟任务 API 暂时不可用')
  await page.getByRole('button', { name: '重新开始' }).click()
  await expect(page.getByTestId('task-error')).toHaveCount(0)
  await expect(page.getByTestId('submit-task')).toBeEnabled()
})

test('Enter sends, Shift+Enter inserts a newline, accepted text clears, and the last image stays visible', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByTestId('confirmation-toggle')).toHaveCSS('background-color', 'rgb(57, 124, 76)')
  const prompt = page.getByTestId('prompt-input')
  const conversation = page.locator('.conversation-scroll')
  const firstTurn = '生成一张晴天海边的产品主视觉'
  await page.getByTestId('confirmation-toggle').uncheck()
  await prompt.fill(firstTurn)
  await expect(page.getByTestId('submit-task')).toBeEnabled()
  await prompt.press('Enter')
  await expect(page.getByTestId('task-result')).toBeVisible({ timeout: 8000 })
  await expect.poll(() => conversation.evaluate((element) => element.scrollHeight - element.clientHeight - element.scrollTop)).toBeLessThan(56)
  await expect(prompt).toHaveValue('')
  await expect(page.locator('.preview-canvas.has-result')).toBeVisible()

  await page.getByTestId('confirmation-toggle').check()
  await prompt.fill('请补充任务说明')
  await prompt.press('Shift+Enter')
  await prompt.type('这一行应当保留')
  await expect(prompt).toHaveValue('请补充任务说明\n这一行应当保留')
  await prompt.press('Enter')

  await expect(page.getByTestId('task-plan')).toBeVisible()
  await expect(prompt).toHaveValue('')
  await expect(page.getByTestId('active-user-message')).toContainText('请补充任务说明')
  await expect(page.locator('.conversation-scroll .user-message').filter({ hasText: firstTurn })).toHaveCount(1)
  await expect(page.locator('.conversation-scroll .user-message')).toHaveCount(2)
  await conversation.evaluate((element) => {
    const filler = document.createElement('div')
    filler.dataset.testScrollFiller = 'true'
    // 固定占位高度，避免移动端 flex 收缩后仍处在自动跟随区域。
    filler.style.flex = '0 0 1200px'
    element.append(filler)
    element.scrollTop = 0
    element.dispatchEvent(new Event('scroll'))
  })
  await expect(conversation).toHaveAttribute('data-follow-latest', 'false')
  await page.getByTestId('confirm-task').click()
  await expect(page.getByTestId('task-result')).toBeVisible({ timeout: 8000 })
  await expect.poll(() => conversation.evaluate((element) => element.scrollTop)).toBe(0)
  await conversation.evaluate((element) => element.querySelector('[data-test-scroll-filler]')?.remove())
  await expect(page.locator('.preview-canvas.has-result')).toBeVisible()
  await expect(page.locator('.asset-list-item.is-selected')).toBeVisible()
})

test('mobile composer and plan fit without horizontal overflow', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 })
  await page.goto('/')
  await expect(page.getByTestId('workflow-select')).toHaveCount(0)
  await expect(page.getByTestId('reference-select')).toHaveCount(0)
  await enterPrompt(page, '在自然光下重新设计陶瓷杯的春季产品图')
  await expect(page.getByTestId('task-plan')).toBeVisible()
  const dimensions = await page.evaluate(() => ({
    viewport: document.documentElement.clientWidth,
    content: document.documentElement.scrollWidth,
  }))
  expect(dimensions.content).toBeLessThanOrEqual(dimensions.viewport)
  await expect(page.getByTestId('cancel-task')).toBeVisible()
})

test('HTTP API mode follows the task contract and sends the in-memory CSRF token', async ({ page }) => {
  const writes: Array<{ url: string; method: string; csrf: string | undefined; body: unknown }> = []
  let taskReads = 0

  await page.route('**/auth/session', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({
      authenticated: true,
      user: { id: 'usr-alice', display_name: 'Alice', email: 'alice@example.test' },
      csrf_token: 'csrf-http-test',
    }),
  }))
  await page.route('**/api/settings/llm', (route) => route.fulfill({
    json: { profiles: [], default_llm_enabled: true },
  }))
  await page.route('**/api/workspaces', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify([{ id: 'workspace-default', name: '默认工作区', is_default: true }]),
  }))
  await page.route(/\/api\/sessions(?:\?|\/)/, async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname.endsWith('/turns')) {
      writes.push({
        url: url.pathname,
        method: request.method(),
        csrf: request.headers()['x-csrf-token'],
        body: request.postDataJSON(),
      })
      await route.fulfill({
        status: 202,
        contentType: 'application/json',
        body: JSON.stringify({ task: {
          id: 'task-http-1',
          session_id: 'ses-1042',
          state: 'accepted',
          created_at: '2026-11-25T12:00:00Z',
        } }),
      })
      return
    }
    if (url.pathname === '/api/sessions/ses-1042') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ id: 'ses-1042', title: 'HTTP 契约测试', workspace_id: 'workspace-default', status: 'active', updated_at: '2026-11-25T12:00:00Z', messages: [], tasks: [] }),
      })
      return
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([{ id: 'ses-1042', title: 'HTTP 契约测试', workspace_id: 'workspace-default', status: 'succeeded', updated_at: '2026-11-25T12:00:00Z', image_count: 0, recent_task: null }]),
    })
  })
  await page.route(/\/api\/assets(?:\?|\/)/, async (route) => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/assets/ast-http-1') {
      await route.fulfill({
        status: 200,
        contentType: 'image/png',
        headers: { 'Content-Disposition': 'attachment; filename="http-result.png"' },
        body: 'mock image bytes',
      })
      return
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ assets: [{ id: 'ast-201', filename: 'reference.jpg', kind: 'input', content_type: 'image/jpeg', size_bytes: 1048576, created_at: '2026-11-25T12:00:00Z', download_path: '/api/assets/ast-201' }], next_cursor: null }),
    })
  })
  await page.route('**/api/memories*', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ memories: [], next_cursor: null }),
  }))
  await page.route('**/api/tasks/task-http-1/events', (route) => route.fulfill({
    status: 200,
    contentType: 'text/event-stream',
    body: 'id: event-http-1\nevent: status\ndata: {"event_id":"event-http-1","state":"running"}\n\n',
  }))
  await page.route('**/api/tasks/task-http-1', async (route) => {
    taskReads += 1
    const task = taskReads === 1
      ? { id: 'task-http-1', session_id: 'ses-1042', state: 'awaiting_confirmation', prompt: '生成一张春日产品图', workflow: 'text_to_image_z_image_turbo', plan: ['读取会话上下文', '提交图像工作流'], created_at: '2026-11-25T12:00:00Z' }
      : { id: 'task-http-1', session_id: 'ses-1042', state: 'succeeded', stage: '已完成', progress: 100, prompt: '生成一张春日产品图', workflow: 'text_to_image_z_image_turbo', result: { output_images: ['/api/assets/ast-http-1'] }, created_at: '2026-11-25T12:00:00Z' }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ task }) })
  })
  await page.route('**/api/tasks/task-http-1/confirm', async (route) => {
    const request = route.request()
    writes.push({
      url: new URL(request.url()).pathname,
      method: request.method(),
      csrf: request.headers()['x-csrf-token'],
      body: request.postDataJSON(),
    })
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ task: { id: 'task-http-1', session_id: 'ses-1042', state: 'queued', created_at: '2026-11-25T12:00:00Z' } }),
    })
  })

  await page.goto('/?api=real&auth=oidc')
  await expect(page.getByTestId('workflow-select')).toHaveCount(0)
  await expect(page.getByTestId('reference-select')).toHaveCount(0)
  await enterPrompt(page, '保留杯子形状并改成春日庭院背景')
  await expect(page.getByTestId('task-plan')).toBeVisible()
  await page.getByTestId('confirm-task').click()
  await expect(page.getByTestId('task-result')).toBeVisible()

  await openOutputPanelIfCollapsed(page)
  const download = page.waitForEvent('download')
  await page.getByTestId('download-result').click()
  expect((await download).suggestedFilename()).toBe('http-result.png')
  expect(writes).toEqual([
    {
      url: '/api/sessions/ses-1042/turns',
      method: 'POST',
      csrf: 'csrf-http-test',
      body: {
        message: '保留杯子形状并改成春日庭院背景',
        workflow: null,
        input_asset_ids: [],
        options: { require_confirmation: true },
      },
    },
    {
      url: '/api/tasks/task-http-1/confirm',
      method: 'POST',
      csrf: 'csrf-http-test',
      body: { approved: true },
    },
  ])
})
