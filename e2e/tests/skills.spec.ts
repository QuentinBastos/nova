import { type Page, expect, test } from "@playwright/test";
import { conversationsSimulees, toast, unique } from "./aide";

// Skills du menu « / » : recettes de l'utilisateur (vrai Nova des tests), et skills de Claude Code (simulées, il n'est pas
// installé ici).
const champ = (page: Page) =>
  page.getByRole("textbox", { name: "Message à Nova" });
const menu = (page: Page) => page.getByRole("listbox", { name: "Commandes" });
const feuille = (page: Page, nom: string | RegExp = "Skills") =>
  page.getByRole("dialog", { name: nom, exact: true });

async function demandes(page: Page) {
  const recues: { text: string; mode?: string; skill?: boolean }[] = [];
  await page.route("**/backend/api/chat", (route) => {
    const { text, mode, skill } = route.request().postDataJSON();
    recues.push({ text, mode, skill });
    return route.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: `data: ${JSON.stringify({ type: "done", engine: "IA locale" })}\n\n`,
    });
  });
  return recues;
}
const simuler = (page: Page, recipes: object[], claude: object[]) =>
  page.route("**/backend/api/skills*", (route) =>
    route.fulfill({ json: { recipes, claude, loading: false } }),
  );
/** Cerveau choisi dans ces tests : « IA locale ». */
const LOCALE = "mac_only";
/** Le Studio connaît le mode de Nova : avant, il ne choisit jamais Claude lui-même (ce pourrait être Privé). */
const pret = async (page: Page) => {
  await page.goto("/?new=chat");
  await expect(
    page.getByRole("button", { name: /^Cerveau : IA locale/ }),
  ).toBeVisible();
};
const ouvrir = async (page: Page) => {
  await page.goto("/?new=chat");
  await champ(page).fill("/skills");
  await champ(page).press("Enter");
  await expect(feuille(page)).toBeVisible();
};

test("créer une recette, la lancer, la modifier, la supprimer puis annuler", async ({
  page,
}) => {
  const recues = await demandes(page);
  const nom = unique("Relis bien").toLowerCase().replace(/ /g, "-");
  await ouvrir(page);
  await feuille(page).getByRole("button", { name: "Nouvelle recette" }).click();
  const editeur = feuille(page, "Nouvelle recette");
  await editeur.getByRole("textbox", { name: "Nom" }).fill("clear");
  await editeur
    .getByRole("textbox", { name: "Consigne" })
    .fill("Corrige les fautes.");
  await editeur.getByRole("button", { name: "Enregistrer" }).click();
  await expect(editeur.getByRole("alert")).toContainText("déjà une commande");
  await editeur.getByRole("textbox", { name: "Nom" }).fill(nom);
  await editeur
    .getByRole("textbox", { name: "Description" })
    .fill("Corrige un texte");
  await editeur.getByRole("button", { name: "Enregistrer" }).click();
  await expect(toast(page, "enregistrée")).toBeVisible();

  // Toucher sa ligne l'écrit dans le champ, prête à être complétée.
  await feuille(page)
    .getByRole("button", { name: new RegExp(`^/${nom}`) })
    .click();
  await expect(feuille(page)).toHaveCount(0);
  await expect(champ(page)).toHaveValue(`/${nom} `);
  await expect(champ(page)).toBeFocused();
  await champ(page).fill(`/${nom} Bonjour a tous`);
  await champ(page).press("Enter");
  await expect.poll(() => recues.length).toBe(1);
  expect(recues[0].text).toBe(`/${nom} Bonjour a tous`);

  // Dans le menu : par son nom ou un mot de sa description ; écrite en entier, Entrée la lance.
  await champ(page).fill("/corr");
  await expect(menu(page)).toContainText(`/${nom}`);
  await champ(page).fill(`/${nom}`);
  await champ(page).press("Enter");
  await expect.poll(() => recues.length).toBe(2);

  await champ(page).fill("/skills");
  await champ(page).press("Enter");
  await feuille(page)
    .getByRole("button", { name: `Modifier /${nom}` })
    .click();
  const modif = feuille(page, `Modifier /${nom}`);
  await modif.getByRole("button", { name: "Supprimer" }).click();
  await expect(
    feuille(page).getByRole("button", { name: `Modifier /${nom}` }),
  ).toHaveCount(0);
  await toast(page, "supprimée")
    .getByRole("button", { name: "Annuler" })
    .click();
  await expect(
    feuille(page).getByRole("button", { name: `Modifier /${nom}` }),
  ).toBeVisible();
  await page.request.delete(`/backend/api/recipes/${nom}`);
});

test("recette pas enregistrée : elle attend, même si on en ouvre une autre ; Retour ramène à la liste", async ({
  page,
}) => {
  const nom = unique("Gardee").toLowerCase().replace(/ /g, "-");
  await page.request.put("/backend/api/recipes", {
    data: { name: nom, text: "Consigne enregistrée." },
  });
  await ouvrir(page);
  await feuille(page).getByRole("button", { name: "Nouvelle recette" }).click();
  const editeur = feuille(page, "Nouvelle recette");
  await editeur.getByRole("textbox", { name: "Nom" }).fill("brouillon");
  await editeur.getByRole("textbox", { name: "Consigne" }).fill("Long texte.");
  await page.goBack();
  await expect(editeur).toHaveCount(0);
  await expect(feuille(page)).toBeVisible();
  // Une autre est ouverte, vidée puis quittée : aucune des deux n'est perdue.
  await feuille(page)
    .getByRole("button", { name: `Modifier /${nom}` })
    .click();
  const modif = feuille(page, `Modifier /${nom}`);
  await modif.getByRole("textbox", { name: "Consigne" }).fill("Autre chose");
  await page.keyboard.press("Escape");
  await expect(modif).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(feuille(page)).toHaveCount(0);
  await champ(page).fill("/skills");
  await champ(page).press("Enter");
  const attente = feuille(page).getByRole("button", {
    name: /Pas encore enregistrée/,
  });
  await expect(attente).toHaveCount(2);
  // Supprimée puis annulée : c'est la recette enregistrée qui revient, pas ce qui s'écrivait.
  await attente.filter({ hasText: nom }).click();
  await modif.getByRole("button", { name: "Supprimer" }).click();
  await toast(page, `/${nom} supprimée`)
    .getByRole("button", { name: "Annuler" })
    .click();
  await feuille(page)
    .getByRole("button", { name: `Modifier /${nom}` })
    .click();
  await expect(modif.getByRole("textbox", { name: "Consigne" })).toHaveValue(
    "Consigne enregistrée.",
  );
  await modif.getByRole("button", { name: "Retour aux skills" }).click();
  await attente.click();
  await expect(editeur.getByRole("textbox", { name: "Consigne" })).toHaveValue(
    "Long texte.",
  );
  await editeur.getByRole("textbox", { name: "Nom" }).fill("");
  await editeur.getByRole("textbox", { name: "Consigne" }).fill("");
  await editeur.getByRole("button", { name: "Retour aux skills" }).click();
  await expect(attente).toHaveCount(0);
  await page.request.delete(`/backend/api/recipes/${nom}`);
});

test("skills de Claude : montrées quand on tape leur nom, et la demande part à Claude", async ({
  page,
}) => {
  const recues = await demandes(page);
  await simuler(
    page,
    [{ name: "pdf-court", description: "Résume un PDF", text: "x" }],
    [
      { name: "pdf", description: "Lire et créer des PDF" },
      { name: "design:ux-copy", description: "Textes d'interface" },
      ...Array.from({ length: 12 }, (_, i) => ({
        name: `lot:essai-${i}`,
        description: "",
      })),
    ],
  );
  await pret(page);
  await champ(page).fill("/");
  await expect(menu(page)).toContainText("/pdf-court");
  await expect(
    menu(page).getByRole("option", { name: /^\/pdf Lire/ }),
  ).toHaveCount(0);
  await champ(page).fill("/essai");
  await expect(menu(page).getByRole("option")).toHaveCount(8);
  await champ(page).fill("/ux");
  await champ(page).press("Enter");
  await expect(champ(page)).toHaveValue("/design:ux-copy ");
  await champ(page).fill("/design:ux-copy Bouton d'envoi");
  await champ(page).press("Enter");
  await expect.poll(() => recues.length).toBe(1);
  expect(recues[0]).toEqual({
    text: "/design:ux-copy Bouton d'envoi",
    mode: LOCALE,
    skill: true,
  });
  await expect(
    page.getByRole("button", { name: "Arrêter", exact: true }),
  ).toHaveCount(0);
  // Une recette, elle, part au cerveau choisi.
  await champ(page).fill("/pdf-court rapport");
  await champ(page).press("Enter");
  await expect.poll(() => recues.length).toBe(2);
  expect(recues[1]).toMatchObject({ mode: LOCALE, skill: false });

  await champ(page).fill("/skills");
  await champ(page).press("Enter");
  await feuille(page)
    .getByRole("searchbox", { name: "Rechercher une skill" })
    .fill("interface");
  const claude = feuille(page).getByRole("region", {
    name: "Skills de Claude",
  });
  await expect(claude.getByRole("listitem")).toHaveCount(1);
  await expect(feuille(page)).toContainText("Aucune recette ne correspond");
});

test("mode Privé : les skills de Claude ne sont pas proposées", async ({
  page,
}) => {
  const recues = await demandes(page);
  await conversationsSimulees(page, ["Une"]);
  await simuler(page, [], [{ name: "pdf", description: "Lire des PDF" }]);
  await page.addInitScript(() => {
    window.EventSource = class extends EventTarget {
      static CLOSED = 2;
      readyState = 1;
      constructor() {
        super();
        (window as unknown as { direct: object }).direct = this;
      }
      close() {}
    } as unknown as typeof EventSource;
  });
  await page.goto("/?new=chat");
  const etat = await (await page.request.get("/backend/api/status")).json();
  await page.evaluate(
    (e) =>
      (
        window as unknown as {
          direct: { onmessage: (m: { data: string }) => void };
        }
      ).direct.onmessage({ data: JSON.stringify(e) }),
    { ...etat, type: "status", mode: "prive" },
  );
  await expect(
    page.getByRole("button", { name: /^Cerveau : Privé/ }),
  ).toBeVisible();
  await champ(page).fill("/pdf");
  await expect(menu(page)).toHaveCount(0);
  await champ(page).fill("/pdf rapport");
  await champ(page).press("Enter");
  await expect.poll(() => recues.length).toBe(1);
  expect(recues[0]).toMatchObject({ mode: "prive", skill: false });
  await champ(page).fill("/skills");
  await champ(page).press("Enter");
  await expect(feuille(page)).toBeVisible();
  await expect(
    feuille(page).getByRole("region", { name: "Skills de Claude" }),
  ).toHaveCount(0);
});

test("skill de Claude : envoyée avant l'arrivée de la liste, « Réessayer » la renvoie à Claude ; pendant une réponse, elle attend dans le champ", async ({
  page,
}) => {
  let donner = () => {};
  let lente = true;
  await page.route("**/backend/api/skills*", async (route) => {
    if (lente) await new Promise<void>((ok) => (donner = ok));
    return route.fulfill({
      json: {
        recipes: [{ name: "relis", description: "Relire", text: "x" }],
        claude: [{ name: "pdf", description: "Lire des PDF" }],
        loading: false,
      },
    });
  });
  const envois: boolean[] = [];
  let laisser = () => {};
  let retenir = false;
  await page.route("**/backend/api/chat", async (route) => {
    envois.push(route.request().postDataJSON().skill);
    if (retenir) await new Promise<void>((ok) => (laisser = ok));
    return route.abort();
  });
  await pret(page);
  await champ(page).fill("/pdf rapport");
  await champ(page).press("Enter");
  await expect(champ(page)).toHaveValue("/pdf rapport");
  expect(envois).toEqual([]);
  lente = false;
  donner();
  await expect.poll(() => envois).toEqual([true]);
  await page.getByRole("button", { name: "Réessayer" }).click();
  await expect.poll(() => envois).toEqual([true, true]);

  await conversationsSimulees(page, ["Une"]);
  let refuser = () => {};
  await page.route("**/backend/api/chat/essai-0/add", async (route) => {
    await new Promise<void>((ok) => (refuser = ok));
    return route.abort();
  });
  await page.goto("/?c=essai-0");
  await expect(
    page.getByRole("button", { name: /^Cerveau : IA locale/ }),
  ).toBeVisible();
  retenir = true;
  await champ(page).fill("Bonjour");
  await champ(page).press("Enter");
  await expect.poll(() => envois).toEqual([true, true, false]);
  await champ(page).fill("/pdf rapport");
  await champ(page).press("Enter");
  await expect(toast(page, "Une skill se lance seule")).toBeVisible();
  await expect(champ(page)).toHaveValue("/pdf rapport");

  // Un message pas parti revient dans le champ, derrière la feuille : choisir une recette ne l'efface pas.
  await champ(page).fill("Et les tests");
  await champ(page).press("Enter");
  await expect(champ(page)).toHaveValue("");
  await champ(page).fill("/skills");
  await champ(page).press("Enter");
  await expect(feuille(page)).toBeVisible();
  refuser();
  await expect(page.getByPlaceholder("Ajoute un message…")).toHaveValue(
    "Et les tests",
  );
  await feuille(page)
    .getByRole("button", { name: /^\/relis/ })
    .click();
  await expect(champ(page)).toHaveValue("/relis Et les tests");

  // Rendu devant une skill qui attendait : elle reste en tête, sinon elle ne se lancerait plus.
  await champ(page).fill("En couleur");
  await champ(page).press("Enter");
  await expect(champ(page)).toHaveValue("");
  await champ(page).fill("/pdf rapport");
  refuser();
  await expect(champ(page)).toHaveValue("/pdf rapport\n\nEn couleur");
  laisser();
});

test("première liste de Claude : le message ne part pas dans une autre conversation ouverte entre-temps", async ({
  page,
}) => {
  const recues = await demandes(page);
  let prete = false;
  await page.route("**/backend/api/skills*", (route) =>
    route.fulfill({
      json: {
        recipes: [],
        claude: prete ? [{ name: "pdf", description: "Lire des PDF" }] : [],
        loading: !prete,
      },
    }),
  );
  await conversationsSimulees(page, ["Une", "Deux"]);
  await pret(page);
  await champ(page).fill("/pdf rapport");
  await champ(page).press("Enter");
  await expect(toast(page, "Claude donne sa liste")).toBeVisible();
  await page.getByRole("button", { name: "Deux", exact: true }).click();
  await expect(page.getByText("Message de essai-1")).toBeVisible();
  prete = true;
  const relue = page.waitForResponse("**/backend/api/skills*");
  await page.evaluate(() => window.dispatchEvent(new Event("nova:skills")));
  await relue;
  await page.waitForTimeout(500);
  expect(recues).toEqual([]);
  await expect(champ(page)).toHaveValue("/pdf rapport");
});

test("recette dont le nom commence une commande : Entrée lance la recette", async ({
  page,
}) => {
  const recues = await demandes(page);
  await simuler(
    page,
    [{ name: "comp", description: "Comparer", text: "x" }],
    [],
  );
  await pret(page);
  await champ(page).fill("/comp");
  await expect(menu(page).getByRole("option").first()).toContainText("/comp ");
  await expect(menu(page)).toContainText("/compact");
  await champ(page).press("Enter");
  await expect.poll(() => recues.map((r) => r.text)).toEqual(["/comp"]);
});

test("première liste de Claude : la skill attend qu'il la donne, puis part ; une recette n'attend pas", async ({
  page,
}) => {
  const recues = await demandes(page);
  let prete = false;
  await page.route("**/backend/api/skills*", (route) =>
    route.fulfill({
      json: {
        recipes: [{ name: "relis", description: "Relire", text: "x" }],
        claude: prete ? [{ name: "pdf", description: "Lire des PDF" }] : [],
        loading: !prete,
      },
    }),
  );
  await pret(page);
  await champ(page).fill("/relis Bonjour");
  await expect(menu(page)).toHaveCount(0);
  await champ(page).press("Enter");
  await expect
    .poll(() => recues)
    .toEqual([{ text: "/relis Bonjour", mode: LOCALE, skill: false }]);
  await expect(
    page.getByRole("button", { name: "Arrêter", exact: true }),
  ).toHaveCount(0);

  await champ(page).fill("/pdf rapport");
  await champ(page).press("Enter");
  await expect(toast(page, "Claude donne sa liste")).toBeVisible();
  await expect(champ(page)).toHaveValue("/pdf rapport");
  expect(recues).toHaveLength(1);
  prete = true;
  await page.evaluate(() => window.dispatchEvent(new Event("nova:skills")));
  await expect
    .poll(() => recues[1])
    .toEqual({ text: "/pdf rapport", mode: LOCALE, skill: true });
  await expect(champ(page)).toHaveValue("");
});
