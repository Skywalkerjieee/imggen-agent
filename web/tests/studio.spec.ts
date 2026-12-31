import { expect, test } from '@playwright/test'
import { sessionLabels } from '../src/shared/sessionLabels'

test('studio distinguishes cancelled and failed sessions from queued sessions', () => {
  expect(new Set([sessionLabels.cancelled, sessionLabels.failed, sessionLabels.queued]).size).toBe(3)
})

test('login keeps routing parameters out of the interface', async ({ page }) => {
  await page.goto('/login?next=%2Fassets%3Fapi%3Dreal&mock=anonymous')
  await expect(page.getByTestId('login-page')).toBeVisible()
  await expect(page.getByTestId('login-page')).not.toContainText('api=real')
})

test('ideas fill a draft without submitting it', async ({ page }) => {
  await page.goto('/')
  const input = page.getByTestId('prompt-input')
  await input.fill('水彩')
  await page.getByRole('button', { name: '山湖插画' }).click()
  await expect(input).toHaveValue(/^水彩\n.*白帆/)
  await expect(input).toBeFocused()
  await expect(page.getByTestId('task-plan')).toHaveCount(0)
})

test('session search combines with the status filter', async ({ page }) => {
  await page.goto('/')
  const sidebar = page.locator('.conversation-sidebar')
  await expect(sidebar).toBeAttached()
  if (!await sidebar.evaluate((el) => el.classList.contains('is-open'))) {
    await page.getByRole('button', { name: '展开会话栏' }).click()
  }
  await sidebar.getByRole('button', { name: '搜索任务' }).click()
  await sidebar.getByRole('searchbox').fill('陶瓷')
  await expect(sidebar.locator('.workspace-conversation')).toHaveCount(1)
  await sidebar.getByRole('button', { name: '筛选任务' }).click()
  await sidebar.getByRole('combobox').selectOption('completed')
  await expect(sidebar.locator('.workspace-conversation')).toHaveCount(0)
  await sidebar.getByRole('combobox').selectOption('running')
  await expect(sidebar.locator('.workspace-conversation')).toContainText('陶瓷')
})

test('demo assets have a local preview and a non-empty matching download', async ({ page }) => {
  await page.goto('/assets')
  const preview = page.getByRole('img', { name: '微光山湖.svg' })
  await expect(preview).toBeVisible()
  await preview.evaluate((image: HTMLImageElement) => image.decode())
  const source = await preview.getAttribute('src')
  const pending = page.waitForEvent('download')
  await page.getByRole('button', { name: '下载 微光山湖.svg' }).click()
  const download = await pending
  expect(download.suggestedFilename()).toBe('微光山湖.svg')
  const chunks = []
  for await (const chunk of await download.createReadStream()) chunks.push(chunk)
  expect(Buffer.concat(chunks).toString()).toBe(decodeURIComponent(source!.split(',').slice(1).join(',')))
})
