import { createHmac } from 'node:crypto'

import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

const PASSWORD = 'E2e-password-2026!'
const STAFF_EMAIL = 'e2e-staff@example.com'
const CUSTOMER_EMAIL = 'e2e-customer@example.com'

function uniqueEmail(prefix: string): string {
  return `${prefix}.${Date.now()}.${Math.floor(Math.random() * 1_000_000)}@example.com`
}

function base32Decode(secret: string): Buffer {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
  const normalized = secret.toUpperCase().replace(/=+$/u, '')
  let bits = 0
  let bitCount = 0
  const bytes: number[] = []

  for (const char of normalized) {
    const value = alphabet.indexOf(char)
    if (value < 0) throw new Error(`Invalid base32 character: ${char}`)
    bits = (bits << 5) | value
    bitCount += 5
    while (bitCount >= 8) {
      bytes.push((bits >>> (bitCount - 8)) & 0xff)
      bitCount -= 8
    }
  }
  return Buffer.from(bytes)
}

function totp(secret: string): string {
  const counter = Math.floor(Date.now() / 1000 / 30)
  const counterBuffer = Buffer.alloc(8)
  counterBuffer.writeBigUInt64BE(BigInt(counter))
  const digest = createHmac('sha1', base32Decode(secret)).update(counterBuffer).digest()
  const offset = digest[digest.length - 1] & 0x0f
  const binary =
    ((digest[offset] & 0x7f) << 24) |
    ((digest[offset + 1] & 0xff) << 16) |
    ((digest[offset + 2] & 0xff) << 8) |
    (digest[offset + 3] & 0xff)
  return String(binary % 1_000_000).padStart(6, '0')
}

async function loginViaUi(page: Page, email: string, password = PASSWORD) {
  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/dashboard$/)
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
}

async function registerViaUi(page: Page, email: string) {
  await page.goto('/register')
  await page.fill('#email', email)
  await page.fill('#password', PASSWORD)
  await page.fill('#confirm', PASSWORD)
  await page.locator('label', { hasText: 'I accept the terms' }).locator('input[type="checkbox"]').check()
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page).toHaveURL(/\/onboarding$/)
  await expect(page.getByRole('heading', { name: 'Set up your account' })).toBeVisible()
}

async function registerViaApi(request: APIRequestContext, email: string) {
  const legalResponse = await request.get('/api/v1/auth/legal-versions/')
  expect(legalResponse.ok()).toBeTruthy()
  const legal = await legalResponse.json()

  const response = await request.post('/api/v1/auth/register/', {
    data: {
      email,
      password: PASSWORD,
      password_confirm: PASSWORD,
      first_name: 'E2E',
      last_name: 'User',
      country_of_residence: 'IE',
      marketing_consent: false,
      tos_version: legal.tos_version,
      privacy_version: legal.privacy_version,
    },
  })
  expect(response.status()).toBe(201)
}

async function csrfFromApiContext(request: APIRequestContext): Promise<string> {
  const state = await request.storageState()
  const cookie = state.cookies.find((item) => item.name === 'csrftoken')
  expect(cookie?.value, 'API login should set a CSRF cookie').toBeTruthy()
  return cookie!.value
}

test('registration creates an httpOnly cookie session that survives reload and logout clears it', async ({ page }) => {
  const email = uniqueEmail('browser-register')
  await registerViaUi(page, email)

  const cookiesAfterRegister = await page.context().cookies()
  const accessCookie = cookiesAfterRegister.find((cookie) => cookie.name === 'cryptomine_access')
  const refreshCookie = cookiesAfterRegister.find((cookie) => cookie.name === 'cryptomine_refresh')
  expect(accessCookie?.httpOnly).toBe(true)
  expect(refreshCookie?.httpOnly).toBe(true)

  const persisted = await page.evaluate(() => localStorage.getItem('cryptomine-auth') ?? '')
  expect(persisted).not.toMatch(/eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+/u)

  await page.goto('/dashboard')
  await expect(page.getByText(email)).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
  await expect(page.getByText(email)).toBeVisible()

  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page).toHaveURL(/\/$/)
  await expect
    .poll(async () => (await page.context().cookies()).some((cookie) => cookie.name === 'cryptomine_access'))
    .toBe(false)
})

test('MFA enrolment through the API challenges the next browser login', async ({ page, request }) => {
  const email = uniqueEmail('browser-mfa')
  await registerViaApi(request, email)

  const loginResponse = await request.post('/api/v1/auth/login/', {
    data: { email, password: PASSWORD },
  })
  expect(loginResponse.ok()).toBeTruthy()
  const csrf = await csrfFromApiContext(request)

  const beginResponse = await request.post('/api/v1/auth/mfa/begin/', {
    data: {},
    headers: { 'X-CSRFToken': csrf },
  })
  expect(beginResponse.ok()).toBeTruthy()
  const enrolment = await beginResponse.json()

  const confirmResponse = await request.post('/api/v1/auth/mfa/confirm/', {
    data: { device_id: enrolment.device_id, code: totp(enrolment.secret) },
    headers: { 'X-CSRFToken': csrf },
  })
  expect(confirmResponse.ok()).toBeTruthy()

  await page.goto('/login')
  await page.fill('#email', email)
  await page.fill('#password', PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.locator('#mfa-code')).toBeVisible()

  await page.fill('#mfa-code', totp(enrolment.secret))
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/dashboard$/)
  await expect(page.getByText(email)).toBeVisible()
})

test('password reset request, wallet and earnings pages render for a customer', async ({ page }) => {
  await page.goto('/forgot-password')
  await page.fill('#reset-email', 'nobody@example.com')
  await page.getByRole('button', { name: 'Send reset link' }).click()
  await expect(page.getByText('If an account exists for that address')).toBeVisible()

  await loginViaUi(page, CUSTOMER_EMAIL)

  await page.goto('/wallet')
  await expect(page.getByRole('heading', { name: 'Wallet' })).toBeVisible()
  await expect(page.getByText('Deposit history')).toBeVisible()
  await expect(page.getByText('Withdrawal history')).toBeVisible()

  await page.goto('/earnings')
  await expect(page.getByRole('heading', { name: /Earnings/ })).toBeVisible()
  await expect(page.getByText('How a settlement works')).toBeVisible()

  await page.goto('/marketplace')
  await expect(page.getByRole('heading', { name: 'Hardware classes' })).toBeVisible()
  await expect(page.getByText('ASIC profile')).toBeVisible()
  await expect(page.getByText('GPU rig profile')).toBeVisible()
  await expect(page.getByText('CPU node profile')).toBeVisible()
  await expect(page.getByText('Antminer S21').first()).toBeVisible()

  await page.goto('/miners')
  await expect(page.getByRole('heading', { name: 'My miners' })).toBeVisible()
  await expect(page.getByText('Modelled on Bitmain Antminer S21')).toBeVisible()
})

test('earnings calculator uses realised projections and can model a contract', async ({ page }) => {
  await loginViaUi(page, CUSTOMER_EMAIL)

  await page.goto('/calculator')
  await expect(page.getByRole('heading', { name: 'Earnings calculator' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'My rented devices' })).toBeVisible()
  await expect(page.getByText('E2E ASIC contract').first()).toBeVisible()
  await expect(page.getByText('Modelled on Bitmain Antminer S21').first()).toBeVisible()
  await expect(page.getByText('0.00005437 BTC').first()).toBeVisible()
  await expect(page.getByText('≈ €4.89').first()).toBeVisible()
  await expect(page.getByText(/not a guaranteed yield/i).first()).toBeVisible()

  await page.getByRole('tab', { name: 'Model a contract' }).click()
  await page.getByLabel('Contract', { exact: true }).selectOption({ label: 'ASIC · Antminer S21 class · 200.00 TH/s' })
  await expect(page.getByText('Projected net / day').first()).toBeVisible()
  await expect(page.getByText('0.00005383 BTC').first()).toBeVisible()
  await expect(page.getByText('high confidence').first()).toBeVisible()
  await expect(page.getByText('Projection basis')).toBeVisible()
  await expect(page.getByText(/not a guaranteed yield/i).first()).toBeVisible()
})

test('staff can enrol in MFA, review KYC documents and publish an announcement', async ({ page }) => {
  await loginViaUi(page, STAFF_EMAIL)

  await page.goto('/cpanel')
  await expect(page.getByRole('heading', { name: 'Control Panel' })).toBeVisible()

  await page.getByRole('button', { name: 'Security' }).click()
  await expect(page.getByText('Two-factor authentication')).toBeVisible()
  await page.getByRole('button', { name: 'Begin enrolment' }).click()
  await expect(page.getByText('Manual secret')).toBeVisible()
  const secret = (await page.locator('code').first().innerText()).trim()
  await page.fill('#mfa-confirm-code', totp(secret))
  await page.getByRole('button', { name: 'Confirm and enable' }).click()
  await expect(page.getByText('Save these codes now')).toBeVisible()
  await expect(page.getByText('Enabled')).toBeVisible()

  await page.getByRole('button', { name: 'Accrual', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Accrual epochs' })).toBeVisible()

  await page.getByRole('button', { name: 'KYC review' }).click()
  await expect(page.getByText(CUSTOMER_EMAIL).first()).toBeVisible()
  const row = page.locator('tr', { hasText: CUSTOMER_EMAIL })
  await row.getByRole('button', { name: 'Documents' }).click()
  await expect(page.getByText('E2E Customer').first()).toBeVisible()
  await page.getByRole('button', { name: 'Accept' }).click()
  await expect(page.getByText('accepted')).toBeVisible()

  await page.getByRole('button', { name: 'Announcements' }).click()
  const title = `E2E maintenance ${Date.now()}`
  await page.fill('#announcement-title', title)
  await page.fill('#announcement-body', 'Planned maintenance for browser test verification.')
  await page.getByRole('button', { name: 'Create announcement' }).click()
  await expect(page.getByText(title)).toBeVisible()

  const updatedTitle = `${title} updated`
  await page.locator('div.rounded-lg.border', { hasText: title }).getByRole('button', { name: 'Edit' }).click()
  await page.fill('#announcement-title', updatedTitle)
  await page.getByRole('button', { name: 'Save announcement' }).click()
  await expect(page.getByText(updatedTitle)).toBeVisible()

  await page.getByRole('button', { name: 'Miners', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Miner catalogue' })).toBeVisible()
  await expect(page.getByText('ASIC · Antminer S21 class').first()).toBeVisible()
  await expect(page.getByText('E2E ASIC contract').first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'New SKU' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Provision miner' })).toBeVisible()

  await page.getByRole('button', { name: 'Settings', exact: true }).click()
  await expect(page.getByText('Platform settings')).toBeVisible()
  await expect(page.getByText('maintenance_mode')).toBeVisible()
  // The seeded staff account is not a superuser: provider credentials stay hidden.
  await expect(page.getByText('Provider settings require a superuser account', { exact: true })).toBeVisible()

  await page.getByRole('button', { name: 'Withdrawals' }).click()
  await expect(page.getByRole('button', { name: 'Inspect & review' })).toBeVisible({ timeout: 15_000 })
  await page.getByRole('button', { name: 'Inspect & review' }).click()
  await expect(page.getByText('Evidence:')).toBeVisible()
  await expect(page.getByText('Funding evidence')).toBeVisible()
  await expect(page.getByText('Deposits', { exact: true })).toBeVisible()
  await expect(page.getByText('Mining earnings', { exact: true })).toBeVisible()
  await page.fill('#decision-reason', 'Reviewed deposits, balances and mining earnings for the E2E withdrawal.')
  await page.getByLabel(/I reviewed the customer/).check()
  await page.getByRole('button', { name: 'Record first approval' }).click()
  await expect(page.getByText('First approval recorded')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Second approval and submit' })).toBeVisible()
})
