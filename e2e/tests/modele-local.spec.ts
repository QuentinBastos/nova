import { expect, test, type Page } from "@playwright/test";

// Premier lancement sans modèle : Ollama répond mais n'a pas le modèle du chat ni celui de la mémoire. Le Nova
// jetable n'a aucune IA locale : le statut et le téléchargement sont simulés dans le navigateur (aucun vrai
// téléchargement). La carte doit le dire avant le premier message, et télécharger d'un clic avec l'avancement.

async function ollamaSansModele(
  page: Page,
  mode = "mac_only",
  services: Record<string, unknown> = {},
) {
  const real = await (await page.request.get("/backend/api/status")).json();
  const status = {
    ...real,
    mode,
    services: { ...real.services, ...services },
    nodes: {
      ...real.nodes,
      mac: {
        ...real.nodes.mac,
        online: true,
        latency_ms: 4,
        model: "gemma4:12b",
        model_installed: false,
        embed_model: "bge-m3",
        embed_installed: false,
      },
    },
  };
  await page.route("**/backend/api/events", (route) =>
    route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: `data: ${JSON.stringify(status)}\n\n`,
    }),
  );
  await page.route("**/backend/api/status", (route) =>
    route.fulfill({ json: status }),
  );
}

const idle = {
  running: false,
  models: [],
  current: "",
  completed: 0,
  total: 0,
  error: "",
  done: false,
};

test("modèle absent : prévenu avant le premier message, téléchargé d’un clic", async ({
  page,
}) => {
  await ollamaSansModele(page);
  let reads = 0;
  let started = false;
  await page.route("**/backend/api/models/pull", (route) => {
    if (route.request().method() === "POST") {
      started = true;
      return route.fulfill({
        json: {
          ...idle,
          running: true,
          models: ["gemma4:12b", "bge-m3"],
          current: "gemma4:12b",
        },
      });
    }
    if (!started) return route.fulfill({ json: idle });
    reads += 1;
    return route.fulfill({
      json: {
        ...idle,
        running: true,
        models: ["gemma4:12b", "bge-m3"],
        current: "gemma4:12b",
        completed: 1_200_000_000 * reads,
        total: 8_100_000_000,
      },
    });
  });

  await page.goto("/?view=chat");
  const card = page
    .getByRole("status")
    .filter({ hasText: "n’est pas encore téléchargé" });
  await expect(card).toContainText(
    "Le modèle de l’IA locale n’est pas encore téléchargé",
  );
  await expect(card).toContainText(
    "Sans gemma4:12b, Nova ne peut pas répondre",
  );
  await expect(card).toContainText(
    "Le modèle de la mémoire (bge-m3) sera téléchargé avec.",
  );
  await card.getByRole("button", { name: "Télécharger" }).click();
  await expect.poll(() => started).toBe(true);
  await expect(
    card.getByRole("progressbar", { name: "Téléchargement du modèle" }),
  ).toBeVisible();
  await expect(card).toContainText(
    /Téléchargement de gemma4:12b : \d,\d \/ 8,1 Go/,
    { timeout: 10_000 },
  );
});

test("échec du téléchargement : le message et « Réessayer »", async ({
  page,
}) => {
  await ollamaSansModele(page);
  await page.route("**/backend/api/models/pull", (route) =>
    route.request().method() === "POST"
      ? route.fulfill({
          status: 409,
          json: {
            detail:
              "IA locale (Ollama) coupée ou injoignable : allume-la dans Machines, puis réessaie",
          },
        })
      : route.fulfill({ json: idle }),
  );
  await page.goto("/?view=chat");
  const card = page
    .getByRole("status")
    .filter({ hasText: "n’est pas encore téléchargé" });
  await card.getByRole("button", { name: "Télécharger" }).click();
  await expect(card).toContainText("allume-la dans Machines");
  await expect(card.getByRole("button", { name: "Réessayer" })).toBeVisible();
});

test("mode Claude : pas de carte, le modèle local ne sert pas", async ({
  page,
}) => {
  await ollamaSansModele(page, "claude");
  await page.route("**/backend/api/models/pull", (route) =>
    route.fulfill({ json: idle }),
  );
  const events = page.waitForResponse("**/backend/api/events");
  await page.goto("/?view=chat");
  await events;
  await expect(
    page.getByRole("heading", { name: "Que veux-tu que je fasse ?" }),
  ).toBeVisible();
  await page.waitForTimeout(500); // statut simulé appliqué
  await expect(page.getByText("n’est pas encore téléchargé")).toHaveCount(0);
});

test("IA locale allumée pendant un redémarrage : une phrase, pas « Erreur switch ollama »", async ({
  page,
}) => {
  // IA locale gérée par Nova et coupée : son interrupteur est dans Machines.
  await ollamaSansModele(page, "mac_only", {
    ollama: { manageable: true, running: false },
  });
  await page.route("**/backend/api/services/ollama/**", (route) =>
    route.fulfill({
      status: 502,
      contentType: "text/html",
      body: "<html>Bad Gateway</html>",
    }),
  );
  await page.goto("/?view=today");
  await page
    .getByRole("button", { name: /^Machines/ })
    .last()
    .click();
  await page.getByRole("switch", { name: "IA locale" }).click();
  await expect(
    page.getByText(
      "IA locale : Nova ne répond pas (redémarrage en cours ?) (502)",
    ),
  ).toBeVisible();
});
