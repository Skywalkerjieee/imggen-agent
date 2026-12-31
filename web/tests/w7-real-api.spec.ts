import { expect, test } from '@playwright/test'

const pngBytes = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l1sAAAAASUVORK5CYII=', 'base64')

async function stubAuthenticatedSession(page: import('@playwright/test').Page) {
  await page.route('**/api/settings/llm', (route) => route.fulfill({
    json: { profiles: [], default_llm_enabled: true },
  }))
  await page.route('**/auth/session', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({
      authenticated: true,
      user: { id: 'usr-w7-alice', display_name: 'Alice', email: 'alice@example.test', roles: ['user'] },
      csrf_token: 'csrf-w7-test',
    }),
  }))
  await page.route('**/api/workspaces', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify([{ id: 'workspace-default', name: '默认工作区', is_default: true, created_at: '2026-12-03T09:00:00Z', updated_at: '2026-12-03T09:00:00Z' }]),
  }))
}

test('switching accounts replaces private sessions, images and memories', async ({ page }) => {
  await stubAuthenticatedSession(page)
  let owner = 'Alice'
  const timestamp = '2026-12-03T09:00:00Z'
  await page.route('**/auth/session', (route) => route.fulfill({
    json: {
      authenticated: Boolean(owner),
      user: owner ? { id: owner, display_name: owner, roles: ['user'] } : null,
      csrf_token: owner ? `csrf-${owner}` : null,
    },
  }))
  await page.route('**/auth/logout', (route) => {
    owner = ''
    return route.fulfill({ status: 204 })
  })
  await page.route('**/auth/login?**', (route) => {
    const params = new URL(route.request().url()).searchParams
    expect(params.get('switch_account')).toBe('true')
    owner = 'Bob'
    return route.fulfill({ status: 302, headers: { location: params.get('next')! } })
  })
  await page.route('**/api/sessions?*', (route) => route.fulfill({
    json: [{ id: owner, title: `${owner}-session`, workspace_id: 'workspace-default', status: 'active', updated_at: timestamp }],
  }))
  await page.route('**/api/sessions/*', (route) => {
    expect(new URL(route.request().url()).pathname).toBe(`/api/sessions/${owner}`)
    return route.fulfill({ json: {
      id: owner, title: `${owner}-session`, status: 'active', updated_at: timestamp,
      messages: [{ id: owner, role: 'user', content: `${owner}-history`, created_at: timestamp }],
      tasks: [],
    } })
  })
  await page.route('**/api/assets?*', (route) => route.fulfill({
    json: { assets: [{ id: owner, filename: `${owner}.png`, kind: 'input', content_type: 'image/png', size_bytes: pngBytes.length, created_at: timestamp }], next_cursor: null },
  }))
  await page.route('**/api/assets/*', (route) => route.fulfill({ contentType: 'image/png', body: pngBytes }))
  await page.route('**/api/memories?*', (route) => route.fulfill({
    json: { memories: [{ id: owner, kind: 'preference', text: `${owner}-preference`, updated_at: timestamp }], next_cursor: null },
  }))

  const sidebar = page.locator('.conversation-sidebar')
  async function checkRecords(current: string, other: string) {
    await expect(sidebar.locator('.account-copy strong')).toHaveText(current)
    await expect(sidebar).toContainText(`${current}-session`)
    await expect(sidebar).not.toContainText(`${other}-session`)
    await expect(page.locator('.conversation-scroll')).toContainText(`${current}-history`)
    await expect(page.locator('.conversation-scroll')).not.toContainText(`${other}-history`)
    await page.goto('/memory?api=real&auth=oidc')
    await expect(page.getByTestId('memory-list')).toContainText(`${current}-preference`)
    await expect(page.getByTestId('memory-list')).not.toContainText(`${other}-preference`)
    await page.goto('/assets?api=real&auth=oidc')
    await expect(page.getByTestId('asset-list')).toContainText(`${current}.png`)
    await expect(page.getByTestId('asset-list')).not.toContainText(`${other}.png`)
  }

  await page.goto('/?api=real&auth=oidc')
  await checkRecords('Alice', 'Bob')
  if (!await sidebar.evaluate((element) => element.classList.contains('is-open'))) {
    await page.locator('.workspace-topbar .panel-toggle').first().click()
  }
  await sidebar.getByRole('button', { name: '退出登录' }).click()
  await page.getByTestId('oidc-switch-account-button').click()
  await checkRecords('Bob', 'Alice')
})

test('real API tests an LLM profile with the authenticated session CSRF token', async ({ page }) => {
  let profileTestCsrf: string | undefined
  await stubAuthenticatedSession(page)
  await page.route('**/api/sessions?*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }))
  await page.route('**/api/assets?*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ assets: [], next_cursor: null }) }))
  await page.route('**/api/memories?*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ memories: [], next_cursor: null }) }))
  await page.route('**/api/settings/llm', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({
      profiles: [{ id: 'profile-w7', name: 'bailian', enabled: true, base_url: 'https://example.test/v1', model: 'deepseek-v4.1-flash', api_key_configured: true }],
      default_llm_enabled: true,
    }),
  }))
  await page.route('**/api/settings/llm/profiles/profile-w7/test', async (route) => {
    profileTestCsrf = route.request().headers()['x-csrf-token']
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, model: 'deepseek-v4.1-flash' }) })
  })

  await page.goto('/settings?api=real&auth=oidc')
  await page.getByRole('button', { name: '测试连接' }).click()

  await expect(page.getByRole('status')).toContainText('连接成功')
  expect(profileTestCsrf).toBe('csrf-w7-test')
})

test('real API creates a session, uploads a reference, streams a task and downloads its output', async ({ page }) => {
  const writes: Array<{ path: string; method: string; csrf?: string; body?: unknown }> = []
  let sessionExists = false
  let turnSubmitted = false
  let taskState = 'accepted'
  let eventCount = 0
  let uploadedAsset = false
  let outputAsset = false
  let hideSavedAsset = false
  const assetDeleteRequests: string[] = []

  await stubAuthenticatedSession(page)
  page.on('request', (request) => {
    if (request.method() === 'DELETE' && new URL(request.url()).pathname.startsWith('/api/assets/')) {
      assetDeleteRequests.push(request.url())
    }
  })
  await page.route(/\/api\/sessions(?:\?|\/|$)/, async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (request.method() === 'POST' && url.pathname === '/api/sessions') {
      sessionExists = true
      writes.push({ path: url.pathname, method: request.method(), csrf: request.headers()['x-csrf-token'], body: request.postDataJSON() })
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ id: 'ses-w7-1', title: '春日产品主视觉', status: 'succeeded', updated_at: '2026-12-02T09:00:00Z', image_count: 0 }) })
      return
    }
    if (url.pathname.endsWith('/turns')) {
      turnSubmitted = true
      writes.push({ path: url.pathname, method: request.method(), csrf: request.headers()['x-csrf-token'], body: request.postDataJSON() })
      await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ task: { id: 'task-w7-1', session_id: 'ses-w7-1', state: 'accepted', stage: '已接收', progress: 5, prompt: '把这张产品图改成春日庭院风格', created_at: '2026-12-02T09:01:00Z' } }) })
      return
    }
    if (url.pathname === '/api/sessions/ses-w7-1') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        id: 'ses-w7-1',
        title: '春日产品主视觉',
        status: 'active',
        updated_at: '2026-12-02T09:00:00Z',
        messages: turnSubmitted ? [{
          id: 'msg-w7-user',
          role: 'user',
          content: '把这张产品图改成春日庭院风格',
          created_at: '2026-12-02T09:01:00Z',
          metadata: {
            task_id: 'task-w7-1',
            input_assets: [
              { id: 'ast-library-1', name: 'saved-reference.png', download_path: '/api/assets/ast-library-1' },
              { id: 'ast-reference-1', name: 'reference.png', download_path: '/api/assets/ast-reference-1' },
            ],
          },
        }] : [],
        tasks: [],
      }) })
      return
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(sessionExists ? [{ id: 'ses-w7-1', title: '春日产品主视觉', status: 'running', updated_at: '2026-12-02T09:00:00Z', image_count: 0, recent_task: null }] : []),
    })
  })

  await page.route(/\/api\/assets(?:\?|\/|$)/, async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (request.method() === 'POST' && url.pathname === '/api/assets') {
      const contentType = request.headers()['content-type'] ?? ''
      const body = request.postDataBuffer()?.toString('latin1') ?? ''
      writes.push({ path: url.pathname, method: request.method(), csrf: request.headers()['x-csrf-token'] })
      expect(contentType).toContain('multipart/form-data; boundary=')
      expect(body).toContain('name="kind"\r\n\r\ninput')
      expect(body).toContain('filename="reference.png"')
      uploadedAsset = true
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ asset: { id: 'ast-reference-1', kind: 'input', filename: 'reference.png', content_type: 'image/png', size_bytes: pngBytes.length, created_at: '2026-12-02T09:00:00Z', download_path: '/api/assets/ast-reference-1' } }) })
      return
    }
    if (url.pathname === '/api/assets/ast-output-1') {
      await route.fulfill({ status: 200, contentType: 'image/png', headers: { 'Content-Disposition': "inline; filename*=UTF-8''spring-result.png" }, body: pngBytes })
      return
    }
    if (url.pathname === '/api/assets/ast-library-1' && !hideSavedAsset) {
      await route.fulfill({ status: 200, contentType: 'image/png', body: pngBytes })
      return
    }
    if (url.pathname === '/api/assets/ast-reference-1') {
      await route.fulfill({ status: 200, contentType: 'image/png', body: pngBytes })
      return
    }
    const listed = hideSavedAsset ? [] : [{ id: 'ast-library-1', kind: 'input', filename: 'saved-reference.png', content_type: 'image/png', size_bytes: pngBytes.length, created_at: '2026-12-01T09:00:00Z', download_path: '/api/assets/ast-library-1' }]
    if (uploadedAsset) listed.push({ id: 'ast-reference-1', kind: 'input', filename: 'reference.png', content_type: 'image/png', size_bytes: pngBytes.length, created_at: '2026-12-02T09:00:00Z', download_path: '/api/assets/ast-reference-1' })
    if (outputAsset) listed.push({ id: 'ast-output-1', kind: 'output', filename: 'spring-result.png', content_type: 'image/png', size_bytes: pngBytes.length, created_at: '2026-12-02T09:02:00Z', download_path: '/api/assets/ast-output-1', task_id: 'task-w7-1' })
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ assets: listed, next_cursor: null }) })
  })
  await page.route('**/api/memories*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ memories: [], next_cursor: null }) }))

  await page.route('**/api/tasks/task-w7-1/events', async (route) => {
    eventCount += 1
    if (eventCount === 1) taskState = 'awaiting_confirmation'
    else {
      taskState = 'succeeded'
      outputAsset = true
    }
    const eventId = `w7-event-${eventCount}`
    await route.fulfill({ status: 200, contentType: 'text/event-stream', body: `id: ${eventId}\nevent: status\ndata: {"event_id":"${eventId}","task_id":"task-w7-1","state":"${taskState}"}\n\n` })
  })
  await page.route('**/api/tasks/task-w7-1/confirm', async (route) => {
    const request = route.request()
    writes.push({ path: new URL(request.url()).pathname, method: request.method(), csrf: request.headers()['x-csrf-token'], body: request.postDataJSON() })
    taskState = 'queued'
    await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ task: { id: 'task-w7-1', session_id: 'ses-w7-1', state: 'queued', stage: '等待执行', progress: 40, prompt: '把这张产品图改成春日庭院风格', created_at: '2026-12-02T09:01:00Z' } }) })
  })
  await page.route('**/api/tasks/task-w7-1', async (route) => {
    const task = taskState === 'awaiting_confirmation'
      ? {
          id: 'task-w7-1', session_id: 'ses-w7-1', state: taskState, stage: '等待确认', progress: 35,
          prompt: '把这张产品图改成春日庭院风格', plan: ['识别参考图内容', '生成春日庭院编辑计划'],
          activity: [
            { stage: 'classify_intent', phase: 'completed', message: '意图识别：图像编辑（模型识别）。', occurred_at: '2026-12-02T09:01:01Z' },
            { stage: 'plan_task', phase: 'completed', message: '计划已生成：模型规划，工作流 image_edit_qwen_2509。', details: ['重写后提示词：春日庭院中的产品主视觉，保留产品外观。', '工作流：image_edit_qwen_2509', '初步工具建议：comfyui.check_workflow、comfyui.submit'], occurred_at: '2026-12-02T09:01:02Z' },
            { stage: 'review_task', phase: 'completed', message: '计划检查：检查通过。', details: ['审核后工具清单：comfyui.check_workflow、comfyui.submit'], occurred_at: '2026-12-02T09:01:03Z' },
          ],
          created_at: '2026-12-02T09:01:00Z',
        }
      : { id: 'task-w7-1', session_id: 'ses-w7-1', state: taskState, stage: '已完成', progress: 100, prompt: '把这张产品图改成春日庭院风格', result: { output_images: ['/api/assets/ast-output-1'] }, created_at: '2026-12-02T09:01:00Z' }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ task }) })
  })

  await page.goto('/?api=real&auth=oidc')
  await expect(page.getByTestId('creative-composer')).toBeVisible()
  await expect(page.locator('.account-copy small')).toHaveText('创作账号')
  await expect(page.locator('.workspace-environment')).toContainText('创作模式')
  await page.getByTestId('add-reference').click()
  await expect(page.getByTestId('reference-picker')).toBeVisible()
  await page.getByTestId('reference-upload-input').setInputFiles({ name: 'reference.png', mimeType: 'image/png', buffer: pngBytes })
  await expect(page.getByTestId('reference-picker-selected')).toBeVisible()
  await expect(page.getByTestId('reference-picker-selected')).toContainText('reference.png')
  const referenceAttachment = page.getByTestId('reference-attachment-preview')
  await expect(referenceAttachment).toContainText('reference.png')
  await expect.poll(() => referenceAttachment.locator('img').evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(1)
  await page.getByTestId('reference-picker-done').click()
  const attachmentBox = await referenceAttachment.boundingBox()
  const promptBox = await page.getByTestId('prompt-input').boundingBox()
  expect(attachmentBox).not.toBeNull()
  expect(promptBox).not.toBeNull()
  expect(attachmentBox!.y + attachmentBox!.height).toBeLessThan(promptBox!.y)
  await page.getByTestId('prompt-input').fill('把这张产品图改成春日庭院风格')
  await referenceAttachment.getByRole('button', { name: '移除参考图 reference.png' }).click()
  await expect(referenceAttachment).toHaveCount(0)
  const libraryAssetIds = await page.evaluate(async () => {
    const response = await fetch('/api/assets?limit=20')
    const body = await response.json() as { assets: Array<{ id: string }> }
    return body.assets.map((asset) => asset.id)
  })
  expect(libraryAssetIds).toContain('ast-reference-1')
  expect(libraryAssetIds).toContain('ast-library-1')
  expect(assetDeleteRequests).toEqual([])
  await page.getByTestId('add-reference').click()
  const referencePicker = page.getByTestId('reference-picker')
  const referencePickerBackdrop = referencePicker.locator('..')
  const uploadButton = referencePicker.getByRole('button', { name: '本地上传' })
  const closeButton = referencePicker.getByRole('button', { name: '关闭参考图选择' })
  await expect(referencePickerBackdrop).toHaveAttribute('data-theme', 'dark')
  await expect(closeButton).toHaveCSS('background-color', 'rgb(37, 42, 39)')
  await expect(uploadButton).toHaveCSS('background-color', 'rgb(37, 42, 39)')
  await expect(referencePicker.getByTestId('reference-picker-card')).toHaveCount(2)
  const savedReferenceCard = referencePicker.getByTestId('reference-picker-card').filter({ hasText: 'saved-reference.png' })
  await expect(referencePicker).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await expect(savedReferenceCard.locator('.reference-picker-selection-mark')).toBeVisible()
  await expect(savedReferenceCard.locator('.reference-picker-selection-mark')).not.toHaveClass(/is-selected/)
  const pickerThumbSize = await page.evaluate(() => window.matchMedia('(max-width: 620px)').matches ? '112px' : '148px')
  await expect(savedReferenceCard.locator('.reference-picker-image-wrap')).toHaveCSS('height', pickerThumbSize)
  await expect(referencePicker.locator('.reference-picker-grid')).toHaveCSS('overflow-y', 'auto')
  const selectionMark = savedReferenceCard.locator('.reference-picker-selection-mark')
  await expect(selectionMark).toHaveCSS('background-color', 'rgb(37, 42, 39)')
  await expect(selectionMark).toHaveCSS('border-top-color', 'rgb(86, 97, 90)')
  await referencePickerBackdrop.evaluate((element) => element.setAttribute('data-theme', 'light'))
  await expect(closeButton).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  await expect(uploadButton).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  await expect(selectionMark).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  await expect(selectionMark).toHaveCSS('border-top-color', 'rgb(200, 212, 203)')
  await referencePickerBackdrop.evaluate((element) => element.setAttribute('data-theme', 'dark'))
  await expect(selectionMark).toHaveCSS('background-color', 'rgb(37, 42, 39)')
  await selectionMark.click()
  await expect(selectionMark).toHaveCSS('background-color', 'rgb(57, 124, 76)')
  await expect(selectionMark).toHaveCSS('border-top-color', 'rgb(57, 124, 76)')
  await selectionMark.click()
  const imageBox = await savedReferenceCard.locator('.reference-picker-image-wrap').boundingBox()
  const metadataBox = await savedReferenceCard.locator('.reference-picker-card-copy').boundingBox()
  const selectBox = await savedReferenceCard.locator('.reference-picker-select').boundingBox()
  expect(imageBox).not.toBeNull()
  expect(metadataBox).not.toBeNull()
  expect(selectBox).not.toBeNull()
  expect(imageBox!.y + imageBox!.height).toBeLessThanOrEqual(metadataBox!.y + 1)
  expect(metadataBox!.y + metadataBox!.height).toBeLessThanOrEqual(selectBox!.y + 1)
  await selectionMark.click()
  await expect(selectionMark).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByTestId('image-lightbox')).toHaveCount(0)
  await selectionMark.click()
  await expect(selectionMark).toHaveAttribute('aria-pressed', 'false')
  await referencePicker.getByRole('button', { name: '放大查看 saved-reference.png' }).click()
  const selectionLightbox = page.getByTestId('image-lightbox')
  await expect(selectionLightbox.getByRole('img', { name: 'saved-reference.png' })).toBeVisible()
  await selectionLightbox.getByRole('button', { name: '添加为参考图' }).click()
  await selectionLightbox.getByRole('button', { name: '关闭图像预览' }).click()
  await expect(referencePicker.getByRole('button', { name: '移除参考图 saved-reference.png' })).toHaveAttribute('aria-pressed', 'true')
  await expect(savedReferenceCard.locator('.reference-picker-selection-mark')).toHaveClass(/is-selected/)
  await referencePicker.getByRole('button', { name: '选择参考图 reference.png' }).click()
  await expect(referencePicker).toContainText('已选 2/3')
  await expect(referencePicker.getByTestId('reference-picker-selected').locator('.reference-picker-selected-item')).toHaveCount(2)
  await page.getByTestId('reference-picker-done').click()
  await expect(referenceAttachment).toContainText('reference.png')
  await expect(referenceAttachment).toContainText('saved-reference.png')
  await page.getByTestId('submit-task').click()
  await expect(page.getByTestId('reference-attachment-preview')).toHaveCount(0)
  await expect(page.getByTestId('prompt-input')).toHaveValue('')
  const sentMessage = page.getByTestId('active-user-message')
  await expect(sentMessage).toContainText('把这张产品图改成春日庭院风格')
  await expect(sentMessage.getByRole('img', { name: 'reference.png', exact: true })).toBeVisible()
  await expect(sentMessage.getByRole('img', { name: 'saved-reference.png', exact: true })).toBeVisible()
  await expect(sentMessage.locator('.message-attachments')).toBeVisible()
  expect(await sentMessage.evaluate((element) => [...element.children].findIndex((child) => child.classList.contains('message-attachments'))))
    .toBeLessThan(await sentMessage.evaluate((element) => [...element.children].findIndex((child) => child.classList.contains('user-message-bubble'))))
  await sentMessage.getByRole('button', { name: '放大查看 reference.png' }).click()
  const attachmentLightbox = page.getByTestId('image-lightbox')
  await expect(attachmentLightbox).toBeVisible()
  await attachmentLightbox.locator('.image-lightbox-stage').click({ position: { x: 10, y: 10 } })
  await expect(attachmentLightbox).toHaveCount(0)
  await expect.poll(() => sentMessage.getByRole('img', { name: 'reference.png', exact: true }).evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(1)
  await expect(page.getByTestId('task-plan')).toBeVisible()
  await expect(page.getByTestId('task-activity')).toContainText('重写后提示词：春日庭院中的产品主视觉')
  await expect(page.getByTestId('task-activity')).toContainText('工作流：image_edit_qwen_2509')
  await expect(page.getByTestId('task-activity')).toContainText('审核后工具清单：comfyui.check_workflow、comfyui.submit')
  await page.getByTestId('confirm-task').click()
  await expect(page.getByTestId('task-result')).toBeVisible()
  await expect(page.getByTestId('task-result').locator('.inline-result-image img')).toBeVisible()
  await expect(sentMessage.getByRole('img', { name: 'reference.png', exact: true })).toBeVisible()
  const outputPanel = page.locator('.asset-sidebar')
  if (!await outputPanel.evaluate((element) => element.classList.contains('is-open'))) {
    await page.locator('.workspace-top-actions .panel-toggle').click()
  }
  await expect(page.getByTestId('result-preview-image')).toBeVisible()
  await expect.poll(() => page.getByTestId('result-preview-image').evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(1)
  await expect(page.getByRole('region', { name: '用户上传图像' })).toContainText('reference.png')
  await expect(page.getByRole('region', { name: '生成图像' })).toContainText('spring-result.png')

  await page.getByRole('button', { name: '放大预览' }).click()
  const lightbox = page.getByTestId('image-lightbox')
  await expect(lightbox).toBeVisible()
  await expect(lightbox.getByRole('img', { name: 'spring-result.png' })).toBeVisible()
  await expect(page.locator('body')).toHaveCSS('overflow', 'hidden')
  await lightbox.getByRole('button', { name: '放大图像' }).click()
  await expect(lightbox.locator('.image-lightbox-zoom-controls')).toContainText('118%')
  await lightbox.getByRole('button', { name: '关闭图像预览' }).click()
  await expect(lightbox).toHaveCount(0)
  await expect(page.locator('body')).not.toHaveCSS('overflow', 'hidden')

  const download = page.waitForEvent('download')
  await page.getByTestId('download-result').click()
  expect((await download).suggestedFilename()).toBe('spring-result.png')
  const isMobile = await page.evaluate(() => window.matchMedia('(max-width: 1100px)').matches)
  if (isMobile) {
    if (await outputPanel.evaluate((element) => element.classList.contains('is-open'))) {
      await page.getByRole('button', { name: '收起结果栏' }).click()
    }
    await page.getByRole('button', { name: '展开会话栏' }).click()
  }
  const assetLibraryLink = page.getByRole('link', { name: '素材库' })
  if (!await assetLibraryLink.isVisible()) await page.locator('.workspace-topbar .panel-toggle').first().click()
  await assetLibraryLink.click()
  await expect(page.getByTestId('asset-list')).toBeVisible()
  await expect(page.getByTestId('uploaded-assets')).toContainText('reference.png')
  await expect(page.getByTestId('generated-assets')).toContainText('spring-result.png')
  const thumbnailSize = page.getByLabel('缩略图大小')
  const originalSize = await thumbnailSize.inputValue()
  await thumbnailSize.focus()
  await thumbnailSize.press('ArrowRight')
  await expect(thumbnailSize).not.toHaveValue(originalSize)
  await page.getByRole('button', { name: '查看 spring-result.png' }).click()
  await expect(page.getByTestId('image-lightbox')).toBeVisible()
  await page.getByRole('button', { name: '关闭图像预览' }).click()
  expect(writes.filter((write) => write.method === 'POST').map((write) => write.csrf)).toEqual(['csrf-w7-test', 'csrf-w7-test', 'csrf-w7-test', 'csrf-w7-test'])
  expect(writes.find((write) => write.path === '/api/sessions/ses-w7-1/turns')?.body).toEqual({
    message: '把这张产品图改成春日庭院风格',
    workflow: null,
    input_asset_ids: ['ast-library-1', 'ast-reference-1'],
    options: { require_confirmation: true },
  })
  expect(writes.find((write) => write.path.endsWith('/confirm'))?.body).toEqual({ approved: true })
  hideSavedAsset = true
  await page.goto('/?api=real&auth=oidc&session=ses-w7-1')
  await page.reload()
  const restoredMessage = page.locator('.conversation-scroll .user-message').first()
  await expect(restoredMessage.getByRole('img', { name: 'reference.png', exact: true })).toBeVisible()
  await expect.poll(() => restoredMessage.getByRole('img', { name: 'reference.png', exact: true }).evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(1)
  await expect(restoredMessage.locator('.message-attachment.is-missing')).toContainText('图像不存在')
  await expect(restoredMessage.locator('.message-attachment.is-missing .missing-image-notice')).toBeVisible()
  await expect(page.getByRole('region', { name: '用户上传图像' }).locator('.asset-list-item').filter({ hasText: 'saved-reference.png' }).locator('.asset-list-thumb.is-unavailable')).toBeVisible()
})

test('OIDC login without real API mode clearly identifies mocked business data', async ({ page }) => {
  const businessRequests: string[] = []
  await stubAuthenticatedSession(page)
  page.on('request', (request) => {
    const pathname = new URL(request.url()).pathname
    if (pathname.startsWith('/api/')) businessRequests.push(pathname)
  })

  await page.goto('/?auth=oidc')
  await expect(page.locator('.account-copy small')).toHaveText('OIDC 登录 / Mock 业务')
  expect(businessRequests).toEqual([])
})

test('real API loads every session cursor page for workspace management', async ({ page }) => {
  const requestedCursors: string[] = []
  await stubAuthenticatedSession(page)
  await page.route('**/api/workspaces', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify([{ id: 'workspace-default', name: '默认工作区', is_default: true, created_at: '2026-12-03T09:00:00Z', updated_at: '2026-12-03T09:00:00Z' }]),
  }))
  await page.route('**/api/sessions?*', (route) => {
    const cursor = new URL(route.request().url()).searchParams.get('cursor') ?? ''
    requestedCursors.push(cursor)
    if (!cursor) {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        headers: { 'X-Next-Cursor': 'page-two' },
        body: JSON.stringify([{ id: 'ses-page-1', title: '第一页会话', workspace_id: 'workspace-default', status: 'active', updated_at: '2026-12-03T09:00:00Z', image_count: 0, recent_task: null }]),
      })
    }
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([{ id: 'ses-page-2', title: '第二页会话', workspace_id: 'workspace-default', status: 'active', updated_at: '2026-12-03T08:00:00Z', image_count: 0, recent_task: null }]),
    })
  })
  await page.route('**/api/sessions/ses-page-1', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ id: 'ses-page-1', title: '第一页会话', workspace_id: 'workspace-default', status: 'active', updated_at: '2026-12-03T09:00:00Z', messages: [], tasks: [] }),
  }))
  await page.route('**/api/assets?*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ assets: [], next_cursor: null }) }))
  await page.route('**/api/memories*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ memories: [], next_cursor: null }) }))

  await page.goto('/?api=real&auth=oidc')
  const sidebar = page.locator('.conversation-sidebar')
  if (!await sidebar.evaluate((element) => element.classList.contains('is-open'))) {
    await page.locator('.workspace-topbar .panel-toggle').first().click()
  }
  await expect(sidebar).toContainText('第一页会话')
  await expect(sidebar).toContainText('第二页会话')
  expect([...new Set(requestedCursors)]).toEqual(['', 'page-two'])
})

test('real API session history is restored and a stale session redirects to OIDC login', async ({ page }) => {
  let sessionCalls = 0
  await stubAuthenticatedSession(page)
  await page.route('**/api/sessions?*', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify([{ id: 'ses-history-1', title: '已保存会话', status: 'succeeded', updated_at: '2026-12-02T09:00:00Z', image_count: 0, recent_task: null }]),
  }))
  await page.route('**/api/sessions/ses-history-1', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ id: 'ses-history-1', title: '已保存会话', status: 'active', updated_at: '2026-12-02T09:00:00Z', messages: [{ id: 'msg-1', role: 'user', content: '只读会话历史', created_at: '2026-12-02T09:00:00Z' }, { id: 'msg-2', role: 'assistant', content: '历史内容已恢复', created_at: '2026-12-02T09:00:01Z' }], tasks: [] }),
  }))
  await page.route('**/api/assets?limit=20', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ assets: [], next_cursor: null }) }))
  await page.route('**/api/memories*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ memories: [], next_cursor: null }) }))
  await page.goto('/?api=real&auth=oidc&session=ses-history-1')
  await expect(page.locator('.conversation-scroll')).toContainText('只读会话历史')
  await expect(page.locator('.conversation-scroll')).toContainText('历史内容已恢复')

  await page.unrouteAll()
  await stubAuthenticatedSession(page)
  await page.route('**/api/sessions?*', async (route) => {
    sessionCalls += 1
    await route.fulfill({ status: sessionCalls === 1 ? 401 : 200, contentType: 'application/json', body: sessionCalls === 1 ? JSON.stringify({ error: { code: 'unauthorized', message: 'Session expired', request_id: 'req-w7' } }) : JSON.stringify({ assets: [], next_cursor: null }) })
  })
  await page.route('**/api/assets?limit=20', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ assets: [], next_cursor: null }) }))
  await page.route('**/api/memories*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ memories: [], next_cursor: null }) }))
  await page.goto('/?api=real&auth=oidc')
  await expect(page).toHaveURL(/\/login\?next=.*api%3Dreal.*auth%3Doidc.*auth=oidc/)
  await expect(page.getByTestId('login-page')).toBeVisible()
})

test('selecting the active conversation from another page returns to the workspace', async ({ page }) => {
  await stubAuthenticatedSession(page)
  await page.route('**/api/sessions?*', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify([{ id: 'ses-return-1', title: 'Return conversation', status: 'succeeded', updated_at: '2026-12-02T09:00:00Z', image_count: 0, recent_task: null }]),
  }))
  await page.route('**/api/sessions/ses-return-1', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ id: 'ses-return-1', title: 'Return conversation', status: 'active', updated_at: '2026-12-02T09:00:00Z', messages: [{ id: 'msg-return-1', role: 'assistant', content: 'Restored conversation content', created_at: '2026-12-02T09:00:01Z' }], tasks: [] }),
  }))
  await page.route('**/api/assets?limit=20', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ assets: [], next_cursor: null }) }))
  await page.route('**/api/memories*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ memories: [], next_cursor: null }) }))

  await page.goto('/?api=real&auth=oidc')
  await expect(page.locator('.conversation-scroll')).toContainText('Restored conversation content')

  const sidebar = page.locator('.conversation-sidebar')
  if (!await sidebar.evaluate((element) => element.classList.contains('is-open'))) {
    await page.locator('.workspace-topbar .panel-toggle').first().click()
  }
  await sidebar.locator('a[href="/settings"]').click()
  await expect(page.getByTestId('route-settings')).toBeVisible()
  if (await page.evaluate(() => window.matchMedia('(max-width: 1100px)').matches)) {
    await page.getByRole('button', { name: '展开会话栏' }).click()
  }
  await sidebar.locator('.workspace-conversation').click()

  await expect(page).toHaveURL(/\/\?.*session=ses-return-1/)
  await expect(page.locator('.conversation-scroll')).toContainText('Restored conversation content')
})

test('real API general-chat task displays its assistant response without an image mock', async ({ page }) => {
  const prompt = `你好，请介绍一下自己，并说明你可以如何协助完成创作任务。${'LongUnbrokenToken'.repeat(24)}`
  const answer = '## 自我介绍\n\n我是 **ImgGen Agent**，可以协助你：\n\n- 梳理任务与计划\n- 完成图像生成或编辑\n\n一般对话会直接以 `Markdown` 返回，不会错误显示图像进度。'
  let restoreCompletedTask = false
  await stubAuthenticatedSession(page)
  await page.route('**/api/sessions?*', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify([{ id: 'ses-chat-1', title: 'General conversation', status: 'running', updated_at: '2026-12-02T09:00:00Z', image_count: 0, recent_task: null }]),
  }))
  await page.route('**/api/sessions/ses-chat-1', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(restoreCompletedTask
      ? {
          id: 'ses-chat-1',
          title: 'General conversation',
          status: 'succeeded',
          updated_at: '2026-12-02T09:01:00Z',
          messages: [
            { id: 'msg-chat-user', role: 'user', content: prompt, created_at: '2026-12-02T09:01:00Z', metadata: { task_id: 'task-chat-1' } },
            { id: 'msg-chat-assistant', role: 'assistant', content: answer, created_at: '2026-12-02T09:01:01Z', metadata: { task_id: 'task-chat-1' } },
          ],
          tasks: [{ id: 'task-chat-1', session_id: 'ses-chat-1', state: 'succeeded', stage: '已完成', progress: 100, prompt, result: { message: answer, output_images: [] }, created_at: '2026-12-02T09:01:00Z' }],
        }
      : { id: 'ses-chat-1', title: 'General conversation', status: 'active', updated_at: '2026-12-02T09:00:00Z', messages: [], tasks: [] }),
  }))
  await page.route('**/api/assets?limit=20', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ assets: [], next_cursor: null }) }))
  await page.route('**/api/memories*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ memories: [], next_cursor: null }) }))
  await page.route('**/api/sessions/ses-chat-1/turns', (route) => route.fulfill({
    status: 202,
    contentType: 'application/json',
    body: JSON.stringify({ task: { id: 'task-chat-1', session_id: 'ses-chat-1', state: 'accepted', stage: '\u5df2\u63a5\u6536', progress: 5, prompt, created_at: '2026-12-02T09:01:00Z' } }),
  }))
  await page.route('**/api/tasks/task-chat-1/events', (route) => route.fulfill({
    status: 200,
    contentType: 'text/event-stream',
    body: 'id: chat-event-1\nevent: status\ndata: {"state":"succeeded"}\n\n',
  }))
  await page.route('**/api/tasks/task-chat-1', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ task: { id: 'task-chat-1', session_id: 'ses-chat-1', state: 'succeeded', stage: '\u5df2\u5b8c\u6210', progress: 100, prompt, result: { message: answer, output_images: [] }, created_at: '2026-12-02T09:01:00Z' } }),
  }))

  await page.goto('/?api=real&auth=oidc&session=ses-chat-1')
  await page.getByTestId('prompt-input').fill(prompt)
  await page.getByTestId('submit-task').click()

  const assistant = page.getByTestId('assistant-response')
  await expect(assistant.locator('.streaming-cursor')).toBeVisible()
  await expect(assistant.locator('h2')).toHaveText('自我介绍')
  await expect(assistant.locator('li')).toHaveCount(2)
  await expect(assistant.locator('code')).toHaveText('Markdown')
  await expect(assistant.locator('.streaming-cursor')).toHaveCount(0, { timeout: 8000 })
  const bubble = page.getByTestId('active-user-message').locator('.user-message-bubble')
  const composer = page.getByTestId('creative-composer')
  const [bubbleBox, assistantBox, composerBox] = await Promise.all([bubble.boundingBox(), assistant.boundingBox(), composer.boundingBox()])
  expect(bubbleBox).not.toBeNull()
  expect(assistantBox).not.toBeNull()
  expect(composerBox).not.toBeNull()
  expect(Math.abs((bubbleBox!.x + bubbleBox!.width) - (composerBox!.x + composerBox!.width))).toBeLessThanOrEqual(1)
  expect(bubbleBox!.x - composerBox!.x).toBeGreaterThanOrEqual(24)
  expect(bubbleBox!.width).toBeLessThan(composerBox!.width)
  expect(Math.abs(assistantBox!.x - composerBox!.x)).toBeLessThanOrEqual(1)
  expect(Math.abs(assistantBox!.width - composerBox!.width)).toBeLessThanOrEqual(1)
  expect(await bubble.evaluate((element) => element.scrollWidth <= element.clientWidth + 1)).toBe(true)
  await expect(page.locator('.task-progress-bar')).toHaveCount(0)
  await expect(page.getByTestId('task-result')).toHaveCount(0)
  await expect(page.locator('.preview-stamp')).toHaveCount(0)

  restoreCompletedTask = true
  await page.reload()
  const restoredAssistant = page.getByTestId('assistant-response')
  await expect(restoredAssistant.locator('h2')).toHaveText('自我介绍')
  expect(await restoredAssistant.locator('.streaming-cursor').count()).toBe(0)
})

test('long-term memory requests and displays semantic preferences only', async ({ page }) => {
  let requestedKind = ''
  await stubAuthenticatedSession(page)
  await page.route('**/api/sessions?*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }))
  await page.route('**/api/assets?*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ assets: [], next_cursor: null }) }))
  await page.route('**/api/memories*', (route) => {
    requestedKind = new URL(route.request().url()).searchParams.get('kind') ?? ''
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        memories: [
          { id: 'mem-preference', kind: 'preference', text: '偏好自然光和留白', updated_at: '2026-12-02T09:00:00Z' },
          { id: 'mem-episode', kind: 'episodic', text: '生成一张猫咪图片', updated_at: '2026-12-02T08:00:00Z' },
        ],
        next_cursor: null,
      }),
    })
  })

  await page.goto('/memory?api=real&auth=oidc')
  await expect(page.getByTestId('memory-list')).toContainText('共 1 条')
  await expect(page.locator('.memory-row')).toHaveCount(1)
  await expect(page.locator('.memory-row time')).not.toContainText('T09:')
  await expect(page.locator('.memory-row time')).toHaveText(/12\/0[12] \d{2}:\d{2}/)
  const memorySummary = (await page.locator('.memory-record-main small').innerText()).trim()
  await page.locator('.memory-record-main').click()
  await expect(page.getByRole('dialog')).toContainText(memorySummary)
  await page.getByRole('button', { name: '关闭详情' }).click()
  await expect(page.locator('.memory-row')).toContainText('偏好自然光和留白')
  await expect(page.locator('.memory-row')).toContainText('语义偏好')
  await expect(page.getByTestId('memory-list')).not.toContainText('生成一张猫咪图片')
  expect(requestedKind).toBe('preference')
})

test('real API cancellation uses the task endpoint and does not report a result', async ({ page }) => {
  let state = 'accepted'
  let cancelCsrf: string | undefined
  await stubAuthenticatedSession(page)
  await page.route('**/api/sessions?*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([{ id: 'ses-cancel-1', title: '取消测试', status: 'running', updated_at: '2026-12-02T09:00:00Z', image_count: 0, recent_task: null }]) }))
  await page.route('**/api/sessions/ses-cancel-1', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'ses-cancel-1', title: '取消测试', status: 'active', updated_at: '2026-12-02T09:00:00Z', messages: [], tasks: [] }) }))
  await page.route('**/api/assets?limit=20', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ assets: [], next_cursor: null }) }))
  await page.route('**/api/memories*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ memories: [], next_cursor: null }) }))
  await page.route('**/api/sessions/ses-cancel-1/turns', (route) => route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ task: { id: 'task-cancel-1', session_id: 'ses-cancel-1', state: 'accepted', prompt: '生成一张城市夜景图片', created_at: '2026-12-02T09:01:00Z' } }) }))
  await page.route('**/api/tasks/task-cancel-1/events', (route) => {
    state = 'awaiting_confirmation'
    return route.fulfill({ status: 200, contentType: 'text/event-stream', body: 'id: cancel-event-1\nevent: status\ndata: {"state":"awaiting_confirmation"}\n\n' })
  })
  await page.route('**/api/tasks/task-cancel-1', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ task: { id: 'task-cancel-1', session_id: 'ses-cancel-1', state, prompt: '生成一张城市夜景图片', plan: ['检查请求', '准备任务'], created_at: '2026-12-02T09:01:00Z' } }) }))
  await page.route('**/api/tasks/task-cancel-1/cancel', async (route) => {
    cancelCsrf = route.request().headers()['x-csrf-token']
    state = 'cancelled'
    await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ task: { id: 'task-cancel-1', session_id: 'ses-cancel-1', state, stage: '已取消', prompt: '生成一张城市夜景图片', created_at: '2026-12-02T09:01:00Z' } }) })
  })

  await page.goto('/?api=real&auth=oidc&session=ses-cancel-1')
  await page.getByTestId('prompt-input').fill('生成一张城市夜景图片')
  await page.getByTestId('submit-task').click()
  await expect(page.getByTestId('task-plan')).toBeVisible()
  await page.getByTestId('cancel-task').click()
  await expect(page.getByTestId('task-cancelled')).toBeVisible()
  await expect(page.getByTestId('task-result')).toHaveCount(0)
  expect(cancelCsrf).toBe('csrf-w7-test')
})
