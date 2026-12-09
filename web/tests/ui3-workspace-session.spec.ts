import { expect, test, type Page } from '@playwright/test'

async function openSidebar(page: Page) {
  const sidebar = page.locator('.conversation-sidebar')
  if (!await sidebar.evaluate((element) => element.classList.contains('is-open'))) {
    await page.locator('.workspace-topbar .panel-toggle').first().click()
  }
  await expect(sidebar).toHaveClass(/is-open/)
}

async function closeSidebar(page: Page) {
  const sidebar = page.locator('.conversation-sidebar')
  if (await sidebar.evaluate((element) => element.classList.contains('is-open'))) {
    await page.locator('.workspace-topbar .panel-toggle').first().click()
  }
}

async function openWorkspaceMenu(page: Page, name: string) {
  await openSidebar(page)
  await page.getByRole('button', { name: `管理工作区 ${name}` }).click()
}

async function createConversationIn(page: Page, workspaceName: string) {
  await openWorkspaceMenu(page, workspaceName)
  await page.getByRole('menuitem', { name: '在此新建会话' }).click()
  await expect(page.getByTestId('creative-composer')).toBeVisible()
  await openSidebar(page)
}

test('context menus remain fully visible in a short sidebar without scrolling the tree', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 410 })
  await page.addInitScript(() => window.localStorage.setItem('imggen-theme', 'light'))
  await page.goto('/')
  await openSidebar(page)

  const trigger = page.getByRole('button', { name: '管理会话 春季产品主视觉' })
  await trigger.click()

  const menu = page.getByRole('menu')
  await expect(menu.getByRole('menuitem', { name: '重命名会话' })).toBeVisible()
  await expect(menu.getByRole('menuitem', { name: '归档会话' })).toBeVisible()
  const menuBox = await menu.boundingBox()
  expect(menuBox).not.toBeNull()
  expect(menuBox!.y).toBeGreaterThanOrEqual(8)
  expect(menuBox!.y + menuBox!.height).toBeLessThanOrEqual(402)
  expect(await menu.evaluate((element) => element.parentElement === document.body)).toBe(true)
  expect(await menu.evaluate((element) => getComputedStyle(element).backgroundColor)).not.toBe('rgba(0, 0, 0, 0)')
})

test('workspaces can split, merge, and delete without losing their conversations', async ({ page }) => {
  const sourceName = 'UI3 Source'
  const splitName = 'UI3 Selected'

  await page.goto('/')
  await openSidebar(page)
  await page.getByRole('button', { name: '新建工作区' }).click()
  await page.getByLabel('工作区名称').fill(sourceName)
  await page.getByRole('button', { name: '保存' }).click()
  await expect(page.locator('.workspace-tree')).toContainText(sourceName)

  await openWorkspaceMenu(page, sourceName)
  await page.getByRole('menuitem', { name: '重命名工作区' }).click()
  await page.getByLabel('工作区名称').fill('UI3 Renamed')
  await page.getByRole('button', { name: '保存' }).click()
  await expect(page.locator('.workspace-tree')).toContainText('UI3 Renamed')

  await createConversationIn(page, 'UI3 Renamed')
  await page.once('dialog', (dialog) => dialog.accept('可拆分会话'))
  await page.getByRole('button', { name: '管理会话 新建创作' }).click()
  await page.getByRole('menuitem', { name: '重命名会话' }).click()
  await expect(page.locator('.workspace-tree')).toContainText('可拆分会话')
  await createConversationIn(page, 'UI3 Renamed')

  await openWorkspaceMenu(page, 'UI3 Renamed')
  await page.getByRole('menuitem', { name: '拆分会话…' }).click()
  const splitDialog = page.getByRole('dialog')
  await splitDialog.getByLabel('新工作区名称').fill(splitName)
  await splitDialog.getByLabel('可拆分会话').check()
  await splitDialog.getByRole('button', { name: '创建并移动' }).click()
  await expect(page.locator('.workspace-tree')).toContainText(splitName)

  await openWorkspaceMenu(page, splitName)
  await page.getByRole('menuitem', { name: '合并到…' }).click()
  const mergeDialog = page.getByRole('dialog')
  await mergeDialog.getByLabel('合并到').selectOption({ label: '默认工作区' })
  await mergeDialog.getByRole('button', { name: '合并' }).click()
  await expect(page.locator('.workspace-tree')).not.toContainText(splitName)
  await expect(page.locator('.workspace-tree')).toContainText('可拆分会话')

  await openWorkspaceMenu(page, 'UI3 Renamed')
  page.once('dialog', (dialog) => {
    expect(dialog.message()).toContain('1 个会话将移至“默认工作区”')
    void dialog.accept()
  })
  await page.getByRole('menuitem', { name: '删除工作区…' }).click()
  await expect(page.locator('.workspace-tree')).not.toContainText('UI3 Renamed')
  await expect(page.locator('.workspace-tree')).toContainText('可拆分会话')
})

test('first-message titles remain stable after manual rename and archived sessions can be restored', async ({ page }) => {
  const automaticTitle = '春日陶瓷杯视觉方案'
  const manualTitle = '已手动命名的产品视觉'

  await page.goto('/')
  await createConversationIn(page, '默认工作区')
  await closeSidebar(page)
  await page.getByTestId('confirmation-toggle').uncheck()
  await page.getByTestId('prompt-input').fill(automaticTitle)
  await page.getByTestId('submit-task').click()
  await expect(page.getByTestId('task-result')).toBeVisible({ timeout: 8000 })
  await expect(page.locator('.workspace-tree')).toContainText(automaticTitle)

  await openSidebar(page)
  await page.once('dialog', (dialog) => dialog.accept(manualTitle))
  await page.getByRole('button', { name: `管理会话 ${automaticTitle}` }).click()
  await page.getByRole('menuitem', { name: '重命名会话' }).click()
  await expect(page.locator('.workspace-tree')).toContainText(manualTitle)
  await closeSidebar(page)

  await page.getByTestId('prompt-input').fill('请再补充一个配色方向')
  await page.getByTestId('submit-task').click()
  await expect(page.getByTestId('task-progress')).toBeVisible()
  await expect(page.getByTestId('task-result')).toBeVisible({ timeout: 8000 })
  await expect(page.locator('.workspace-tree')).toContainText(manualTitle)
  await expect(page.locator('.workspace-tree')).not.toContainText('请再补充一个配色方向')

  await openSidebar(page)
  await page.getByRole('button', { name: `管理会话 ${manualTitle}` }).click()
  await page.getByRole('menuitem', { name: '归档会话' }).click()
  await expect(page.locator('.workspace-tree')).not.toContainText(manualTitle)
  await openSidebar(page)
  await page.getByRole('link', { name: '全部' }).click()
  await page.getByRole('button', { name: /已归档/ }).click()
  const archivedRow = page.locator('.record-row').filter({ hasText: manualTitle })
  await expect(archivedRow).toBeVisible()
  await archivedRow.getByRole('button', { name: `恢复会话 ${manualTitle}` }).click()
  await expect(page.locator('.workspace-tree')).toContainText(manualTitle)
})
