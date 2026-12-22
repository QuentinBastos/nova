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

test("Réglages au téléphone : chaque bouton se touche facilement (44 px)", async ({
  page,
}) => {
  for (const rubrique of [
    "Notifications",
    "Entretien et mises à jour",
    "IA locale",
  ]) {
    await page.goto("/?settings=1");
    await page
      .getByRole("dialog")
      .getByRole("button", { name: new RegExp(`^${rubrique}`) })
      .click();
    await page.waitForTimeout(500);
    const petits = await page.getByRole("dialog").evaluate((d) =>
      [...d.querySelectorAll("button, a[href]")]
        .filter((e) => {
          const r = e.getBoundingClientRect();
          return (
            r.width > 0 &&
            r.height > 0 &&
            !e.classList.contains("hit-44") &&
            Math.min(r.width, r.height) < 32
          );
        })
        .map((e) =>
          (e.getAttribute("aria-label") || (e as HTMLElement).innerText).trim(),
        ),
    );
    expect(petits, rubrique).toEqual([]);
  }
});

test("Sessions : le menu au même endroit que sur les autres pages", async ({
  page,
}) => {
  await page.goto("/?view=sessions");
  const menu = page.getByRole("button", { name: "Conversations et machines" });
  await expect(menu).toBeVisible();
  const relire = page.getByRole("button", { name: "Relire les sessions" });
  const [m, r] = [await menu.boundingBox(), await relire.boundingBox()];
  expect(m!.x).toBeGreaterThan(r!.x); // le menu tout à droite, comme Aujourd'hui, Todo, Musique
});
