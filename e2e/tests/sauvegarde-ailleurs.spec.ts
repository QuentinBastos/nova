import { expect, test } from "@playwright/test";
import { existsSync, readdirSync } from "node:fs";
import path from "node:path";
import { toast } from "./aide";

// Copie des sauvegardes dans un autre dossier (ici e2e/.data/disque, créé par serve-backend.sh).
test("choisir un dossier de copie y recopie la dernière sauvegarde", async ({
  page,
}) => {
  const disque = path.resolve(__dirname, "..", ".data", "disque");
  await page.goto("/?settings=maintenance");
  await page.getByRole("button", { name: "Sauvegarder maintenant" }).click();
  await expect(toast(page, /Sauvegarde du .* faite/)).toBeVisible();
  await page.getByRole("button", { name: /^Copie ailleurs/ }).click();
  const field = page.getByRole("textbox", {
    name: "Dossier de la copie des sauvegardes",
  });
  await field.fill("dossier/relatif");
  await page.getByRole("button", { name: "Enregistrer", exact: true }).click();
  await expect(toast(page, /Chemin complet attendu/)).toBeVisible();
  await field.fill(disque);
  await page.getByRole("button", { name: "Enregistrer", exact: true }).click();
  await expect(
    toast(page, /Dossier enregistré : la dernière sauvegarde y est copiée/),
  ).toBeVisible();
  await expect(page.getByText(/Dernière copie : /)).toBeVisible();
  const copies = readdirSync(path.join(disque, "Nova sauvegardes")).filter(
    (d) => !d.startsWith("."),
  );
  expect(copies.length).toBe(1);
  expect(
    existsSync(
      path.join(disque, "Nova sauvegardes", copies[0], "devices.json"),
    ),
  ).toBe(false);
});
