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
  await dialog.getByRole("button", { name: /^Connecteurs/ }).click();

  await expect(dialog.getByText("Coffre : Verrouillé")).toBeVisible();
  await dialog.getByRole("button", { name: "Déverrouiller" }).click();
  expect(unlockBody).toEqual({ action: "unlock" });

  // Le Studio relit l'état et l'affiche déverrouillé (le bouton devient « Verrouiller »).
  await expect(dialog.getByText("Coffre : Déverrouillé")).toBeVisible({
    timeout: 8000,
  });
  await expect(
    dialog.getByRole("button", { name: "Verrouiller" }),
  ).toBeVisible();
});
