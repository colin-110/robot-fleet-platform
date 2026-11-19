import fs from "node:fs";
import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { DEMO, SESSION_FILE } from "./global-setup.js";

// The API is on the dashboard's own origin locally, and on another host when
// the dashboard is served elsewhere (Vercel), so it can be set separately.
const API_URL = process.env.E2E_API_URL || process.env.E2E_BASE_URL || "https://localhost";
// Against a shared deployment, skip the test that sends a robot a command.
const READ_ONLY = Boolean(process.env.E2E_READ_ONLY);

const cards = (page) => page.locator(".robotCard");
const roster = (page) => page.getByRole("heading", { name: "Fleet Roster" });

/** Opens the console with the session global-setup.js signed in. */
async function openConsole(page) {
  const session = JSON.parse(fs.readFileSync(SESSION_FILE, "utf8"));
  await page.addInitScript((saved) => {
    sessionStorage.setItem("fleet.session", JSON.stringify(saved));
  }, session);
  await page.goto("/");
  await expect(roster(page)).toBeVisible();
  await expect(cards(page).first()).toBeVisible();
}

async function openPage(page, name) {
  // On a phone the navigation sits behind a menu button.
  const menu = page.getByRole("button", { name: "Open navigation" });
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("navigation", { name: "Primary" }).getByRole("button", { name }).click();
}

async function seriousViolations(page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa"])
    // Map tiles are third-party images drawn by Leaflet.
    .exclude(".leaflet-container")
    .analyze();
  return results.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).join(", ")})`);
}

test.describe("sign-in", () => {
  test("the demo account signs in from the login screen and stays signed in after a reload", async ({ page }) => {
    await page.goto("/");
    const form = page.getByRole("form", { name: "Sign in" });
    await expect(form.getByLabel("Username")).toHaveValue(DEMO.username);
    await expect(form.getByLabel("Password")).toHaveValue(DEMO.password);
    await form.getByRole("button", { name: "Sign in" }).click();
    await expect(roster(page)).toBeVisible();

    await page.reload();
    await expect(roster(page)).toBeVisible();
    await expect(page.getByRole("form", { name: "Sign in" })).toHaveCount(0);
  });

  test("a wrong password is refused and the console stays hidden", async ({ page }) => {
    await page.goto("/");
    const form = page.getByRole("form", { name: "Sign in" });
    await form.getByLabel("Password").fill("not-the-password");
    await form.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(roster(page)).toHaveCount(0);
  });

  test("the API refuses fleet data without signing in", async ({ request }) => {
    const response = await request.get(`${API_URL}/api/v1/robots/status`);
    expect(response.status()).toBe(401);
  });
});

test.describe("fleet console", () => {
  test("shows the fleet and keeps it live over the WebSocket", async ({ page }) => {
    const socket = page.waitForEvent("websocket", (ws) => ws.url().includes("/ws"));
    await openConsole(page);
    const ws = await socket;
    // Frames keep arriving while the robots report: the console is live.
    await ws.waitForEvent("framereceived", { timeout: 30_000 });
    expect(await cards(page).count()).toBeGreaterThan(0);
  });

  test("searching a robot's id shows only that robot", async ({ page }) => {
    await openConsole(page);
    const id = (await cards(page).first().locator(".robotCard__id").textContent()).trim();
    await page.getByLabel("Search robots by id, mission, or status").fill(id);
    await expect(cards(page)).toHaveCount(1);
    await expect(cards(page).first().locator(".robotCard__id")).toHaveText(id);
  });

  test("an operator can send a robot a command", async ({ page }) => {
    test.skip(READ_ONLY, "Read-only run against a shared deployment");
    await openConsole(page);
    const sent = page.waitForResponse(
      (r) => r.url().includes("/api/v1/commands/") && r.request().method() === "POST",
    );
    await cards(page).first().getByRole("button", { name: /return to base/i }).click();
    expect((await sent).ok()).toBe(true);
  });

  test("every page of the console renders", async ({ page }) => {
    await openConsole(page);

    await openPage(page, "Fleet Analytics");
    await expect(roster(page)).toHaveCount(0);

    await openPage(page, "Telemetry");
    await expect(page.locator(".leaflet-container")).toBeVisible();

    await openPage(page, "Event Log");
    await expect(page.locator(".logPage")).toBeVisible();

    await openPage(page, "System Health");
    await expect(page.getByRole("list", { name: "Status counts" })).toBeVisible();
  });
});

test.describe("accessibility (WCAG 2 AA)", () => {
  test("the login screen has no serious issues", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("form", { name: "Sign in" })).toBeVisible();
    expect(await seriousViolations(page)).toEqual([]);
  });

  test("the fleet console has no serious issues, in either theme", async ({ page }) => {
    await openConsole(page);
    expect(await seriousViolations(page)).toEqual([]);

    await page.getByRole("button", { name: /Switch to (light|dark) theme/ }).click();
    expect(await seriousViolations(page)).toEqual([]);
  });
});
