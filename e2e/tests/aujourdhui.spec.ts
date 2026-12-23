import { expect, type Page, test } from "@playwright/test";
import { isoDay, unique } from "./aide";

test("une tâche à l’échéance passée est « en retard » dans Aujourd’hui", async ({
  page,
}) => {
  await page.goto("/?view=today");
  const title = unique("Échéance passée");
  // Très ancienne : la vue ne montre que deux tâches, les plus en retard d'abord.
  const r = await page.request.post("/backend/api/todos", {
    data: { title, due: isoDay(-300) },
  });
  expect(r.ok()).toBeTruthy();
  await page.reload();
  const row = page.getByRole("listitem").filter({ hasText: title });
  await expect(row).toBeVisible();
  await expect(row).toContainText(/retard/i);
  await page.request.delete(`/backend/api/todos/${(await r.json()).id}`);
});

// Tâches servies par le navigateur : les comptes de la phrase ne dépendent pas des autres tests.
async function taches(page: Page, dues: number[]) {
  await page.goto("/?view=notes");
  const modele = await page.request.post("/backend/api/todos", {
    data: { title: unique("Modèle"), due: isoDay(30) },
  });
  const base = await modele.json();
  await page.request.delete(`/backend/api/todos/${base.id}`);
  await page.route(/\/backend\/api\/todos(\?.*)?$/, (route) =>
    route.fulfill({
      json: dues.map((d, i) => ({
        ...base,
        id: 9000 + i,
        title: `Tâche ${i + 1}`,
        due: isoDay(d),
        remind_at: "",
        done: false,
      })),
    }),
  );
  await page.goto("/?view=today");
}

for (const [dues, phrase] of [
  [[], "Rien à faire aujourd’hui."],
  [[0], "Une chose à faire."],
  [[-1], "Une chose à faire, en retard."],
  [[-1, -2], "Deux choses à faire, toutes en retard."],
  [[-1, 0, 0, 0, 5], "Quatre choses à faire, dont une en retard."],
] as [number[], string][])
  test(`la journée en une phrase : « ${phrase} »`, async ({ page }) => {
    await taches(page, dues);
    await expect(page.getByText(phrase, { exact: true })).toBeVisible();
  });

test("deux tâches au plus, le reste compté dans « Tout voir »", async ({
  page,
}) => {
  await taches(page, [-1, 0, 0, 0]);
  const section = page.getByRole("region", { name: "À faire" });
  await expect(section.getByRole("checkbox")).toHaveCount(2);
  await expect(section.getByRole("checkbox").first()).toHaveAccessibleName(
    "Tâche 1",
  );
  await section.getByRole("button", { name: /^Tout voir\s*2 autres/ }).click();
  await expect(
    page.getByRole("heading", { level: 1, name: "Todo" }),
  ).toBeVisible();
});

test("tickets : celui qui avance et sa prochaine étape, puis les comptes", async ({
  page,
}) => {
  await page.route("**/backend/api/profile", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      json: { ...(await response.json()), tickets_enabled: true },
    });
  });
  const ticket = (number: number, more: object) => ({
    number,
    title: `Ticket ${number}`,
    status: "en cours",
    labels: [],
    blocked_by: [],
    steps_done: 2,
    steps_total: 6,
    next_step: "écrire le test",
    updated_at: `2026-12-0${number}T10:00:00Z`,
    created_at: "2026-12-01T10:00:00Z",
    ...more,
  });
  await page.route("**/backend/api/tickets/board**", (route) =>
    route.fulfill({
      json: [
        ticket(1, {}),
        ticket(2, {}),
        ticket(3, { status: "bloqué", next_step: "" }),
      ],
    }),
  );
  await page.goto("/?view=today");
  const section = page.getByRole("region", { name: "Tickets" });
  await expect(
    section.getByRole("button", { name: /^Ticket 2.*écrire le test.*2\/6/ }),
  ).toBeVisible();
  await expect(
    section.getByRole("button", { name: /^Bloqué\s*1/ }),
  ).toBeVisible();
  await expect(
    section.getByRole("button", { name: /^En cours\s*2/ }),
  ).toBeVisible();
  await expect(section.getByText("Ticket 1")).toHaveCount(0);
});
