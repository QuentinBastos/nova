import { type Page, expect, test } from "@playwright/test";

// Sessions des IA de code : le Nova jetable n'en a aucune, la liste et ses actions sont simulées.
const session = (id: string, title: string, more: Record<string, unknown>) => ({
  provider: "claude",
  id,
  profile: "nova",
  profile_label: "Nova",
  project: "/home/lea/projets/studio",
  title,
  first: "",
  last: "",
  last_role: "assistant",
  updated_at: Date.now() / 1000 - 720,
  limit: null,
  conversation_id: `conv-${id}`,
  running: false,
  resume_at: null,
  ...more,
});

async function sessions(page: Page, autres: string[], items: unknown[]) {
  const etat = await (await page.request.get("/backend/api/status")).json();
  const status = {
    ...etat,
    type: "status",
    nodes: {
      ...etat.nodes,
      claude: { label: "Claude Code", online: true, model: "" },
      codex: { label: "Codex", online: autres.includes("codex"), model: "" },
      antigravity: {
        label: "Antigravity",
        online: autres.includes("antigravity"),
        model: "",
      },
    },
  };
  await page.route("**/backend/api/status*", (r) =>
    r.fulfill({ json: status }),
  );
  await page.route("**/backend/api/events", (r) =>
    r.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: `retry: 600000\ndata: ${JSON.stringify(status)}\n\n`,
    }),
  );
  await page.route("**/backend/api/ai-sessions?*", (r) =>
    r.fulfill({ json: items }),
  );
  const envoyes: { path: string; body: unknown }[] = [];
  await page.route("**/backend/api/ai-sessions/*", (r) => {
    const path = new URL(r.request().url()).pathname.split("/").pop()!;
    envoyes.push({ path, body: r.request().postDataJSON() });
    if (path === "resume-later")
      return r.fulfill({ json: { resume_at: Date.now() / 1000 + 3600 } });
    return r.fulfill({ status: 409, json: { detail: "essai" } });
  });
  return envoyes;
}
const limite = {
  provider: "claude",
  message: "",
  resets_at: Date.now() / 1000 + 3600,
};

test("sessions : l'état seulement s'il y a quelque chose à savoir", async ({
  page,
}) => {
  await sessions(
    page,
    ["codex"],
    [
      session("a", "Export complet", {
        running: true,
        last: "J’écris le test.",
      }),
      session("b", "Audit", { last: "Deux paquets à mettre à jour." }),
      session("c", "Script", {
        profile: "mac",
        profile_label: "Claude Code de la machine",
      }),
      session("d", "Images", { limit: limite }),
    ],
  );
  await page.goto("/?view=sessions");
  const ligne = (t: string) =>
    page.getByRole("listitem").filter({ hasText: t });
  await expect(ligne("Export complet")).toContainText(
    "En cours, ~/projets/studio",
  );
  await expect(ligne("Audit")).toContainText("~/projets/studio, il y a 12 min");
  await expect(ligne("Audit")).toContainText("Deux paquets à mettre à jour.");
  await expect(ligne("Script")).toContainText(
    "~/projets/studio, terminal, il y a 12 min",
  );
  await expect(ligne("Images")).toContainText(
    /Limite atteinte, retour (à|le) \d+/,
  );
  await expect(ligne("Images")).toContainText(
    "~/projets/studio, il y a 12 min",
  );
  await expect(page.getByText(/ouverte au terminal est copiée/)).toBeVisible();
  // L'autre IA active a son onglet, celles qui ne le sont pas n'en ont pas.
  const ia = page.getByRole("radiogroup", { name: "IA" });
  await expect(ia.getByRole("radio")).toHaveText(["Claude", "Codex"]);
});

test("sessions : une limite garde « Reprendre » ; une seule autre IA, un bouton direct ; plusieurs, un menu", async ({
  page,
}) => {
  const items = [session("d", "Images", { limit: limite })];
  const envoyes = await sessions(page, ["codex", "antigravity"], items);
  await page.goto("/?view=sessions");
  await page.getByRole("button", { name: /^Reprendre (à|le) / }).click();
  await expect
    .poll(() => envoyes)
    .toContainEqual({
      path: "resume-later",
      body: { conversation_id: "conv-d", cancel: false },
    });
  // Le même bouton ouvre et referme le menu.
  const autre = page.getByRole("button", { name: "Autre IA" });
  await autre.click();
  await expect(page.getByRole("menuitem")).toHaveCount(2);
  await autre.click();
  await expect(page.getByRole("menuitem")).toHaveCount(0);
  await autre.click();
  await expect(page.getByRole("menuitem")).toHaveText(["Codex", "Antigravity"]);
  await page.getByRole("menuitem", { name: "Antigravity" }).click();
  await expect
    .poll(() => envoyes)
    .toContainEqual({
      path: "handoff",
      body: { conversation_id: "conv-d", to: "antigravity" },
    });
});

test("sessions : une seule autre IA, pas de menu pour un seul choix", async ({
  page,
}) => {
  const envoyes = await sessions(
    page,
    ["codex"],
    [session("d", "Images", { limit: limite })],
  );
  await page.goto("/?view=sessions");
  await page.getByRole("button", { name: "Continuer avec Codex" }).click();
  await expect
    .poll(() => envoyes)
    .toContainEqual({
      path: "handoff",
      body: { conversation_id: "conv-d", to: "codex" },
    });
});
