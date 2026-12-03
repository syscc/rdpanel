// Run from the patched web directory (see overlay/README.md). No real service or account is used.
import { chromium, expect } from "@playwright/test";
import { preview } from "vite";

const server = await preview({ mode: "mock", preview: { host: "127.0.0.1", port: 0, strictPort: true } });
const origin = `http://127.0.0.1:${server.httpServer.address().port}`;
let browser;
try {
  browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL || undefined });
  const anonymous = await browser.newContext({ locale: "zh-CN", viewport: { width: 390, height: 844 } });
  await anonymous.addInitScript(() => localStorage.setItem("rdpanel-mock-user", ""));
  const login = await anonymous.newPage();
  const loginBranding = login.waitForResponse(
    (response) => /\/api\/v1\/admin\/branding$/.test(new URL(response.url()).pathname) && response.ok(),
  );
  await login.goto(`${origin}/login`);
  await loginBranding;
  await expect(login.getByLabel("用户名")).toBeVisible();
  await expect(login.getByRole("button", { name: "登录", exact: true })).toBeVisible();
  await expect(login.locator("html")).toHaveAttribute("lang", /^zh(?:-|$)/i);
  await anonymous.close();

  const page = await browser.newPage({ locale: "zh-CN", colorScheme: "dark" });
  const branding = page.waitForResponse(
    (response) => /\/api\/v1\/admin\/branding$/.test(new URL(response.url()).pathname) && response.ok(),
  );
  await page.goto(origin);
  const brandingBody = await (await branding).json();
  await expect(page.locator("h1").filter({ hasText: /^你好，/ })).toBeVisible({ timeout: 10_000 });
  const onboarding = page.getByRole("dialog");
  if (brandingBody.onboarding_enabled === true) {
    await expect(onboarding).toBeVisible({ timeout: 10_000 });
    await page.keyboard.press("Escape");
    await expect(onboarding).toBeHidden();
  } else {
    await expect(onboarding).toHaveCount(0);
  }
  await page.goto(`${origin}/devices`);
  for (const [heading, menu, name, next] of [
    ["设备", "语言", "English", "en"],
    ["Devices", "Language", "Русский", "ru"],
    ["Устройства", "Язык", "简体中文", "zh"],
  ]) {
    await expect(page.getByRole("heading", { name: heading, exact: true }).first()).toBeVisible();
    await page.getByRole("button", { name: menu, exact: true }).click();
    await page.getByRole("menuitemradio", { name, exact: true }).click();
    await expect.poll(() => page.evaluate(() => localStorage.getItem("rdpanel-lang"))).toBe(next);
    await page.reload();
  }
  await expect(page.getByRole("heading", { name: "设备", exact: true }).first()).toBeVisible();
  await page.goto(`${origin}/api-docs.html`);
  await expect(page.locator("#apidocs-title")).toHaveText("API 文档");
  console.log("PASS: zh-CN mobile login, dashboard, devices, English/Russian/Chinese menu, reload and API docs");
} finally {
  await browser?.close();
  await server.close();
}
