import { expect, type Page, test } from "@playwright/test";

// Réglages > Entretien : ce qu'il y a à faire en haut, l'état ensuite, les erreurs au toucher. États servis par le
// navigateur (le Nova jetable n'a ni mise à jour, ni erreur, ni quota GitHub).
async function entretien(
  page: Page,
  health: Record<string, unknown> = {},
  update: Record<string, unknown> = {},
) {
  const base = await (
    await page.request.get("/backend/api/health/details")
  ).json();
  await page.route("**/backend/api/health/details", (route) =>
    route.fulfill({ json: { ...base, ...health } }),
  );
  await page.route(/\/backend\/api\/update(\?.*)?$/, (route) =>
    route.fulfill({
      json: {
        supported: true,
        current: "abc1234",
        behind: 0,
        ahead: 0,
        dirty: false,
        commits: [],
        checked_at: Date.now() / 1000,
        ...update,
      },
    }),
  );
  await page.goto("/?settings=maintenance");
  return page.getByRole("dialog");
}

test("mise à jour prête : une carte en haut, les nouveautés au toucher", async ({
  page,
}) => {
  const dialog = await entretien(
    page,
    {},
    { behind: 2, commits: ["1a2b3c4 Première nouveauté", "5d6e7f8 Seconde"] },
  );
  await expect(dialog.getByText("Une mise à jour est prête")).toBeVisible();
  await expect(dialog.getByText("Première nouveauté")).toHaveCount(0);
  await dialog.getByRole("button", { name: "Voir les nouveautés" }).click();
  await expect(dialog.getByText("Première nouveauté")).toBeVisible();
  await expect(
    dialog.getByRole("button", { name: "Mettre à jour" }),
  ).toBeVisible();
});

test("rien à faire : pas de carte, les erreurs des journaux au toucher", async ({
  page,
}) => {
  const dialog = await entretien(page, {
    logs_found: true,
    errors: [{ service: "voix", line: "délai dépassé", at: null }],
    services: { studio: { running: true }, ollama: { running: true } },
  });
  await expect(dialog.getByText("Tout fonctionne")).toBeVisible();
  // La vérification est lue (sa date s'affiche) : l'absence de carte veut dire quelque chose.
  await expect(dialog.getByText(/^vérifiée à/)).toBeVisible();
  await expect(dialog.getByText("Une mise à jour est prête")).toHaveCount(0);
  const journaux = dialog.getByRole("button", { name: /^Journaux/ });
  await expect(journaux).toContainText("1 erreur récente");
  await expect(dialog.getByText("délai dépassé")).toHaveCount(0);
  await journaux.click();
  await expect(dialog.getByText("délai dépassé")).toBeVisible();
});

test("ce qui cloche se lit sans rien ouvrir", async ({ page }) => {
  const dialog = await entretien(
    page,
    {
      logs_found: true,
      errors: [],
      services: {
        studio: { running: true },
        ollama: { running: false },
        voice: { running: false },
      },
      disk: { free_gb: 4.2, total_gb: 500 },
      backup_error: { error: "disque plein", at: Date.now() / 1000 },
      backup_mirror: { path: "/Volumes/Copie", at: 1, error: "absent" },
    },
    { check_error: "dépôt injoignable", check_error_at: Date.now() / 1000 },
  );
  // Sur une seule ligne, même au téléphone : les services éteints seulement, sans le serveur vocal, facultatif.
  await page.setViewportSize({ width: 375, height: 812 });
  const services = dialog.getByText("IA locale à l’arrêt");
  await expect(services).toBeVisible();
  expect((await services.boundingBox())!.height).toBeLessThan(30);
  await expect(dialog.getByText("4,2 Go libres")).toBeVisible();
  await expect(dialog.getByText(/disque plein/)).toBeVisible();
  await expect(dialog.getByText(/dépôt injoignable/)).toBeVisible();
  await expect(
    dialog.getByRole("button", { name: /^Copie ailleurs/ }),
  ).toContainText("En échec");
});

test("services gérés hors de Nova (Docker) : jamais « Tout fonctionne »", async ({
  page,
}) => {
  const dialog = await entretien(page, {
    services: { studio: { running: null }, ollama: { running: null } },
  });
  await expect(dialog.getByText("Gérés hors de Nova")).toBeVisible();
  await expect(dialog.getByText("Tout fonctionne")).toHaveCount(0);
});
