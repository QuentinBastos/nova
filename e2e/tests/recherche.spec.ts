import { expect, test } from "@playwright/test";
import { unique } from "./aide";

test("⌘K trouve une tâche sans accents ni majuscules et l’ouvre dans la Todo", async ({
  page,
}) => {
  await page.goto("/?view=chat");
  const title = unique("Réviser l’Été indien");
  expect(
    (await page.request.post("/backend/api/todos", { data: { title } })).ok(),
  ).toBeTruthy();
  await page.keyboard.press("ControlOrMeta+k");
  const field = page.getByRole("combobox", { name: "Rechercher dans Nova" });
  await field.fill("ete INDIEN");
  const option = page.getByRole("option", {
    name: new RegExp(title.split(" ").pop()!),
  });
  await expect(option).toBeVisible();
  await field.press("Enter");
  await expect(
    page.getByRole("heading", { name: "Todo", level: 1 }),
  ).toBeVisible();
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toBeVisible();
});

test("la loupe ouvre la recherche, Échap la ferme", async ({ page }) => {
  await page.goto("/?view=todo");
  await page.getByRole("button", { name: "Rechercher (⌘K)" }).first().click();
  const field = page.getByRole("combobox", { name: "Rechercher dans Nova" });
  await field.fill("zzzz introuvable");
  await expect(page.getByText(/Rien trouvé/)).toBeVisible();
  await field.press("Escape");
  await expect(field).toHaveCount(0);
});

test("une conversation se retrouve par son texte, avec l’extrait, et les autres au toucher", async ({
  page,
}) => {
  await page.route(/\/backend\/api\/search\?/, (route) =>
    route.fulfill({
      json: {
        q: "marée",
        todos: [],
        notes: [],
        tickets: [],
        conversations: [
          {
            id: "c1",
            title: "Week-end",
            excerpt: "…la marée basse est à midi",
          },
        ],
        conversations_more: true,
      },
    }),
  );
  await page.route(/\/backend\/api\/conversations\?.*q=/, (route) =>
    route.fulfill({
      json: {
        conversations: [
          { id: "c1", title: "Week-end", updated_at: 2 },
          {
            id: "c2",
            title: "Pêche à pied",
            updated_at: 1,
            excerpt: "coefficient de marée",
          },
        ],
        next: null,
      },
    }),
  );
  await page.goto("/?view=chat");
  await page.keyboard.press("ControlOrMeta+k");
  await page
    .getByRole("combobox", { name: "Rechercher dans Nova" })
    .fill("marée");
  await expect(page.getByText("…la marée basse est à midi")).toBeVisible();
  await page
    .getByRole("button", { name: "Afficher plus de conversations" })
    .click();
  await expect(page.getByRole("option")).toHaveCount(2);
  await expect(page.getByText("coefficient de marée")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Afficher plus de conversations" }),
  ).toHaveCount(0);
});
