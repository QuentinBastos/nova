import { expect, test } from "@playwright/test";

// Réglages > Connecteurs : un coffre (Bitwarden) montre son état et un bouton « Déverrouiller ». Le vrai
// déverrouillage ouvre une pop-up masquée (mot de passe maître) ; ici une fausse API répond, le Nova jetable n'a
// pas de coffre réel.
test("coffre verrouillé : le bouton Déverrouiller lance le déverrouillage et l'état passe à déverrouillé", async ({
  page,
}) => {
  let unlocked = false;
  let unlockBody: unknown = null;

  await page.route(/\/backend\/api\/mcp$/, (route) =>
    route.fulfill({
      json: {
        servers: [
          {
            name: "bitwarden",
            targets: ["local"],
            local: true,
            state: "ready",
            detail: "",
            tools: [
              "bitwarden_status",
              "bitwarden_unlock",
              "bitwarden_lock",
              "bitwarden_get",
            ],
            enabled: true,
            vault: true,
          },
        ],
      },
    }),
  );
  await page.route(/\/backend\/api\/mcp\/bitwarden\/vault$/, async (route) => {
    if (route.request().method() === "POST") {
      unlockBody = route.request().postDataJSON();
      unlocked = true; // la pop-up remplacée : le mot de passe est « saisi » aussitôt
      await route.fulfill({ json: { started: true } });
    } else {
      await route.fulfill({
        json: { status: unlocked ? "unlocked" : "locked" },
      });
    }
  });

  await page.goto("/?settings=1");
  const dialog = page.getByRole("dialog");
  // La liste le dit sans ouvrir la rubrique.
  const rubrique = dialog.getByRole("button", { name: /^Connecteurs/ });
  await expect(rubrique).toContainText("Coffre verrouillé");
  await rubrique.click();

  const coffre = dialog.getByRole("button", { name: /^Coffre Bitwarden/ });
  await expect(coffre).toContainText("Verrouillé");
  await dialog
    .getByRole("button", { name: "Déverrouiller", exact: true })
    .click();
  expect(unlockBody).toEqual({ action: "unlock" });

  // Le Studio relit l'état et l'affiche déverrouillé (le bouton devient « Verrouiller »).
  await expect(coffre).toContainText("Déverrouillé", { timeout: 8000 });
  await expect(
    dialog.getByRole("button", { name: "Verrouiller", exact: true }),
  ).toBeVisible();
  // De retour à la liste, la ligne n'a plus rien à signaler.
  await dialog.getByRole("button", { name: "Réglages", exact: true }).click();
  await expect(rubrique).not.toContainText("Coffre verrouillé");
});

test("mot de passe du coffre demandé depuis les Réglages : la saisie passe devant eux", async ({
  page,
}) => {
  const recu: unknown[] = [];
  await page.route("**/backend/api/confirm/**", (route) => {
    recu.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true } });
  });
  await page.route("**/backend/api/events", (route) =>
    route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: `retry: 600000\ndata: ${JSON.stringify({
        type: "confirm_request",
        id: "essai",
        tool: "bitwarden · saisie",
        args: {},
        reason: "Mot de passe maître",
        risk: "secret",
        timeout_s: 60,
        fields: [{ name: "password", label: "Mot de passe", secret: true }],
      })}\n\n`,
    }),
  );
  await page.goto("/?settings=1");
  const demande = page.getByRole("dialog", { name: "Demande de validation" });
  const champ = demande.getByLabel("Mot de passe", { exact: true });
  // Avant, elle s'ouvrait derrière la feuille : visible pour le test, mais impossible à toucher.
  await champ.click({ timeout: 5000 });
  await champ.fill("essai");
  // Tab reste dans la demande, pas dans les Réglages derrière.
  for (let i = 0; i < 5; i++) {
    await page.keyboard.press("Tab");
    expect(
      await demande.evaluate((d) => d.contains(document.activeElement)),
    ).toBe(true);
  }
  await demande.getByRole("button", { name: "Envoyer" }).click();
  await expect(demande).toHaveCount(0);
  expect(recu).toEqual([
    { approved: true, always_session: false, values: { password: "essai" } },
  ]);
  // Les Réglages sont toujours là, et Échap les ferme de nouveau.
  const reglages = page.getByRole("dialog", { name: "Réglages" });
  await expect(reglages).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(reglages).toHaveCount(0);
});

test("demande déjà là, puis Réglages ouverts : le clavier reste à la demande, et Échap la refuse", async ({
  page,
}) => {
  const recu: { approved: boolean }[] = [];
  await page.route("**/backend/api/confirm/**", (route) => {
    recu.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true } });
  });
  await page.route("**/backend/api/events", (route) =>
    route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: `retry: 600000\ndata: ${JSON.stringify({
        type: "confirm_request",
        id: "essai",
        tool: "outil_essai",
        args: {},
        reason: "Demande d’essai",
        risk: "write_local",
        timeout_s: 60,
      })}\n\n`,
    }),
  );
  await page.goto("/?view=chat");
  await expect(
    page.getByRole("region", { name: "Demande de validation" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Réglages", exact: true }).click();
  const demande = page.getByRole("dialog", { name: "Demande de validation" });
  await expect(demande).toBeVisible();
  await expect
    .poll(() => demande.evaluate((d) => d.contains(document.activeElement)))
    .toBe(true);
  await page.waitForTimeout(500);
  await page.keyboard.press("Escape");
  await expect(demande).toHaveCount(0);
  expect(recu.map((r) => r.approved)).toEqual([false]);
  await expect(page.getByRole("dialog", { name: "Réglages" })).toBeVisible();
});

test("connecteurs : la liste ne dit que l’inhabituel, le reste est sur la page de chacun", async ({
  page,
}) => {
  const serveur = (name: string, more: object) => ({
    name,
    targets: ["local"],
    local: true,
    state: "ready",
    detail: "",
    tools: [`${name}_lire`],
    enabled: true,
    ...more,
  });
  let relance = 0;
  await page.route(/\/backend\/api\/mcp$/, (route) =>
    route.fulfill({
      json: {
        servers: [
          serveur("mails", {}),
          serveur("navigateur", {
            state: "error",
            detail: "Délai dépassé",
            tools: [],
          }),
          serveur("traduction", { state: "off", enabled: false, tools: [] }),
          serveur("code", {
            local: false,
            targets: ["claude"],
            state: "elsewhere",
            tools: [],
          }),
        ],
      },
    }),
  );
  await page.route("**/backend/api/mcp/navigateur/restart", (route) => {
    relance += 1;
    return route.fulfill({ json: serveur("navigateur", {}) });
  });
  await page.goto("/?settings=1");
  const dialog = page.getByRole("dialog");
  const rubrique = dialog.getByRole("button", { name: /^Connecteurs/ });
  await expect(rubrique).toContainText("Un en panne");
  await rubrique.click();
  const local = dialog.getByRole("group", { name: "Pour l’IA locale" });
  await expect(local.getByRole("button")).toHaveText([
    "Mails",
    /^Navigateur\s*Ne répond pas$/,
    /^Traduction\s*Désactivé$/,
  ]);
  await expect(
    dialog.getByRole("group", { name: "Pour les IA de code" }),
  ).toContainText("Code");
  await local.getByRole("button", { name: /^Navigateur/ }).click();
  await expect(dialog.locator("#settings-title")).toHaveText("Navigateur");
  await expect(dialog.getByText("Délai dépassé")).toBeVisible();
  await expect(
    dialog.getByRole("switch", { name: "navigateur pour l’IA locale" }),
  ).toBeChecked();
  await dialog.getByRole("button", { name: "Relancer", exact: true }).click();
  await expect(dialog.getByText("Prêt")).toBeVisible();
  await expect(dialog.getByText("lire", { exact: true })).toBeVisible();
  expect(relance).toBe(1);
  await dialog
    .getByRole("button", { name: "Connecteurs", exact: true })
    .click();
  await expect(
    local.getByRole("button", { name: "Navigateur", exact: true }),
  ).toBeVisible();
});
