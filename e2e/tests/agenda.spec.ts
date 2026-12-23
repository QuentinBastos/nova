import { expect, test } from "@playwright/test";
import { addTodo, isoDay, toast, unique } from "./aide";

test("l’agenda montre chaque fois d’une tâche répétée, et une ligne ouvre la fiche", async ({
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
  await page.getByRole("button", { name: "Agenda", exact: true }).click();
  const rows = page.getByRole("button", { name: new RegExp(title) });
  await expect(rows.first()).toBeVisible();
  expect(await rows.count()).toBeGreaterThanOrEqual(2);
  await expect(rows.first()).toContainText(/18\sh/);
  await rows.first().click();
  // Sa fiche s'ouvre par-dessus l'agenda, qui reste là.
  const fiche = page.getByRole("dialog");
  await expect(
    fiche.getByRole("textbox", { name: "Titre de la tâche" }),
  ).toHaveValue(title);
  await page.keyboard.press("Escape");
  await expect(fiche).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Agenda", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  // Le champ d'ajout reste là aussi.
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toBeVisible();
});

test("l’agenda garde l’heure de la série quand une fois est reportée", async ({
  page,
}) => {
  await page.goto("/?view=todo");
  const title = unique("Série reportée");
  // Série de chaque jour à 18 h, dont la prochaine fois a été reportée à 19 h : les jours suivants restent à 18 h.
  const r = await page.request.post("/backend/api/todos", {
    data: {
      title,
      remind_at: `${isoDay(2)}T19:00`,
      recur: "jour",
      recur_anchor: `${isoDay(1)}T18:00`,
    },
  });
  expect(r.ok()).toBeTruthy();
  expect((await r.json()).series_start).toBe(`${isoDay(1)}T18:00`);
  await page.reload();
  await page.getByRole("button", { name: "Agenda", exact: true }).click();
  const rows = page.getByRole("button", { name: new RegExp(title) });
  await expect(rows.first()).toContainText(/19\sh/);
  expect(await rows.count()).toBeGreaterThanOrEqual(3);
  for (const i of [1, 2]) await expect(rows.nth(i)).toContainText(/18\sh/);
});

test("l’agenda montre les prochaines fois d’une tâche répétée en retard", async ({
  page,
}) => {
  await page.goto("/?view=todo");
  const title = unique("Poubelles");
  const r = await page.request.post("/backend/api/todos", {
    data: { title, remind_at: `${isoDay(1)}T09:00`, recur: "semaine" },
  });
  expect(r.ok()).toBeTruthy();
  // Sonnée avant-hier et jamais cochée : en retard, et elle sonnera de nouveau la semaine prochaine.
  const late = await page.request.patch(
    `/backend/api/todos/${(await r.json()).id}`,
    { data: { remind_at: `${isoDay(-2)}T09:00` } },
  );
  expect(late.ok()).toBeTruthy();
  await page.reload();
  await page.getByRole("button", { name: "Agenda", exact: true }).click();
  await expect(
    page
      .getByRole("region", { name: "En retard" })
      .getByRole("button", { name: new RegExp(title) }),
  ).toBeVisible();
  const rows = page.getByRole("button", { name: new RegExp(title) });
  expect(await rows.count()).toBeGreaterThanOrEqual(2);
});

test("ajoutée depuis l’agenda sans date : on dit où elle est", async ({
  page,
}) => {
  await page.goto("/?view=todo");
  await page.getByRole("button", { name: "Agenda", exact: true }).click();
  await addTodo(page, unique("Sans date"));
  await expect(toast(page, "Ajoutée à la liste, sans date")).toBeVisible();
});
