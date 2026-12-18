import { expect, type Page, test } from "@playwright/test";

/** Sign in with the dev login (enabled only on the throwaway test server). */
async function signIn(page: Page, email: string, name = email.split("@")[0]) {
  const r = await page.request.post("/auth/dev-login", { data: { email, name } });
  expect(r.ok()).toBeTruthy();
}

/** A state-changing API call with the CSRF token, as the app sends it. */
async function call(page: Page, method: "PUT" | "PATCH" | "POST", path: string, data: unknown) {
  const csrf = (await page.context().cookies()).find((c) => c.name === "us_csrf")?.value ?? "";
  const r = await page.request.fetch(path, { method, data, headers: { "X-CSRF-Token": decodeURIComponent(csrf) } });
  expect(r.ok(), `${method} ${path}: ${await r.text()}`).toBeTruthy();
  return r.json();
}

const ADMIN = "e2e-admin@unicommerce.com";

test("a member chats with Info Lookup and sees the reply and this month's budget", async ({ page }) => {
  await signIn(page, "e2e-member@unicommerce.com");
  await page.goto("/?skill=qna");
  await expect(page.getByRole("heading", { name: "New chat with Info Lookup" })).toBeVisible();
  await expect(page.getByText(/left this month/)).toBeVisible();
  await page.getByLabel("Message").fill("What is a sale order item?");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page).toHaveURL(/\/c\//);
  await expect(page.getByText("Needs info. Draft waiting for approval.")).toBeVisible();
  await expect(page.getByText(/Worked for/)).toBeVisible();
});

test("Connect Claude refuses a malformed token and accepts a login token", async ({ page }) => {
  await signIn(page, "e2e-claude@unicommerce.com");
  await page.goto("/connections");
  await page.getByLabel("Claude token").fill("not-a-claude-token-at-all");
  await page.getByRole("button", { name: "Connect Claude" }).click();
  await expect(page.getByText(/That is not a Claude login token/)).toBeVisible();
  await page.getByLabel("Claude token").fill("sk-ant-oat01-" + "e".repeat(36) + "E2E1");
  await page.getByRole("button", { name: "Connect Claude" }).click();
  await expect(page.getByText(/Connected with the token ending E2E1/)).toBeVisible();
  await expect(page.getByText(/It expires on/)).toBeVisible();
});

test("an admin builds, tests and publishes a tool", async ({ page }) => {
  await signIn(page, ADMIN, "E2E Admin");
  const me = await (await page.request.get("/api/me")).json();
  const tech = (await (await page.request.get("/api/admin/teams")).json()).find((t: { name: string }) => t.name === "Tech");
  await call(page, "PATCH", `/api/admin/users/${me.id}`, { teamId: tech.id });
  page.on("dialog", (d) => d.accept());

  await page.goto("/admin/tools");
  await page.getByRole("button", { name: "New tool" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Returns helper");
  await page.getByLabel("One-line description").fill("Explains why a return order was rejected");
  await page.getByRole("button", { name: "Create draft" }).click();
  await expect(page).toHaveURL(/\/admin\/tools\/returns-helper\/build/);
  await expect(page.getByText(/Write the instructions in returns-helper\/SKILL.md/)).toBeVisible();

  await page.getByRole("textbox", { name: "returns-helper/SKILL.md" }).fill(
    "# Returns helper\n\nExplain why a return order was rejected, citing the rule and the screen to check.\n");
  await page.getByRole("button", { name: "Save file" }).click();
  await expect(page.getByText("Saved returns-helper/SKILL.md.")).toBeVisible();
  await call(page, "PATCH", "/api/tools/returns-helper", { claudeMode: "user_login" });
  await call(page, "PUT", "/api/me/claude", { token: "sk-ant-oat01-" + "a".repeat(40) });
  await page.reload();
  await expect(page.getByText("Ready to publish.")).toBeVisible();

  await page.getByRole("button", { name: "Test in a private chat" }).click();
  await page.getByLabel("First message").fill("Why was RO-1 rejected?");
  await page.getByRole("button", { name: "Start test chat" }).click();
  await expect(page.getByText(/A private test of the draft of returns-helper/)).toBeVisible();
  await expect(page.getByText(/Worked for/)).toBeVisible();

  await page.getByRole("link", { name: "Open the builder" }).click();
  await page.getByRole("button", { name: "Publish version 1" }).click();
  await expect(page.getByText("Version 1 is live.", { exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: /1\s*Live/ })).toBeVisible();
});

test("connector requests refuse a plain http URL", async ({ page }) => {
  await signIn(page, ADMIN, "E2E Admin");
  await page.goto("/admin/connectors");
  await page.getByRole("button", { name: "Request a connector" }).click();
  await page.locator("#cr-name").fill("Example");
  await page.locator("#cr-id").fill("example");
  await page.locator("#cr-url").fill("http://mcp.example.com/mcp");
  await page.locator("#cr-purpose").fill("Testing the request checks");
  await page.getByRole("button", { name: "Send request" }).click();
  await expect(page.getByText(/must use an https:\/\/ URL/)).toBeVisible();
});
