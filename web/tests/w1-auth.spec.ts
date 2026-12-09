import { expect, test } from '@playwright/test'

test('anonymous users are redirected to login with the intended route', async ({ page }) => {
  await page.goto('/assets?mock=anonymous')

  await expect(page).toHaveURL('/login?next=%2Fassets')
  await expect(page.getByTestId('login-page')).toBeVisible()
  await expect(page.getByTestId('oidc-login-button')).toBeEnabled()
  await expect(page.getByTestId('app-shell')).toHaveCount(0)
})

test('mock OIDC login restores the requested route without browser token storage', async ({ page }) => {
  await page.goto('/assets?mock=anonymous')
  await page.getByTestId('oidc-login-button').click()

  await expect(page).toHaveURL('/assets')
  await expect(page.getByTestId('asset-list')).toBeVisible()
  await expect(page.locator('.record-row').first()).toBeVisible()
  expect(await page.evaluate(() => ({ theme: localStorage.getItem('imggen-theme'), session: sessionStorage.length }))).toEqual({ theme: 'dark', session: 0 })
  expect(new URL(page.url()).search).toBe('')
})

test('authenticated users can log out and sign in again', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByTestId('workspace-overview')).toBeVisible()

  const sidebar = page.locator('.conversation-sidebar')
  const sidebarIsOpen = await sidebar.evaluate((element) => element.classList.contains('is-open'))
  if (!sidebarIsOpen) await page.locator('.workspace-topbar .panel-toggle').first().click()
  await sidebar.locator('.workspace-account button').click()

  await expect(page).toHaveURL('/login?next=%2F')
  await expect(page.getByTestId('login-page')).toBeVisible()

  await page.getByTestId('oidc-login-button').click()
  await expect(page).toHaveURL('/')
  await expect(page.getByTestId('workspace-overview')).toBeVisible()
})

test('login failure remains visible and does not bypass the auth boundary', async ({ page }) => {
  await page.goto('/assets?mock=login-error')
  await page.getByTestId('oidc-login-button').click()
  await expect(page).toHaveURL('/login?next=%2Fassets')
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page.getByTestId('app-shell')).toHaveCount(0)
})

test('mobile login page has no horizontal overflow', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/?mock=anonymous')
  await expect(page.getByTestId('login-page')).toBeVisible()
  const dimensions = await page.evaluate(() => ({
    viewport: document.documentElement.clientWidth,
    content: document.documentElement.scrollWidth,
  }))
  expect(dimensions.content).toBeLessThanOrEqual(dimensions.viewport)
})
