import { expect, test } from "@playwright/test";
import { addTodo, parisAt, unique } from "./aide";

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
});
