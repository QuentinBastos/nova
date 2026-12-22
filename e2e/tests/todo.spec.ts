import { expect, test } from "@playwright/test";
import { addTodo, toast, unique } from "./aide";

test.beforeEach(async ({ page }) => {
  await page.goto("/?view=todo");
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toBeVisible();
});

test("une date dans le texte devient un rappel et sort du titre", async ({
  page,
}) => {
  const title = unique("Payer EDF");
  await addTodo(page, `${title} demain 9h`);
  // Avant 5 h, « demain » compte depuis la nuit pas encore dormie : c'est alors « aujourd'hui ».
  await expect(
    toast(page, /Rappel posé : (demain|aujourd'hui) 09h00/),
  ).toBeVisible();
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toBeVisible();
});

test("une répétition avec son jour (« chaque mois le 5 à 10h »)", async ({
  page,
}) => {
  const title = unique("Loyer");
  await addTodo(page, `${title} chaque mois le 5 à 10h`);
  await expect(toast(page, /5 .* 10h00, puis chaque mois/)).toBeVisible();
  const row = page
    .getByRole("listitem")
    .filter({ has: page.getByRole("checkbox", { name: title, exact: true }) });
  await expect(row).toContainText("chaque mois");
});

test("cocher puis Annuler", async ({ page }) => {
  const title = unique("À cocher");
  await addTodo(page, title);
  const box = page.getByRole("checkbox", { name: title, exact: true });
  await box.click();
  await expect(box).toHaveAttribute("aria-checked", "true");
  await toast(page, /./)
    .getByRole("button", { name: "Annuler" })
    .first()
    .click();
  await expect(box).toHaveAttribute("aria-checked", "false");
});

test("un double-clic sur la corbeille ne supprime qu’une tâche", async ({
  page,
}) => {
  const a = unique("Première");
  const b = unique("Seconde");
  await addTodo(page, a);
  await addTodo(page, b);
  await page
    .getByRole("button", { name: `Supprimer ${a}`, exact: true })
    .dblclick({ force: true });
  await expect(
    page.getByRole("checkbox", { name: a, exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("checkbox", { name: b, exact: true }),
  ).toBeVisible();
  await expect(toast(page, "Tâche supprimée")).toHaveCount(1);
});

test("renommer une tâche, puis Échap la replie", async ({ page }) => {
  const title = unique("À renommer");
  const renamed = unique("Renommée");
  await addTodo(page, title);
  await page.getByRole("button", { name: title, exact: true }).click();
  const field = page.getByRole("textbox", { name: "Titre de la tâche" });
  await field.fill(renamed);
  await field.press("Enter");
  await expect(
    page.getByRole("checkbox", { name: renamed, exact: true }),
  ).toBeVisible();
  await page.getByRole("textbox", { name: "Notes" }).press("Escape");
  await expect(
    page.getByRole("textbox", { name: "Titre de la tâche" }),
  ).toHaveCount(0);
});

test("la liste tient après un rechargement", async ({ page }) => {
  const title = unique("Persistante");
  await addTodo(page, title);
  await page.reload();
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toBeVisible();
});

test("en-tête de la Todo : jamais « 0 aujourd’hui »", async ({ page }) => {
  await page.goto("/?view=todo");
  const header = page
    .getByRole("heading", { name: "Todo", level: 1 })
    .locator("..");
  await expect(header).toContainText(
    /Rien pour aujourd'hui|[1-9]\d* aujourd'hui/,
  );
  await expect(header).not.toContainText(/(^|\D)0 aujourd'hui/);
});
