import { expect, test, type Page } from "@playwright/test";
import {
  addTodo,
  carte,
  conversationsSimulees,
  isoDay,
  ticketsSimules,
  toast,
  unique,
} from "./aide";

// Téléphone (412 × 915) : rien ne déborde en largeur, la barre d'onglets mène aux vues, une tâche s'ajoute.
for (const view of ["today", "todo", "notes", "chat"]) {
  test(`aucun débordement horizontal (${view})`, async ({ page }) => {
    await page.goto(`/?view=${view}`);
    await page.waitForLoadState("networkidle");
    const width = await page.evaluate(
      () => document.documentElement.scrollWidth,
    );
    expect(width).toBeLessThanOrEqual(412);
  });
}

test("ajouter une tâche au téléphone", async ({ page }) => {
  await page.goto("/?view=todo");
  const title = unique("Au téléphone");
  await addTodo(page, title);
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toBeVisible();
});

test("barre du bas symétrique : Chat au milieu, deux onglets de chaque côté", async ({
  page,
}) => {
  await page.goto("/?view=today");
  const nav = page.getByRole("navigation", { name: "Navigation" });
  const names = await nav
    .getByRole("button")
    .evaluateAll((els) =>
      els.map((e) =>
        (e.getAttribute("aria-label") || e.textContent || "").trim(),
      ),
    );
  expect(names).toHaveLength(5);
  expect(names[2]).toMatch(/^Chat/);
  // Toucher le bouton central ouvre le Chat ; une fois dans le Chat, il sert à parler à Nova.
  await nav.getByRole("button", { name: /^Chat/ }).click();
  await expect(
    nav.getByRole("button", { name: "Parler à Nova" }),
  ).toBeVisible();
});

test("Réglages au téléphone : chaque bouton se touche facilement (44 px)", async ({
  page,
}) => {
  for (const rubrique of [
    "Notifications",
    "Entretien et mises à jour",
    "IA locale",
  ]) {
    await page.goto("/?settings=1");
    await page
      .getByRole("dialog")
      .getByRole("button", { name: new RegExp(`^${rubrique}`) })
      .click();
    await page.waitForTimeout(500);
    const petits = await page.getByRole("dialog").evaluate((d) =>
      [...d.querySelectorAll("button, a[href]")]
        .filter((e) => {
          const r = e.getBoundingClientRect();
          return (
            r.width > 0 &&
            r.height > 0 &&
            !e.classList.contains("hit-44") &&
            Math.min(r.width, r.height) < 32
          );
        })
        .map((e) =>
          (e.getAttribute("aria-label") || (e as HTMLElement).innerText).trim(),
        ),
    );
    expect(petits, rubrique).toEqual([]);
  }
});

test("le bouton menu est à gauche dans toutes les vues, et ouvre le tiroir", async ({
  page,
}) => {
  for (const view of ["today", "chat", "todo", "notes", "music", "sessions"]) {
    await page.goto(`/?view=${view}`);
    const menu = page
      .getByRole("button", { name: "Conversations et machines" })
      .filter({ visible: true });
    await expect(menu, view).toHaveCount(1);
    const box = (await menu.boundingBox())!;
    expect(Math.round(box.x), view).toBe(16);
    expect(box.y, view).toBeLessThan(20);
  }
  // Depuis la dernière vue (qui n'avait pas toujours ce bouton) : le tiroir s'ouvre, puis rend le focus au menu.
  const menu = page
    .getByRole("button", { name: "Conversations et machines" })
    .filter({ visible: true });
  await menu.click();
  await expect(page.getByRole("button", { name: /^Réglages/ })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Nouvelle conversation" }).first(),
  ).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(menu).toBeFocused();
});

test("le grand titre passe dans la barre quand on défile, et revient", async ({
  page,
}) => {
  for (let i = 0; i < 14; i++)
    await page.request.post("/backend/api/todos", {
      data: { title: unique("Défilement"), due: isoDay(2) },
    });
  await page.goto("/?view=todo");
  const barre = page.locator("[data-topbar]").filter({ visible: true });
  const titre = page.getByRole("heading", { level: 1, name: "Todo" });
  await expect(titre).toBeInViewport();
  await expect(barre).not.toHaveAttribute("data-solid");
  await expect(barre.locator("p")).toHaveCSS("opacity", "0");
  await page.mouse.move(200, 500);
  await page.mouse.wheel(0, 400);
  await expect(barre).toHaveAttribute("data-solid", "true");
  await expect(barre.locator("p")).toHaveCSS("opacity", "1");
  // La barre reste collée tout en haut, le titre au milieu de l'écran, le contenu dessous.
  expect((await barre.boundingBox())!.y).toBe(0);
  const p = (await barre.locator("p").boundingBox())!;
  expect(Math.abs(p.x + p.width / 2 - 206)).toBeLessThan(60);
  await page.mouse.wheel(0, -800);
  await expect(barre).not.toHaveAttribute("data-solid");
});

test("fenêtre passée d’ordinateur à téléphone : le grand titre se réduit au bon moment", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1180, height: 820 });
  for (let i = 0; i < 14; i++)
    await page.request.post("/backend/api/todos", {
      data: { title: unique("Rotation"), due: isoDay(3) },
    });
  await page.goto("/?view=todo");
  await expect(
    page.getByRole("heading", { level: 1, name: "Todo" }),
  ).toBeVisible();
  // La liste entière est là : plus courte que l'écran, la page ne défilerait pas.
  await expect
    .poll(() => page.getByRole("checkbox", { name: /^Rotation/ }).count())
    .toBeGreaterThanOrEqual(14);
  await page.setViewportSize({ width: 820, height: 600 });
  const barre = page.locator("[data-topbar]").filter({ visible: true });
  await page.mouse.move(400, 400);
  // Le titre (41 px) vient de passer sous la barre, son sous-titre pas encore.
  await page.mouse.wheel(0, 50);
  await expect(barre).toHaveAttribute("data-solid", "true");
});

test("bouton central : bulle neutre hors du Chat, bleu dans le Chat", async ({
  page,
}) => {
  await page.goto("/?view=today");
  const nav = page.getByRole("navigation", { name: "Navigation" });
  const chat = nav.getByRole("button", { name: /^Chat/ });
  await expect(chat).not.toHaveCSS("background-color", "rgb(0, 113, 227)");
  await chat.click();
  await expect(nav.getByRole("button", { name: "Parler à Nova" })).toHaveCSS(
    "background-color",
    "rgb(0, 113, 227)",
  );
});

test("pastille de la Todo : seulement ce qui est en retard", async ({
  page,
}) => {
  // Tâches servies par le navigateur : celles laissées par les autres tests n'y comptent pas.
  await page.goto("/?view=today");
  const modele = await (
    await page.request.post("/backend/api/todos", {
      data: { title: unique("Pastille"), due: isoDay(0) },
    })
  ).json();
  await page.request.delete(`/backend/api/todos/${modele.id}`);
  let jours = [0];
  await page.route(/\/backend\/api\/todos(\?.*)?$/, (route) =>
    route.fulfill({
      json: jours.map((d, i) => ({ ...modele, id: 9000 + i, due: isoDay(d) })),
    }),
  );
  await page.reload();
  const todo = page
    .getByRole("navigation", { name: "Navigation" })
    .getByRole("button", { name: /^Todo/ });
  await expect(page.getByText("Une chose à faire.")).toBeVisible();
  await expect(todo).toHaveAccessibleName("Todo");
  jours = [0, -1];
  await page.reload();
  await expect(todo).toHaveAccessibleName(/1 en retard/);
});

// Balayage au doigt, comme un vrai toucher (Playwright n'en a pas).
async function balayer(
  page: Page,
  cible: import("@playwright/test").Locator,
  dx: number,
  dy = 0,
) {
  const b = (await cible.boundingBox())!;
  const [x, y] = [b.x + b.width * 0.7, b.y + b.height / 2];
  const cdp = await page.context().newCDPSession(page);
  const point = (type: string, k: number) =>
    cdp.send("Input.dispatchTouchEvent", {
      type: type as "touchStart",
      touchPoints:
        type === "touchEnd" ? [] : [{ x: x + dx * k, y: y + dy * k }],
    });
  await point("touchStart", 0);
  for (let k = 1; k <= 6; k++) await point("touchMove", k / 6);
  await point("touchEnd", 1);
}

test("Todo au téléphone : balayer découvre « Supprimer », un petit geste ou un défilement non", async ({
  page,
}) => {
  await page.goto("/?view=todo");
  const title = unique("À balayer");
  await addTodo(page, title);
  const ligne = page
    .getByRole("listitem")
    .filter({ has: page.getByRole("checkbox", { name: title, exact: true }) });
  const supprimer = page.getByRole("button", {
    name: `Supprimer ${title}`,
    exact: true,
  });
  const titre = page.getByRole("button", { name: title, exact: true });
  // Au milieu de l'écran : dans une longue liste, la ligne pouvait être sous le champ d'ajout, qui recevait le geste.
  await titre.evaluate((x) => x.scrollIntoView({ block: "center" }));
  const decouvert = () =>
    supprimer.evaluate((b) => {
      const r = b.getBoundingClientRect();
      const top = document.elementFromPoint(
        r.x + r.width / 2,
        r.y + r.height / 2,
      );
      return b.contains(top);
    });
  await balayer(page, ligne, -30);
  await page.waitForTimeout(350);
  expect(await decouvert()).toBe(false);
  await balayer(page, ligne, -160);
  await expect.poll(decouvert).toBe(true);
  // Ce geste n'a pas ouvert la fiche ; toucher la ligne la referme seulement.
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await titre.click({ position: { x: 5, y: 5 }, force: true });
  await expect.poll(decouvert).toBe(false);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await balayer(page, ligne, -160);
  await expect.poll(decouvert).toBe(true);
  await supprimer.click();
  await expect(ligne).toHaveCount(0);
  await expect(toast(page, "Tâche supprimée")).toBeVisible();
});

test("fiche d’une tâche au téléphone : elle suit le doigt, et le menu des pages tient dans l’écran", async ({
  page,
}) => {
  await page.goto("/?view=todo");
  const title = unique("À tirer");
  await addTodo(page, title);
  const titre = page.getByRole("button", { name: title, exact: true });
  await titre.click();
  const fiche = page.getByRole("dialog");
  await expect(fiche).toBeVisible();
  await page.waitForTimeout(600);
  const champ = fiche.getByRole("textbox", { name: "Titre de la tâche" });
  const repos = (await champ.boundingBox())!.y;
  const [x, y] = [195, repos - 60];
  const cdp = await page.context().newCDPSession(page);
  const point = (type: "touchStart" | "touchMove" | "touchEnd", dy: number) =>
    cdp.send("Input.dispatchTouchEvent", {
      type,
      touchPoints: type === "touchEnd" ? [] : [{ x, y: y + dy }],
    });
  await point("touchStart", 0);
  for (const dy of [15, 30, 45, 60]) await point("touchMove", dy);
  await expect
    .poll(async () => (await champ.boundingBox())!.y - repos)
    .toBeGreaterThan(25);
  for (const dy of [120, 200, 280]) await point("touchMove", dy);
  await point("touchEnd", 280);
  await expect(fiche).toHaveCount(0);
  // « Page » dans les réglages d'ajout : son menu tient dans la largeur.
  await page
    .getByRole("textbox", { name: "Nouvelle tâche" })
    .fill("Appeler demain 9h");
  await page.getByRole("button", { name: "Page", exact: true }).click();
  const menu = (await page.getByRole("menu").boundingBox())!;
  expect(menu.x).toBeGreaterThanOrEqual(0);
  expect(menu.x + menu.width).toBeLessThanOrEqual(page.viewportSize()!.width);
});

test("Todo au téléphone : le champ reste sous le pouce, rien ne se cache dessous", async ({
  page,
}) => {
  for (let i = 0; i < 14; i++)
    await page.request.post("/backend/api/todos", {
      data: { title: unique("Longue liste") },
    });
  await page.goto("/?view=todo");
  const champ = page.getByRole("textbox", { name: "Nouvelle tâche" });
  const nav = (await page
    .getByRole("navigation", { name: "Navigation" })
    .boundingBox())!;
  const b = (await champ.boundingBox())!;
  expect(b.y + b.height).toBeLessThan(nav.y);
  expect(nav.y - (b.y + b.height)).toBeLessThan(40);
  // Tout en bas de la liste, la dernière ligne se lit au-dessus du champ.
  await page.mouse.move(200, 400);
  await page.mouse.wheel(0, 20000);
  await page.waitForTimeout(400);
  const derniere = (await page.locator("section").last().boundingBox())!;
  expect(derniere.y + derniere.height).toBeLessThan(b.y);
  // Le message « Annuler » se pose au-dessus du champ.
  const title = unique("Message");
  await addTodo(page, title);
  await page.getByRole("checkbox", { name: title, exact: true }).click();
  const message = toast(page, `Fait : ${title}`);
  await expect(message).toBeVisible();
  await page.waitForTimeout(600);
  const m = (await message.boundingBox())!;
  expect(m.y + m.height).toBeLessThanOrEqual((await champ.boundingBox())!.y);
});

test("Tickets au téléphone : six à faire puis « autres », « Fait » replié, tout se déplie en cherchant", async ({
  page,
}) => {
  await ticketsSimules(page, [
    carte(1, "Bloquant", { status: "en cours" }),
    ...Array.from({ length: 9 }, (_, i) => carte(10 + i, `Sujet ${i + 1}`)),
    carte(30, "Sujet terminé", { status: "fait" }),
  ]);
  await page.goto("/?view=tickets");
  const aFaire = page.getByRole("region", { name: "À faire" });
  await expect(aFaire.getByRole("listitem")).toHaveCount(7);
  await aFaire.getByRole("button", { name: "3 autres" }).click();
  await expect(aFaire.getByRole("listitem")).toHaveCount(9);
  await expect(page.getByText("Sujet terminé")).toBeHidden();
  // La recherche est derrière la loupe, clavier prêt ; la refermer rend toute la liste.
  const champ = page.getByRole("searchbox", { name: "Rechercher un ticket" });
  await expect(champ).toBeHidden();
  const loupe = page.getByRole("button", { name: "Chercher un ticket" });
  await loupe.click();
  await expect(champ).toBeFocused();
  await champ.fill("termine");
  await expect(
    page.getByRole("region", { name: "Fait" }).getByRole("listitem"),
  ).toHaveCount(1);
  await expect(aFaire).toHaveCount(0);
  await loupe.click();
  await expect(champ).toBeHidden();
  await expect(aFaire).toBeVisible();
});

test("Tickets au téléphone : la page défile d'un bloc, le titre passe dans la barre, Actualiser est en bas", async ({
  page,
}) => {
  await ticketsSimules(
    page,
    Array.from({ length: 14 }, (_, i) =>
      carte(10 + i, `Sujet ${i + 1}`, { status: "en cours" }),
    ),
  );
  await page.goto("/?view=tickets");
  await expect(page.getByRole("region", { name: "En cours" })).toBeVisible();
  await page.mouse.move(200, 400);
  await page.mouse.wheel(0, 20000);
  await expect(
    page.locator("[data-topbar]").filter({ visible: true }),
  ).toHaveAttribute("data-solid", "true");
  const actualiser = page.getByRole("button", { name: "Actualiser" });
  const nav = (await page
    .getByRole("navigation", { name: "Navigation" })
    .boundingBox())!;
  await expect
    .poll(async () => {
      const b = (await actualiser.boundingBox())!;
      return b.y + b.height;
    })
    .toBeLessThanOrEqual(nav.y);
  const relu = page.waitForRequest("**/backend/api/tickets/board*");
  await actualiser.click();
  await relu;
});

test("puce du moteur : le modèle ne se lit qu’au toucher", async ({ page }) => {
  await conversations(page);
  await page.goto("/?view=chat");
  await ouvrirConversation(page);
  const puce = page.getByRole("button", { name: /^Moteur : Mac/ });
  await expect(puce).toBeVisible();
  await expect(page.getByText(MODELE)).toHaveCount(0);
  await puce.click();
  const fiche = page.getByRole("group", { name: "Détails de la réponse" });
  await expect(fiche).toContainText(MODELE);
  await expect(fiche).toContainText("Cette IA tourne à la maison.");
  await expect(fiche).toContainText("42,5 tokens/s");
  // Un nom de modèle très long reste dans l'écran.
  const box = (await fiche.boundingBox())!;
  expect(box.x + box.width).toBeLessThanOrEqual(412);
  await page.keyboard.press("Escape");
  await expect(fiche).toHaveCount(0);
});

test("cerveau et permissions : un seul bouton, rangés par ce qui sort de la maison", async ({
  page,
}) => {
  await page.goto("/?view=chat");
  const bouton = page.getByRole("button", { name: /^Cerveau :/ });
  await expect(bouton).toHaveCount(1);
  await expect(bouton).toHaveAccessibleName(
    "Cerveau : IA locale. Permissions : Équilibré",
  );
  await bouton.click();
  const menu = page.getByRole("menu", { name: "Cerveau et permissions" });
  await expect(
    menu
      .getByRole("group", { name: "Reste à la maison" })
      .getByRole("menuitemradio", { name: "IA locale" }),
  ).toHaveAttribute("aria-checked", "true");
  // Tout le menu tient dans l'écran.
  const box = (await menu.boundingBox())!;
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(412);
  // « Sans limite » laisse le menu ouvert, montre le garde-fou et marque le bouton.
  const permissions = menu.getByRole("group", { name: "Permissions" });
  const enregistre = page.waitForResponse("**/backend/api/permission");
  await permissions.getByRole("menuitemradio", { name: "Sans limite" }).click();
  await enregistre;
  await expect(
    permissions.getByRole("menuitemcheckbox", { name: /^Garde-fou/ }),
  ).toBeVisible();
  await expect(bouton).toHaveAccessibleName(/Permissions : Sans limite/);
  const remis = page.waitForResponse("**/backend/api/permission");
  await permissions.getByRole("menuitemradio", { name: "Équilibré" }).click();
  await remis;
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect(bouton).toBeFocused();
});

test("Réglages au téléphone : un titre de rubrique long ne passe pas sous « Réglages »", async ({
  page,
}) => {
  await page.goto("/?settings=1");
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: /^Cette machine/ }).click();
  const back = await dialog
    .getByRole("button", { name: "Réglages", exact: true })
    .boundingBox();
  const titleLeft = await dialog.locator("#settings-title").evaluate((h) => {
    const s = getComputedStyle(h);
    return h.getBoundingClientRect().left + parseFloat(s.paddingLeft);
  });
  expect(back).not.toBeNull();
  expect(titleLeft).toBeGreaterThanOrEqual(back!.x + back!.width);
});

test("Réglages > Appareils au téléphone : le nom de chaque appareil se lit en entier", async ({
  page,
}) => {
  await page.goto("/?settings=1");
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: /^Appareils/ }).click();
  await expect(dialog.getByText("cet appareil")).toBeVisible();
  const coupes = await dialog.evaluate((d) =>
    [...d.querySelectorAll("li span, li p")]
      .filter(
        (e) =>
          getComputedStyle(e).textOverflow === "ellipsis" &&
          e.scrollWidth > e.clientWidth + 1,
      )
      .map((e) => (e as HTMLElement).innerText),
  );
  expect(coupes).toEqual([]);
});

test("Réglages au téléphone : les rubriques gardent leur bouton « Relire »", async ({
  page,
}) => {
  // Le titre de la section double celui de la feuille et reste caché, mais pas les boutons de l'en-tête.
  for (const [rubrique, bouton] of [["IA locale", "Relire la machine"]]) {
    await page.goto("/?settings=1");
    const dialog = page.getByRole("dialog");
    await dialog
      .getByRole("button", { name: new RegExp(`^${rubrique}`) })
      .click();
    await expect(dialog.getByRole("button", { name: bouton })).toBeVisible();
  }
});

test("Réglages > IA locale au téléphone : aucun texte ne sort de la feuille", async ({
  page,
}) => {
  // La commande d'installation de Claude Code porte un long chemin (CLAUDE_CONFIG_DIR=…) sans espace.
  await page.goto("/?settings=1");
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: /^IA locale/ }).click();
  await expect(dialog.getByText(/^Claude Code :/)).toBeVisible();
  // Texte plus large que sa boîte : il en sort, même si la boîte, elle, reste dans la feuille.
  const sortent = await dialog.evaluate((d) =>
    [...d.querySelectorAll("p, li")]
      .filter((e) => e.scrollWidth > e.clientWidth + 1)
      .map((e) => (e as HTMLElement).innerText.slice(0, 60)),
  );
  expect(sortent).toEqual([]);
});

test("tiroir au téléphone : chaque ligne se touche facilement (44 px)", async ({
  page,
}) => {
  await page.goto("/?view=today");
  await page
    .getByRole("button", { name: "Conversations et machines" })
    .first()
    .click();
  for (const name of [
    /^Musique/,
    /^Sessions des IA/,
    /^Réglages/,
    /^Machines/,
  ]) {
    const box = await page.getByRole("button", { name }).last().boundingBox();
    expect(box, String(name)).not.toBeNull();
    expect(box!.height, String(name)).toBeGreaterThanOrEqual(44);
  }
});

const ouvrirTiroir = (page: Page) =>
  page
    .getByRole("button", { name: "Conversations et machines" })
    .filter({ visible: true })
    .click();

const tiroir = (page: Page) =>
  page.getByRole("complementary", { name: "Conversations et machines" });

test("tiroir : une conversation se balaie pour la supprimer, et « Annuler » la rend", async ({
  page,
}) => {
  const supprimees = await conversationsSimulees(page, [
    "Itinéraire",
    "Recette",
  ]);
  await page.goto("/?view=today");
  await ouvrirTiroir(page);
  const t = tiroir(page);
  const ligne = t.getByRole("button", { name: "Recette", exact: true });
  await page.waitForTimeout(400); // tiroir en place
  await balayer(page, ligne, -170);
  // Balayée, elle ne s'est pas ouverte.
  await expect(t).toBeInViewport();
  const supprimer = t.getByRole("button", {
    name: "Supprimer la conversation « Recette »",
  });
  await page.waitForTimeout(300);
  await supprimer.click();
  await expect(ligne).toHaveCount(0);
  await toast(page, "Conversation supprimée")
    .getByRole("button", { name: "Annuler" })
    .click();
  await expect(ligne).toBeVisible();
  expect(supprimees).toEqual([]);
});

test("tiroir : une suppression refusée rend la conversation, et le dit", async ({
  page,
}) => {
  await conversationsSimulees(page, ["Itinéraire", "Recette"]);
  await page.route(/\/backend\/api\/conversations\/essai-1$/, (route) =>
    route.request().method() === "DELETE"
      ? route.fulfill({ status: 503, json: { detail: "occupé" } })
      : route.fallback(),
  );
  await page.goto("/?view=today");
  await ouvrirTiroir(page);
  await page.waitForTimeout(400);
  const ligne = tiroir(page).getByRole("button", {
    name: "Recette",
    exact: true,
  });
  await balayer(page, ligne, -170);
  await page.waitForTimeout(300);
  await tiroir(page)
    .getByRole("button", { name: "Supprimer la conversation « Recette »" })
    .click();
  await expect(ligne).toHaveCount(0);
  await expect(toast(page, /Suppression impossible/)).toBeVisible({
    timeout: 12_000,
  });
  await expect(ligne).toBeVisible();
});

test("tiroir : l'appui long donne « Supprimer », sans ouvrir la conversation", async ({
  page,
}) => {
  await conversationsSimulees(page, ["Itinéraire", "Recette"]);
  await page.goto("/?view=today");
  await ouvrirTiroir(page);
  await page.waitForTimeout(400);
  const ligne = tiroir(page).getByRole("button", {
    name: "Recette",
    exact: true,
  });
  const b = (await ligne.boundingBox())!;
  const cdp = await page.context().newCDPSession(page);
  const [x, y] = [b.x + 40, b.y + b.height / 2];
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchStart",
    touchPoints: [{ x, y }],
  });
  await page.waitForTimeout(700);
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchEnd",
    touchPoints: [],
  });
  await page.getByRole("menuitem", { name: "Supprimer" }).click();
  await expect(ligne).toHaveCount(0);
  // Le menu refermé, le tiroir est toujours là.
  await page.waitForTimeout(500);
  await expect(tiroir(page)).toBeInViewport();
  await expect(toast(page, "Conversation supprimée")).toBeVisible();
  await expect(page.getByText("Message de essai-1")).toHaveCount(0);
});

test("tiroir : Machines s'ouvre en feuille, le Retour la ferme et reste dans la vue", async ({
  page,
}) => {
  await page.goto("/?view=chat");
  await page
    .getByRole("navigation", { name: "Navigation" })
    .getByRole("button", { name: /^Todo/ })
    .click();
  await ouvrirTiroir(page);
  await tiroir(page)
    .getByRole("button", { name: /^Machines/ })
    .click();
  const feuille = page.getByRole("dialog", { name: "Machines" });
  await expect(feuille).toBeVisible();
  await page.waitForTimeout(600); // un retour arrière en retard la refermait
  await expect(feuille).toBeVisible();
  await expect(tiroir(page)).not.toBeInViewport();
  await page.goBack();
  await expect(feuille).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Todo", level: 1 }),
  ).toBeVisible();
  await page.goBack();
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toBeHidden();
});

test("tiroir : « Rechercher partout » ouvre la recherche, clavier prêt", async ({
  page,
}) => {
  await page.goto("/?view=today");
  await ouvrirTiroir(page);
  await page.getByRole("button", { name: "Rechercher partout" }).click();
  const champ = page.getByRole("combobox", { name: "Rechercher dans Nova" });
  await expect(champ).toBeFocused();
  await page.waitForTimeout(500);
  await expect(champ).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(champ).toHaveCount(0);
  await expect(
    page
      .getByRole("button", { name: "Conversations et machines" })
      .filter({ visible: true }),
  ).toBeFocused();
  // Retour ferme la recherche, et rien d'autre.
  await ouvrirTiroir(page);
  await page.getByRole("button", { name: "Rechercher partout" }).click();
  await expect(champ).toBeFocused();
  await page.waitForTimeout(400);
  await page.goBack();
  await expect(champ).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Aujourd'hui", level: 1 }),
  ).toBeVisible();
});

test("interrupteur au téléphone : la taille d'iOS (51 × 31)", async ({
  page,
}) => {
  await page.goto("/?settings=1");
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: /^Notifications/ }).click();
  const box = await dialog
    .getByRole("switch", { name: "Alertes des agents" })
    .boundingBox();
  expect(box && [Math.round(box.width), Math.round(box.height)]).toEqual([
    51, 31,
  ]);
});

test("Réglages au téléphone : les titres de rubrique se lisent en entier", async ({
  page,
}) => {
  // Nom de système long, comme sous Linux (« Debian GNU/Linux 12 (bookworm) ») : le titre de la page reste « Cette machine ».
  const systeme = await (await page.request.get("/backend/api/system")).json();
  await page.route("**/backend/api/system", (route) =>
    route.fulfill({
      json: { ...systeme, os_label: "Debian GNU/Linux 12 (bookworm)" },
    }),
  );
  for (const rubrique of ["Entretien et mises à jour", "Cette machine"]) {
    await page.goto("/?settings=1");
    const dialog = page.getByRole("dialog");
    const bouton = dialog.getByRole("button", {
      name: new RegExp(`^${rubrique}`),
    });
    // La rubrique du système attend la lecture de la machine (le libellé porte alors le nom du système).
    if (rubrique === "Cette machine")
      await expect(bouton).toContainText("Debian");
    await bouton.click();
    const coupe = await dialog
      .locator("#settings-title")
      .evaluate((h) => h.scrollWidth > h.clientWidth + 1);
    expect(coupe, rubrique).toBe(false);
  }
});

test("Réglages au téléphone : les cellules se détachent du fond de la feuille", async ({
  page,
}) => {
  await page.goto("/?settings=1");
  const dialog = page.getByRole("dialog");
  await expect(dialog.locator(".cell").first()).toBeVisible();
  // Rapport de luminance entre une cellule et le fond réel de la feuille (verre posé sur le voile noir).
  const ratio = await dialog.evaluate((d) => {
    const rgba = (c: string) => (c.match(/[\d.]+/g) || []).map(Number);
    const lum = ([r, g, b]: number[]) => {
      const f = (v: number) => {
        v /= 255;
        return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
      };
      return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
    };
    const [r, g, b, a = 1] = rgba(getComputedStyle(d).backgroundColor);
    // Sous la feuille : le voile noir à 60 % sur la page noire, donc du noir.
    const sheet = [r * a, g * a, b * a];
    const cell = rgba(
      getComputedStyle(d.querySelector(".cell")!).backgroundColor,
    );
    return (lum(cell) + 0.05) / (lum(sheet) + 0.05);
  });
  expect(ratio).toBeGreaterThan(1.12);
});

test("Réglages au téléphone : séparateurs en retrait, comme iOS", async ({
  page,
}) => {
  // Le séparateur part du début du texte de la ligne (16 px, après l'icône dans Cette machine), pas du bord.
  for (const [rubrique, retrait] of [
    ["Notifications", "16px"],
    ["Cette machine", "48px"],
  ]) {
    await page.goto("/?settings=1");
    const dialog = page.getByRole("dialog");
    const bouton = dialog.getByRole("button", {
      name: new RegExp(`^${rubrique}`),
    });
    // La rubrique du système attend la lecture de la machine (« Cette machine », puis son système), sinon elle montre « Lecture… ».
    if (rubrique === "Cette machine")
      await expect(bouton).toHaveText(/^Cette machine.+/);
    await bouton.click();
    // La page lit d'abord ses réglages (« Lecture… ») : la liste a au moins deux lignes.
    const sep = await dialog
      .locator(".cell:has(> :nth-child(2))")
      .first()
      .evaluate((list) => {
        const second = list.children[1] as HTMLElement;
        return {
          left: getComputedStyle(second, "::before").left,
          bord: getComputedStyle(second).borderTopWidth,
        };
      });
    expect(sep, rubrique).toEqual({ left: retrait, bord: "0px" });
  }
});

test("Réglages au téléphone : « Réduire la transparence » rend la feuille opaque", async ({
  page,
}) => {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Emulation.setEmulatedMedia", {
    features: [{ name: "prefers-reduced-transparency", value: "reduce" }],
  });
  await page.goto("/?settings=1");
  const fond = await page
    .getByRole("dialog")
    .evaluate((d) => getComputedStyle(d).backgroundColor);
  expect(fond).toBe("rgb(8, 8, 10)");
});

test("titres de section au téléphone alignés sur le contenu des cellules, comme sur iOS", async ({
  page,
}) => {
  await page.goto("/?view=today");
  await page.request.post("/backend/api/todos", {
    data: { title: unique("Alignement"), due: isoDay(0) },
  });
  await page.reload();
  const header = page.locator("[data-section-header]").first();
  await expect(header).toBeVisible();
  const gap = await header.evaluate((h) => {
    const r = document.createRange();
    r.selectNodeContents(h.querySelector("h3")!);
    const cell = (h.nextElementSibling as HTMLElement).getBoundingClientRect();
    return Math.round(r.getBoundingClientRect().left - cell.left);
  });
  expect(gap).toBe(16);
});

test("séparateurs en retrait dans l’agenda, comme sur iOS", async ({
  page,
}) => {
  const title = unique("Séparateur");
  await page.goto("/?view=todo");
  for (const at of ["10:00", "11:00"])
    await page.request.post("/backend/api/todos", {
      data: { title, remind_at: `${isoDay(1)}T${at}`, recur: "jour" },
    });
  await page.reload();
  await page.getByRole("button", { name: "Agenda", exact: true }).click();
  await expect(
    page.getByRole("button", { name: new RegExp(title) }).first(),
  ).toBeVisible();
  const sep = (sel: string) =>
    page
      .locator(sel)
      .first()
      .evaluate((list) => {
        const second = list.children[1] as HTMLElement;
        return {
          border: getComputedStyle(second).borderTopWidth,
          left: getComputedStyle(second, "::before").left,
        };
      });
  expect(await sep("main section ul:has(> :nth-child(2))")).toEqual({
    border: "0px",
    left: "16px",
  });
});

const creerNote = async (page: Page, data: Record<string, unknown>) =>
  (await (
    await page.request.post("/backend/api/notes", {
      data: { source: "texte", markdown: "Du texte.", ...data },
    })
  ).json()) as { id: string };

test("Notes au téléphone : titre, date et texte ; les sous-pages comptées, rangées dans leur page", async ({
  page,
}) => {
  const titre = unique("Voyage");
  const { id } = await creerNote(page, {
    title: titre,
    markdown: "Comparer le train et la voiture.",
  });
  const sous = unique("Hôtels");
  await creerNote(page, { title: sous, parent: id });
  await creerNote(page, { title: unique("Trains"), parent: id });
  const favori = unique("Idées");
  const f = await creerNote(page, { title: favori });
  await page.request.patch(`/backend/api/notes/${f.id}`, {
    data: { favorite: true },
  });
  await page.goto("/?view=notes");
  const pages = page.getByRole("region", { name: "Pages" });
  const ligne = pages.getByRole("button", { name: new RegExp(`^${titre}`) });
  await expect(ligne).toContainText("Comparer le train et la voiture.");
  await expect(ligne).toContainText("2 pages");
  await expect(ligne).toContainText(/\d+\sh/); // l'heure, aujourd'hui
  // Une sous-page est dans sa page, un favori dans les favoris.
  await expect(page.getByText(sous)).toBeHidden();
  await expect(pages.getByText(favori)).toHaveCount(0);
  await expect(
    page.getByRole("region", { name: "Favoris" }).getByText(favori),
  ).toBeVisible();
  await ligne.click();
  await expect(
    page.getByRole("button", { name: new RegExp(`^${sous}`) }),
  ).toBeVisible();
  // Le retour est à la place du bouton menu ; la page garde l'étoile et « … » à droite.
  const retour = page
    .getByRole("button", { name: "Notes", exact: true })
    .filter({ visible: true })
    .first();
  expect(Math.round((await retour.boundingBox())!.x)).toBe(16);
  await retour.click();
  await expect(ligne).toBeVisible();
});

test("Notes au téléphone : la barre d'outils suit l'écriture, au-dessus des onglets", async ({
  page,
}) => {
  const { id } = await creerNote(page, { title: unique("Écrire") });
  await page.goto(`/?note=${id}`);
  const texte = page.locator('main [contenteditable="true"]').first();
  await expect(texte).toBeVisible();
  const barre = page.locator(".milkdown-top-bar");
  await expect(barre).toBeHidden();
  await texte.click();
  await expect(barre).toBeVisible();
  const nav = (await page
    .getByRole("navigation", { name: "Navigation" })
    .boundingBox())!;
  const b = (await barre.boundingBox())!;
  expect(b.y + b.height).toBeLessThanOrEqual(nav.y);
  expect(b.x).toBeGreaterThanOrEqual(0);
  expect(b.x + b.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  // La liste des styles se voit en entier, et le style choisi s'applique.
  await barre.getByRole("button", { name: "Style du texte" }).click();
  const option = page.locator(".top-bar-heading-option", {
    hasText: "Titre 2",
  });
  await expect(option).toBeInViewport({ ratio: 1 });
  await option.click();
  await expect(texte.locator("h2")).toHaveCount(1);
  // La barre défile au doigt sans rien déclencher : l'appui compte, pas le balayage.
  await texte.press("ControlOrMeta+a");
  await balayer(page, barre.getByRole("button", { name: "Italique" }), -120);
  await page.waitForTimeout(300);
  await expect(texte.locator("em")).toHaveCount(0);
  expect(
    await barre.evaluate((x) => x.scrollLeft),
    "la barre a défilé",
  ).toBeGreaterThan(20);
  await barre.evaluate((x) => (x.scrollLeft = 0));
  await barre.getByRole("button", { name: "Italique" }).tap();
  await expect(texte.locator("em")).toHaveCount(1);
  // Beaucoup de lignes : celle qu'on écrit reste au-dessus de la barre.
  await texte.press("ControlOrMeta+End");
  for (let i = 0; i < 40; i++) await page.keyboard.press("Enter");
  await page.keyboard.type("dernière");
  const ligne = (await texte.getByText("dernière").last().boundingBox())!;
  expect(ligne.y + ligne.height).toBeLessThanOrEqual(
    (await barre.boundingBox())!.y + 2,
  );
});

test("Notes au téléphone : le micro est sous le pouce, et ne couvre pas la dernière ligne", async ({
  page,
}) => {
  for (let i = 0; i < 9; i++)
    await creerNote(page, { title: unique("Longue liste") });
  await page.goto("/?view=notes");
  const micro = page
    .getByRole("button", { name: "Enregistrer un cours ou une réunion" })
    .filter({ visible: true });
  const m = (await micro.boundingBox())!;
  const nav = (await page
    .getByRole("navigation", { name: "Navigation" })
    .boundingBox())!;
  expect(m.y + m.height).toBeLessThan(nav.y);
  // La liste d'abord : le bouton est là avant elle, et une page vide ne défile pas.
  await expect
    .poll(() =>
      page.getByRole("region", { name: "Pages" }).getByRole("listitem").count(),
    )
    .toBeGreaterThanOrEqual(9);
  await page.mouse.move(200, 400);
  await page.mouse.wheel(0, 20000);
  await page.waitForTimeout(400);
  const fin = (await page
    .getByRole("region", { name: "Pages" })
    .getByRole("listitem")
    .last()
    .boundingBox())!;
  expect(fin.y + fin.height).toBeLessThanOrEqual(m.y);
});

test("séparateurs des listes d’une note en retrait jusqu’au texte, comme sur iOS", async ({
  page,
}) => {
  await page.goto("/?view=notes");
  const note = await (
    await page.request.post("/backend/api/notes", {
      data: { title: unique("Classeur"), source: "texte", markdown: "x" },
    })
  ).json();
  for (const title of ["Chapitre 1", "Chapitre 2"])
    await page.request.post("/backend/api/notes", {
      data: { title, source: "texte", parent: note.id, markdown: "x" },
    });
  for (const title of ["Relire", "Envoyer"])
    await page.request.post("/backend/api/todos", {
      data: { title: unique(title), note: note.id },
    });
  await page.goto(`/?note=${note.id}`);
  await expect(page.getByText("Chapitre 2")).toBeVisible();
  // Les listes affichées (la conversation, gardée montée derrière, a aussi les siennes).
  const lists = page
    .locator(".divide-inset:has(> :nth-child(2))")
    .filter({ visible: true });
  await expect(lists).toHaveCount(2);
  for (const list of await lists.all()) {
    const { sep, text } = await list.evaluate((l) => {
      const row = l.children[1] as HTMLElement;
      const label = [...row.querySelectorAll("button, span")].find(
        (e) => e.children.length === 0 && e.textContent?.trim(),
      ) as HTMLElement;
      return {
        sep: parseFloat(getComputedStyle(row, "::before").left),
        text: Math.round(
          label.getBoundingClientRect().left - l.getBoundingClientRect().left,
        ),
      };
    });
    expect(sep).toBe(text);
  }
});

test("Réglages au téléphone : trois groupes, et une page intérieure revient à sa rubrique", async ({
  page,
}) => {
  await page.goto("/?settings=1");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { level: 3 })).toHaveText([
    "Nova",
    "Services",
    "Système",
  ]);
  await expect(dialog.getByRole("listitem")).toHaveCount(8);
  await dialog.getByRole("button", { name: /^Entretien et/ }).click();
  await dialog.getByRole("button", { name: /^Copie ailleurs/ }).click();
  const titre = dialog.locator("#settings-title");
  await expect(titre).toHaveText("Copie ailleurs");
  await dialog.getByRole("button", { name: "Entretien", exact: true }).click();
  await expect(titre).toHaveText("Entretien");
  await dialog.getByRole("button", { name: "Réglages", exact: true }).click();
  await expect(titre).toHaveText("Réglages");
});

test("Réglages au téléphone : la feuille tirée vers le bas se ferme, un petit geste la laisse", async ({
  page,
}) => {
  await page.goto("/?settings=1");
  const dialog = page.getByRole("dialog");
  const titre = dialog.locator("#settings-title");
  await expect(titre).toBeVisible();
  const cdp = await page.context().newCDPSession(page);
  const tirer = async (dy: number) => {
    const b = (await titre.boundingBox())!;
    const [x, y] = [b.x + b.width / 2, b.y + b.height / 2];
    const envoyer = (type: string, at: number) =>
      cdp.send("Input.dispatchTouchEvent", {
        type: type as "touchStart",
        touchPoints: type === "touchEnd" ? [] : [{ x, y: at }],
      });
    await envoyer("touchStart", y);
    for (let i = 1; i <= 5; i++) await envoyer("touchMove", y + (dy * i) / 5);
    await envoyer("touchEnd", y + dy);
  };
  await tirer(40);
  await page.waitForTimeout(400);
  await expect(dialog).toBeVisible();
  await tirer(200);
  await expect(dialog).toHaveCount(0);
});

test("Tailles d'iOS au téléphone : lignes d'Entretien à 17 px, explications plus petites, lignes d’Aujourd’hui à 17 px", async ({
  page,
}) => {
  const taille = (l: import("@playwright/test").Locator) =>
    l.evaluate((e) => getComputedStyle(e).fontSize);
  await page.goto("/?settings=maintenance");
  const dialog = page.getByRole("dialog");
  for (const ligne of [
    dialog.getByText(/^Version /),
    // « Studio, IA locale, voix », ou « Services » si l'un d'eux est arrêté sur la machine qui lance les tests.
    dialog.getByText(/^(Studio, .*|Services)$/),
    dialog.getByText("Disque", { exact: true }),
    dialog.getByText("Dernière", { exact: true }),
    dialog.getByText("Copie ailleurs", { exact: true }),
  ])
    expect(await taille(ligne.first())).toBe("17px");
  await dialog.getByRole("button", { name: /^Copie ailleurs/ }).click();
  expect(
    await taille(dialog.getByText(/^Chaque sauvegarde est aussi copiée/)),
  ).toBe("13px");
  await page.goto("/?view=today");
  expect(await taille(page.getByText("Ta semaine", { exact: true }))).toBe(
    "17px",
  );
});

const MODELE = "hf.co/exemple/Un-Modele-Au-Nom-Vraiment-Tres-Long-GGUF:IQ3_M";
// Une conversation servie par une fausse API : le Nova jetable n'a pas de modèle pour en écrire.
async function conversations(page: Page, enCours = false) {
  const id = "conv-essai";
  await page.route("**/backend/api/conversations?**", (route) =>
    route.fulfill({
      json: {
        conversations: [
          { id, title: "Conversation d'essai", updated_at: Date.now() / 1000 },
        ],
        next: null,
      },
    }),
  );
  await page.route(`**/backend/api/conversations/${id}`, (route) =>
    route.fulfill({
      json: {
        messages: [
          { role: "user", content: "Une question" },
          {
            role: "assistant",
            content: "La réponse d'essai",
            engine: "Mac",
            model: MODELE,
            tokens_per_s: 42.5,
          },
        ],
        meta: {},
      },
    }),
  );
  if (enCours)
    await page.route("**/backend/api/activity", (route) =>
      route.fulfill({
        json: [
          {
            active: true,
            conversation_id: id,
            since: Date.now() / 1000 - 60,
            engine: "Mac",
            label: "Claude : npm audit",
            stage: "tool",
          },
        ],
      }),
    );
}

const ouvrirConversation = async (page: Page) => {
  await page
    .getByRole("button", { name: "Conversations et machines" })
    .filter({ visible: true })
    .click();
  // Avec une réponse en cours, son étape (« Claude : npm audit ») précède le titre dans le nom du bouton.
  await page.getByRole("button", { name: /Conversation d'essai$/ }).click();
};

test("ouvrir une conversation depuis le Chat : reste dans le Chat", async ({
  page,
}) => {
  await conversations(page);
  await page.goto("/?view=todo");
  const nav = page.getByRole("navigation", { name: "Navigation" });
  await nav.getByRole("button", { name: /^Chat/ }).click();
  await ouvrirConversation(page);
  await expect(page.getByText("La réponse d'essai")).toBeVisible();
  await page.waitForTimeout(500); // les retours arrière du navigateur sont différés
  await expect(page.getByText("La réponse d'essai")).toBeVisible();
  // Le retour arrière suivant mène bien à la vue d'avant.
  await page.goBack();
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toBeVisible();
});

test("conversation vide au téléphone : les raccourcis tiennent sur une rangée, juste au-dessus de la saisie", async ({
  page,
}) => {
  await page.goto("/?view=chat");
  const rangee = page.getByRole("group", { name: "Raccourcis" });
  await expect(rangee).toBeVisible();
  const boites = await rangee
    .getByRole("button")
    .evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
  expect(new Set(boites.map((b) => Math.round(b.y))).size).toBe(1);
  for (const b of boites) expect(b.height).toBeGreaterThanOrEqual(44);
  const champ = (await page
    .getByRole("textbox", { name: "Message à Nova" })
    .boundingBox())!;
  const ecart = champ.y - (boites[0].y + boites[0].height);
  expect(ecart).toBeGreaterThanOrEqual(0);
  expect(ecart).toBeLessThan(60);
  // Tout tient dans l'écran, sans défiler.
  const titre = page.getByRole("heading", {
    name: "Que veux-tu que je fasse ?",
  });
  await expect(titre).toBeInViewport();
});

test("le bas du Chat grandit : la fin de la conversation reste visible", async ({
  page,
}) => {
  await conversations(page);
  await page.route("**/backend/api/conversations/conv-essai", (route) =>
    route.fulfill({
      json: {
        messages: [
          { role: "user", content: "Une question" },
          {
            role: "assistant",
            content: `${"Un paragraphe.\n\n".repeat(30)}La toute fin.`,
            engine: "Mac",
          },
        ],
        meta: {},
      },
    }),
  );
  await page.goto("/?view=chat");
  // Machine lente : le texte finit de s'afficher bien après l'ouverture, le fil doit quand même arriver en bas.
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: 12 });
  await ouvrirConversation(page);
  const fin = page.getByText("La toute fin.");
  await expect(fin).toBeInViewport();
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: 1 });
  const champ = page.getByRole("textbox", { name: "Message à Nova" });
  await champ.fill("un\ndeux\ntrois\nquatre\ncinq");
  const bas = async () => {
    const b = (await fin.boundingBox())!;
    return (await champ.boundingBox())!.y - (b.y + b.height);
  };
  await expect.poll(bas).toBeGreaterThan(0);
  // Remonté pour relire : rien ne bouge quand le champ se vide.
  const fil = page.getByRole("log", { name: "Conversation" }).locator("..");
  await fil.evaluate((e) => (e.scrollTop = 0));
  await page.waitForTimeout(200);
  await champ.fill("");
  await page.waitForTimeout(200);
  expect(await fil.evaluate((e) => e.scrollTop)).toBe(0);
});

test("très petit écran (320 px) : la consigne du champ tient sur une ligne", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto("/?view=chat");
  const champ = page.getByRole("textbox", { name: "Message à Nova" });
  await expect(champ).toBeVisible();
  const box = (await champ.boundingBox())!;
  expect(box.height).toBeLessThan(45);
  expect(box.width).toBeGreaterThan(140);
  const width = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(width).toBeLessThanOrEqual(320);
});

test("champ du Chat au téléphone : le bouton du cerveau laisse la place au texte", async ({
  page,
}) => {
  await page.goto("/?view=chat");
  const champ = page.getByRole("textbox", { name: "Message à Nova" });
  const cerveau = page.getByRole("button", { name: /^Cerveau :/ });
  await expect(cerveau.getByText("IA locale")).toBeVisible();
  await champ.fill("Un message");
  await expect(cerveau.getByText("IA locale")).toBeHidden();
  expect((await champ.boundingBox())!.width).toBeGreaterThan(200);
});

test("message passager dans le Chat : au-dessus du champ et du bouton Envoyer", async ({
  page,
}) => {
  await conversations(page, true);
  await page.route("**/backend/api/chat/*/add", (route) => route.abort());
  await page.goto("/?view=chat");
  await ouvrirConversation(page);
  await expect(page.getByText("Claude : npm audit")).toBeVisible();
  const champ = page.getByRole("textbox", { name: "Message à Nova" });
  await champ.fill("Continue");
  await page.getByRole("button", { name: "Envoyer", exact: true }).click();
  const message = toast(page, "Message non envoyé");
  await expect(message).toBeVisible();
  await page.waitForTimeout(600); // fin de l'animation d'entrée
  const bas = (await message.boundingBox())!;
  const activite = (await page.getByText("Claude : npm audit").boundingBox())!;
  expect(bas.y + bas.height).toBeLessThanOrEqual(activite.y);
  await expect(champ).toHaveValue("Continue");
});
