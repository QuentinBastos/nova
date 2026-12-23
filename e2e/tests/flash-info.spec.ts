import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

// Flash info parlé : le Nova jetable n'a pas la voix de Nova (Kokoro), le bulletin et son audio sont simulés dans le
// navigateur (un court silence). La notification ouvre le lecteur ; « Écouter le flash info » d'Aujourd'hui lit
// aussitôt celui du jour (préparé à l'heure réglée), en prépare un s'il n'y en a pas ; « Actualiser » en refait un.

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

/** Heure locale « 2026-12-22T07:00 » d'aujourd'hui, comme l'écrit Nova. */
function todayAt(hour: number): string {
  // Le jour à Paris, fuseau du navigateur des tests (timezoneId), pas celui de la machine qui les lance : la CI
  // tourne en UTC, et entre 23 h et minuit UTC ce n'est plus le même jour (CI rouge du 22/12 à 23 h UTC).
  const day = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Europe/Paris",
  }).format(new Date());
  return `${day}T${String(hour).padStart(2, "0")}:00`;
}

async function flashSimule(page: Page, at = FLASH.at) {
  const made: string[] = [];
  await page.route("**/backend/api/flash", (route) => {
    if (route.request().method() === "POST") {
      made.push("nouveau");
      return route.fulfill({ json: { started: true, voice: "kokoro" } });
    }
    // Préparé en tâche de fond : le nouveau bulletin paraît dans l'état après la demande.
    const flash = made.length
      ? { ...FLASH, at: todayAt(9), made_at: Date.now() / 1000 }
      : { ...FLASH, at };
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

test("« Écouter le flash info » lit tout de suite celui du jour, « Actualiser » en refait un", async ({
  page,
}) => {
  const made = await flashSimule(page, todayAt(7));
  await page.goto("/?view=today");
  await page.getByRole("button", { name: /Écouter le flash info/ }).click();
  const player = page.getByRole("region", { name: "Flash info" });
  await expect(player).toContainText("7 h 00");
  expect(made).toEqual([]); // préparé d'avance : rien à attendre
  await player.getByRole("button", { name: "Actualiser" }).click();
  await expect(player).toContainText("9 h 00");
  expect(made).toEqual(["nouveau"]);
});

test("pas de flash aujourd’hui : « Écouter le flash info » en prépare un", async ({
  page,
}) => {
  const made = await flashSimule(page, "2026-12-01T07:00");
  await page.goto("/?view=today");
  await page.getByRole("button", { name: /Écouter le flash info/ }).click();
  const player = page.getByRole("region", { name: "Flash info" });
  await expect(player).toContainText("9 h 00");
  expect(made).toEqual(["nouveau"]);
});

test("le lecteur suit d’une vue à l’autre sans couper le son, et revient dans Aujourd’hui", async ({
  page,
}) => {
  await flashSimule(page, todayAt(7));
  await page.goto("/?view=today");
  await page.getByRole("button", { name: /Écouter le flash info/ }).click();
  const player = page.getByRole("region", { name: "Flash info" });
  await expect(player).toContainText("Préparé à 7 h 00");
  // Il remplace le bouton, dans la carte : il ne couvre plus le titre de la vue.
  await expect(
    page.getByRole("button", { name: /Écouter le flash info/ }),
  ).toHaveCount(0);
  const titre = page.getByRole("heading", { level: 1 });
  const [p, h] = [(await player.boundingBox())!, (await titre.boundingBox())!];
  expect(p.y).toBeGreaterThan(h.y + h.height);
  const curseur = player.getByRole("slider");
  await curseur.fill("2");
  for (const vue of ["Todo", "Chat"]) {
    await page
      .getByRole("navigation")
      .getByRole("button", { name: vue })
      .click();
    await expect(player).toHaveCount(1);
    await expect(player.getByRole("slider")).toHaveCount(0);
    await expect(player).toContainText(/0:0[23] sur 0:0\d/);
  }
  await player.getByRole("button", { name: /^Flash info/ }).click();
  await expect(player).toBeFocused();
  await expect(titre).toHaveText("Aujourd'hui");
  await expect(player.getByRole("slider")).toBeVisible();
  await player.getByRole("button", { name: "Fermer le flash info" }).click();
  await expect(player).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /Écouter le flash info/ }),
  ).toBeVisible();
});
