import { expect, test } from "@playwright/test";
import { addTodo, unique } from "./aide";

test("Ta semaine compte une tâche cochée tout de suite", async ({ page }) => {
  await page.goto("/?view=todo");
  const title = unique("Faite cette semaine");
  await addTodo(page, title);
  await page.getByRole("checkbox", { name: title, exact: true }).click();
  await page.goto("/?view=today");
  const week = page.getByRole("region", { name: "Ta semaine" });
  await week.getByRole("button", { name: "Ta semaine" }).click();
  await expect(week).toContainText(/\d+ tâches? faites?, .* en 7 jours\./);
  await expect(week).toContainText(title);
});
