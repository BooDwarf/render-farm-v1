import { expect, test } from "@playwright/test";
import { loginWithOtp } from "./helpers/auth.js";
import { uniqueEmail } from "./helpers/api.js";

test("passwordless account creates and approves a Pix credit top-up", async ({ page, request }) => {
  const email = uniqueEmail("credits");
  await page.goto("/");
  await loginWithOtp(page, request, email);

  await page.goto("/conta/creditos");
  await expect(page.getByRole("heading", { name: "Créditos" })).toBeVisible();
  const balance = page.getByRole("region", { name: "Saldo de créditos" });
  await expect(balance).toContainText("R$ 0,00");

  await page.getByRole("button", { name: "R$ 20,00" }).click();
  await page.getByRole("button", { name: "Gerar Pix de recarga" }).click();
  await expect(page.getByRole("heading", { name: "Pague o Pix de R$ 20,00" })).toBeVisible();
  await page
    .getByRole("complementary", { name: "Controles de desenvolvimento" })
    .getByRole("button", { name: "Simular aprovação" })
    .click();

  await expect(balance).toContainText("R$ 20,00");
  const desktopLedger = page.locator(".history-desktop");
  await expect(desktopLedger).toBeVisible();
  await expect(desktopLedger.getByText("Recarga Pix")).toBeVisible();
  await expect(desktopLedger.getByText(/R\$\s*20,00/).first()).toBeVisible();
});
