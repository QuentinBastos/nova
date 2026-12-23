import { type Page, expect, test } from "@playwright/test";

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
  await page.route(`**${API}/profile`, async (route) => {
    const res = await route.fetch();
    await route.fulfill({
      response: res,
      json: {
        ...(await res.json()),
        tickets_enabled: true,
        tickets_repo: "moi/nova",
      },
    });
  });
  const card = {
    number: 12,
    title: "Corriger le menu",
    status: "à faire",
    labels: [],
    steps_done: 0,
    steps_total: 0,
    updated_at: "2026-12-01T10:00:00Z",
    url: "https://github.com/moi/nova/issues/12",
    parent: null,
    children_total: 0,
    children_done: 0,
    blocked_by: [],
    files: 0,
    todos: 0,
    next_step: null,
  };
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
  await expect(fiche.getByText("Menu corrigé.", { exact: true })).toBeVisible();
  await expect(fiche.getByText("Autres dépôts", { exact: true })).toHaveCount(
    0,
  );
});
