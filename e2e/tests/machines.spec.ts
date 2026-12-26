import { type Page, expect, test } from "@playwright/test";
import { machinesSimulees } from "./aide";

// Feuille Machines et barre latérale. L'état des machines est simulé : le Nova jetable n'a ni PC ni IA locale.
const ouvrir = async (page: Page) => {
  await page.getByRole("button", { name: /^Machines/ }).click();
  return page.getByRole("dialog", { name: "Machines" });
};

test("machines : un état en trois mots, la mémoire vidéo se libère, les modèles se choisissent par-dessus", async ({
  page,
}) => {
  await machinesSimulees(page, {
    online: true,
    power_on: true,
    state: "loaded",
    model_loaded: true,
    loaded_models: [{ name: "x", vram_bytes: 18 * 2 ** 30 }],
  });
  const demandes: string[] = [];
  await page.route("**/backend/api/desktop/**", (route) => {
    demandes.push(new URL(route.request().url()).pathname);
    return route.fulfill({
      json: {
        known: true,
        models: [],
        model: "",
        config_model: "",
        private_model: "",
        private_override: "",
        config_private_model: "",
      },
    });
  });
  await page.goto("/?view=today");
  await expect(page.getByRole("button", { name: /^Machines/ })).toContainText(
    "Tout est allumé",
  );
  const feuille = await ouvrir(page);
  await expect(feuille.getByText("Allumé, modèle chargé")).toBeVisible();
  await expect(feuille.getByText("Modele-35B-Instruct")).toBeVisible();
  // Le choix d'un modèle s'ouvre devant la feuille, et Échap ne ferme que lui.
  await feuille.getByRole("button", { name: /^Modèle de Nova/ }).click();
  const choix = page.getByRole("dialog", { name: "Modèle de Nova" });
  await expect(choix.getByText("Aucun modèle sur le PC.")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(choix).toHaveCount(0);
  await expect(feuille).toBeVisible();
  // Retour aussi.
  await page.waitForTimeout(300);
  await feuille.getByRole("button", { name: /^Modèle Privé/ }).click();
  const prive = page.getByRole("dialog", { name: "Modèle Privé" });
  await expect(prive).toBeVisible();
  await page.goBack();
  await expect(prive).toHaveCount(0);
  await expect(feuille).toBeVisible();
  // ⌘K n'ouvre pas la recherche par-dessus : son résultat serait caché.
  await page.keyboard.press("ControlOrMeta+k");
  await expect(
    page.getByRole("combobox", { name: "Rechercher dans Nova" }),
  ).toHaveCount(0);
  const liberer = feuille.getByRole("button", {
    name: /^Libérer la mémoire vidéo/,
  });
  await expect(liberer).toContainText("18 Go");
  demandes.length = 0;
  await liberer.click();
  await expect.poll(() => demandes.length).toBeGreaterThan(0);
});

test("machines : la mémoire se lit d'un coup d'œil, les applis se déplient, fermer demande deux touchers", async ({
  page,
}) => {
  await machinesSimulees(page, { online: false, power_on: false });
  const fermees: unknown[] = [];
  await page.route("**/backend/api/apps/quit", (route) => {
    fermees.push(route.request().postDataJSON());
    return route.fulfill({
      json: { ok: true, closed: "Navigateur", freed_gb: 2.4 },
    });
  });
  await page.goto("/?view=today");
  await expect(page.getByRole("button", { name: /^Machines/ })).toContainText(
    "ne répond pas",
  );
  const feuille = await ouvrir(page);
  await expect(feuille.getByText(/11,2 Go sur 16/)).toBeVisible();
  await expect(feuille.getByText("Navigateur")).toHaveCount(0);
  await feuille
    .getByRole("button", { name: "Applis les plus lourdes" })
    .click();
  await expect(feuille.getByText("Nova", { exact: true })).toBeVisible();
  await feuille.getByRole("button", { name: "Fermer Navigateur" }).click();
  expect(fermees).toEqual([]);
  await feuille
    .getByRole("button", { name: "Confirmer la fermeture de Navigateur" })
    .click();
  await expect.poll(() => fermees).toEqual([{ name: "Navigateur" }]);
});

test("une vieille conversation ouverte par un lien est dans la liste, avec son titre", async ({
  page,
}) => {
  await page.route(/\/backend\/api\/conversations(\?.*)?$/, (route) =>
    route.fulfill({
      json: {
        conversations: [
          { id: "recente", title: "Récente", updated_at: Date.now() / 1000 },
        ],
        next: "1,x",
      },
    }),
  );
  await page.route("**/backend/api/conversations/ancienne", (route) =>
    route.fulfill({
      json: {
        id: "ancienne",
        title: "Très ancienne",
        updated_at: 1_700_000_000,
        messages: [{ role: "user", content: "Bonjour" }],
        meta: {},
      },
    }),
  );
  await page.goto("/?c=ancienne");
  const groupe = page.getByRole("region", { name: "Plus ancien" });
  const ligne = groupe.getByRole("button", {
    name: "Très ancienne",
    exact: true,
  });
  await expect(ligne).toHaveAttribute("aria-current", "page");
  // À la souris : la corbeille au survol, et le même choix au clic droit.
  await ligne.click({ button: "right" });
  const supprimer = page.getByRole("menuitem", { name: "Supprimer" });
  await expect(supprimer).toBeVisible();
  // Le fil du Chat qui défile pendant une réponse ne ferme pas ce menu.
  await page
    .locator("main")
    .evaluate((m) => m.dispatchEvent(new Event("scroll")));
  await page.waitForTimeout(100);
  await expect(supprimer).toBeVisible();
  await page.keyboard.press("Escape");
  await ligne.hover();
  await groupe
    .getByRole("button", {
      name: "Supprimer la conversation « Très ancienne »",
    })
    .click();
  await expect(groupe).toHaveCount(0);
});

test("serveur vocal : rien à voir tant qu'il est éteint, un interrupteur pour le couper s'il tourne", async ({
  page,
}) => {
  const voix = (running: boolean) => ({
    voice: {
      running,
      all_running: running,
      installed: true,
      manageable: true,
    },
  });
  const pc = {
    online: true,
    power_on: true,
    state: "loaded",
    model_loaded: true,
  };
  await machinesSimulees(page, pc, voix(false));
  await page.goto("/?view=today");
  await expect(page.getByRole("button", { name: /^Machines/ })).toContainText(
    "Tout est allumé",
  );
  let feuille = await ouvrir(page);
  await expect(
    feuille.getByRole("switch", { name: "IA locale" }),
  ).toBeVisible();
  await expect(feuille.getByText(/voix|vocal/i)).toHaveCount(0);

  await page.unrouteAll({ behavior: "ignoreErrors" });
  await machinesSimulees(page, pc, voix(true));
  await page.goto("/?view=today");
  feuille = await ouvrir(page);
  await expect(
    feuille.getByRole("switch", { name: "Serveur vocal (LiveKit)" }),
  ).toBeChecked();
});
