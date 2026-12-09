import { expect, test } from '@playwright/test'

test('OIDC session endpoint protects a route and restores its destination after login', async ({ page }) => {
  let authenticated = false
  await page.route('**/auth/session', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(authenticated
      ? { authenticated: true, user: { id: 'usr_alice', display_name: 'Alice', email: 'alice@example.test', roles: ['user'] }, csrf_token: 'csrf-test' }
      : { authenticated: false, user: null }),
  }))
  await page.route('**/auth/login?**', async (route) => {
    const params = new URL(route.request().url()).searchParams
    expect(params.has('switch_account')).toBe(false)
    authenticated = true
    const next = params.get('next') ?? '/'
    await route.fulfill({ status: 302, headers: { location: next } })
  })

  await page.goto('/assets?auth=oidc')
  await expect(page).toHaveURL('/login?next=%2Fassets%3Fauth%3Doidc&auth=oidc')
  await expect(page.getByTestId('oidc-switch-account-button')).toBeVisible()
  await page.getByTestId('oidc-login-button').click()

  await expect(page).toHaveURL('/assets?auth=oidc')
  await expect(page.getByTestId('asset-list')).toBeVisible()
  expect(await page.evaluate(() => ({
    localStorage: Object.keys(localStorage),
    sessionStorage: Object.keys(sessionStorage),
    path: window.location.pathname + window.location.search,
  }))).toEqual({
    localStorage: ['imggen-theme'],
    sessionStorage: [],
    path: '/assets?auth=oidc',
  })
})

test('OIDC account switch requests a fresh provider login', async ({ page }) => {
  const alice = { id: 'usr_alice', display_name: 'Alice', email: 'alice@example.test', roles: ['user'] }
  const bob = { id: 'usr_bob', display_name: 'Bob', email: 'bob@example.test', roles: ['user'] }
  let user: typeof alice | null = alice
  let switchAccount: string | null = null
  await page.route('**/auth/session', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(user
      ? { authenticated: true, user, csrf_token: 'csrf-test' }
      : { authenticated: false, user: null }),
  }))
  await page.route('**/auth/logout', async (route) => {
    user = null
    await route.fulfill({ status: 204 })
  })
  await page.route('**/auth/login?**', async (route) => {
    const requestUrl = new URL(route.request().url())
    switchAccount = requestUrl.searchParams.get('switch_account')
    user = switchAccount === 'true' ? bob : alice
    await route.fulfill({ status: 302, headers: { location: requestUrl.searchParams.get('next') ?? '/' } })
  })

  await page.goto('/assets?auth=oidc')
  await expect(page.getByTestId('asset-list')).toBeVisible()
  const sidebar = page.locator('.conversation-sidebar')
  const accountName = sidebar.locator('.account-copy strong')
  await expect(accountName).toHaveText('Alice')
  if (!await sidebar.evaluate((element) => element.classList.contains('is-open'))) {
    await page.locator('.workspace-topbar .panel-toggle').first().click()
  }
  await sidebar.getByRole('button', { name: '退出登录' }).click()
  await expect(page).toHaveURL('/login?next=%2F&auth=oidc')
  await page.getByRole('button', { name: '更换账号' }).click()

  await expect(page.getByTestId('workspace-overview')).toBeVisible()
  expect(switchAccount).toBe('true')
  await expect(accountName).toHaveText('Bob')
})

test('OIDC logout sends the in-memory CSRF token and clears the browser session', async ({ page }) => {
  let authenticated = true
  let logoutCsrf: string | undefined
  await page.route('**/auth/session', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(authenticated
      ? { authenticated: true, user: { id: 'usr_alice', display_name: 'Alice', email: 'alice@example.test', roles: ['user'] }, csrf_token: 'csrf-test' }
      : { authenticated: false, user: null }),
  }))
  await page.route('**/auth/logout', async (route) => {
    logoutCsrf = route.request().headers()['x-csrf-token']
    authenticated = false
    await route.fulfill({ status: 204 })
  })

  await page.goto('/?auth=oidc')
  await expect(page.getByTestId('workspace-overview')).toBeVisible()
  const sidebar = page.locator('.conversation-sidebar')
  if (!await sidebar.evaluate((element) => element.classList.contains('is-open'))) {
    await page.locator('.workspace-topbar .panel-toggle').first().click()
  }
  await sidebar.getByRole('button', { name: '退出登录' }).click()

  expect(logoutCsrf).toBe('csrf-test')
  await expect(page).toHaveURL('/login?next=%2F&auth=oidc')
  expect(await page.evaluate(() => ({
    localStorage: Object.keys(localStorage),
    sessionStorage: Object.keys(sessionStorage),
  }))).toEqual({ localStorage: ['imggen-theme'], sessionStorage: [] })
})
