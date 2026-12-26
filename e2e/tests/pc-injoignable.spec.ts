import { type Page, expect, test } from "@playwright/test";
import { machinesSimulees } from "./aide";

// PC à GPU muet : ce que Nova sait vraiment de lui, « Demander à Claude » sous la réponse, et l'alerte réglable.
const champ = (page: Page) =>
  page.getByRole("textbox", { name: "Message à Nova" });
// La page à la même heure que ces tests (la CI est en UTC).
test.use({ timezoneId: Intl.DateTimeFormat().resolvedOptions().timeZone });
/** Hier à 7 h 29. */
const hier = () => {
  const h = new Date();
  h.setDate(h.getDate() - 1);
  h.setHours(7, 29, 0, 0);
  return h.getTime() / 1000;
};
const MUET = { online: false, power_on: false, label: "Tour" };

for (const [cas, noeud, ligne, resume] of [
  [
    "réveil resté sans réponse",
    { unreachable: true, seen_at: hier() },
    "Injoignable, vu hier à 7 h 29",
    "injoignable",
  ],
  [
    "silence inexpliqué",
    { seen_at: hier() },
    "Ne répond pas, vu hier à 7 h 29",
    "ne répond pas",
  ],
  ["endormi par Nova", { sleep_asked: true }, "En veille", "en veille"],
  [
    "Tailscale arrêté ici",
    { here: "Tailscale est arrêté sur cette machine", seen_at: hier() },
    "Tailscale est arrêté sur cette machine",
    "hors de portée",
  ],
] as const)
  test(`Machines, ${cas} : « ${ligne} »`, async ({ page }) => {
    await machinesSimulees(page, { ...MUET, ...noeud });
    await page.goto("/?view=chat");
    const bouton = page.getByRole("button", { name: /^Machines/ });
    await expect(bouton).toContainText(resume);
    await bouton.click();
    await expect(page.getByRole("dialog", { name: "Machines" })).toContainText(
      ligne,
    );
  });

test("PC muet : « Demander à Claude » lui confie la question, sans la répéter ni changer de cerveau", async ({
  page,
}) => {
  await machinesSimulees(page, MUET);
  const envois: Record<string, unknown>[] = [];
  await page.route("**/backend/api/chat", (route) => {
    const corps = route.request().postDataJSON();
    envois.push(corps);
    const claude = corps.mode === "claude";
    const texte = claude
      ? "Les marées viennent de la Lune."
      : "Tour ne répond pas.";
    const evs = [
      { type: "start", engine: claude ? "Claude Code" : "Routeur" },
      { type: "token", text: texte },
      {
        type: "done",
        engine: claude ? "Claude Code" : "Routeur",
        offer_wake: !claude,
        offer_claude: !claude,
      },
    ];
    return route.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: evs.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(""),
    });
  });
  await page.goto("/?new=chat");
  await champ(page).fill("Explique les marées");
  await champ(page).press("Enter");
  const bouton = page.getByRole("button", { name: "Demander à Claude" });
  await expect(bouton).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Réveiller Tour" }),
  ).toBeVisible();
  expect(envois).toHaveLength(1);
  await bouton.click();
  await expect(page.getByText("Les marées viennent de la Lune.")).toBeVisible();
  expect(envois[1]).toMatchObject({
    text: "Explique les marées",
    mode: "claude",
    again: true,
  });
  await expect(
    page.getByRole("log").getByText("Explique les marées"),
  ).toHaveCount(1);
  await expect(bouton).toHaveCount(0);
  // Le message suivant part au cerveau choisi, comme avant.
  await champ(page).fill("Et les vagues ?");
  await champ(page).press("Enter");
  await expect.poll(() => envois.length).toBe(3);
  expect(envois[2].mode).not.toBe("claude");
  expect(envois[2].again).toBe(false);
});

test("« Demander à Claude » raté : « Réessayer » le refait vers Claude, la question reste une seule fois", async ({
  page,
}) => {
  await machinesSimulees(page, MUET);
  const envois: { text: string; mode?: string; again?: boolean }[] = [];
  await page.route("**/backend/api/chat", (route) => {
    const { text, mode, again } = route.request().postDataJSON();
    envois.push({ text, mode, again });
    if (envois.length === 2) return route.abort();
    const pc = envois.length === 1;
    return route.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: `data: ${JSON.stringify({ type: "token", text: pc ? "Tour ne répond pas." : "La Lune." })}\n\ndata: ${JSON.stringify({ type: "done", engine: pc ? "Routeur" : "Claude Code", offer_claude: pc })}\n\n`,
    });
  });
  await page.goto("/?new=chat");
  await champ(page).fill("Explique les marées");
  await champ(page).press("Enter");
  await page.getByRole("button", { name: "Demander à Claude" }).click();
  await page.getByRole("button", { name: "Réessayer" }).click();
  await expect(page.getByText("La Lune.")).toBeVisible();
  const demande = { text: "Explique les marées", mode: "claude", again: true };
  expect(envois.slice(1)).toEqual([demande, demande]);
  const fil = page.getByRole("log");
  await expect(fil.getByText("Explique les marées")).toHaveCount(1);
  await expect(fil.getByText("Tour ne répond pas.")).toHaveCount(1);
});

test("texte privé : Claude n'est pas proposé", async ({ page }) => {
  await machinesSimulees(page, MUET);
  await page.route("**/backend/api/chat", (route) =>
    route.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: `data: ${JSON.stringify({ type: "token", text: "Tour ne répond pas." })}\n\ndata: ${JSON.stringify({ type: "done", engine: "Routeur", offer_wake: true, offer_claude: false })}\n\n`,
    }),
  );
  await page.goto("/?new=chat");
  await champ(page).fill("Mon IBAN");
  await champ(page).press("Enter");
  await expect(
    page.getByRole("button", { name: "Réveiller Tour" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Demander à Claude" }),
  ).toHaveCount(0);
});

test("Réglages : l'alerte du PC se coupe ; sans PC, elle n'est pas proposée", async ({
  page,
}) => {
  let desktop: boolean | null = true;
  const recus: unknown[] = [];
  await page.route("**/backend/api/notify/settings", async (route) => {
    if (route.request().method() === "POST") {
      const corps = route.request().postDataJSON();
      recus.push(corps);
      desktop = corps.desktop;
    }
    const vrai = await (
      await page.request.get("/backend/api/notify/settings")
    ).json();
    return route.fulfill({ json: { ...vrai, desktop } });
  });
  const ouvrir = async () => {
    await page.goto("/?settings=1");
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /^Notifications/ })
      .click();
    await expect(
      page.getByRole("switch", { name: "Alertes des agents" }),
    ).toBeVisible();
  };
  const alerte = page.getByRole("switch", { name: "Alertes du PC à GPU" });
  await ouvrir();
  await expect(alerte).toBeChecked();
  await alerte.click();
  await expect(alerte).not.toBeChecked();
  await expect.poll(() => recus).toEqual([{ desktop: false }]);
  desktop = null;
  await ouvrir();
  await expect(alerte).toHaveCount(0);
});
