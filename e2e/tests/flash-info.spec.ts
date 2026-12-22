import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

// Flash info parlé : le Nova jetable n'a pas la voix de Nova (Kokoro), le bulletin et son audio sont simulés dans le
// navigateur (un court silence). La notification ouvre le lecteur ; « Écouter le flash info » d'Aujourd'hui en
// prépare un nouveau quand le dernier est trop vieux.

const AUDIO = path.join(__dirname, "..", "fixtures", "silence.wav");
const FLASH = {
  id: "20261222-0700",
  at: "2026-12-22T07:00",
  made_at: 0,
  parts: [
    "Bonjour. Nous sommes le mardi 22 décembre, il est 7 heures. Voici ton flash info.",
    "Les titres de l’actualité.",
    "Premier titre du jour.",
  ],
  contains: "1 titre de l’actualité",
  seconds: 3,
  audio: "20261222-0700.wav",
};

async function flashSimule(page: Page) {
  const made: string[] = [];
  await page.route("**/backend/api/flash", (route) => {
    if (route.request().method() === "POST") {
      made.push("nouveau");
      return route.fulfill({ json: { started: true, voice: "kokoro" } });
    }
    // Préparé en tâche de fond : le nouveau bulletin paraît dans l'état après la demande.
    const flash = made.length
      ? { ...FLASH, made_at: Date.now() / 1000 }
      : FLASH;
    return route.fulfill({
      json: { voice: true, flash, building: false, error: "" },
    });
  });
  await page.route("**/backend/api/flash/20261222-0700", (route) =>
    route.fulfill({ json: FLASH }),
  );
  await page.route("**/backend/api/flash/20261222-0700/audio", (route) =>
    route.fulfill({ path: AUDIO, contentType: "audio/wav" }),
  );
  return made;
}

test("la notification ouvre le flash info, son texte se lit", async ({
  page,
}) => {
  await flashSimule(page);
  await page.goto("/?flash=20261222-0700");
  const player = page.getByRole("region", { name: "Flash info" });
  await expect(player).toBeVisible();
  await expect(player).toContainText("7 h 00");
  await player.getByRole("button", { name: "Lire le texte" }).click();
  await expect(player).toContainText("Premier titre du jour.");
  // Lecture lancée à la main (un navigateur peut refuser la lecture automatique).
  const toggle = player.getByRole("button", { name: /^(Lecture|Pause)$/ });
  if ((await toggle.getAttribute("aria-label")) === "Lecture")
    await toggle.click();
  await expect(player.getByRole("button", { name: "Pause" })).toBeVisible();
  await player.getByRole("button", { name: "Fermer le flash info" }).click();
  await expect(player).toBeHidden();
});

test("« Écouter le flash info » prépare un bulletin frais", async ({
  page,
}) => {
  const made = await flashSimule(page);
  await page.goto("/?view=today");
  await page.getByRole("button", { name: /Écouter le flash info/ }).click();
  const player = page.getByRole("region", { name: "Flash info" });
  await expect(
    player.getByRole("button", { name: "Lire le texte" }),
  ).toBeVisible();
  expect(made).toEqual(["nouveau"]); // le dernier datait de 1970 : un nouveau, pas l'ancien
});
