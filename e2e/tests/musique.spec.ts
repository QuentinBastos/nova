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

async function spotifySimule(page: Page, linked = true) {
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
    if (path === "player") return route.fulfill({ json: linked ? STATE : {} });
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
  await expect(page.getByText("Matin")).toBeVisible();
  await page
    .getByRole("searchbox", { name: "Chercher sur Spotify" })
    .fill("zutomayo");
  await page
    .getByRole("button", { name: /ZUTOMAYO/ })
    .last()
    .click();
  await expect
    .poll(() => sent)
    .toContainEqual({ path: "play", body: { uri: "spotify:artist:zuto" } });
  await page.getByRole("button", { name: /MacBook/ }).click();
  await expect
    .poll(() => sent)
    .toContainEqual({
      path: "control",
      body: { action: "transfer", device_id: "mac" },
    });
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
