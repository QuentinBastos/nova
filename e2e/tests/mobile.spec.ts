import { expect, test } from "@playwright/test";
import { addTodo, unique } from "./aide";

// Téléphone (412 × 915) : rien ne déborde en largeur, la barre d'onglets mène aux vues, une tâche s'ajoute.
for (const view of ["today", "todo", "notes", "chat"]) {
  test(`aucun débordement horizontal (${view})`, async ({ page }) => {
    await page.goto(`/?view=${view}`);
    await page.waitForLoadState("networkidle");
    const width = await page.evaluate(
      () => document.documentElement.scrollWidth,
    );
    expect(width).toBeLessThanOrEqual(412);
  });
}

test("ajouter une tâche au téléphone", async ({ page }) => {
  await page.goto("/?view=todo");
  const title = unique("Au téléphone");
  await addTodo(page, title);
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toBeVisible();
});

test("barre du bas symétrique : Chat au milieu, deux onglets de chaque côté", async ({
  page,
}) => {
  await page.goto("/?view=today");
  const nav = page.getByRole("navigation", { name: "Navigation" });
  const names = await nav
    .getByRole("button")
    .evaluateAll((els) =>
      els.map((e) =>
        (e.getAttribute("aria-label") || e.textContent || "").trim(),
      ),
    );
  expect(names).toHaveLength(5);
  expect(names[2]).toMatch(/^Chat/);
  // Toucher le bouton central ouvre le Chat ; une fois dans le Chat, il sert à parler à Nova.
  await nav.getByRole("button", { name: /^Chat/ }).click();
  await expect(
    nav.getByRole("button", { name: "Parler à Nova" }),
  ).toBeVisible();
});
