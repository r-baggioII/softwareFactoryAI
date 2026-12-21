import { expect, test } from "@playwright/test";

const PASSWORD = process.env.SFAI_KEYCLOAK_DEMO_PASSWORD;
// The M3 demo's Work Item: two Developer runs, QA failed then passed, PR ready (ADR 18).
const DEMO_ITEM = process.env.DEMO_ITEM ?? "41735c9e-5e15-48b9-9d86-e05cc77a6a25";
const SHOTS = process.env.SHOTS ?? "/tmp/e2e-shots";

async function signIn(page, user) {
  await page.goto("/workitems");
  await page.getByRole("button", { name: "Entrar" }).click();
  await expect(page).toHaveURL(/localhost:18180\/realms\/sfai/);
  await page.locator("#username").fill(user);
  await page.locator("#password").fill(PASSWORD);
  await page.locator("#kc-login").click();
  await expect(page.getByRole("heading", { name: "Mis pedidos" })).toBeVisible();
}

test.beforeAll(() => {
  if (!PASSWORD) throw new Error("set SFAI_KEYCLOAK_DEMO_PASSWORD");
});

test("a client signs in, follows a Work Item and starts a request", async ({ page }) => {
  await signIn(page, "cliente");
  await expect(page.locator("tbody tr").first()).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/1-workitems.png`, fullPage: true });

  await page.goto(`/workitems/${DEMO_ITEM}`);
  await expect(page.getByRole("heading", { name: "Buscar tableros por nombre en la lista" })).toBeVisible();
  await expect(page.getByText("Listo para revisión", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("QA encontró problemas")).toBeVisible(); // the timeline, live
  await expect(page.getByText("QA aprobó")).toBeVisible();
  await expect(page.getByRole("link", { name: "Ver el pull request" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Traza" })).toHaveCount(0); // factory only
  await expect(page.getByRole("link", { name: "Bandeja" })).toHaveCount(0);
  await page.screenshot({ path: `${SHOTS}/2-workitem.png`, fullPage: true });

  await page.getByRole("link", { name: "Nuevo pedido" }).first().click();
  await page.getByRole("button", { name: "Empezar" }).click(); // no model call yet
  await expect(page.getByText("Contame qué te gustaría cambiar")).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/3-intake.png`, fullPage: true });
});

test("a factory developer sees the inbox and the trace", async ({ page }) => {
  await signIn(page, "dev");
  await page.getByRole("link", { name: "Bandeja" }).click();
  await expect(page.locator(`a[href="/workitems/${DEMO_ITEM}"]`)).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/4-inbox.png`, fullPage: true });
  await page.goto(`/workitems/${DEMO_ITEM}`);
  await expect(page.getByRole("link", { name: "Traza" })).toBeVisible();
});
