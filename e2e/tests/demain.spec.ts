import { expect, test } from "@playwright/test";
import { addTodo, unique } from "./aide";

// Le soir, la vue Aujourd'hui montre aussi ce qui attend demain ; l'après-midi, non.
test("bloc « Demain » le soir seulement", async ({ page }) => {
  const title = unique("Rendre le rapport");
  await page.goto("/?view=todo");
  await addTodo(page, `${title} demain 10h`);
  const now = new Date();
  const at = (h: number) =>
    new Date(now.getFullYear(), now.getMonth(), now.getDate(), h, 30);

  await page.clock.setFixedTime(at(15));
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
