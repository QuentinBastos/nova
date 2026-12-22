import { expect, test } from "@playwright/test";
import { addTodo, unique } from "./aide";

test("Ta semaine compte une tâche cochée tout de suite", async ({ page }) => {
  await page.goto("/?view=todo");
  const title = unique("Faite cette semaine");
  await addTodo(page, title);
  await page.getByRole("checkbox", { name: title, exact: true }).click();
  await page.goto("/?view=today");
  const week = page.getByRole("region", { name: "Ta semaine" });
  await expect(week).toContainText(
    /Ces 7 derniers jours : \d+ tâches? faites?/,
  );
  await expect(week).toContainText(title);
});
