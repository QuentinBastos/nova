import { expect, test } from "@playwright/test";
import { isoDay, unique } from "./aide";

test("une tâche à l’échéance passée est « en retard » dans Aujourd’hui", async ({
  page,
}) => {
  await page.goto("/?view=today");
  const title = unique("Échéance passée");
  const r = await page.request.post("/backend/api/todos", {
    data: { title, due: isoDay(-2) },
  });
  expect(r.ok()).toBeTruthy();
  await page.reload();
  const row = page.getByRole("listitem").filter({ hasText: title });
  await expect(row).toBeVisible();
  await expect(row).toContainText(/retard/i);
});
