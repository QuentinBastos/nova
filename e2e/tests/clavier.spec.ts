import { expect, test } from "@playwright/test";

// Clavier : une fenêtre modale garde le focus (Tab et Maj+Tab tournent dedans), Échap la ferme, ⌘K ouvre la recherche.

test("Réglages : Tab reste dans la fenêtre, Échap la ferme", async ({
  page,
}) => {
  await page.goto("/?settings=1");
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  for (let i = 0; i < 15; i++) {
    await page.keyboard.press(i % 4 === 3 ? "Shift+Tab" : "Tab");
    const inside = await dialog.evaluate((d) =>
      d.contains(document.activeElement),
    );
    expect(inside, `tabulation ${i + 1}`).toBe(true);
  }
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
});

test("⌘K ouvre la recherche, le champ prend le focus, Échap la ferme", async ({
  page,
}) => {
  await page.goto("/?view=today");
  await page.keyboard.press("Meta+k");
  await expect(page.getByRole("combobox")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("combobox")).toHaveCount(0);
});
