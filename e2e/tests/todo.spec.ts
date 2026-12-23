import { expect, type Page, test } from "@playwright/test";
import { addTodo, isoDay, toast, unique } from "./aide";

test.beforeEach(async ({ page }) => {
  await page.goto("/?view=todo");
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toBeVisible();
});

test("une date dans le texte devient un rappel et sort du titre", async ({
  page,
}) => {
  const title = unique("Payer EDF");
  await addTodo(page, `${title} demain 9h`);
  // Avant 5 h, « demain » compte depuis la nuit pas encore dormie : c'est alors « aujourd'hui ».
  await expect(
    toast(page, /Rappel posé : (demain|aujourd'hui) à\s9\sh/),
  ).toBeVisible();
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toBeVisible();
});

test("une répétition avec son jour (« chaque mois le 5 à 10h »)", async ({
  page,
}) => {
  const title = unique("Loyer");
  await addTodo(page, `${title} chaque mois le 5 à 10h`);
  await expect(
    toast(
      page,
      // Le 5 demain ou aujourd'hui se dit ainsi.
      /Rappel posé : (5 .*|demain|aujourd'hui) à\s10\sh, puis chaque mois/,
    ),
  ).toBeVisible();
  const row = page
    .getByRole("listitem")
    .filter({ has: page.getByRole("checkbox", { name: title, exact: true }) });
  await expect(row).toContainText("chaque mois");
});

test("cocher puis Annuler", async ({ page }) => {
  const title = unique("À cocher");
  await addTodo(page, title);
  const box = page.getByRole("checkbox", { name: title, exact: true });
  await box.click();
  await expect(box).toHaveAttribute("aria-checked", "true");
  await toast(page, /./)
    .getByRole("button", { name: "Annuler" })
    .first()
    .click();
  await expect(box).toHaveAttribute("aria-checked", "false");
});

test("un double-clic sur la corbeille ne supprime qu’une tâche", async ({
  page,
}) => {
  const a = unique("Première");
  const b = unique("Seconde");
  await addTodo(page, a);
  await addTodo(page, b);
  await page
    .getByRole("button", { name: `Supprimer ${a}`, exact: true })
    .dblclick({ force: true });
  await expect(
    page.getByRole("checkbox", { name: a, exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("checkbox", { name: b, exact: true }),
  ).toBeVisible();
  await expect(toast(page, "Tâche supprimée")).toHaveCount(1);
});

test("renommer une tâche, puis Échap la replie", async ({ page }) => {
  const title = unique("À renommer");
  const renamed = unique("Renommée");
  await addTodo(page, title);
  await page.getByRole("button", { name: title, exact: true }).click();
  const field = page.getByRole("textbox", { name: "Titre de la tâche" });
  await field.fill(renamed);
  await field.press("Enter");
  await expect(
    page.getByRole("checkbox", { name: renamed, exact: true }),
  ).toBeVisible();
  // La fiche est par-dessus la liste ; Échap la ferme et rend le focus à la ligne.
  await page.getByRole("textbox", { name: "Notes" }).press("Escape");
  await expect(
    page.getByRole("textbox", { name: "Titre de la tâche" }),
  ).toHaveCount(0);
});

test("la liste tient après un rechargement", async ({ page }) => {
  const title = unique("Persistante");
  await addTodo(page, title);
  await page.reload();
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toBeVisible();
});

test("en-tête de la Todo : jamais « 0 aujourd’hui »", async ({ page }) => {
  await page.goto("/?view=todo");
  const header = page
    .getByRole("heading", { name: "Todo", level: 1 })
    .locator("..");
  await expect(header).toContainText(
    /Rien pour aujourd'hui|[1-9]\d* aujourd'hui/,
  );
  await expect(header).not.toContainText(/(^|\D)0 aujourd'hui/);
});

const ligne = (page: Page, title: string) =>
  page
    .getByRole("listitem")
    .filter({ has: page.getByRole("checkbox", { name: title, exact: true }) });

test("une ligne ne montre que son échéance ; tout le reste est dans la fiche", async ({
  page,
}) => {
  const title = unique("Fiche");
  await addTodo(page, title);
  await expect(ligne(page, title)).not.toContainText("perso");
  await page.getByRole("button", { name: title, exact: true }).click();
  const fiche = page.getByRole("dialog");
  // Un réglage par ligne, enregistré en le quittant.
  await fiche.getByLabel("Priorité").selectOption("haute");
  await expect(ligne(page, title)).toContainText("priorité haute");
  await fiche.getByLabel("Projet").fill("Maison");
  await fiche.getByLabel("Projet").press("Enter");
  await fiche.getByLabel("Rappel", { exact: true }).fill(`${isoDay(3)}T09:30`);
  await fiche.getByLabel("Rappel", { exact: true }).press("Enter");
  await expect(ligne(page, title)).toContainText(/à\s9\sh\s30/);
  await fiche.getByLabel("Répéter le rappel").selectOption("semaine");
  await expect(ligne(page, title)).toContainText("chaque semaine");
  await fiche.getByRole("button", { name: "Retirer le rappel" }).click();
  await expect(ligne(page, title)).not.toContainText(/à\s9\sh\s30/);
  await fiche.getByRole("button", { name: "Fermer" }).click();
  await expect(fiche).toHaveCount(0);
  await page.reload();
  await page.getByRole("button", { name: title, exact: true }).click();
  await expect(fiche.getByLabel("Projet")).toHaveValue("maison");
});

test("la fiche : le Retour la ferme sans quitter la Todo, et « Supprimer » s’annule", async ({
  page,
}) => {
  const title = unique("À jeter");
  await addTodo(page, title);
  await page.getByRole("button", { name: title, exact: true }).click();
  const fiche = page.getByRole("dialog");
  await expect(fiche).toBeVisible();
  await page.goBack();
  await expect(fiche).toHaveCount(0);
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toBeVisible();
  await page.getByRole("button", { name: title, exact: true }).click();
  await fiche.getByRole("button", { name: "Supprimer la tâche" }).click();
  await expect(ligne(page, title)).toHaveCount(0);
  await toast(page, "Tâche supprimée")
    .getByRole("button", { name: "Annuler" })
    .click();
  await expect(ligne(page, title)).toBeVisible();
});

test("une tâche cochée reste un instant à sa place, puis rejoint « Fait », replié", async ({
  page,
}) => {
  const title = unique("Bientôt faite");
  await addTodo(page, title);
  const box = page.getByRole("checkbox", { name: title, exact: true });
  await box.click();
  await expect(box).toHaveAttribute("aria-checked", "true");
  await expect(box).toHaveCount(0, { timeout: 4000 });
  const fait = page.getByRole("region", { name: "Fait" });
  await fait.getByRole("button", { name: /^Afficher \d+/ }).click();
  await expect(box).toBeVisible();
});

test("projet : le menu filtre, la pastille le dit et rend toute la liste", async ({
  page,
}) => {
  const [a, b] = [unique("Au jardin"), unique("Au bureau")];
  for (const [title, project] of [
    [a, "jardin"],
    [b, "bureau"],
  ])
    await page.request.post("/backend/api/todos", { data: { title, project } });
  await page.reload();
  await page.getByRole("button", { name: "Projets et notifications" }).click();
  await page.getByRole("menuitemradio", { name: "jardin" }).click();
  await expect(ligne(page, a)).toBeVisible();
  await expect(ligne(page, b)).toHaveCount(0);
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toHaveAttribute("placeholder", "Ajouter à jardin…");
  await page.getByRole("button", { name: /^Projet jardin/ }).click();
  await expect(ligne(page, b)).toBeVisible();
});

test("les réglages d’ajout n’apparaissent qu’en écrivant", async ({ page }) => {
  const date = page.getByRole("button", { name: "Date", exact: true });
  await expect(date).toHaveCount(0);
  const field = page.getByRole("textbox", { name: "Nouvelle tâche" });
  await field.fill("Appeler demain 9h");
  await expect(
    page.getByRole("button", { name: /^Rappel détecté/ }),
  ).toBeVisible();
  await expect(date).toBeVisible();
  await page.getByRole("button", { name: /^Rappel détecté/ }).click();
  await expect(
    page.getByRole("button", { name: /^Rappel détecté/ }),
  ).toHaveCount(0);
  await expect(field).toBeFocused();
});

test("la fiche marque la tâche faite, puis la remet à faire ; une longue note se lit en entier", async ({
  page,
}) => {
  const title = unique("Finie");
  await addTodo(page, title);
  await page.getByRole("button", { name: title, exact: true }).click();
  const fiche = page.getByRole("dialog");
  const notes = fiche.getByRole("textbox", { name: "Notes" });
  await notes.fill("Un seul paragraphe, sans retour à la ligne. ".repeat(6));
  expect(
    await notes.evaluate((n) => n.scrollHeight - n.clientHeight),
  ).toBeLessThanOrEqual(1);
  await fiche.getByRole("button", { name: "Marquer comme faite" }).click();
  await expect(fiche).toHaveCount(0);
  await expect(toast(page, `Fait : ${title}`)).toBeVisible();
  const fait = page.getByRole("region", { name: "Fait" });
  await fait.getByRole("button", { name: /^Afficher/ }).click();
  await fait.getByRole("button", { name: title, exact: true }).click();
  await fiche.getByRole("button", { name: "Remettre à faire" }).click();
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toHaveAttribute("aria-checked", "false");
});

test("fiche : le menu des pages de notes se voit en entier", async ({
  page,
}) => {
  await page.route(/\/backend\/api\/notes$/, (route) =>
    route.fulfill({
      json: {
        notes: Array.from({ length: 12 }, (_, i) => ({
          id: `page-essai-${i}`,
          title: `Page ${i + 1}`,
          icon: "",
          parent: null,
        })),
      },
    }),
  );
  await page.reload(); // la liste des pages est lue une fois par ouverture
  const title = unique("À relier");
  await addTodo(page, title);
  await page.getByRole("button", { name: title, exact: true }).click();
  const fiche = page.getByRole("dialog");
  await fiche.getByText("Page de notes").scrollIntoViewIfNeeded();
  await fiche
    .getByRole("button", { name: /Aucune/ })
    .last()
    .click();
  const chercher = page.getByRole("textbox", { name: /page/i }).last();
  await expect(chercher).toBeVisible();
  await expect(page.getByText("Page 12", { exact: true })).toBeAttached();
  // Dessiné, pas seulement présent : la carte le coupait.
  expect(
    await chercher.evaluate((c) => {
      const r = c.getBoundingClientRect();
      const top = document.elementFromPoint(
        r.x + r.width / 2,
        r.y + r.height / 2,
      );
      return c === top || c.contains(top);
    }),
  ).toBe(true);
});

test("une demande de validation passe devant la fiche d’une tâche", async ({
  page,
}) => {
  const title = unique("Fiche ouverte");
  await addTodo(page, title);
  let demander: () => void = () => {};
  const pret = new Promise<void>((r) => (demander = r));
  await page.route("**/backend/api/confirm/**", (route) =>
    route.fulfill({ json: { ok: true } }),
  );
  await page.route("**/backend/api/events", async (route) => {
    await pret;
    await route.fulfill({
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
    });
  });
  await page.reload();
  await page.getByRole("button", { name: title, exact: true }).click();
  const fiche = page.getByRole("dialog", { name: `Tâche : ${title}` });
  await expect(fiche).toBeVisible();
  demander();
  const demande = page.getByRole("dialog", { name: "Demande de validation" });
  await expect(demande).toBeVisible();
  await page.waitForTimeout(500);
  await page.keyboard.press("Escape");
  await expect(demande).toHaveCount(0);
  await expect(fiche).toBeVisible();
});
