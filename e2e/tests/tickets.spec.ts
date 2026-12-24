import { type Page, expect, test } from "@playwright/test";
import { carte, ticketsSimules } from "./aide";

// Fiche d'un ticket. Le Nova jetable n'a pas de dépôt GitHub : le profil, le ticket et ses sessions sont simulés.
const API = "/backend/api";
const session = (id: string, repo: string, excerpt: string) => ({
  conversation_id: id,
  title: "Ticket 12",
  started_at: 1_780_000_000,
  ended_at: 1_780_000_600,
  state: "done",
  label: null,
  excerpt,
  repo,
});

async function ticket12(page: Page, ailleurs: unknown[]) {
  // Un seul départ, partout : profil gardé d'avant (« pas de tickets »), relu lentement, comme sur un appareil pas
  // rouvert depuis que les tickets sont activés. Le lien /?ticket=12 ne doit pas se perdre en attendant.
  await page.addInitScript(
    (key) =>
      localStorage.setItem(key, JSON.stringify({ tickets_enabled: false })),
    "nova.profile",
  );
  const profil = await (await page.request.get(`${API}/profile`)).json();
  await page.route(`**${API}/profile`, async (route) => {
    await new Promise((r) => setTimeout(r, 1500));
    await route.fulfill({
      json: {
        ...profil,
        tickets_enabled: true,
        tickets_repo: "moi/nova",
      },
    });
  });
  const card = carte(12, "Corriger le menu");
  await page.route(`**${API}/tickets/board*`, (route) =>
    route.fulfill({ json: [card] }),
  );
  await page.route(`**${API}/tickets/12`, (route) =>
    route.fulfill({
      json: {
        ...card,
        body: "",
        steps: [],
        children: [],
        blocking: [],
        blocked_by_all: [],
        file_list: [],
        todo_list: [],
        comments: [],
        prs: [],
        activity: [],
      },
    }),
  );
  await page.route(`**${API}/tickets/12/sessions*`, (route) =>
    route.fulfill({
      json: route.request().url().includes("elsewhere=true")
        ? ailleurs
        : [session("ici", "moi/nova", "Menu corrigé.")],
    }),
  );
}

test("fiche d'un ticket : les sessions d'un autre dépôt sont à part, avec leur dépôt", async ({
  page,
}) => {
  await ticket12(page, [session("la-bas", "autre/depot", "Page refaite.")]);
  await page.goto("/?ticket=12");
  const fiche = page.getByRole("dialog");
  await fiche.getByRole("button", { name: /^Sessions Claude/ }).click();
  await expect(fiche.getByText("Autres dépôts", { exact: true })).toBeVisible();
  await expect(fiche.getByText("autre/depot · Page refaite.")).toBeVisible();
  // Celle du dépôt actuel garde sa place, sans nom de dépôt.
  await expect(fiche.getByText("Menu corrigé.", { exact: true })).toBeVisible();
});

test("fiche d'un ticket : pas de rubrique « Autres dépôts » quand il n'y en a pas", async ({
  page,
}) => {
  await ticket12(page, []);
  await page.goto("/?ticket=12");
  const fiche = page.getByRole("dialog");
  await fiche.getByRole("button", { name: /^Sessions Claude/ }).click();
  await expect(fiche.getByText("Menu corrigé.", { exact: true })).toBeVisible();
  await expect(fiche.getByText("Autres dépôts", { exact: true })).toHaveCount(
    0,
  );
});

const etapes = (faites: number, total: number) =>
  Array.from({ length: total }, (_, index) => ({
    index,
    text: `Étape ${index + 1}`,
    done: index < faites,
  }));

test("fiche d'un ticket : le plan montre la suite, le reste au toucher", async ({
  page,
}) => {
  await ticketsSimules(page, [carte(12, "Export complet")], {
    12: { steps: etapes(4, 9) },
  });
  await page.goto("/?ticket=12");
  const fiche = page.getByRole("dialog");
  await expect(fiche.getByText("4 sur 9")).toBeVisible();
  // Les deux dernières faites et la suivante.
  await expect(fiche.getByRole("checkbox")).toHaveCount(3);
  await expect(
    fiche.getByRole("checkbox", { name: "Étape 5" }),
  ).toHaveAttribute("aria-checked", "false");
  await fiche.getByRole("button", { name: "6 autres étapes" }).click();
  await expect(fiche.getByRole("checkbox")).toHaveCount(9);
  await fiche.getByRole("button", { name: "Réduire le plan" }).click();
  await expect(fiche.getByRole("checkbox")).toHaveCount(3);
  // Cocher ne fait pas glisser la liste : un double toucher ne coche pas l'étape d'après.
  await page.route("**/backend/api/tickets/12", async (route) => {
    if (route.request().method() !== "PATCH") return route.fallback();
    await new Promise((r) => setTimeout(r, 3000));
    return route.abort();
  });
  const cinq = fiche.getByRole("checkbox", { name: "Étape 5" });
  const avant = (await cinq.boundingBox())!.y;
  await cinq.click();
  await expect(cinq).toHaveAttribute("aria-checked", "true");
  await expect(fiche.getByRole("checkbox", { name: "Étape 6" })).toBeVisible();
  expect((await cinq.boundingBox())!.y).toBe(avant);
  // Ajouter une étape : tout le plan se voit, le champ est à la suite.
  await fiche.getByRole("button", { name: "Ajouter…" }).click();
  await page.getByRole("menuitem", { name: "Une étape" }).click();
  await expect(
    fiche.getByRole("textbox", { name: "Nouvelle étape" }),
  ).toBeFocused();
  await expect(fiche.getByRole("checkbox")).toHaveCount(9);
});

test("fiche d'un ticket : une ligne par sujet, dépliée sur place ; une note commencée ne se cache pas", async ({
  page,
}) => {
  await ticketsSimules(page, [carte(12, "Export complet")], {
    12: {
      children: [{ number: 13, title: "Une partie", status: "fait" }],
      prs: [
        {
          number: 40,
          title: "Export",
          state: "OPEN",
          draft: false,
          checks: "SUCCESS",
          url: "https://github.com/moi/nova/pull/40",
          closes: true,
        },
      ],
      comments: [
        { author: "moi", at: "2026-12-01T10:00:00Z", body: "Vu ensemble." },
      ],
    },
  });
  await page.goto("/?ticket=12");
  const fiche = page.getByRole("dialog");
  await expect(
    fiche.getByRole("button", { name: "Parties 1 sur 1" }),
  ).toBeVisible();
  const prs = fiche.getByRole("button", { name: "Pull requests 1, CI verte" });
  await expect(prs).toHaveAttribute("aria-expanded", "false");
  await expect(fiche.getByText("fermera le ticket")).toHaveCount(0);
  await prs.click();
  await expect(fiche.getByText("fermera le ticket")).toBeVisible();
  // Rien de joint : pas de ligne vide.
  await expect(
    fiche.getByRole("button", { name: /^Fichiers, liens/ }),
  ).toHaveCount(0);
  const journal = fiche.getByRole("button", { name: /^Activité et journal/ });
  await journal.click();
  await expect(fiche.getByText("Vu ensemble.")).toBeVisible();
  const note = fiche.getByRole("textbox", { name: "Note au journal" });
  await note.fill("À finir");
  await journal.click();
  await expect(note).toBeVisible();
  await note.fill("");
  await journal.click();
  await expect(note).toHaveCount(0);
});

test("fiche d'un ticket : « Ajouter… » un lien ouvre sa ligne, et la refermer l'annule", async ({
  page,
}) => {
  await ticketsSimules(page, [carte(12, "Export complet")]);
  await page.goto("/?ticket=12");
  const fiche = page.getByRole("dialog");
  await fiche.getByRole("button", { name: "Ajouter…" }).click();
  await page.getByRole("menuitem", { name: /^Un lien/ }).click();
  const numero = fiche.getByRole("textbox", { name: "Numéro du ticket" });
  await expect(numero).toBeFocused();
  await fiche.getByRole("button", { name: /^Fichiers, liens/ }).click();
  await expect(numero).toHaveCount(0);
  // Une partie en cours d'ajout, puis un autre endroit touché : la rubrique reste ouverte, rien ne saute.
  await fiche.getByRole("button", { name: "Ajouter…" }).click();
  await page.getByRole("menuitem", { name: /^Une partie/ }).click();
  const partie = fiche.getByRole("textbox", { name: "Nouvelle partie" });
  await expect(partie).toBeFocused();
  // La description s'écrit depuis le menu de la fiche.
  await fiche.getByRole("button", { name: "Plus d'actions" }).click();
  await page.getByRole("menuitem", { name: "Ajouter une description" }).click();
  await expect(
    fiche.getByRole("textbox", { name: "Description du ticket" }),
  ).toBeFocused();
});

test("tableau : une seule ligne de détail par carte, la plus utile ; « / » va à la recherche", async ({
  page,
}) => {
  await ticketsSimules(page, [
    carte(21, "Relire", {
      status: "en cours",
      next_step: "Relire les journaux",
      steps_done: 1,
      steps_total: 3,
      labels: ["bug"],
    }),
    carte(22, "Copier ailleurs", {
      status: "bloqué",
      blocked_by: [{ number: 21, title: "Relire", status: "en cours" }],
      next_step: "Choisir le disque",
    }),
    carte(23, "Suivi", {
      status: "en cours",
      last_activity: {
        actor: "claude-code",
        actor_label: "Claude Code",
        action: "étape cochée",
        at: Math.floor(Date.now() / 1000) - 60,
        external: true,
      },
    }),
    carte(24, "Terminé à l'instant", {
      status: "fait",
      last_activity: {
        actor: "gemini",
        actor_label: "Gemini CLI",
        action: "statut passé à fait",
        at: Math.floor(Date.now() / 1000) - 60,
        external: true,
      },
    }),
  ]);
  await page.goto("/?view=tickets");
  await expect(
    page.getByText(/^#21\sRelire les journaux$/).filter({ visible: true }),
  ).toBeVisible();
  await expect(
    page.getByText("Attend #21").filter({ visible: true }),
  ).toBeVisible();
  await expect(page.getByText(/Choisir le disque/i)).toHaveCount(0);
  // Un ticket fini n'est plus « au travail », même terminé il y a une minute.
  await expect(page.getByText("Gemini CLI y travaille")).toHaveCount(0);
  await expect(
    page.getByText("Claude Code y travaille").filter({ visible: true }),
  ).toBeVisible();
  await expect(page.getByText("2 en cours, 1 bloqué")).toBeVisible();
  // Le reste est toujours dit aux lecteurs d'écran.
  await expect(
    page.getByRole("button", {
      name: /^Relire, ticket 21, bug, 1 étape faite/i,
    }),
  ).toBeVisible();
  await page.locator("body").press("/");
  await expect(
    page.getByRole("searchbox", { name: "Rechercher un ticket" }),
  ).toBeFocused();
});
