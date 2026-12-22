import { expect, test } from "@playwright/test";
import { addTodo, unique } from "./aide";

test("l’agenda montre chaque fois d’une tâche répétée, et une ligne rouvre la liste", async ({
  page,
}) => {
  await page.goto("/?view=todo");
  const title = unique("Sport agenda");
  // Le jour de la semaine de demain : toujours deux fois en quatorze jours. Un jour fixe n'y passe qu'une fois quand
  // c'est aujourd'hui et que l'heure est passée (« tous les lundis 18h », un lundi soir).
  const jour = new Date(Date.now() + 24 * 3600_000).toLocaleDateString(
    "fr-FR",
    {
      weekday: "long",
      timeZone: "Europe/Paris",
    },
  );
  await addTodo(page, `${title} tous les ${jour}s 18h`);
  await page.getByRole("radio", { name: "Agenda" }).click();
  const rows = page.getByRole("button", { name: new RegExp(title) });
  await expect(rows.first()).toBeVisible();
  expect(await rows.count()).toBeGreaterThanOrEqual(2);
  await expect(rows.first()).toContainText("18h00");
  await rows.first().click();
  await expect(page.getByRole("radio", { name: "Liste" })).toHaveAttribute(
    "aria-checked",
    "true",
  );
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toBeVisible();
});
