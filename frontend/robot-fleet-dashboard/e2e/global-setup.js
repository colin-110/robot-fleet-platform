import fs from "node:fs";
import path from "node:path";
import { request } from "@playwright/test";

// Signs in once for the whole run through the API, and saves the session for
// the tests to start from. The API allows 10 sign-ins a minute per client, so
// signing in through the form in every test would trip its own rate limit.
export const SESSION_FILE = path.join(import.meta.dirname, ".auth", "session.json");
export const DEMO = { username: "demo", password: "fleetops-demo" };

export default async function globalSetup(config) {
  const apiUrl = process.env.E2E_API_URL || config.projects[0].use.baseURL;
  const context = await request.newContext({ ignoreHTTPSErrors: true });
  let response;
  for (let attempt = 0; attempt < 8; attempt += 1) {
    response = await context.post(`${apiUrl}/api/v1/auth/login`, { data: DEMO });
    // A run started right after another can find the minute's sign-ins used up.
    if (response.status() !== 429) break;
    await new Promise((resolve) => setTimeout(resolve, 10_000));
  }
  if (!response.ok()) throw new Error(`Demo sign-in failed: HTTP ${response.status()}`);
  const body = await response.json();
  fs.mkdirSync(path.dirname(SESSION_FILE), { recursive: true });
  // The shape the dashboard keeps in sessionStorage (src/utils/auth.js).
  fs.writeFileSync(
    SESSION_FILE,
    JSON.stringify({
      token: body.access_token,
      username: body.username,
      role: body.role,
      expiresAt: body.expires_at,
    }),
  );
  await context.dispose();
}
