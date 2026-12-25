import { type Page, expect, test } from "@playwright/test";
import { conversationsSimulees, toast } from "./aide";

// Commandes du champ du Chat (« / »), avec les noms de Claude Code : menu, clavier, et ce que chacune fait.
const champ = (page: Page) =>
  page.getByRole("textbox", { name: "Message à Nova" });
const menu = (page: Page) => page.getByRole("listbox", { name: "Commandes" });
const choix = (page: Page, nom: string | RegExp) =>
  menu(page).getByRole("option", { name: nom });

const MESURE = {
  target: "local",
  engine: "IA locale",
  used: 9200,
  window: 16384,
  parts: [
    { id: "system", tokens: 1200 },
    { id: "tools", tokens: 5000 },
    { id: "messages", tokens: 3000 },
  ],
  forgotten: 12,
  can_compact: true,
};

/** Une conversation ouverte, avec les évènements diffusés par Nova envoyés par le test. */
async function ouvrir(
  page: Page,
  messages: object[] = [
    { role: "user", content: "Range mes photos" },
    { role: "assistant", content: "C'est rangé.", engine: "IA locale" },
  ],
) {
  await conversationsSimulees(page, ["Ranger", "Autre"]);
  await page.addInitScript(() => {
    window.EventSource = class extends EventTarget {
      static CLOSED = 2;
      readyState = 1;
      onopen?: () => void;
      constructor() {
        super();
        (window as unknown as { direct: object }).direct = this;
        setTimeout(() => this.onopen?.());
      }
      close() {}
    } as unknown as typeof EventSource;
  });
  const etat = {
    messages,
    envoyes: [] as string[],
    resumes: [] as Record<string, unknown>[],
    modes: [] as string[],
    mesure: { ...MESURE } as object,
  };
  await page.route("**/backend/api/conversations/essai-0", (route) =>
    route.fulfill({
      json: {
        id: "essai-0",
        title: "Ranger",
        updated_at: 1,
        messages: etat.messages,
        meta: {},
      },
    }),
  );
  await page.route("**/backend/api/conversations/essai-0/context*", (route) =>
    route.fulfill({ json: etat.mesure }),
  );
  await page.route("**/backend/api/conversations/essai-0/compact", (route) => {
    etat.resumes.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true } });
  });
  await page.route("**/backend/api/chat", (route) => {
    etat.envoyes.push(route.request().postDataJSON().text);
    return route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: `data: ${JSON.stringify({ type: "start", engine: "IA locale" })}\n\ndata: ${JSON.stringify({ type: "token", text: "Reçu." })}\n\ndata: ${JSON.stringify({ type: "done", engine: "IA locale" })}\n\n`,
    });
  });
  await page.route("**/backend/api/mode", (route) => {
    etat.modes.push(route.request().postDataJSON().mode);
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto("/?c=essai-0");
  await expect(page.getByRole("log", { name: "Conversation" })).not.toBeEmpty();
  await expect(page.getByText("Range mes photos")).toBeVisible();
  const diffuser = (ev: object) =>
    page.evaluate(
      (e) =>
        (
          window as unknown as {
            direct: { onmessage: (m: { data: string }) => void };
          }
        ).direct.onmessage({ data: JSON.stringify(e) }),
      { conversation_id: "essai-0", ...ev },
    );
  return { ...etat, etat, diffuser };
}

test("« / » ouvre le menu, on le filtre, on le parcourt au clavier, Échap le ferme", async ({
  page,
}) => {
  const { envoyes } = await ouvrir(page);
  await champ(page).fill("/");
  await expect(menu(page).getByRole("option")).toHaveCount(11); // « /stop » : seulement pendant une réponse
  await expect(choix(page, /\/clear/)).toHaveAttribute("aria-selected", "true");
  await champ(page).press("ArrowDown");
  await expect(choix(page, /\/compact/)).toHaveAttribute(
    "aria-selected",
    "true",
  );
  const actif = await champ(page).getAttribute("aria-activedescendant");
  await expect(choix(page, /\/compact/)).toHaveId(actif!);
  await champ(page).press("ArrowUp");
  await champ(page).press("ArrowUp");
  await expect(choix(page, /\/help/)).toHaveAttribute("aria-selected", "true");
  // Par le nom, ou par un mot français.
  await champ(page).fill("/con");
  await expect(menu(page).getByRole("option")).toHaveCount(2); // context, resume (continue)
  await champ(page).fill("/résu");
  await expect(menu(page).getByRole("option")).toHaveCount(2); // resume, compact
  // Tab complète, sans lancer.
  await champ(page).fill("/comp");
  await champ(page).press("Tab");
  await expect(champ(page)).toHaveValue("/compact ");
  await expect(champ(page)).toBeFocused();
  await champ(page).fill("/cl");
  await champ(page).press("Escape");
  await expect(menu(page)).toHaveCount(0);
  await expect(champ(page)).toHaveValue("/cl");
  await champ(page).press("e");
  await expect(menu(page)).toHaveCount(0); // fermé jusqu'à ce que le champ soit vidé
  await champ(page).fill("");
  await champ(page).fill("/cl");
  await expect(menu(page)).toBeVisible();
  expect(envoyes).toEqual([]);
});

test("ce qui n'est pas une commande part comme un message", async ({
  page,
}) => {
  const { envoyes } = await ouvrir(page);
  for (const texte of [
    "/tmp/notes.txt, lis-le",
    "/init",
    "/clear puis range",
    "voir /context",
  ]) {
    await champ(page).fill(texte);
    await expect(menu(page)).toHaveCount(0);
    await champ(page).press("Enter");
    await expect(champ(page)).toHaveValue("");
    await expect(
      page.getByRole("button", { name: "Arrêter", exact: true }),
    ).toHaveCount(0);
  }
  await expect.poll(() => envoyes.length).toBe(4);
  expect(envoyes[2]).toBe("/clear puis range");
});

test("/clear : nouvelle conversation, l'ancienne reste dans la liste", async ({
  page,
}) => {
  const { envoyes } = await ouvrir(page);
  await champ(page).fill("/clear");
  await champ(page).press("Enter");
  await expect(
    page.getByRole("heading", { name: "Que veux-tu que je fasse ?" }),
  ).toBeVisible();
  await expect(champ(page)).toHaveValue("");
  await expect(champ(page)).toBeFocused();
  await expect(page.getByRole("button", { name: /^Ranger/ })).toBeVisible();
  // Rien à mesurer ni à résumer dans une conversation vide.
  await champ(page).fill("/context");
  await champ(page).press("Enter");
  await expect(toast(page, "Contexte vide")).toBeVisible();
  await champ(page).fill("/compact");
  await page.getByRole("button", { name: "Envoyer", exact: true }).click();
  await expect(toast(page, "Rien à résumer")).toBeVisible();
  expect(envoyes).toEqual([]);
});

test("/context : de quoi le contexte est fait, et le résumer depuis là", async ({
  page,
}) => {
  const { resumes } = await ouvrir(page);
  await champ(page).fill("/context");
  await champ(page).press("Enter");
  const feuille = page.getByRole("dialog", { name: "Contexte" });
  await expect(
    feuille.getByRole("meter", { name: "Contexte utilisé" }),
  ).toHaveAttribute("aria-valuenow", "56");
  await expect(feuille).toContainText("environ 9,2 k sur 16 k jetons");
  await expect(feuille.getByRole("listitem")).toHaveCount(3);
  await expect(feuille).toContainText(
    "Les 12 plus anciens messages ne tiennent plus",
  );
  await feuille
    .getByRole("button", { name: "Résumer la conversation" })
    .click();
  await expect(feuille).toHaveCount(0);
  await expect.poll(() => resumes.length).toBe(1);
  expect(resumes[0]).toMatchObject({ focus: "" });
});

test("/context : le résumé automatique se coupe et se remet ; refusé, l'interrupteur revient", async ({
  page,
}) => {
  const { etat } = await ouvrir(page);
  etat.mesure = { ...MESURE, auto: true };
  const demandes: boolean[] = [];
  await page.route("**/backend/api/settings/auto-compact", (route) => {
    const { enabled } = route.request().postDataJSON();
    demandes.push(enabled);
    if (demandes.length > 1) return route.fulfill({ status: 500, json: {} });
    // La mesure relue ensuite est encore l'ancienne : c'est la réponse de Nova qui compte.
    return route.fulfill({ json: { auto_compact: enabled } });
  });
  await champ(page).fill("/context");
  await champ(page).press("Enter");
  const auto = page
    .getByRole("dialog", { name: "Contexte" })
    .getByRole("switch", { name: "Résumé automatique" });
  await expect(auto).toBeChecked();
  await page.route("**/backend/api/conversations/essai-0/context*", (route) =>
    route.abort(),
  );
  await auto.click();
  await expect(auto).not.toBeChecked();
  await expect(auto).toBeEnabled();
  expect(demandes).toEqual([false]);
  await auto.click();
  await expect.poll(() => demandes).toEqual([false, true]);
  await expect(auto).toBeEnabled();
  await expect(auto).not.toBeChecked();
});

test("résumé fait par Nova toute seule : son repère arrive dans le fil, sans message ni attente", async ({
  page,
}) => {
  const { etat, envoyes, diffuser } = await ouvrir(page);
  const repere = page.getByRole("group", { name: "Conversation résumée" });
  // Celui d'une autre conversation ne change rien ici.
  await diffuser({
    type: "compacted",
    conversation_id: "essai-1",
    ok: true,
    auto: true,
  });
  etat.messages.push({
    role: "assistant",
    content: "Tu ranges tes photos par année.",
    engine: "Résumé",
  });
  await champ(page).fill("Je suis en train d'écrire");
  await diffuser({ type: "compacted", ok: true, auto: true });
  await expect(repere).toHaveCount(1);
  await expect(champ(page)).toHaveValue("Je suis en train d'écrire");
  await expect(page.getByText("Range mes photos")).toBeVisible();
  await expect(toast(page, "Conversation résumée")).toHaveCount(0);
  await repere.getByRole("button", { name: "Conversation résumée" }).click();
  await expect(repere).toContainText("Tu ranges tes photos par année.");
  // Annoncé deux fois (reconnexion) : un seul repère ; et on écrit comme d'habitude.
  await diffuser({ type: "compacted", ok: true, auto: true });
  await champ(page).press("Enter");
  await expect.poll(() => envoyes).toEqual(["Je suis en train d'écrire"]);
  await expect(repere).toHaveCount(1);
});

test("résumé automatique sur un écran en retard : la conversation est relue, le repère n'est pas au mauvais endroit", async ({
  page,
}) => {
  const { etat, diffuser } = await ouvrir(page);
  etat.messages.push(
    { role: "user", content: "Et mes vidéos ?" },
    { role: "assistant", content: "Rangées aussi.", engine: "IA locale" },
    { role: "assistant", content: "Tout est rangé.", engine: "Résumé" },
  );
  await diffuser({ type: "compacted", ok: true, auto: true });
  await expect(page.getByText("Rangées aussi.")).toBeVisible();
  await expect(
    page.getByRole("group", { name: "Conversation résumée" }),
  ).toHaveCount(1);
});

test("/compact : on voit qu'elle résume, puis le repère et ce qu'on y gagne ; les messages restent", async ({
  page,
}) => {
  const { resumes, envoyes, etat, diffuser } = await ouvrir(page);
  await champ(page).fill("/compact garde les dates");
  await champ(page).press("Enter");
  await expect(champ(page)).toHaveValue("");
  await expect.poll(() => resumes.length).toBe(1);
  expect(resumes[0].focus).toBe("garde les dates");
  await diffuser({
    type: "activity",
    active: true,
    engine: "",
    label: "Nova résume la conversation",
    stage: "compact",
    since: Date.now() / 1000,
  });
  await expect(page.getByText("Nova résume la conversation")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Arrêter", exact: true }),
  ).toBeVisible();
  // Un message écrit pendant ce temps reste dans le champ.
  await champ(page).fill("Et les vidéos ?");
  await champ(page).press("Enter");
  await expect(toast(page, "Nova résume la conversation")).toBeVisible();
  await expect(champ(page)).toHaveValue("Et les vidéos ?");
  etat.messages = [
    ...etat.messages,
    {
      role: "assistant",
      content: "Photos rangées le 3 mai.",
      engine: "Résumé",
    },
  ];
  await diffuser({ type: "activity", active: false });
  await diffuser({ type: "compacted", ok: true, before: 9200, after: 6400 });
  await expect(toast(page, "9,2 k jetons avant, 6,4 k")).toBeVisible();
  await expect(page.getByText("Range mes photos")).toBeVisible();
  const repere = page.getByRole("button", { name: "Conversation résumée" });
  await expect(page.getByText("Photos rangées le 3 mai.")).toHaveCount(0);
  await repere.click();
  await expect(page.getByText("Photos rangées le 3 mai.")).toBeVisible();
  await expect(repere).toHaveAttribute("aria-expanded", "true");
  await champ(page).press("Enter");
  await expect.poll(() => envoyes).toEqual(["Et les vidéos ?"]);
});

test("résumé raté ou arrêté : c'est dit, à l'écran qui l'a demandé", async ({
  page,
}) => {
  const { diffuser, resumes } = await ouvrir(page);
  await diffuser({ type: "compacted", ok: false, error: "D'un autre écran" });
  await champ(page).fill("/compact");
  await champ(page).press("Enter");
  await expect.poll(() => resumes.length).toBe(1);
  let arrets = 0;
  await page.route("**/backend/api/chat/essai-0/stop", (route) => {
    arrets += 1;
    return route.fulfill({ json: { ok: true } });
  });
  await diffuser({
    type: "activity",
    active: true,
    label: "Nova résume la conversation",
    stage: "compact",
  });
  await page.getByRole("button", { name: "Arrêter", exact: true }).click();
  await expect.poll(() => arrets).toBe(1);
  await diffuser({ type: "activity", active: false });
  await diffuser({ type: "compacted", ok: false, error: "Résumé arrêté" });
  await expect(toast(page, "Résumé arrêté")).toBeVisible();
  await expect(toast(page, "D'un autre écran")).toHaveCount(0);
  // Refusé d'emblée : la raison de Nova.
  await page.route("**/backend/api/conversations/essai-0/compact", (route) =>
    route.fulfill({ status: 409, json: { detail: "Nova travaille ici" } }),
  );
  await champ(page).fill("/compact");
  await champ(page).press("Enter");
  await expect(toast(page, "Nova travaille ici")).toBeVisible();
});

test("/model et /permissions : on choisit dans une liste, le choix actuel est coché", async ({
  page,
}) => {
  const { modes } = await ouvrir(page);
  await champ(page).fill("/mod");
  await champ(page).press("Enter");
  await expect(champ(page)).toHaveValue("/model ");
  await expect(choix(page, /IA locale/)).toBeVisible();
  await expect(
    menu(page).getByRole("option", { selected: true }),
  ).toContainText("choisi");
  await champ(page).fill("/model loc");
  await expect(menu(page)).toHaveCount(0);
  await champ(page).fill("/model ia");
  await champ(page).press("Enter");
  await expect(toast(page, "Cerveau : IA locale")).toBeVisible();
  await expect(champ(page)).toHaveValue("");
  expect(modes).toEqual(["mac_only"]);
  await champ(page).fill("/permissions");
  await champ(page).press("Enter");
  await expect(menu(page).getByRole("option")).toHaveCount(3);
});

test("rouvert, le menu ne garde pas la ligne choisie la fois d'avant", async ({
  page,
}) => {
  await ouvrir(page);
  await champ(page).fill("/permissions ");
  await champ(page).press("ArrowDown");
  await champ(page).press("Escape");
  await champ(page).fill("");
  await champ(page).fill("/permissions ");
  const active = menu(page).getByRole("option", { selected: true });
  await expect(active).toContainText("choisi");
  await champ(page).fill("/");
  await champ(page).press("ArrowDown");
  await champ(page).fill("");
  await champ(page).fill("/");
  await expect(active).toContainText("/clear");
});

test("/compact refusé : la consigne écrite revient dans le champ", async ({
  page,
}) => {
  const { diffuser, resumes } = await ouvrir(page);
  await diffuser({ type: "activity", active: true, label: "Nova réfléchit" });
  await champ(page).fill("/compact garde les dates");
  await champ(page).press("Enter");
  await expect(toast(page, "Nova travaille")).toBeVisible();
  await expect(champ(page)).toHaveValue("/compact garde les dates");
  await diffuser({ type: "activity", active: false });
  await page.route("**/backend/api/conversations/essai-0/compact", (route) =>
    route.fulfill({ status: 503, json: { detail: "Nova se met à jour" } }),
  );
  await champ(page).press("Enter");
  await expect(toast(page, "Nova se met à jour")).toBeVisible();
  await expect(champ(page)).toHaveValue("/compact garde les dates");
  expect(resumes).toEqual([]);
});

test("résumé lancé puis raté : la consigne revient dans le champ, ou dans le message si on écrit déjà", async ({
  page,
}) => {
  const { diffuser, resumes } = await ouvrir(page);
  const error = "L'IA locale est coupée";
  await champ(page).fill("/compact garde les dates");
  await champ(page).press("Enter");
  await expect.poll(() => resumes.length).toBe(1);
  await diffuser({ type: "compacted", ok: false, error });
  await expect(toast(page, error)).toBeVisible();
  await expect(champ(page)).toHaveValue("/compact garde les dates");
  await champ(page).press("Enter");
  await expect.poll(() => resumes.length).toBe(2);
  await champ(page).fill("Un brouillon");
  await diffuser({ type: "compacted", ok: false, error });
  await expect(
    toast(page, "/compact garde les dates").getByRole("button", {
      name: "Copier",
    }),
  ).toBeVisible();
  await expect(champ(page)).toHaveValue("Un brouillon");
});

test("refus tardif après un changement de conversation : la consigne ne s'écrit pas dans l'autre", async ({
  page,
}) => {
  await ouvrir(page);
  let refuser = () => {};
  await page.route(
    "**/backend/api/conversations/essai-0/compact",
    async (route) => {
      await new Promise<void>((ok) => (refuser = ok));
      return route.abort();
    },
  );
  await champ(page).fill("/compact garde les dates");
  await champ(page).press("Enter");
  await expect(champ(page)).toHaveValue("");
  await page.getByRole("button", { name: "Autre", exact: true }).click();
  await expect(page.getByText("Message de essai-1")).toBeVisible();
  refuser();
  await expect(toast(page, "/compact garde les dates")).toBeVisible();
  await expect(champ(page)).toHaveValue("");
});

test("résumé qui finit sous le doigt : un second appui sur Arrêter n'ouvre pas le micro", async ({
  page,
}) => {
  const { diffuser } = await ouvrir(page);
  await diffuser({
    type: "activity",
    active: true,
    label: "Nova résume la conversation",
    stage: "compact",
  });
  await expect(
    page.getByRole("button", { name: "Arrêter", exact: true }),
  ).toBeVisible();
  // Mesuré dans la page : la protection ne dure que 600 ms.
  const bloque = await page.evaluate(async () => {
    const w = window as unknown as {
      direct: { onmessage: (m: { data: string }) => void };
    };
    w.direct.onmessage({
      data: JSON.stringify({
        type: "activity",
        active: false,
        conversation_id: "essai-0",
      }),
    });
    await new Promise((r) => setTimeout(r, 150));
    return document.querySelector<HTMLButtonElement>(
      '[aria-label="Dicter un message"]',
    )?.disabled;
  });
  expect(bloque).toBe(true);
  await expect(
    page.getByRole("button", { name: "Dicter un message" }),
  ).toBeEnabled();
});

test("résumé fini pendant qu'on était ailleurs : le repère est là au retour, et on peut continuer avec Claude", async ({
  page,
}) => {
  const { diffuser, etat } = await ouvrir(page, [
    { role: "user", content: "Range mes photos" },
    { role: "assistant", content: "C'est rangé.", engine: "Claude Code" },
  ]);
  const continuer = page.getByRole("button", { name: "Continuer avec Claude" });
  await expect(continuer).toBeVisible();
  await diffuser({
    type: "activity",
    active: true,
    label: "Nova résume la conversation",
    stage: "compact",
  });
  await expect(page.getByText("Nova résume la conversation")).toBeVisible();
  await page.getByRole("button", { name: /^Todo/ }).click();
  await expect(champ(page)).toBeHidden();
  etat.messages = [
    ...etat.messages,
    {
      role: "assistant",
      content: "Claude Code a résumé sa session.",
      engine: "Résumé de Claude Code",
    },
  ];
  await diffuser({ type: "activity", active: false });
  await expect(champ(page)).toBeHidden(); // on n'est pas ramené au Chat
  await page.getByRole("button", { name: /^Chat/ }).click();
  await expect(page.getByText("Session de Claude Code résumée")).toBeVisible();
  await expect(continuer).toBeVisible();
});

test("« Réessayer » pendant un résumé : le texte n'est pas perdu", async ({
  page,
}) => {
  const { diffuser } = await ouvrir(page);
  await page.route("**/backend/api/chat", (route) => route.abort());
  await champ(page).fill("Et les vidéos ?");
  await champ(page).press("Enter");
  const encore = page.getByRole("button", { name: "Réessayer" });
  await expect(encore).toBeVisible();
  await champ(page).fill("");
  await diffuser({
    type: "activity",
    active: true,
    label: "Nova résume la conversation",
    stage: "compact",
  });
  await encore.click();
  await expect(champ(page)).toHaveValue("Et les vidéos ?");
});

test("une notification touchée ferme la feuille du contexte", async ({
  page,
}) => {
  await ouvrir(page);
  await champ(page).fill("/context");
  await champ(page).press("Enter");
  const feuille = page.getByRole("dialog", { name: "Contexte" });
  await expect(feuille).toBeVisible();
  await page.evaluate(() =>
    navigator.serviceWorker.dispatchEvent(
      new MessageEvent("message", {
        data: { type: "nova-open", url: "/?c=essai-1" },
      }),
    ),
  );
  await expect(feuille).toHaveCount(0);
  await expect(page.getByText("Message de essai-1")).toBeVisible();
});

test("panneau Session après un résumé de Claude : pas la mesure d'avant", async ({
  page,
}) => {
  const { etat } = await ouvrir(page, [
    { role: "user", content: "Range mes photos" },
    {
      role: "assistant",
      content: "C'est rangé.",
      engine: "Claude Code",
      agent: [{ kind: "context", id: "context", used: 180000, window: 200000 }],
    },
    {
      role: "assistant",
      content: "Claude Code a résumé sa session.",
      engine: "Résumé de Claude Code",
    },
  ]);
  etat.mesure = {
    target: "claude",
    engine: "Claude Code",
    used: null,
    window: 200000,
    parts: [],
    forgotten: 0,
    can_compact: true,
  };
  let finir = () => {};
  await page.unroute("**/backend/api/chat");
  await page.route("**/backend/api/chat", async (route) => {
    await new Promise<void>((ok) => (finir = ok));
    return route.abort();
  });
  await champ(page).fill("/session");
  await champ(page).press("Enter");
  const panneau = page.getByRole("complementary", { name: "Session" });
  await expect(panneau).toContainText("donnera la mesure");
  await champ(page).fill("continue");
  await champ(page).press("Enter");
  await expect(
    page.getByRole("button", { name: "Arrêter", exact: true }),
  ).toBeVisible();
  await expect(panneau).toContainText("donnera la mesure");
  await expect(panneau.getByRole("meter")).toHaveCount(0);
  finir();
});

test("/session, /resume, /copy et /help font ce qu'ils disent", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await ouvrir(page);
  const lancer = async (c: string) => {
    await champ(page).fill(c);
    await champ(page).press("Enter");
  };
  await lancer("/copy");
  await expect(toast(page, "Réponse copiée")).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    "C'est rangé.",
  );
  await lancer("/session");
  const panneau = page.getByRole("complementary", { name: "Session" });
  await expect(
    panneau.getByRole("meter", { name: "Contexte utilisé" }),
  ).toBeVisible();
  await lancer("/session");
  await expect(panneau).toHaveCount(0);
  await lancer("/help");
  const aide = page.getByRole("dialog", { name: "Raccourcis clavier" });
  await expect(
    aide.getByRole("list", { name: "Commandes du Chat" }),
  ).toContainText("/compact");
  await page.keyboard.press("Escape");
  await expect(aide).toHaveCount(0);
  await lancer("/resume");
  await expect(page.getByRole("dialog", { name: /Recherch/ })).toBeVisible();
});

test.describe("au téléphone", () => {
  test.use({
    viewport: { width: 375, height: 667 },
    hasTouch: true,
    isMobile: true,
  });
  test("le menu se touche, tient dans l'écran, et ses lignes sont assez hautes", async ({
    page,
  }) => {
    const { resumes } = await ouvrir(page);
    await champ(page).tap();
    await champ(page).fill("/");
    const cadre = (await menu(page).boundingBox())!;
    expect(cadre.x).toBeGreaterThanOrEqual(0);
    expect(cadre.x + cadre.width).toBeLessThanOrEqual(375);
    expect(cadre.y).toBeGreaterThanOrEqual(0);
    for (const o of await menu(page).getByRole("option").all())
      expect((await o.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await choix(page, /\/compact/).tap();
    await expect.poll(() => resumes.length).toBe(1);
    await expect(menu(page)).toHaveCount(0);
    // « Envoyer » lance aussi une commande écrite en entier.
    await champ(page).fill("/context");
    await page.getByRole("button", { name: "Envoyer", exact: true }).tap();
    await expect(page.getByRole("dialog", { name: "Contexte" })).toBeVisible();
  });
});
