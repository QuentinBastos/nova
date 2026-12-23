import { expect, test } from "@playwright/test";
import { addTodo, isoDay, parisAt, unique } from "./aide";

// Le soir, la vue Aujourd'hui montre aussi ce qui attend demain ; l'après-midi, non.
test("bloc « Demain » le soir seulement", async ({ page }) => {
  const title = unique("Rendre le rapport");
  // Aujourd'hui à Paris, même quand la CI (UTC) est encore la veille. L'horloge est figée dès l'ajout : avant 5 h,
  // « demain » se compte depuis la nuit pas encore dormie (when.ts), et la tâche tombait le jour même.
  const at = (h: number) => parisAt(h, 30);
  await page.clock.setFixedTime(at(15));
  await page.goto("/?view=todo");
  await addTodo(page, `${title} demain 10h`);

  await page.goto("/?view=today");
  await expect(
    page.getByRole("heading", { name: "Aujourd'hui", level: 1 }),
  ).toBeVisible();
  await expect(page.getByRole("region", { name: "Demain" })).toHaveCount(0);

  await page.clock.setFixedTime(at(19));
  await page.goto("/?view=today");
  const demain = page.getByRole("region", { name: "Demain" });
  await expect(demain).toBeVisible();
  await expect(demain.getByText(title)).toBeVisible();
  // L'heure du rappel est dans sa colonne, devant le titre.
  await expect(
    demain.getByRole("button", { name: new RegExp(`^10\\sh\\s*${title}`) }),
  ).toBeVisible();
});

test("vendredi soir, rien le week-end : le bloc montre lundi", async ({
  page,
}) => {
  // Un vendredi dans plus d'une semaine : aucune tâche des autres tests ne tombe ce week-end-là.
  let days = 8;
  while (new Date(`${isoDay(days)}T12:00:00Z`).getUTCDay() !== 5) days++;
  const title = unique("Préparer la réunion");
  await page.clock.setFixedTime(parisAt(15, 30, days));
  await page.goto("/?view=todo");
  await addTodo(page, `${title} lundi 10h`);

  await page.clock.setFixedTime(parisAt(19, 30, days));
  await page.goto("/?view=today");
  const lundi = page.getByRole("region", { name: "Lundi" });
  await expect(lundi).toBeVisible();
  await expect(lundi.getByText(title)).toBeVisible();
  await expect(page.getByRole("region", { name: "Demain" })).toHaveCount(0);
});
