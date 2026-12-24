import { expect, test, type Page } from "@playwright/test";

// Vue Musique : le Nova jetable n'a pas de compte Spotify, l'API de Nova vers Spotify est simulée dans le
// navigateur. Ce qui joue, pause, recherche puis lecture d'un élément touché, et la vue sans compte relié.

const STATE = {
  playing: true,
  progress_ms: 4000,
  shuffle: false,
  item: {
    name: "TAIDADA",
    artists: "ZUTOMAYO",
    uri: "spotify:track:t",
    album: "Single",
    image: "",
    duration_ms: 200000,
  },
  device: {
    id: "tel",
    name: "Pixel 10 Pro",
    type: "Smartphone",
    volume: 60,
    volume_ok: false,
  },
};

async function spotifySimule(
  page: Page,
  linked = true,
  joue: Record<string, unknown> = STATE,
) {
  const sent: unknown[] = [];
  await page.route("**/backend/api/spotify/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/backend/api/spotify/", "");
    if (route.request().method() === "POST") {
      sent.push({ path, body: route.request().postDataJSON() });
      return route.fulfill({ json: { ok: true } });
    }
    if (path === "status")
      return route.fulfill({
        json: {
          linked,
          account: "Alex",
          relink: false,
          client_id: "x",
          callback: "",
        },
      });
    if (path === "player") return route.fulfill({ json: linked ? joue : {} });
    if (path === "devices")
      return route.fulfill({
        json: [
          { id: "tel", name: "Pixel 10 Pro", type: "Smartphone", active: true },
          { id: "mac", name: "MacBook", type: "Computer", active: false },
        ],
      });
    if (path === "playlists")
      return route.fulfill({
        json: [
          { name: "Matin", uri: "spotify:playlist:abc", image: "", tracks: 12 },
        ],
      });
    if (path === "search")
      return route.fulfill({
        json: {
          artists: [
            { name: "ZUTOMAYO", uri: "spotify:artist:zuto", image: "" },
          ],
          tracks: [],
          albums: [],
          playlists: [],
        },
      });
    return route.fulfill({ status: 404, json: {} });
  });
  return sent;
}

test("Musique : ce qui joue, pause, recherche puis lecture", async ({
  page,
}) => {
  const sent = await spotifySimule(page);
  await page.goto("/?view=music");
  const now = page.getByRole("region", { name: "En cours" });
  await expect(now).toContainText("TAIDADA");
  await expect(now).toContainText("Pixel 10 Pro");
  await now.getByRole("button", { name: "Pause" }).click();
  await expect
    .poll(() => sent)
    .toContainEqual({ path: "control", body: { action: "pause" } });
  // Les playlists, la recherche et l'appareil sont en feuille ; toucher un élément le joue et referme.
  await page.getByRole("button", { name: "Playlists" }).click();
  const listes = page.getByRole("dialog", { name: "Tes playlists" });
  await expect(listes.getByText("12 titres")).toBeVisible();
  await listes.getByRole("button", { name: /Matin/ }).click();
  await expect
    .poll(() => sent)
    .toContainEqual({ path: "play", body: { uri: "spotify:playlist:abc" } });
  await expect(listes).toHaveCount(0);
  await page.getByRole("button", { name: "Chercher sur Spotify" }).click();
  const champ = page.getByRole("searchbox", { name: "Chercher sur Spotify" });
  await expect(champ).toBeFocused();
  await champ.fill("zutomayo");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /ZUTOMAYO/ })
    .click();
  await expect
    .poll(() => sent)
    .toContainEqual({ path: "play", body: { uri: "spotify:artist:zuto" } });
  await now.getByRole("button", { name: /Pixel 10 Pro/ }).click();
  const appareils = page.getByRole("dialog", { name: "Jouer sur" });
  await expect(
    appareils.getByRole("button", { name: "Pixel 10 Pro" }),
  ).toHaveAttribute("aria-pressed", "true");
  await appareils.getByRole("button", { name: "MacBook" }).click();
  await expect
    .poll(() => sent)
    .toContainEqual({
      path: "control",
      body: { action: "transfer", device_id: "mac" },
    });
});

test("Musique : l'avancée suit l'horloge, le curseur part au lâcher et au clavier, le volume aussi", async ({
  page,
}) => {
  const sent = await spotifySimule(page, true, {
    ...STATE,
    device: { ...STATE.device, volume_ok: true },
  });
  await page.goto("/?view=music");
  const position = page.getByRole("slider", {
    name: "Position dans le morceau",
  });
  await expect(position).toHaveAttribute(
    "aria-valuetext",
    /^0:0[4-6] sur 3:20$/,
  );
  await position.focus();
  await page.keyboard.press("End");
  await expect
    .poll(() => sent)
    .toContainEqual({
      path: "control",
      body: { action: "seek", position_ms: 200000 },
    });
  await page.getByRole("button", { name: /Pixel 10 Pro/ }).click();
  await page.getByRole("slider", { name: "Volume" }).focus();
  await page.keyboard.press("Home");
  await expect
    .poll(() => sent)
    .toContainEqual({ path: "control", body: { action: "volume", volume: 0 } });
});

test("Musique : rien ne joue, « Reprendre » relance le dernier morceau vu", async ({
  page,
}) => {
  await spotifySimule(page);
  await page.goto("/?view=music");
  await expect(page.getByRole("region", { name: "En cours" })).toContainText(
    "TAIDADA",
  );
  await page.unrouteAll({ behavior: "ignoreErrors" });
  const sent = await spotifySimule(page, true, {});
  await page.reload();
  await expect(page.getByText("Rien ne joue")).toBeVisible();
  // L'appareil ouvert se lit et se change d'ici aussi ; les playlists et la recherche sont dans la page.
  await expect(
    page.getByRole("button", { name: /Pixel 10 Pro/ }),
  ).toBeVisible();
  await expect(page.getByText("Matin")).toBeVisible();
  await expect(
    page.getByRole("searchbox", { name: "Chercher sur Spotify" }),
  ).toBeVisible();
  await page.getByRole("button", { name: /^Reprendre/ }).click();
  await expect
    .poll(() => sent)
    .toContainEqual({ path: "play", body: { uri: "spotify:track:t" } });
});

test("Musique sans compte relié : renvoie aux Réglages", async ({ page }) => {
  await spotifySimule(page, false);
  await page.goto("/?view=music");
  await expect(page.getByText("Spotify n’est pas relié à Nova.")).toBeVisible();
  // Ce que la vue apporte, dit avant de renvoyer vers les Réglages.
  await expect(
    page.getByText(/piloter la musique du téléphone, aussi à la voix/),
  ).toBeVisible();
});

test("Musique : un podcast ou une publicité garde ses commandes, et n'est pas proposé à reprendre", async ({
  page,
}) => {
  const sent = await spotifySimule(page, true, { ...STATE, item: null });
  await page.goto("/?view=music");
  const now = page.getByRole("region", { name: "En cours" });
  await expect(now).toContainText("Lecture en cours");
  await now.getByRole("button", { name: "Pause" }).click();
  await expect
    .poll(() => sent)
    .toContainEqual({ path: "control", body: { action: "pause" } });
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await spotifySimule(page, true, {
    ...STATE,
    item: { ...STATE.item, name: "Épisode 12", uri: "spotify:episode:e" },
  });
  await page.reload();
  await expect(now).toContainText("Épisode 12");
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await spotifySimule(page, true, {});
  await page.reload();
  await expect(page.getByText("Rien ne joue")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Reprendre/ })).toHaveCount(0);
});

test("Musique : aucun appareil actif, il se choisit quand même", async ({
  page,
}) => {
  const sent = await spotifySimule(page, true, {});
  await page.route("**/backend/api/spotify/devices", (route) =>
    route.fulfill({
      json: [
        { id: "tel", name: "Pixel 10 Pro", type: "Smartphone", active: false },
        { id: "mac", name: "MacBook", type: "Computer", active: false },
      ],
    }),
  );
  await page.goto("/?view=music");
  await page.getByRole("button", { name: "Choisir un appareil" }).click();
  await page
    .getByRole("dialog", { name: "Jouer sur" })
    .getByRole("button", { name: "MacBook" })
    .click();
  await expect
    .poll(() => sent)
    .toContainEqual({
      path: "control",
      body: { action: "transfer", device_id: "mac" },
    });
});
