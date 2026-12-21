import { expect, test } from "@playwright/test";
import { resolve } from "node:path";

const fixture = resolve(process.cwd(), "e2e", ".cache", "cube_3f.blend");

test("guest orders with real Blender, mock Pix, and downloads the finished render", async ({ page }) => {
  const email = `guest+${Date.now()}@e2e.test`;
  await page.goto("/");
  await page.locator('input[type="file"]').setInputFiles(fixture);
  await page.getByLabel("Seu e-mail").fill(email);
  await page.getByRole("button", { name: "Enviar e analisar" }).click();

  await expect(page).toHaveURL(/\/jobs\/[0-9a-f-]+/i, { timeout: 60_000 });
  const jobUrl = page.url();
  await expect(page.getByRole("heading", { name: "Prévias e orçamento" })).toBeVisible({
    timeout: 120_000,
  });
  await expect(page.getByRole("region", { name: "Resumo do orçamento" })).toContainText("R$");

  await page.getByRole("button", { name: "Aprovar e pagar com Pix" }).click();
  await expect(page.getByRole("heading", { name: "Pague com Pix" })).toBeVisible();
  const devControls = page.getByRole("complementary", { name: "Controles de desenvolvimento" });
  await devControls.getByRole("button", { name: "Simular aprovação" }).click();

  await expect(page.getByRole("heading", { name: "Concluído" })).toBeVisible({ timeout: 120_000 });
  const download = page
    .getByRole("region", { name: "Download dos quadros" })
    .getByRole("link", { name: "Baixar quadros (.zip)" });
  await expect(download).toBeVisible();
  await expect(download).toHaveAttribute("href", /\/storage\/local\//);

  await page.reload();
  await expect(page).toHaveURL(jobUrl.replace(/#.*$/, ""));
  await expect(page.getByRole("heading", { name: "Concluído" })).toBeVisible({ timeout: 30_000 });
});
