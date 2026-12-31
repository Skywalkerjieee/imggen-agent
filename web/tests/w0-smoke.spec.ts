import { expect, test } from '@playwright/test'

test('workspace loads the creative workbench and primary routes', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByTestId('app-shell')).toBeVisible()
  await expect(page.getByTestId('workspace-overview')).toBeVisible()
  await expect(page.getByTestId('creative-composer')).toBeVisible()

  const sidebar = page.locator('.conversation-sidebar')
  const sidebarIsOpen = await sidebar.evaluate((element) => element.classList.contains('is-open'))
  if (!sidebarIsOpen) await page.locator('.workspace-topbar .panel-toggle').first().click()

  await expect(page.locator('.conversation-sidebar .workspace-sidebar-toolbar')).toContainText('工作区')
  await expect(page.locator('.conversation-sidebar .brand-name')).toHaveCount(0)
  await expect(page.locator('.workspace-topbar .workspace-brand')).toContainText('ImgGen Agent')
  await expect(page.locator('.conversation-sidebar .workspace-tree')).toBeVisible()
  await expect(page.locator('.conversation-sidebar .workspace-conversation', { hasText: '春季产品主视觉' })).toBeVisible()
  await expect(page.locator('.conversation-sidebar .workspace-round-list')).toHaveCount(0)
  await expect(page.locator('.conversation-sidebar .workspace-conversation-list .workspace-conversation').first()).toBeVisible()
  await expect(page.getByTestId('prompt-input')).toBeVisible()
  await expect(page.getByTestId('session-select')).toHaveCount(0)
  await expect(page.getByTestId('workflow-select')).toHaveCount(0)

  await sidebar.getByRole('link', { name: '全部' }).click()
  await expect(page).toHaveURL('/sessions')
  await expect(page.locator('.conversation-sidebar')).toBeVisible()
  if (test.info().project.name === 'mobile-chromium') {
    await expect(page.locator('.workspace-resize-handle-left')).toHaveCount(0)
  } else {
    await expect(page.locator('.workspace-resize-handle-left')).toBeAttached()
  }
  await expect(page.getByTestId('session-list')).toBeVisible()
  await expect(page.locator('.record-row').first()).toBeVisible()
})

test('asset and memory routes show their mock records', async ({ page }) => {
  await page.goto('/assets')
  await expect(page.getByTestId('asset-list')).toBeVisible()
  await expect(page.locator('.record-row').first()).toBeVisible()
  await expect(page.locator('.conversation-sidebar .workspace-tree')).toContainText('StellarBlade')
  await expect(page.getByRole('link', { name: '素材库' })).toHaveAttribute('aria-current', 'page')

  await page.goto('/memory')
  await expect(page.getByTestId('memory-list')).toBeVisible()
  await expect(page.locator('.memory-row').first()).toBeVisible()
  await expect(page.locator('.conversation-sidebar .workspace-tree')).toContainText('StellarBlade')
  await expect(page.getByRole('link', { name: '长期记忆' })).toHaveAttribute('aria-current', 'page')
})

test('settings switches the shared theme across routes', async ({ page }) => {
  await page.goto('/settings')
  await expect(page.getByTestId('settings-page')).toBeVisible()
  await expect(page.getByTestId('theme-dark')).toBeChecked()

  await page.getByTestId('theme-light').click()
  await expect(page.getByTestId('theme-light')).toBeChecked()
  await expect(page.getByTestId('app-shell')).toHaveAttribute('data-theme', 'light')
  await expect(page.evaluate(() => localStorage.getItem('imggen-theme'))).resolves.toBe('light')

  await page.goto('/assets')
  await expect(page.getByTestId('app-shell')).toHaveAttribute('data-theme', 'light')
  await expect(page.locator('.record-row').first()).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  await page.goto('/memory')
  await expect(page.locator('.memory-row').first()).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  await expect(page.locator('.memory-record-main strong').first()).toHaveCSS('color', 'rgb(32, 42, 36)')
  await expect(page.locator('.memory-record-main small').first()).toHaveCSS('color', 'rgb(113, 128, 120)')
  await page.goto('/settings')
  await expect(page.locator('.settings-heading h2').first()).toHaveCSS('color', 'rgb(32, 42, 36)')
  await expect(page.locator('.settings-kicker').first()).toHaveCSS('color', 'rgb(113, 128, 120)')
  await page.getByTestId('theme-dark').click()
  await expect(page.getByTestId('app-shell')).toHaveAttribute('data-theme', 'dark')
  await expect(page.locator('.settings-heading h2').first()).toHaveCSS('color', 'rgb(232, 236, 233)')
  await expect(page.locator('.settings-kicker').first()).toHaveCSS('color', 'rgb(137, 149, 141)')
  await expect(page.getByTestId('theme-light')).toHaveCSS('background-color', 'rgb(30, 34, 32)')
  await page.goto('/memory')
  await expect(page.locator('.memory-record-main strong').first()).toHaveCSS('color', 'rgb(232, 236, 233)')
  await expect(page.locator('.memory-record-main small').first()).toHaveCSS('color', 'rgb(137, 149, 141)')
  await expect(page.locator('.memory-toggle input').first()).toHaveCSS('color-scheme', 'dark')
})

test('desktop workspace uses project conversations and draggable sidebars on every route', async ({ page }) => {
  test.skip(test.info().project.name === 'mobile-chromium', 'sidebar resizing is a desktop interaction')
  await page.goto('/')

  await expect(page.locator('.conversation-sidebar .workspace-conversation', { hasText: '春季产品主视觉' })).toBeVisible()
  await expect(page.locator('.conversation-sidebar .workspace-tree-task')).toHaveCount(0)
  await expect(page.locator('.conversation-sidebar .workspace-conversation-list .workspace-conversation').first()).toBeVisible()

  const leftSidebar = page.locator('.conversation-sidebar')
  const leftBefore = await leftSidebar.boundingBox()
  const leftHandle = page.locator('.workspace-resize-handle-left')
  const leftHandleBox = await leftHandle.boundingBox()
  expect(leftBefore).not.toBeNull()
  expect(leftHandleBox).not.toBeNull()
  await page.mouse.move(leftHandleBox!.x + 2, leftHandleBox!.y + 120)
  await page.mouse.down()
  await page.mouse.move(leftHandleBox!.x + 48, leftHandleBox!.y + 120)
  await page.mouse.up()
  const leftAfter = await leftSidebar.boundingBox()
  expect(leftAfter!.width).toBeGreaterThan(leftBefore!.width)

  const rightSidebar = page.locator('.asset-sidebar')
  const rightBefore = await rightSidebar.boundingBox()
  const previewBefore = await page.locator('.preview-canvas').boundingBox()
  const rightHandle = page.locator('.workspace-resize-handle-right')
  const rightHandleBox = await rightHandle.boundingBox()
  expect(rightBefore).not.toBeNull()
  expect(rightHandleBox).not.toBeNull()
  await page.mouse.move(rightHandleBox!.x + 2, rightHandleBox!.y + 120)
  await page.mouse.down()
  await page.mouse.move(rightHandleBox!.x - 48, rightHandleBox!.y + 120)
  await page.mouse.up()
  const rightAfter = await rightSidebar.boundingBox()
  const previewAfter = await page.locator('.preview-canvas').boundingBox()
  expect(rightAfter!.width).toBeGreaterThan(rightBefore!.width)
  expect(previewBefore).not.toBeNull()
  expect(previewAfter!.width).toBeGreaterThan(previewBefore!.width)

  await page.goto('/memory')
  await expect(page.locator('.conversation-sidebar')).toBeVisible()
  await expect(page.locator('.workspace-resize-handle-left')).toBeAttached()
  await expect(page.locator('.asset-sidebar')).not.toHaveClass(/is-open/)
  await page.getByRole('button', { name: '展开结果栏' }).click()
  await expect(page.locator('.asset-sidebar')).toBeVisible()
  await expect(page.locator('.workspace-resize-handle-right')).toBeAttached()
})

test('empty and error mock modes render recoverable states', async ({ page }) => {
  await page.goto('/assets?mock=empty')
  await expect(page.getByTestId('asset-list').locator('.empty-state')).toBeVisible()

  await page.goto('/assets?mock=error')
  const errorPanel = page.locator('.error-panel')
  await expect(errorPanel).toBeVisible()
  await errorPanel.locator('button').click()
  await expect(errorPanel).toBeVisible()
})

test('unknown route provides a way back to the workspace', async ({ page }) => {
  await page.goto('/not-a-route')
  await expect(page.getByTestId('route-not-found')).toBeVisible()
  await page.locator('.state-panel a').click()
  await expect(page).toHaveURL('/')
  await expect(page.getByTestId('workspace-overview')).toBeVisible()
})

test('mobile viewport has no horizontal overflow and navigation remains usable', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/assets')
  await expect(page.getByTestId('asset-list')).toBeVisible()
  await expect(page.getByRole('link', { name: '素材库' })).toBeVisible()
  await expect(page.getByRole('link', { name: '长期记忆' })).toBeVisible()
  const dimensions = await page.evaluate(() => ({
    viewport: document.documentElement.clientWidth,
    content: document.documentElement.scrollWidth,
  }))
  expect(dimensions.content).toBeLessThanOrEqual(dimensions.viewport)
  await page.goto('/memory')
  await expect(page.getByTestId('memory-list')).toBeVisible()
})
