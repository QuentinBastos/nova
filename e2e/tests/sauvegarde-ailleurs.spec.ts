import { expect, test } from "@playwright/test";
import { existsSync, readdirSync } from "node:fs";
import path from "node:path";
import { toast } from "./aide";

// Copie des sauvegardes dans un autre dossier (« disque » du Nova jetable, refait à chaque lancement par
// serve-backend.sh : un dossier commun gardait la copie de la veille).
test("choisir un dossier de copie y recopie la dernière sauvegarde", async ({
  page,
}) => {
  const disque = path.join(
    process.env.E2E_DIR ?? path.resolve(__dirname, "..", ".data"),
    "disque",
  );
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
