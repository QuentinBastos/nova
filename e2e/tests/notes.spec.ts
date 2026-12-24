import { type Page, expect, test } from "@playwright/test";
import { unique } from "./aide";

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
  await resultats.getByRole("button").click();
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
