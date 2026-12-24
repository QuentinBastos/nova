import { type Page, expect, test } from "@playwright/test";
import { conversationsSimulees, toast } from "./aide";

// Plusieurs conversations à la fois : envoyer dans une autre pendant qu'une réponse s'écrit. Nova finit la première
// seule, et sa réponse est relue quand on y revient. Réponses et évènements envoyés par le test.
type Flux = { envoyer: (ev: object) => void; coupe: boolean };
async function preparer(page: Page, { lent = false } = {}) {
  await conversationsSimulees(page, ["Première", "Seconde"]);
  await page.addInitScript((retenir) => {
    const vrai = window.fetch.bind(window);
    const w = window as unknown as {
      flux: Flux[];
      demandes: { text: string; conversation_id: string }[];
      arrets: string[];
      direct: { onmessage: (m: { data: string }) => void };
      lacher: () => void;
    };
    w.flux = [];
    w.demandes = [];
    w.arrets = [];
    window.EventSource = class extends EventTarget {
      static CLOSED = 2;
      readyState = 1;
      onopen?: () => void;
      constructor() {
        super();
        w.direct = this as unknown as typeof w.direct;
        setTimeout(() => this.onopen?.());
      }
      close() {}
    } as unknown as typeof EventSource;
    window.fetch = async (input, init) => {
      const url = String(input instanceof Request ? input.url : input);
      if (/\/chat\/[^/]+\/stop$/.test(url)) {
        w.arrets.push(url.split("/").at(-2)!);
        return Response.json({ ok: true });
      }
      if (!url.endsWith("/backend/api/chat")) return vrai(input, init);
      w.demandes.push(JSON.parse(String(init?.body)));
      if (retenir) await new Promise<void>((ok) => (w.lacher = ok));
      const f: Flux = { envoyer: () => {}, coupe: false };
      const corps = new ReadableStream({
        start(c) {
          f.envoyer = (ev) =>
            c.enqueue(
              new TextEncoder().encode(`data: ${JSON.stringify(ev)}\n\n`),
            );
          init?.signal?.addEventListener("abort", () => {
            f.coupe = true;
            c.error(new DOMException("arrêt", "AbortError"));
          });
        },
      });
      w.flux.push(f);
      return new Response(corps, {
        headers: { "Content-Type": "text/event-stream" },
      });
    };
  }, lent);
  await page.goto("/?c=essai-0");
  await expect(page.getByText("Message de essai-0")).toBeVisible();
  type W = {
    flux: Flux[];
    demandes: { text: string; conversation_id: string }[];
    arrets: string[];
    direct: { onmessage: (m: { data: string }) => void };
    lacher: () => void;
  };
  return {
    envoyer: (n: number, ev: object) =>
      page.evaluate(
        ([i, e]) =>
          (window as unknown as W).flux[i as number].envoyer(e as object),
        [n, ev] as const,
      ),
    activite: (cid: string, active: boolean) =>
      page.evaluate(
        ([c, a]) =>
          (window as unknown as W).direct.onmessage({
            data: JSON.stringify({
              type: "activity",
              conversation_id: c,
              active: a,
              engine: "Claude Code",
              label: "Claude Code réfléchit",
            }),
          }),
        [cid, active] as const,
      ),
    lire: () =>
      page.evaluate(() => {
        const w = window as unknown as W;
        return {
          demandes: w.demandes.map((d) => [d.conversation_id, d.text]),
          coupes: w.flux.map((f) => f.coupe),
          arrets: w.arrets,
        };
      }),
    lacher: () => page.evaluate(() => (window as unknown as W).lacher()),
  };
}
const champ = (page: Page) =>
  page.getByRole("textbox", { name: "Message à Nova" });
const envoyer = async (page: Page, texte: string) => {
  await champ(page).fill(texte);
  await champ(page).press("Enter");
};

test("deux conversations à la fois : la seconde répond, la première finit seule et se relit", async ({
  page,
}) => {
  const f = await preparer(page);
  await envoyer(page, "Corrige le bug");
  await expect.poll(async () => (await f.lire()).coupes.length).toBe(1);
  await f.activite("essai-0", true);
  await f.envoyer(0, { type: "start", engine: "Claude Code" });
  await f.envoyer(0, { type: "token", text: "Je cherche." });
  await expect(page.getByText("Je cherche.")).toBeVisible();

  await page.getByRole("button", { name: "Seconde", exact: true }).click();
  await expect(page.getByText("Message de essai-1")).toBeVisible();
  await champ(page).fill("Et la doc ?");
  await expect(
    page.getByRole("button", { name: "Envoyer", exact: true }),
  ).toBeEnabled();
  await champ(page).press("Enter");
  await expect.poll(async () => (await f.lire()).demandes.length).toBe(2);
  await f.activite("essai-1", true);
  await f.envoyer(1, { type: "token", text: "Voici la doc." });
  await expect(page.getByText("Voici la doc.")).toBeVisible();
  const etat = await f.lire();
  expect(etat.demandes).toEqual([
    ["essai-0", "Corrige le bug"],
    ["essai-1", "Et la doc ?"],
  ]);
  // L'écran a lâché la première, sans l'arrêter chez Nova.
  expect(etat.coupes).toEqual([true, false]);
  expect(etat.arrets).toEqual([]);
  await expect(page.getByText("Réponse interrompue")).toHaveCount(0);

  // « Arrêter » vise celle qu'on regarde.
  await page.getByRole("button", { name: "Arrêter", exact: true }).click();
  await expect.poll(async () => (await f.lire()).arrets).toEqual(["essai-1"]);
  await f.activite("essai-1", false);

  // De retour sur la première : elle travaille encore, puis sa réponse arrive.
  await page.route("**/backend/api/conversations/essai-0", (route) =>
    route.fulfill({
      json: {
        id: "essai-0",
        title: "Première",
        updated_at: 1,
        messages: [
          { role: "user", content: "Corrige le bug" },
          {
            role: "assistant",
            content: "C'est corrigé.",
            engine: "Claude Code",
          },
        ],
        meta: {},
      },
    }),
  );
  await page
    .getByRole("button", { name: /Première/ })
    .first()
    .click();
  await f.activite("essai-0", false);
  await expect(page.getByText("C'est corrigé.")).toBeVisible();
});

test("message d'avant pas encore reçu par Nova : rien n'est coupé, le texte reste", async ({
  page,
}) => {
  const f = await preparer(page, { lent: true });
  await envoyer(page, "Corrige le bug");
  await expect.poll(async () => (await f.lire()).demandes.length).toBe(1);
  await page.getByRole("button", { name: "Seconde", exact: true }).click();
  await expect(page.getByText("Message de essai-1")).toBeVisible();
  await envoyer(page, "Et la doc ?");
  await expect(toast(page, "encore en route")).toBeVisible();
  await expect(champ(page)).toHaveValue("Et la doc ?");
  expect((await f.lire()).demandes).toHaveLength(1);
  await f.lacher();
  await expect.poll(async () => (await f.lire()).coupes).toEqual([false]);
  await champ(page).press("Enter");
  await expect.poll(async () => (await f.lire()).demandes.length).toBe(2);
  await f.lacher();
});
