import { expect, test, type Page } from "@playwright/test";

// Réglages > Notifications : « En semaine seulement » sous l'heure du résumé du matin (rien le samedi ni le
// dimanche), enregistré sur la machine maison. Le Nova jetable n'a pas la voix de Nova : la ligne du flash info
// n'y paraît pas, le backend la teste (test_flash_info.py).
async function openNotifications(page: Page) {
  await page.goto("/?settings=1");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /^Notifications/ })
    .click();
  return page.getByRole("switch", {
    name: "Résumé du matin en semaine seulement",
  });
}

test("résumé du matin « En semaine seulement » : coché, gardé, décoché", async ({
  page,
}) => {
  const weekdays = await openNotifications(page);
  await expect(weekdays).toHaveAttribute("aria-checked", "false");
  await weekdays.click();
  await expect(weekdays).toHaveAttribute("aria-checked", "true");

  const again = await openNotifications(page);
  await expect(again).toHaveAttribute("aria-checked", "true");
  await again.click();
  await expect(again).toHaveAttribute("aria-checked", "false");
  // L'interrupteur bouge avant la fin de l'enregistrement : la machine maison est relue jusqu'à ce qu'il y soit.
  await expect
    .poll(
      async () =>
        (await (await page.request.get("/backend/api/notify/settings")).json())
          .morning_weekdays,
    )
    .toBe(false);
});

test("interrupteur à l'ordinateur : la taille de macOS (42 × 24)", async ({
  page,
}) => {
  const weekdays = await openNotifications(page);
  const box = await weekdays.boundingBox();
  expect(box && [Math.round(box.width), Math.round(box.height)]).toEqual([
    42, 24,
  ]);
});
