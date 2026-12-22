import { expect, test } from "@playwright/test";
import { unique } from "./aide";

test("une page créée garde son titre et son texte après un rechargement", async ({
  page,
}) => {
  await page.goto("/?view=notes");
  const title = unique("Page de test");
  await page.getByRole("button", { name: "Nouvelle page" }).first().click();
  const field = page.getByRole("textbox", { name: "Titre de la page" });
  await field.fill(title);
  await field.press("Enter");
  const body = page.locator('main [contenteditable="true"]').first();
  await expect(body).toBeFocused(); // Entrée dans le titre passe au texte de la page
  await body.pressSequentially("Texte écrit pendant le test.");
  // Rechargée aussitôt (avant la pause qui déclenche l'enregistrement) : la dernière frappe doit partir quand même.
  await page.reload();
  await expect(
    page.getByRole("textbox", { name: "Titre de la page" }),
  ).toHaveValue(title);
  await expect(page.getByText("Texte écrit pendant le test.")).toBeVisible();
});
