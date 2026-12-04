import { expect, test } from "@playwright/test";

test("normal backend lifecycle is silent, but deployment errors remain visible", async ({ page }) => {
  let phase = "idle";
  let message = "Idle backend released; the next operation will submit a new job.";
  let count = 0;
  await page.route("**/api/deployment", async (route) => {
    count += 1;
    await route.fulfill({ json: { phase, message, backendHealthy: false } });
  });
  await page.clock.install();
  await page.goto("/");
  await expect.poll(() => count).toBeGreaterThan(0);
  await expect(page.getByText("GPU 后端：", { exact: false })).toHaveCount(0);
  for (const next of ["submitting", "starting", "waiting", "stopping", "offline"]) {
    phase = next;
    message = next === "submitting" ? "Submitting through the jrun HTTP service." : next;
    const before = count;
    await page.clock.fastForward(4000);
    await expect.poll(() => count).toBeGreaterThan(before);
    await expect(page.getByText("GPU 后端：", { exact: false })).toHaveCount(0);
  }
  phase = "error";
  message = "Deployment failed: queue unavailable.";
  await page.clock.fastForward(4000);
  await expect(page.getByText(`GPU 后端：${message}`, { exact: true })).toBeVisible();
});

test("healthy deployment polling slows down and pauses in hidden tabs", async ({ page }) => {
  let count = 0;
  await page.route("**/api/deployment", async (route) => {
    count += 1;
    await route.fulfill({ json: { phase: "ready", message: "ready", backendHealthy: true } });
  });
  await page.clock.install();
  await page.goto("/");
  await expect.poll(() => count).toBeGreaterThan(0);
  await page.waitForTimeout(50);
  const initial = count; // React StrictMode may issue an aborted startup probe.
  await page.clock.fastForward(20_000);
  expect(count).toBe(initial);
  await page.clock.fastForward(15_000);
  await expect.poll(() => count).toBe(initial + 1);
  await page.waitForTimeout(50);
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await page.clock.fastForward(120_000);
  expect(count).toBe(initial + 1);
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: false });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect.poll(() => count).toBe(initial + 2);
});

test("classic API without deployment endpoint stops polling after 404", async ({ page }) => {
  let count = 0;
  await page.route("**/api/deployment", async (route) => {
    count += 1;
    await route.fulfill({ status: 404, json: { detail: "Not Found" } });
  });
  await page.clock.install();
  await page.goto("/");
  await expect.poll(() => count).toBeGreaterThan(0);
  await page.waitForTimeout(50);
  const initial = count;
  await page.clock.fastForward(120_000);
  expect(count).toBe(initial);
});
