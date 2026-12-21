import { expect, test, type Page } from "@playwright/test";
import { loginWithOtp } from "./helpers/auth.js";
import { uniqueEmail } from "./helpers/api.js";

async function expectNoHorizontalOverflow(page: Page) {
  const overflow = await page.evaluate(() => ({
    body: document.body.scrollWidth - document.body.clientWidth,
    document: document.documentElement.scrollWidth - document.documentElement.clientWidth,
  }));
  expect(overflow.body).toBeLessThanOrEqual(1);
  expect(overflow.document).toBeLessThanOrEqual(1);
}

test("390x844 home, authentication, and mobile credit ledger remain usable", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Seu \.blend renderizado/ })).toBeVisible();
  const mobileHowTo = page.locator("details.howto-mobile");
  await expect(mobileHowTo).toBeVisible();
  await expect(mobileHowTo).not.toHaveAttribute("open", "");
  await mobileHowTo.getByText("Como funciona", { exact: true }).click();
  await expect(mobileHowTo).toHaveAttribute("open", "");
  await expectNoHorizontalOverflow(page);

  const email = uniqueEmail("mobile");
  await loginWithOtp(page, request, email);
  await page.goto("/conta/creditos");
  await expect(page.getByRole("heading", { name: "Créditos" })).toBeVisible();
  await page.getByRole("button", { name: "R$ 20,00" }).click();
  await page.getByRole("button", { name: "Gerar Pix de recarga" }).click();
  await page
    .getByRole("complementary", { name: "Controles de desenvolvimento" })
    .getByRole("button", { name: "Simular aprovação" })
    .click();

  const mobileLedger = page.locator(".history-mobile");
  await expect(mobileLedger).toBeVisible();
  await expect(page.locator(".history-desktop")).toBeHidden();
  await expect(mobileLedger.getByText("Recarga Pix")).toBeVisible();
  await expect(mobileLedger.getByText(/R\$\s*20,00/).first()).toBeVisible();
  await expectNoHorizontalOverflow(page);
});
