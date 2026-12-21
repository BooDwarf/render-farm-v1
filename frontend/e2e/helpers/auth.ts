import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { extractOtp, latestEmailFor } from "./devEmails.js";

export async function loginWithOtp(
  page: Page,
  request: APIRequestContext,
  email: string,
): Promise<void> {
  await page.getByRole("button", { name: "Entrar", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Entrar ou criar conta" });
  await dialog.getByLabel("Seu e-mail").fill(email);
  await dialog.getByRole("button", { name: "Enviar código" }).click();
  await expect(page.getByRole("dialog", { name: "Entrar ou criar conta" })).toContainText(
    "Confirme o código de 6 dígitos",
  );
  const message = await latestEmailFor(request, email, "código de acesso");
  await dialog.getByLabel("Código de 6 dígitos").fill(extractOtp(message));
  await dialog.getByRole("button", { name: "Confirmar e entrar" }).click();
  await expect(dialog).toBeHidden();
  await expect
    .poll(async () => (await page.context().cookies()).some((cookie) => cookie.name === "rf_session"))
    .toBe(true);
}
