import { type Page, type Route, expect, test } from "@playwright/test";
import { image, toast, unique } from "./aide";

test("une page créée garde son titre et son texte après un rechargement", async ({
  page,
}) => {
  await page.goto("/?view=notes");
  const title = unique("Page de test");
  await page.getByRole("button", { name: "Nouvelle page" }).click();
  await page.getByRole("menuitem", { name: "Page vide" }).click();
  const field = page.getByRole("textbox", { name: "Titre de la page" });
  await field.fill(title);
  await field.press("Enter");
  const body = page.locator('main [contenteditable="true"]').first();
  await expect(body).toBeFocused(); // Entrée dans le titre passe au texte de la page
  await body.pressSequentially("Texte écrit pendant le test.");
  // Rechargée aussitôt (avant la pause qui déclenche l'enregistrement) : la dernière frappe doit partir quand même.
  await page.reload();
  await expect(
    page.getByRole("textbox", { name: "Titre de la page" }),
  ).toHaveValue(title);
  await expect(page.getByText("Texte écrit pendant le test.")).toBeVisible();
});

const creer = async (page: Page, data: Record<string, unknown>) =>
  (await (
    await page.request.post("/backend/api/notes", {
      data: { source: "texte", markdown: "Du texte.", ...data },
    })
  ).json()) as { id: string };

test("texte tapé juste avant un rechargement : il part même si le service worker est occupé", async ({
  page,
}) => {
  const { id } = await creer(page, { title: unique("Service occupé") });
  await page.goto(`/?note=${id}`);
  const texte = page.locator('main [contenteditable="true"]').first();
  await expect(texte).toContainText("Du texte.");
  await page.waitForFunction(() => navigator.serviceWorker.controller !== null);
  await texte.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.type(" Dernière frappe.");
  // Occupé dès qu'il a répondu au rechargement, donc au moment où la page s'en va : un envoi qui attendait son tour
  // derrière lui se perdait avec elle.
  const [worker] = page.context().serviceWorkers();
  await worker.evaluate(() => {
    const vrai = self.fetch;
    self.fetch = async (...demande: Parameters<typeof fetch>) => {
      const reponse = await vrai(...demande);
      setTimeout(() => {
        const fin = Date.now() + 1000;
        while (Date.now() < fin);
      }, 0);
      return reponse;
    };
  });
  await page.reload();
  await expect(texte).toContainText("Du texte. Dernière frappe.");
  const note = await (
    await page.request.get(`/backend/api/notes/${id}`)
  ).json();
  expect(note.markdown).toContain("Dernière frappe.");
});

test("page : l'étoile et le menu ; icône, Markdown et retour à la mise en page", async ({
  page,
}) => {
  const title = unique("Page réglée");
  const { id } = await creer(page, { title, markdown: "Un **mot** gras." });
  await page.goto(`/?note=${id}`);
  await expect(
    page.getByRole("textbox", { name: "Titre de la page" }),
  ).toHaveValue(title);
  await page.getByRole("button", { name: "Ajouter aux favoris" }).click();
  await expect(
    page.getByRole("button", { name: "Retirer des favoris" }),
  ).toBeVisible();
  const menu = async (item: string) => {
    await page.getByRole("button", { name: "Actions de la page" }).click();
    await page.getByRole("menuitem", { name: item }).click();
  };
  // Sans icône, rien devant le titre ; choisie, elle s'y pose et se retire de là.
  const icone = page.getByRole("button", { name: "Changer l’icône" });
  await expect(icone).toHaveCount(0);
  await menu("Changer l’icône");
  await page.getByRole("dialog").getByRole("button", { name: "📚" }).click();
  await expect(icone).toHaveText("📚");
  await icone.click();
  await page.getByRole("button", { name: "Retirer l’icône" }).click();
  await expect(icone).toHaveCount(0);
  await menu("Écrire en Markdown");
  await expect(
    page.getByRole("textbox", { name: "Contenu de la page en Markdown" }),
  ).toHaveValue(/Un \*\*mot\*\* gras\./);
  await menu("Revenir à la mise en page");
  await expect(page.locator('main [contenteditable="true"] strong')).toHaveText(
    "mot",
  );
});

test("recherche : les pages trouvées avec leur passage ; en ouvrir une la referme", async ({
  page,
}) => {
  const mot = unique("zirconium").split(" ").pop()!;
  const title = unique("Chimie");
  await creer(page, {
    title,
    markdown: `Première ligne.\n\nLe ${mot} fond tard.`,
  });
  await page.goto("/?view=notes");
  const champ = page.getByRole("searchbox", {
    name: "Chercher dans les notes",
  });
  await champ.fill(mot);
  const resultats = page.getByRole("region", { name: "Résultats" });
  await expect(resultats.getByRole("listitem")).toHaveCount(1);
  await expect(resultats).toContainText(`${mot} fond tard`);
  await resultats.getByRole("button").first().click();
  await expect(
    page.getByRole("textbox", { name: "Titre de la page" }),
  ).toHaveValue(title);
  await expect(champ).toHaveValue("");
});

test("recherche : ouvrir une page de l'arbre la referme, et un texte en cours n'est pas perdu", async ({
  page,
}) => {
  const ouverte = unique("Ouverte");
  const autre = unique("Autre page");
  const { id } = await creer(page, { title: ouverte, markdown: "Début." });
  await creer(page, { title: autre });
  await page.goto(`/?note=${id}`);
  const texte = page.locator('main [contenteditable="true"]').first();
  await texte.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.type(" Suite pas encore partie.");
  const champ = page.getByRole("searchbox", {
    name: "Chercher dans les notes",
  });
  await champ.fill(autre);
  await expect(page.getByRole("region", { name: "Résultats" })).toBeVisible();
  await champ.fill("");
  await expect(texte).toContainText("Suite pas encore partie.");
  await champ.fill(ouverte);
  await expect(page.getByRole("region", { name: "Résultats" })).toBeVisible();
  await page
    .getByRole("list", { name: "Pages", exact: true })
    .getByText(autre)
    .click();
  await expect(
    page.getByRole("textbox", { name: "Titre de la page" }),
  ).toHaveValue(autre);
  // Le menu « Nouvelle page » se voit en entier dans sa colonne.
  await page.getByRole("button", { name: "Nouvelle page" }).click();
  const item = page.getByRole("menuitem", {
    name: "Importer du texte ou un son",
  });
  await expect(item).toBeInViewport({ ratio: 1 });
  expect(
    await item.evaluate((el) => {
      const r = el.getBoundingClientRect();
      return el.contains(
        document.elementFromPoint(r.left + 14, r.top + r.height / 2),
      );
    }),
  ).toBe(true);
});

const arbre = (page: Page) =>
  page.getByRole("list", { name: "Pages", exact: true });
const ligne = (page: Page, titre: string) =>
  arbre(page).getByRole("listitem").filter({ hasText: titre });

test("liste des pages : la corbeille au survol, « Annuler » rend la page ouverte avec sa dernière frappe", async ({
  page,
}) => {
  const titre = unique("À jeter");
  const { id } = await creer(page, { title: titre });
  await page.goto(`/?note=${id}`);
  const champ = page.getByRole("textbox", { name: "Titre de la page" });
  await expect(champ).toHaveValue(titre);
  const texte = page.locator('main [contenteditable="true"]').first();
  await texte.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.type(" Dernière frappe.");
  const poubelle = arbre(page).getByRole("button", {
    name: `Supprimer « ${titre} »`,
  });
  await expect(poubelle).toHaveCSS("opacity", "0");
  await ligne(page, titre).hover();
  await expect(poubelle).toHaveCSS("opacity", "1");
  await poubelle.click();
  await expect(toast(page, "Page mise à la corbeille")).toBeVisible();
  await expect(ligne(page, titre)).toHaveCount(0);
  await expect(champ).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Notes", level: 1 }),
  ).toBeVisible();
  await expect(toast(page, "Page non enregistrée")).toHaveCount(0);
  await toast(page, "Page mise à la corbeille")
    .getByRole("button", { name: "Annuler" })
    .click();
  await expect(champ).toHaveValue(titre);
  await expect(texte).toContainText("Dernière frappe.");
});

test("liste des pages : avec des sous-pages, la corbeille demande d'abord", async ({
  page,
}) => {
  const parente = unique("Dossier");
  const { id } = await creer(page, { title: parente });
  await creer(page, { title: unique("Dedans"), parent: id });
  await page.goto("/?view=notes");
  await ligne(page, parente).hover();
  await arbre(page)
    .getByRole("button", { name: `Supprimer « ${parente} »` })
    .click();
  const fenetre = page.getByRole("dialog", { name: /^Supprimer/ });
  await expect(fenetre).toContainText("et sa sous-page");
  await fenetre.getByText("Annuler", { exact: true }).click();
  await expect(ligne(page, parente)).toBeVisible();
  await arbre(page)
    .getByRole("button", { name: `Supprimer « ${parente} »` })
    .click({ force: true });
  await fenetre.getByRole("button", { name: "Supprimer", exact: true }).click();
  await expect(ligne(page, parente)).toHaveCount(0);
});

test("liste des pages : elle se replie, le reste gardé, et le choix tient au rechargement", async ({
  page,
}) => {
  const titre = unique("Large");
  const { id } = await creer(page, { title: titre });
  await page.goto(`/?note=${id}`);
  const champ = page.getByRole("textbox", { name: "Titre de la page" });
  await expect(champ).toHaveValue(titre);
  await page
    .getByRole("button", { name: "Replier la liste des pages" })
    .click();
  await expect(arbre(page)).toBeHidden();
  const ouvrir = page.getByRole("button", {
    name: "Afficher la liste des pages",
  });
  await expect(ouvrir).toBeFocused();
  await page.reload();
  await expect(champ).toHaveValue(titre);
  await expect(arbre(page)).toBeHidden();
  // Sur l'accueil, chercher et créer restent possibles sans la liste.
  await page
    .getByRole("navigation", { name: "Chemin" })
    .getByRole("button", { name: "Notes" })
    .click();
  await expect(
    page
      .getByRole("button", { name: "Nouvelle page" })
      .filter({ visible: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Chercher dans les notes" })
    .filter({ visible: true })
    .click();
  await page
    .getByRole("searchbox", { name: "Chercher dans les notes" })
    .filter({ visible: true })
    .fill(titre);
  await expect(page.getByRole("region", { name: "Résultats" })).toBeVisible();
  await ouvrir.click();
  await expect(arbre(page)).toBeVisible();
  // Repliée pendant une recherche : le champ et son texte restent au-dessus des résultats.
  await page
    .getByRole("button", { name: "Replier la liste des pages" })
    .click();
  await expect(
    page
      .getByRole("searchbox", { name: "Chercher dans les notes" })
      .filter({ visible: true }),
  ).toHaveValue(titre);
  await expect(ouvrir.filter({ visible: true })).toBeFocused();
});

test("couverture : ajoutée au-dessus du titre, repositionnée, retirée puis rendue ; le texte n'y touche pas", async ({
  page,
}) => {
  const { id } = await creer(page, { title: unique("Voyage") });
  await page.goto(`/?note=${id}`);
  const champ = page.getByRole("textbox", { name: "Titre de la page" });
  await champ.hover();
  await expect(
    page.getByRole("button", { name: "Ajouter une couverture" }),
  ).toBeVisible();
  await page.getByLabel("Image de couverture").setInputFiles({
    name: "vue.png",
    mimeType: "image/png",
    buffer: image(120, 240),
  });
  const couverture = page.locator('main img[src*="couverture-"]');
  await expect(couverture).toBeVisible();
  const c = (await couverture.boundingBox())!;
  const t = (await champ.boundingBox())!;
  expect(c.y + c.height).toBeLessThanOrEqual(t.y);
  await expect(
    page.getByRole("button", { name: "Ajouter une couverture" }),
  ).toHaveCount(0);

  const menu = async (nom: string) => {
    await couverture.hover();
    await page.getByRole("button", { name: "Couverture de la page" }).click();
    await page.getByRole("menuitem", { name: nom }).click();
  };
  // On la fait glisser vers le bas : le haut de l'image se découvre.
  await menu("Repositionner");
  const position = page.getByRole("slider", {
    name: "Position de la couverture",
  });
  await expect(position).toBeFocused();
  await page.mouse.move(c.x + 200, c.y + 60);
  await page.mouse.down();
  await page.mouse.move(c.x + 200, c.y + 160, { steps: 5 });
  await page.mouse.up();
  await expect
    .poll(async () => Number(await position.getAttribute("aria-valuenow")))
    .toBeLessThan(48);
  await page.keyboard.press("ArrowUp");
  const y = Number(await position.getAttribute("aria-valuenow"));
  await page.getByRole("button", { name: "Enregistrer la position" }).click();
  await expect(position).toHaveCount(0);
  const lue = async () =>
    (await page.request.get(`/backend/api/notes/${id}`)).json();
  await expect.poll(async () => (await lue()).cover_y).toBe(y);
  await page.reload();
  await expect(couverture).toHaveCSS("object-position", `50% ${y}%`);
  // Échap laisse la position enregistrée.
  await menu("Repositionner");
  await page.keyboard.press("PageDown");
  await page.keyboard.press("Escape");
  await expect(position).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Couverture de la page" }),
  ).toBeFocused();
  await expect(couverture).toHaveCSS("object-position", `50% ${y}%`);
  // Échap pendant le glissement : bouger encore ne le reprend pas.
  await menu("Repositionner");
  await page.mouse.move(c.x + 200, c.y + 60);
  await page.mouse.down();
  await page.mouse.move(c.x + 200, c.y + 100, { steps: 3 });
  await page.keyboard.press("Escape");
  await page.mouse.move(c.x + 200, c.y + 140, { steps: 3 });
  await page.mouse.up();
  await expect(position).toHaveCount(0);
  await expect(couverture).toHaveCSS("object-position", `50% ${y}%`);
  // Enregistrement raté : l'image revient à la position enregistrée.
  const panne = (route: Route) =>
    route.request().method() === "PATCH" ? route.abort() : route.fallback();
  await page.route(`**/backend/api/notes/${id}`, panne);
  await menu("Repositionner");
  await page.keyboard.press("PageDown");
  await page.keyboard.press("Enter");
  await expect(page.locator("[data-sonner-toast]").first()).toBeVisible();
  await expect(couverture).toHaveCSS("object-position", `50% ${y}%`);
  await page.unroute(`**/backend/api/notes/${id}`, panne);

  await menu("Retirer la couverture");
  await expect(couverture).toHaveCount(0);
  await toast(page, "Couverture retirée")
    .getByRole("button", { name: "Annuler" })
    .click();
  await expect(couverture).toHaveCSS("object-position", `50% ${y}%`);
  expect((await lue()).markdown.trim()).toBe("Du texte.");
});

test("couverture refusée : un fichier qui n'est pas une image le dit, la page reste telle quelle", async ({
  page,
}) => {
  const { id } = await creer(page, { title: unique("Sans image") });
  await page.goto(`/?note=${id}`);
  await page.getByLabel("Image de couverture").setInputFiles({
    name: "faux.png",
    mimeType: "image/png",
    buffer: Buffer.from("pas une image"),
  });
  await expect(toast(page, /Image non reconnue/)).toBeVisible();
  await expect(page.locator('main img[src*="couverture-"]')).toHaveCount(0);
});

test("page modifiée ailleurs, texte pas enregistré : la corbeille refuse, rien ne se perd", async ({
  page,
}) => {
  const titre = unique("En conflit");
  const { id } = await creer(page, { title: titre });
  await page.goto(`/?note=${id}`);
  const texte = page.locator('main [contenteditable="true"]').first();
  await expect(texte).toContainText("Du texte.");
  await page.route(`**/backend/api/notes/${id}`, (route) =>
    route.request().method() === "PATCH"
      ? route.fulfill({
          status: 409,
          json: { detail: "La page a été modifiée sur un autre appareil" },
        })
      : route.fallback(),
  );
  await texte.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.type(" Pas encore envoyé.");
  await ligne(page, titre).hover();
  await arbre(page)
    .getByRole("button", { name: `Supprimer « ${titre} »` })
    .click();
  await expect(toast(page, "Page non supprimée")).toBeVisible();
  await expect(texte).toContainText("Pas encore envoyé.");
  expect((await page.request.get(`/backend/api/notes/${id}`)).status()).toBe(
    200,
  );
});

test("double clic sur la corbeille : une seule page part ; les lignes gardent leur trait", async ({
  page,
}) => {
  const titres = [
    unique("Ligne un"),
    unique("Ligne deux"),
    unique("Ligne trois"),
  ];
  for (const title of titres) await creer(page, { title });
  await page.goto("/?view=notes");
  const recentes = page.getByRole("region", { name: "Récentes" });
  const premiere = recentes.getByRole("listitem").first();
  await expect(premiere).toContainText(titres[2]);
  expect(
    await recentes
      .getByRole("listitem")
      .nth(1)
      .evaluate((el) => getComputedStyle(el, "::before").zIndex),
  ).toBe("10");
  const demandes: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "DELETE") demandes.push(r.url());
  });
  await premiere.hover();
  await premiere
    .getByRole("button", { name: `Supprimer « ${titres[2]} »` })
    .last()
    .dblclick();
  await expect(toast(page, "Page mise à la corbeille")).toBeVisible();
  await expect(premiere).toContainText(titres[1]);
  await page.waitForTimeout(300);
  expect(demandes).toHaveLength(1);
  await expect(toast(page, "Page non supprimée")).toHaveCount(0);
});
