import { expect, test } from "@playwright/test";
import { applicationRoot } from "../src/state/appPaths";

const selectedModel = "sshleifer/tiny-gpt2";

test.beforeEach(async ({ page }) => {
  await page.route("**/api/prompt/options", route => route.fulfill({ json: {
    models: ["Qwen/Qwen2.5-7B-Instruct", selectedModel], templates: ["plain", "chat"], maxNewTokens: 512
  } }));
  let model = selectedModel;
  await page.route("**/api/model-warmup", route => {
    model = route.request().postDataJSON().model;
    return route.fulfill({ status: 202, json: { id: "warmup-1" } });
  });
  await page.route("**/api/model-warmup/warmup-1", route =>
    route.fulfill({ json: { phase: "ready", model } })
  );
});

async function selectAndStart(page: import("@playwright/test").Page) {
  await page.getByLabel("对话模型").selectOption(selectedModel);
  await page.getByRole("button", { name: "加载模型并进入" }).click();
}

test("landing stays static until Try, then opens empty Chat only when backend is ready", async ({ page }) => {
  const mutations: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST") mutations.push(request.url());
  });
  await page.route("**/api/deployment/start", route => route.fulfill({ json: { backendHealthy: true } }));
  await page.goto("/landing.html");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("看见模型内部");
  expect(mutations).toEqual([]);
  await page.getByRole("link", { name: /立即试用 Explorer/ }).click();
  expect(mutations).toEqual([]);
  let ready = false;
  await page.route("**/api/model-warmup/warmup-1", route => route.fulfill({ json: ready
    ? { phase: "ready", model: selectedModel }
    : { phase: "loading" } }));
  await selectAndStart(page);
  await expect(page.locator("#launch-title")).toHaveText("正在加载模型");
  await expect(page).toHaveURL(/\/landing.html$/);
  ready = true;
  await expect(page).toHaveURL(/\/try\?model=/);
  await expect(page.getByLabel("Analysis model")).toHaveValue(selectedModel);
  await page.getByLabel("Analysis model").selectOption("Qwen/Qwen2.5-7B-Instruct");
  await expect(page.getByLabel("Analysis prompt")).toBeVisible();
  await expect(page.locator(".chat-history-row")).toHaveCount(0);
  expect(mutations).toHaveLength(2);
  expect(mutations[0]).toContain("/api/deployment/start");
});

test("cold start stays on landing, deduplicates clicks and waits for health", async ({ page }) => {
  let ready = false;
  let starts = 0;
  await page.clock.install();
  await page.route("**/api/deployment/start", route => {
    starts += 1;
    return route.fulfill({ status: 202, json: { phase: "submitting", backendHealthy: false } });
  });
  await page.route("**/api/deployment", route => route.fulfill({ json: {
    phase: ready ? "ready" : "waiting", backendHealthy: ready,
  } }));
  await page.goto("/landing.html");
  await page.getByRole("link", { name: /立即试用 Explorer/ }).click();
  await selectAndStart(page);
  await expect(page).toHaveURL(/\/landing.html$/);
  await expect(page.locator("#launch-message")).toContainText("提交后端任务");
  await page.locator('a[href="./try"]').first().evaluate((link: HTMLAnchorElement) => link.click());
  expect(starts).toBe(1);
  await page.clock.fastForward(2200);
  await expect(page).toHaveURL(/\/landing.html$/);
  ready = true;
  await page.clock.fastForward(2200);
  await expect(page).toHaveURL(/\/try\?model=/);
  expect(starts).toBe(1);
});

test("startup errors stay on landing and allow explicit retry", async ({ page }) => {
  let fail = true;
  await page.route("**/api/deployment/start", route => route.fulfill({ json: fail
    ? { phase: "error", backendHealthy: false, message: "Queue unavailable" }
    : { backendHealthy: true } }));
  await page.goto("/landing.html");
  await page.getByRole("link", { name: /立即试用 Explorer/ }).click();
  await selectAndStart(page);
  await expect(page.locator("#launch-message")).toContainText("Queue unavailable");
  await expect(page).toHaveURL(/\/landing.html$/);
  fail = false;
  await selectAndStart(page);
  await expect(page).toHaveURL(/\/try\?model=/);
});

test("cancel waiting never navigates when an in-flight health request completes", async ({ page }) => {
  await page.clock.install();
  await page.route("**/api/deployment/start", route => route.fulfill({ status: 202,
    json: { phase: "waiting", backendHealthy: false } }));
  await page.route("**/api/deployment", route => route.fulfill({ json: { backendHealthy: true } }));
  await page.goto("/landing.html");
  await page.getByRole("link", { name: /立即试用 Explorer/ }).click();
  await selectAndStart(page);
  await expect(page.locator("#launch-status")).toBeVisible();
  await page.getByRole("button", { name: "取消等待" }).click();
  await page.clock.fastForward(10_000);
  await expect(page).toHaveURL(/\/landing.html$/);
  await expect(page.locator("#launch-message")).toContainText("不会跳转页面");
});

test("landing works at mobile widths and anchors connect to real sections", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/landing.html");
  await page.getByRole("link", { name: /了解技术架构/ }).click();
  await expect(page).toHaveURL(/#architecture$/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await expect(page.locator("#capabilities article")).toHaveCount(6);
});

test("application paths keep direct and reverse-proxy mounts", () => {
  expect(applicationRoot("/")).toBe("/");
  expect(applicationRoot("/try")).toBe("/");
  expect(applicationRoot("/interpretability/")).toBe("/interpretability/");
  expect(applicationRoot("/interpretability/try")).toBe("/interpretability/");
  expect(applicationRoot("/interpretability/explorer")).toBe("/interpretability/");
  expect(applicationRoot("/v1/proxy/8082/dataset-test")).toBe("/v1/proxy/8082/");
});

test("production-shaped root and proxy prefix reach the existing Explorer", async ({ page }) => {
  const base = process.env.LANDING_PRODUCTION_URL;
  test.skip(!base, "Set LANDING_PRODUCTION_URL to the static production preview");
  const mutations: string[] = [];
  page.on("request", request => { if (request.method() === "POST") mutations.push(request.url()); });
  await page.route("**/interpretability/api/deployment/start", route => route.fulfill({ json: { backendHealthy: true } }));
  await page.goto(`${base}/interpretability/`);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("看见模型内部");
  await page.getByRole("link", { name: /立即试用 Explorer/ }).click();
  await selectAndStart(page);
  await expect(page).toHaveURL(/\/interpretability\/try\?model=/);
  await expect(page.getByLabel("Analysis prompt")).toBeVisible();
  await page.goto(`${base}/interpretability/explorer`);
  await page.getByRole("button", { name: "Return to SafeLens home" }).click();
  await expect(page).toHaveURL(/\/interpretability\/try$/);
  await expect(page.getByLabel("Analysis prompt")).toBeVisible();
  await page.getByRole("link", { name: "SafeLens home" }).click();
  await expect(page).toHaveURL(/\/interpretability\/$/);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("看见模型内部");
  expect(mutations).toHaveLength(2);
  expect(mutations[0]).toContain("/interpretability/api/deployment/start");
});
