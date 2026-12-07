import { expect, test, type Page } from "@playwright/test";

async function signInAs(page: Page, label: string) {
  await page.goto("/login");
  await page.getByRole("button", { name: new RegExp(label) }).click();
}

test("customer asks for a refund -> admin approves -> customer sees confirmation", async ({ browser }) => {
  // Two isolated browser contexts: the customer and the support agent are signed in at the same time.
  const customer = await (await browser.newContext()).newPage();
  const admin = await (await browser.newContext()).newPage();

  // 1. Customer asks for a refund over the $50 auto-approval limit.
  await signInAs(customer, "Customer: Jordan Lee");
  await customer.waitForURL("/");
  await customer.getByRole("button", { name: "Open support chat" }).click();
  await customer.getByLabel("Message").fill("My watch from order #1050 arrived broken, I want a refund please");
  await customer.getByRole("button", { name: "Send" }).click();
  await expect(customer.getByTestId("chat-messages")).toContainText("submitted a refund request for $249.00");
  await expect(customer.getByTestId("chat-status")).toContainText("Waiting for a team member");

  // 2. The support agent sees it in the inbox and approves it.
  await signInAs(admin, "Support agent");
  await admin.waitForURL("/admin/inbox");
  const row = admin.getByTestId("inbox-row").filter({ hasText: "Jordan Lee" }).first();
  await expect(row).toContainText("Waiting approval", { timeout: 20_000 });
  await row.click();
  const card = admin.getByTestId("pending-action");
  await expect(card).toContainText("$249.00", { timeout: 20_000 });
  await expect(card).toContainText("eligible");
  await card.getByRole("button", { name: "Approve" }).click();
  await expect(admin.getByTestId("admin-transcript")).toContainText("approved your refund of $249.00");

  // 3. The customer's open chat picks up the confirmation without reloading.
  await expect(customer.getByTestId("chat-messages")).toContainText("approved your refund of $249.00", { timeout: 15_000 });
  await expect(customer.getByTestId("chat-status")).toHaveCount(0);
});

test("customer cannot open the admin dashboard", async ({ page }) => {
  await signInAs(page, "Customer: Alex Rivera");
  await page.waitForURL("/");
  await page.goto("/admin/inbox");
  await expect(page).toHaveURL(/\/login/);
});
