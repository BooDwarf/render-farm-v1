import { expect, test } from "@playwright/test";
import { extractRecoveryLink, latestEmailFor } from "./helpers/devEmails.js";
import { seedJobToAwaitingPayment, uniqueEmail } from "./helpers/api.js";

test("recovery email restores an active guest job and its code is single-use", async ({
  browser,
  page,
  request,
}) => {
  const email = uniqueEmail("recovery");
  const seeded = await seedJobToAwaitingPayment(request, email);

  await page.goto("/");
  await page.getByRole("button", { name: "Retomar pedido" }).click();
  const dialog = page.getByRole("dialog", { name: "Retomar pedido" });
  await dialog.getByLabel("E-mail usado no envio").fill(email);
  await dialog.getByRole("button", { name: "Enviar link de acesso" }).click();
  await expect(dialog).toContainText("Se houver pedidos ativos");

  const message = await latestEmailFor(request, email, "link de acesso");
  const recoveryLink = extractRecoveryLink(message);
  await page.goto(recoveryLink);
  await expect(page).toHaveURL(new RegExp(`/jobs/${seeded.jobId}$`), { timeout: 30_000 });
  await expect(page.getByRole("heading", { name: "Prévias e orçamento" })).toBeVisible();

  const freshContext = await browser.newContext();
  const freshPage = await freshContext.newPage();
  await freshPage.goto(recoveryLink);
  await expect(freshPage.getByRole("heading", { name: "Link expirado ou já utilizado" })).toBeVisible({
    timeout: 30_000,
  });
  await expect(freshPage.getByText(/inválido, expirou ou já foi utilizado/i)).toBeVisible();
  await freshContext.close();
});
