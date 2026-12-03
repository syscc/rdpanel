// Run against the actual candidate's embedded production UI, never an MSW server.
import { chromium, expect } from '@playwright/test';

const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL || undefined });
try {
  const page = await browser.newPage({ locale: 'zh-CN', baseURL: process.env.SMOKE_URL });
  // Login also fetches branding. Register this wait before the first navigation
  // so the initial onboarding decision cannot race the login transition.
  const brandingResponse = page.waitForResponse(
    (response) => /\/api\/v1\/admin\/branding$/.test(new URL(response.url()).pathname) && response.ok(),
  );
  await page.goto('/login');
  const branding = await (await brandingResponse).json();
  const onboardingEnabled = branding.onboarding_enabled === true;
  await expect(page.getByLabel('用户名')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', /^zh(?:-|$)/i);
  for (const [menu, name, lang] of [['语言','English','en'], ['Language','Русский','ru'], ['Язык','简体中文','zh']]) {
    await page.getByRole('button', { name: menu, exact: true }).click();
    await page.getByRole('menuitemradio', { name, exact: true }).click();
    await expect.poll(() => page.evaluate(() => localStorage.getItem('rdpanel-lang'))).toBe(lang);
    await page.reload();
  }
  await page.getByLabel('用户名').fill('ci-smoke');
  await page.getByLabel('密码').fill(process.env.SMOKE_PASSWORD);
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page).not.toHaveURL(/\/login/);
  if (onboardingEnabled) {
    const onboarding = page.getByRole('dialog');
    await expect(onboarding).toBeVisible({ timeout: 10_000 });
    await page.keyboard.press('Escape');
    await expect(onboarding).toBeHidden();
  } else {
    await expect(page.getByRole('dialog')).toHaveCount(0);
  }
  await expect(page.getByText('当前在线', { exact: true }).first()).toBeVisible();
  await expect(page.getByText('最近连接', { exact: true }).first()).toBeVisible();
  for (const [path, name] of [['/devices','设备'], ['/users','用户']]) {
    await page.goto(path);
    await expect(page.getByRole('heading', { name, exact: true }).first()).toBeVisible();
  }
  console.log('PASS: zh-CN login, en/ru/zh selection and persistence, dashboard, devices and users.');
} finally {
  await browser.close();
}
