import { expect, test, type Page } from "@playwright/test";

const CONTENT_PAGES = [
  ["/como-funciona", "Como funciona"],
  ["/precos", "Preços"],
  ["/duvidas", "Dúvidas frequentes"],
  ["/sobre", "Sobre o projeto"],
  ["/termos", "Termos de uso"],
  ["/privacidade", "Privacidade"],
  ["/endereco-que-nao-existe", "Página não encontrada"],
] as const;

/** Collects what a visitor would never see but a developer should: script and network errors. */
function watchForErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    // A signed-out visitor makes /auth/me answer 401, and the browser logs that as an error.
    if (message.type() === "error" && !message.text().includes("401")) errors.push(message.text());
  });
  return errors;
}

async function expectNoHorizontalScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
}

test("a visitor orders a sample scene, pays with the simulated Pix and gets the frames", async ({
  page,
}) => {
  const errors = watchForErrors(page);
  await page.goto("/");
  await expectNoHorizontalScroll(page);
  await page.getByRole("button", { name: "Usar a cena Giroscópio" }).click();

  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+$/);
  await expect(page.getByRole("heading", { name: "Diagnóstico" })).toBeVisible();
  await page.getByRole("button", { name: "Gerar prévias" }).click();

  await expect(page.getByRole("heading", { name: "Prévias e orçamento" })).toBeVisible();
  await expect(page.getByRole("img", { name: /Prévia do quadro/ })).toHaveCount(3);
  await expectNoHorizontalScroll(page);
  await page.getByRole("button", { name: /^Aprovar e pagar/ }).filter({ visible: true }).click();

  await page.getByRole("button", { name: "Simular aprovação" }).click();
  await expect(page.getByRole("heading", { name: "Concluído" })).toBeVisible({ timeout: 60_000 });
  await expectNoHorizontalScroll(page);

  await page.getByRole("button", { name: "Reproduzir" }).click();
  await expect(page.getByRole("button", { name: "Pausar" })).toBeVisible();

  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: /Baixar quadros/ }).filter({ visible: true }).click();
  expect((await download).suggestedFilename()).toMatch(/\.zip$/);
  expect(errors).toEqual([]);
});

test("a demo account pays with credits and sees the order and the ledger", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Entrar", exact: true }).click();
  await page.getByRole("button", { name: "Criar conta demo" }).click();
  await expect(page.getByRole("dialog")).toBeHidden();

  await page.getByRole("button", { name: "Usar a cena Vitrine de cerâmica" }).click();
  await page.getByRole("button", { name: "Gerar prévias" }).click();
  await page.getByRole("button", { name: /^Pagar com créditos/ }).filter({ visible: true }).click();
  await expect(page.getByRole("heading", { name: "Concluído" })).toBeVisible({ timeout: 60_000 });

  await page.goto("/conta/pedidos");
  await expect(
    page.getByText("vitrine-ceramica.blend").filter({ visible: true }).first(),
  ).toBeVisible();
  await page.goto("/conta/creditos");
  await expect(
    page.getByText("Créditos de demonstração").filter({ visible: true }).first(),
  ).toBeVisible();
  await expect(page.getByRole("region", { name: "Saldo de créditos" })).toContainText("R$ 45,10");

  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "Painel administrativo" })).toBeVisible();
  await expect(page.getByText("Somente leitura na demonstração")).toBeVisible();
  await expect(page.getByRole("button", { name: "Reconciliar" })).toHaveCount(0);
  await expectNoHorizontalScroll(page);
});

test("every page opens from its own address without errors", async ({ page }) => {
  const errors = watchForErrors(page);
  for (const [path, heading] of CONTENT_PAGES) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    await expectNoHorizontalScroll(page);
  }
  expect(errors).toEqual([]);
});

test("the price calculator reacts to the numbers and refuses invalid ones", async ({ page }) => {
  await page.goto("/precos");
  const result = page.getByRole("region", { name: "Valor simulado" });
  await page.getByLabel("Quadros da animação").fill("10");
  await page.getByLabel("Segundos por quadro").fill("5");
  await expect(result).toContainText("R$ 4,90");
  await page.getByLabel("Quadros da animação").fill("0");
  await expect(page.getByText(/Informe um número de 1 a/)).toBeVisible();
  await expect(result).toContainText("—");
});
