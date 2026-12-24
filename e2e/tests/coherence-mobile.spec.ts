import { type Page, expect, test } from "@playwright/test";
import {
  carte,
  conversationsSimulees,
  image,
  ticketsSimules,
  toast,
  unique,
} from "./aide";

// Ce qui vaut pour toute l'appli au téléphone : Retour remonte d'un cran, un lien s'ouvre devant ce qui était ouvert,
// et rien de ce qui flotte en bas ne couvre un bouton.
const onglet = (page: Page, nom: RegExp) =>
  page
    .getByRole("navigation", { name: "Navigation" })
    .getByRole("button", { name: nom });
const reglages = (page: Page) =>
  page.getByRole("dialog").filter({ has: page.locator("#settings-title") });
/** Notification touchée : le service worker dit à la page déjà ouverte où aller. */
const notification = (page: Page, url: string) =>
  page.evaluate((u) => {
    navigator.serviceWorker.dispatchEvent(
      new MessageEvent("message", { data: { type: "nova-open", url: u } }),
    );
  }, url);

async function reglagesDepuisLaTodo(page: Page) {
  await page.goto("/?view=chat");
  await onglet(page, /^Todo/).click();
  await expect(
    page.getByRole("heading", { name: "Todo", level: 1 }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Conversations et machines" })
    .filter({ visible: true })
    .click();
  await page.getByRole("button", { name: /^Réglages/ }).click();
  await expect(reglages(page)).toBeVisible();
}

test("Réglages : Retour remonte d'une page, puis les ferme sans changer de vue", async ({
  page,
}) => {
  await reglagesDepuisLaTodo(page);
  const titre = page.locator("#settings-title");
  await reglages(page)
    .getByRole("button", { name: /^Entretien et/ })
    .click();
  await reglages(page)
    .getByRole("button", { name: /^Copie ailleurs/ })
    .click();
  await expect(titre).toHaveText("Copie ailleurs");
  await page.goBack();
  await expect(titre).toHaveText("Entretien");
  await page.goBack();
  await expect(titre).toHaveText("Réglages");
  await page.goBack();
  await expect(reglages(page)).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Todo", level: 1 }),
  ).toBeVisible();
});

test("Réglages fermés par la croix depuis une page intérieure : Retour revient à la vue d'avant", async ({
  page,
}) => {
  await reglagesDepuisLaTodo(page);
  await reglages(page)
    .getByRole("button", { name: /^Entretien et/ })
    .click();
  await reglages(page)
    .getByRole("button", { name: /^Copie ailleurs/ })
    .click();
  await reglages(page)
    .getByRole("button", { name: "Fermer les réglages" })
    .click();
  await expect(reglages(page)).toHaveCount(0);
  await page.waitForTimeout(300); // les entrées des Réglages s'en vont
  await page.goBack();
  await expect(
    page.getByRole("textbox", { name: "Message à Nova" }),
  ).toBeVisible();
});

test("notification touchée pendant les Réglages : sa vue s'ouvre devant, Retour ne les rouvre pas", async ({
  page,
}) => {
  await reglagesDepuisLaTodo(page);
  await notification(page, "/?view=notes");
  await expect(reglages(page)).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Notes", level: 1 }),
  ).toBeVisible();
  await page.goBack();
  await expect(
    page.getByRole("heading", { name: "Todo", level: 1 }),
  ).toBeVisible();
  await expect(reglages(page)).toHaveCount(0);
});

test("notification depuis une page intérieure des Réglages : un seul Retour rend la vue, un second celle d'avant", async ({
  page,
}) => {
  await reglagesDepuisLaTodo(page);
  await reglages(page)
    .getByRole("button", { name: /^Entretien et/ })
    .click();
  await reglages(page)
    .getByRole("button", { name: /^Copie ailleurs/ })
    .click();
  await expect(page.locator("#settings-title")).toHaveText("Copie ailleurs");
  await notification(page, "/?view=notes");
  await expect(
    page.getByRole("heading", { name: "Notes", level: 1 }),
  ).toBeVisible();
  await page.goBack();
  await expect(
    page.getByRole("heading", { name: "Todo", level: 1 }),
  ).toBeVisible();
  await page.goBack();
  await expect(
    page.getByRole("textbox", { name: "Message à Nova" }),
  ).toBeVisible();
});

test("notification de mise à jour dans les Réglages : « ‹ Réglages » mène à la liste", async ({
  page,
}) => {
  await reglagesDepuisLaTodo(page);
  await reglages(page)
    .getByRole("button", { name: /^Entretien et/ })
    .click();
  await reglages(page)
    .getByRole("button", { name: /^Copie ailleurs/ })
    .click();
  await notification(page, "/?settings=maintenance");
  const titre = page.locator("#settings-title");
  await expect(titre).toHaveText("Entretien");
  await reglages(page)
    .getByRole("button", { name: "Réglages", exact: true })
    .click();
  await expect(titre).toHaveText("Réglages");
});

test("fiche d'un ticket ouverte : la mise à jour ouvre les Réglages, qui restent ; une autre vue se quitte d'un Retour", async ({
  page,
}) => {
  await ticketsSimules(page, [carte(12, "Ranger le garage")]);
  await page.goto("/?view=tickets");
  const ouvrir = () =>
    page
      .getByRole("button", { name: /Ranger le garage/ })
      .filter({ visible: true })
      .first()
      .click();
  await ouvrir();
  const fiche = page
    .getByRole("dialog")
    .filter({ hasText: "Confier à Claude" });
  await expect(fiche).toBeVisible();
  await notification(page, "/?settings=maintenance");
  await expect(reglages(page)).toBeVisible();
  await expect(fiche).toHaveCount(0);
  await page.waitForTimeout(600); // le retour arrière de la fiche les refermait
  await expect(page.locator("#settings-title")).toHaveText("Entretien");
  await page.goBack();
  await expect(reglages(page)).toHaveCount(0);

  await ouvrir();
  await expect(fiche).toBeVisible();
  await notification(page, "/?view=today");
  await expect(
    page.getByRole("heading", { name: "Aujourd'hui", level: 1 }),
  ).toBeVisible();
  await page.goBack();
  await expect(
    page.getByRole("heading", { name: "Tickets", level: 1 }),
  ).toBeVisible();
  expect(new URL(page.url()).search).toBe("");
});

test("fiche d'un ticket avec un brouillon : une notification demande avant de le perdre", async ({
  page,
}) => {
  await ticketsSimules(page, [carte(12, "Ranger le garage")]);
  await page.goto("/?ticket=12");
  const fiche = page.getByRole("dialog");
  await expect(fiche.getByText("Ranger le garage").first()).toBeVisible();
  await fiche.getByRole("button", { name: "Activité et journal" }).click();
  const champ = fiche.getByRole("textbox", { name: "Note au journal" });
  await champ.fill("Pas fini d'écrire");
  // La même fiche : rien ne se perd, rien à demander.
  let demandes = 0;
  page.on("dialog", () => demandes++);
  const lue = page.waitForTimeout(400);
  await notification(page, "/?ticket=12");
  await lue;
  expect(demandes).toBe(0);
  await expect(champ).toHaveValue("Pas fini d'écrire");
  page.once("dialog", (d) => void d.dismiss());
  await notification(page, "/?view=todo");
  await expect(champ).toHaveValue("Pas fini d'écrire");
  page.once("dialog", (d) => void d.accept());
  await notification(page, "/?view=todo");
  await expect(fiche).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Todo", level: 1 }),
  ).toBeVisible();
});

test("page de notes : Retour ferme la fenêtre, pas la page ; « Annuler » a le focus", async ({
  page,
}) => {
  const titre = unique("Page à garder");
  const { id } = await (
    await page.request.post("/backend/api/notes", {
      data: { source: "texte", title: titre, markdown: "Du texte" },
    })
  ).json();
  await page.goto("/?view=notes");
  await page
    .getByRole("region", { name: "Pages" })
    .getByRole("button", { name: new RegExp(`^${titre}`) })
    .click();
  const champ = page.getByRole("textbox", { name: "Titre de la page" });
  await expect(champ).toHaveValue(titre);
  const demander = async () => {
    await page
      .getByRole("button", { name: "Actions de la page" })
      .filter({ visible: true })
      .click();
    await page.getByRole("menuitem", { name: /^Supprimer/ }).click();
  };
  await demander();
  const fenetre = page.getByRole("dialog", { name: /^Supprimer/ });
  await expect(fenetre.getByText("Annuler", { exact: true })).toBeFocused();
  const rouge = (await fenetre
    .getByRole("button", { name: "Supprimer", exact: true })
    .boundingBox())!;
  expect(rouge.height).toBeGreaterThanOrEqual(44);
  await page.goBack();
  await expect(fenetre).toHaveCount(0);
  await expect(champ).toHaveValue(titre);
  await demander();
  await fenetre.getByRole("button", { name: "Supprimer", exact: true }).click();
  await expect(toast(page, "Page mise à la corbeille")).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Notes", level: 1 }),
  ).toBeVisible();
  await page.waitForTimeout(400); // un retour arrière en retard rouvrait la page supprimée
  await expect(champ).toHaveCount(0);
  await page.request.delete(`/backend/api/notes/trash/${id}`);
});

test("panneau Session : une feuille comme les autres, Retour la ferme", async ({
  page,
}) => {
  await conversationsSimulees(page, ["Plan du week-end"]);
  await page.goto("/?c=essai-0");
  await expect(page.getByText("Message de essai-0")).toBeVisible();
  await page.getByRole("button", { name: "Session", exact: true }).click();
  const feuille = page.getByRole("dialog", { name: "Session" });
  await expect(feuille.getByRole("heading", { name: "Session" })).toBeVisible();
  await expect(
    feuille.getByRole("button", { name: "Actualiser" }),
  ).toBeVisible();
  await page.goBack();
  await expect(feuille).toHaveCount(0);
  await expect(page.getByText("Message de essai-0")).toBeVisible();
});

test("« Nouveau ticket » en paysage : la croix et « Créer le ticket » restent accessibles", async ({
  page,
}) => {
  await ticketsSimules(page, [carte(1, "Un ticket")]);
  await page.setViewportSize({ width: 800, height: 360 });
  await page.goto("/?view=tickets");
  await expect(page.getByText("Un ticket").first()).toBeVisible();
  await page.keyboard.press("n");
  const fenetre = page.getByRole("dialog", { name: "Nouveau ticket" });
  await expect(
    fenetre.getByRole("button", { name: "Fermer" }).last(),
  ).toBeInViewport({ ratio: 1 });
  const creer = fenetre.getByRole("button", { name: "Créer le ticket" });
  await creer.scrollIntoViewIfNeeded();
  await expect(creer).toBeInViewport({ ratio: 1 });
});

test("mise à jour proposée : ni le mini-lecteur ni le micro des Notes ne couvrent son bouton", async ({
  page,
}) => {
  await page.route("**/backend/api/update?*", (r) =>
    r.fulfill({ json: { supported: true, behind: 2 } }),
  );
  await page.route("**/backend/api/spotify/**", (r) => {
    const path = new URL(r.request().url()).pathname.split("/").pop();
    if (path === "status")
      return r.fulfill({ json: { linked: true, client_id: "x" } });
    if (path === "player")
      return r.fulfill({
        json: {
          playing: true,
          progress_ms: 1000,
          item: {
            name: "Morceau",
            artists: "Groupe",
            uri: "spotify:track:a",
            image: "",
            duration_ms: 200000,
          },
          device: { id: "a", name: "Enceinte", type: "Speaker", volume: 50 },
        },
      });
    return r.fulfill({ json: [] });
  });
  await page.goto("/?view=notes");
  const lecteur = page.getByRole("button", { name: "Pause", exact: true });
  await expect(lecteur).toBeVisible();
  const bandeau = page
    .locator(".above-tabs")
    .filter({ hasText: /mise à jour/i });
  const bouton = bandeau.getByRole("button").first();
  await expect(bouton).toBeVisible();
  const micro = page.getByRole("button", {
    name: "Enregistrer un cours ou une réunion",
  });
  const bas = async (l: typeof bouton) => {
    const b = (await l.boundingBox())!;
    return b.y + b.height;
  };
  await expect
    .poll(async () => (await lecteur.boundingBox())!.y - (await bas(bouton)))
    .toBeGreaterThan(0);
  const m = micro.filter({ visible: true });
  await expect
    .poll(async () => (await bouton.boundingBox())!.y - (await bas(m)))
    .toBeGreaterThanOrEqual(0);
});

test("mise à jour et question de Claude ensemble : l'une sur l'autre, au-dessus des onglets", async ({
  page,
}) => {
  await page.route("**/backend/api/update?*", (r) =>
    r.fulfill({ json: { supported: true, behind: 2 } }),
  );
  await page.route("**/backend/api/events", (r) =>
    r.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: `retry: 600000\ndata: ${JSON.stringify({
        type: "agent_question",
        id: "q-essai",
        conversation_id: "essai-0",
        title: "Essai",
        questions: [
          {
            question: "Quelle base ?",
            header: "Base",
            options: [{ label: "SQLite" }, { label: "Postgres" }],
          },
        ],
      })}\n\n`,
    }),
  );
  await page.goto("/?view=notes");
  const question = page.getByRole("region", {
    name: "Question de Claude Code",
  });
  await expect(question).toBeVisible();
  const maj = page
    .locator(".above-tabs")
    .filter({ hasText: /mise à jour/i })
    .getByRole("button")
    .first();
  await expect(maj).toBeVisible();
  const boite = async (l: typeof maj) => (await l.boundingBox())!;
  await expect
    .poll(async () => {
      const m = await boite(maj);
      return (await boite(question)).y - m.y - m.height;
    })
    .toBeLessThan(24);
  const q = await boite(question);
  const nav = await boite(page.getByRole("navigation", { name: "Navigation" }));
  expect(q.y + q.height).toBeLessThanOrEqual(nav.y);
});

test("page rechargée Réglages ouverts : un seul Retour rend la vue d'avant", async ({
  page,
}) => {
  await reglagesDepuisLaTodo(page);
  await reglages(page)
    .getByRole("button", { name: /^Entretien et/ })
    .click();
  await expect(page.locator("#settings-title")).toHaveText("Entretien");
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Todo", level: 1 }),
  ).toBeVisible();
  await expect(reglages(page)).toHaveCount(0);
  await page.waitForTimeout(400); // les entrées des Réglages s'en vont
  await page.goBack();
  await expect(
    page.getByRole("textbox", { name: "Message à Nova" }),
  ).toBeVisible();
});

test("Notes au téléphone : la couverture va d'un bord à l'autre, son menu se touche ; une page se balaie", async ({
  page,
}) => {
  const titre = unique("Photo du haut");
  const { id } = await (
    await page.request.post("/backend/api/notes", {
      data: { source: "texte", title: titre, markdown: "Du texte." },
    })
  ).json();
  await page.goto(`/?view=notes&note=${id}`);
  await page
    .getByRole("button", { name: "Actions de la page" })
    .filter({ visible: true })
    .click();
  const choix = page.waitForEvent("filechooser");
  await page.getByRole("menuitem", { name: "Ajouter une couverture" }).click();
  await (
    await choix
  ).setFiles({
    name: "vue.png",
    mimeType: "image/png",
    buffer: image(200, 200),
  });
  const couverture = page.locator('main img[src*="couverture-"]');
  await expect(couverture).toBeVisible();
  const c = (await couverture.boundingBox())!;
  expect(c.x).toBe(0);
  expect(c.width).toBe(page.viewportSize()!.width);
  await expect(
    page.getByRole("button", { name: "Couverture de la page" }),
  ).toHaveCSS("opacity", "1");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);

  await page.goto("/?view=notes");
  const ligne = page
    .getByRole("region", { name: "Pages" })
    .getByRole("listitem")
    .filter({ hasText: titre });
  const b = (await ligne.boundingBox())!;
  const cdp = await page.context().newCDPSession(page);
  const [x, y] = [b.x + b.width - 40, b.y + b.height / 2];
  const doigt = (type: string, at: number) =>
    cdp.send("Input.dispatchTouchEvent", {
      type: type as "touchStart",
      touchPoints: type === "touchEnd" ? [] : [{ x: at, y }],
    });
  await doigt("touchStart", x);
  for (let i = 1; i <= 6; i++) await doigt("touchMove", x - i * 25);
  await doigt("touchEnd", x - 150);
  await page.waitForTimeout(350);
  await ligne
    .getByRole("button", { name: `Supprimer « ${titre} »` })
    .first()
    .click();
  await expect(toast(page, "Page mise à la corbeille")).toBeVisible();
  await expect(ligne).toHaveCount(0);
});

test("Chat au téléphone : Envoyer et Arrêter côte à côte pendant une réponse, faciles à toucher", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const vrai = window.fetch.bind(window);
    window.fetch = (input, init) => {
      const url = String(input instanceof Request ? input.url : input);
      if (!url.endsWith("/backend/api/chat")) return vrai(input, init);
      const corps = new ReadableStream({
        start(c) {
          const dire = (ev: object) =>
            c.enqueue(
              new TextEncoder().encode(`data: ${JSON.stringify(ev)}\n\n`),
            );
          dire({ type: "conversation", conversation_id: "essai-flux" });
          dire({ type: "token", text: "Je regarde." });
        },
      });
      return Promise.resolve(
        new Response(corps, {
          headers: { "Content-Type": "text/event-stream" },
        }),
      );
    };
  });
  await page.route("**/backend/api/chat/essai-flux/add", (r) =>
    r.fulfill({ json: { ok: true } }),
  );
  await page.goto("/?new=chat");
  const champ = page.getByRole("textbox", { name: "Message à Nova" });
  const envoyer = page.getByRole("button", { name: "Envoyer", exact: true });
  const arreter = page.getByRole("button", { name: "Arrêter", exact: true });
  await champ.fill("Range mes fichiers");
  await envoyer.click();
  await expect(page.getByText("Je regarde.")).toBeVisible();
  await champ.fill("Laisse les photos, et tout ce qui date de cette année");
  const e = (await envoyer.boundingBox())!;
  const a = (await arreter.boundingBox())!;
  expect(e.x + e.width).toBeLessThanOrEqual(a.x);
  expect(a.x + a.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  expect((await champ.boundingBox())!.width).toBeGreaterThan(90);
  await envoyer.click();
  const attente = page.getByRole("list", { name: "Messages en attente" });
  await expect(attente).toBeInViewport();
  await expect(attente).toContainText("Laisse les photos");
});
