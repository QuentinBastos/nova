import { expect, test } from "@playwright/test";
import { addTodo, toast, unique } from "./aide";

// En dernier (le fichier passe après les autres) : la restauration remet la Todo à l'état de la sauvegarde.
test("sauvegarder, puis restaurer la Todo enlève la tâche ajoutée après", async ({
  page,
}) => {
  await page.goto("/?settings=maintenance");
  await page.getByRole("button", { name: "Sauvegarder maintenant" }).click();
  await expect(toast(page, /Sauvegarde du .* faite/)).toBeVisible();

  await page.goto("/?view=todo");
  const after = unique("Ajoutée après la sauvegarde");
  await addTodo(page, after);
  await expect(
    page.getByRole("checkbox", { name: after, exact: true }),
  ).toBeVisible();

  await page.goto("/?settings=maintenance");
  await page.getByRole("button", { name: /^Restaurer/ }).click();
  const saved = page.getByRole("list", { name: "Sauvegardes gardées" });
  await saved
    .getByRole("button", { name: /^Restaurer/ })
    .first()
    .click();
  const dialog = page
    .getByRole("dialog")
    .filter({ hasText: "Restaurer la sauvegarde du" });
  await dialog.getByText("Todo", { exact: true }).click();
  await dialog
    .getByRole("button", { name: /^Restaurer/ })
    .last()
    .click();
  await expect(toast(page, /Restauré depuis la sauvegarde du/)).toBeVisible();

  await page.goto("/?view=todo");
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toBeVisible();
  await expect(
    page.getByRole("checkbox", { name: after, exact: true }),
  ).toHaveCount(0);
});
