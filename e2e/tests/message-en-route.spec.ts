import { type Page, expect, test } from "@playwright/test";
import { conversationsSimulees, toast } from "./aide";
import { micro } from "./voix";

// Parler à Nova pendant qu'elle travaille : le message attend sous la réponse, elle le lit en route, et la suite s'écrit
// après lui. La réponse est envoyée par morceaux par le test (page.route la rendrait d'un bloc).
test.use(micro("micro-parole.wav")); // pour la dictée pendant une réponse
const CID = "essai-flux";
type Ev = Record<string, unknown>;

async function flux(page: Page) {
  await page.addInitScript((cid) => {
    const vrai = window.fetch.bind(window);
    const w = window as unknown as {
      envoyer: (ev: object) => void;
      finir: () => void;
      demandes: string[];
    };
    w.demandes = [];
    // Évènements diffusés par Nova à tous les écrans (« activity ») : envoyés par le test.
    window.EventSource = class extends EventTarget {
      static CLOSED = 2;
      readyState = 1;
      onopen?: () => void;
      onmessage?: (e: { data: string }) => void;
      constructor() {
        super();
        (window as unknown as { direct: object }).direct = this;
        setTimeout(() => this.onopen?.());
      }
      close() {}
    } as unknown as typeof EventSource;
    window.fetch = (input, init) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.endsWith(`/chat/${cid}/stop`))
        return Promise.resolve(Response.json({ ok: true }));
      if (!url.endsWith("/backend/api/chat")) return vrai(input, init);
      w.demandes.push(JSON.parse(String(init?.body)).text);
      const corps = new ReadableStream({
        start(c) {
          const enc = new TextEncoder();
          w.envoyer = (ev) =>
            c.enqueue(enc.encode(`data: ${JSON.stringify(ev)}\n\n`));
          w.finir = () => c.close();
          init?.signal?.addEventListener("abort", () =>
            c.error(new DOMException("arrêt", "AbortError")),
          );
        },
      });
      return Promise.resolve(
        new Response(corps, {
          headers: { "Content-Type": "text/event-stream" },
        }),
      );
    };
  }, CID);
  const ajoutes: { id: string; text: string }[] = [];
  let refuse = false;
  await page.route(`**/backend/api/chat/${CID}/add`, (route) => {
    if (refuse) return route.fulfill({ status: 409, json: { detail: "fini" } });
    ajoutes.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true } });
  });
  // Nova rend un message repris ou resté non lu, une seule fois.
  const rendus: string[] = [];
  const lus = new Set<string>();
  await page.route(`**/backend/api/chat/${CID}/add/*`, async (route) => {
    const id = route.request().url().split("/").pop()!;
    const m = ajoutes.find((x) => x.id === id);
    const ok = Boolean(m) && !lus.has(id) && !rendus.includes(id);
    if (ok) rendus.push(id);
    // Comme Nova : l'état sans ce message est diffusé avant la réponse.
    if (ok) await activite({ queued: [] });
    return route.fulfill({ json: { ok, text: ok ? m!.text : "" } });
  });
  const activite = (ev: Ev) =>
    page.evaluate(
      (e) =>
        (
          window as unknown as {
            direct: { onmessage: (m: { data: string }) => void };
          }
        ).direct.onmessage({ data: JSON.stringify(e) }),
      {
        type: "activity",
        active: true,
        conversation_id: CID,
        engine: "PC à GPU",
        label: "Nova écrit",
        ...ev,
      },
    );
  const envoyer = (ev: Ev) =>
    page.evaluate(
      (e) => (window as unknown as { envoyer: (x: object) => void }).envoyer(e),
      { conversation_id: CID, message_id: "m1", ...ev },
    );
  return {
    ajoutes,
    rendus,
    lire: (id: string) => lus.add(id),
    activite,
    refuser: () => (refuse = true),
    envoyer,
    finir: async () => {
      await envoyer({ type: "done", engine: "PC à GPU" });
      await page.evaluate(() =>
        (window as unknown as { finir: () => void }).finir(),
      );
    },
    demandes: () =>
      page.evaluate(
        () => (window as unknown as { demandes: string[] }).demandes,
      ),
  };
}
const champ = (page: Page) =>
  page.getByRole("textbox", { name: "Message à Nova" });
const attente = (page: Page) =>
  page.getByRole("list", { name: "Messages en attente" });

async function commencer(page: Page) {
  const f = await flux(page);
  await page.goto("/?new=chat");
  await champ(page).fill("Range mes fichiers");
  await champ(page).press("Enter");
  await f.envoyer({ type: "conversation" });
  await f.envoyer({ type: "start", engine: "PC à GPU" });
  await f.envoyer({ type: "token", text: "Je regarde le dossier." });
  await expect(page.getByText("Je regarde le dossier.")).toBeVisible();
  return f;
}

test("message ajouté pendant une réponse : il attend dessous, puis la suite s'écrit après lui", async ({
  page,
}) => {
  const f = await commencer(page);
  await expect(champ(page)).toHaveAttribute(
    "placeholder",
    "Ajoute un message…",
  );
  await champ(page).fill("Laisse les photos");
  await expect(
    page.getByRole("button", { name: "Arrêter", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Envoyer", exact: true }),
  ).toBeEnabled();
  await champ(page).press("Enter");
  await expect(champ(page)).toHaveValue("");
  await expect(attente(page)).toContainText("Laisse les photos");
  await expect(attente(page)).toContainText("à la prochaine étape");
  await expect.poll(() => f.ajoutes.length).toBe(1);
  // La réponse continue sans s'arrêter, le message reste dessous.
  await f.envoyer({ type: "token", text: " Il y a 12 fichiers." });
  await expect(
    page.getByText("Je regarde le dossier. Il y a 12 fichiers."),
  ).toBeVisible();
  await f.envoyer({ type: "user_added", items: f.ajoutes });
  await expect(attente(page)).toHaveCount(0);
  await f.envoyer({ type: "token", text: "D'accord, sans les photos." });
  await f.finir();
  const fil = page.getByRole("log", { name: "Conversation" });
  await expect(fil).toContainText(
    /Range mes fichiers.*Il y a 12 fichiers\..*Laisse les photos.*D'accord, sans les photos\./s,
  );
  await expect(page.getByText("Laisse les photos")).toHaveCount(1);
  await page.waitForTimeout(1800);
  await expect(champ(page)).toHaveValue(""); // lu : il ne revient pas dans le champ
  expect(await f.demandes()).toEqual(["Range mes fichiers"]);
});

test("message repris avant d'être lu : son texte revient dans le champ", async ({
  page,
}) => {
  const f = await commencer(page);
  await champ(page).fill("Plutôt demain");
  await champ(page).press("Enter");
  await expect.poll(() => f.ajoutes.length).toBe(1);
  await f.activite({ queued: f.ajoutes });
  await attente(page).getByRole("button", { name: "Reprendre" }).click();
  await expect(attente(page)).toHaveCount(0);
  await expect(champ(page)).toHaveValue("Plutôt demain");
  // Déjà lu entre-temps : il reste envoyé.
  await champ(page).press("Enter");
  await expect.poll(() => f.ajoutes.length).toBe(2);
  f.lire(f.ajoutes[1].id);
  await attente(page).getByRole("button", { name: "Reprendre" }).click();
  await expect(toast(page, "Nova l’a déjà lu.")).toBeVisible();
  await expect(champ(page)).toHaveValue("");
});

test("réponse arrêtée avant la lecture : le message revient dans le champ, avant ce qu'on tapait", async ({
  page,
}) => {
  const f = await commencer(page);
  await champ(page).fill("Et le dossier Images ?");
  await champ(page).press("Enter");
  await expect.poll(() => f.ajoutes.length).toBe(1);
  await champ(page).fill("Autre idée");
  await page.getByRole("button", { name: "Arrêter", exact: true }).click();
  await expect(champ(page)).toHaveValue("Et le dossier Images ?\n\nAutre idée");
  await expect(attente(page)).toHaveCount(0);
});

test("la réponse finit au moment où le message part : il est envoyé comme les autres", async ({
  page,
}) => {
  const f = await commencer(page);
  f.refuser();
  await champ(page).fill("Merci, et ensuite ?");
  await champ(page).press("Enter");
  await expect(attente(page)).toHaveCount(0);
  expect(await f.demandes()).toHaveLength(1);
  await f.finir();
  await expect
    .poll(f.demandes)
    .toEqual(["Range mes fichiers", "Merci, et ensuite ?"]);
  await expect(page.getByText("Merci, et ensuite ?")).toHaveCount(1);
});

test("Nova injoignable : le message revient dans le champ et le dit", async ({
  page,
}) => {
  await commencer(page);
  await page.route(`**/backend/api/chat/${CID}/add`, (r) => r.abort());
  await champ(page).fill("Tu m'entends ?");
  await champ(page).press("Enter");
  await expect(toast(page, "Message non envoyé")).toBeVisible();
  await expect(champ(page)).toHaveValue("Tu m'entends ?");
  await expect(attente(page)).toHaveCount(0);
});

test("tâche lancée d'ailleurs à Claude Code : on y ajoute aussi un message, qui dit quand il part", async ({
  page,
}) => {
  await conversationsSimulees(page, ["Corriger le bug"]);
  await page.route("**/backend/api/events", (r) =>
    r.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: `retry: 600000\ndata: ${JSON.stringify({
        type: "activity",
        active: true,
        conversation_id: "essai-0",
        engine: "Claude Code",
        label: "Claude Code réfléchit",
        since: Date.now() / 1000,
        queued: [{ id: "add-telephone", text: "Écrit au téléphone" }],
      })}\n\n`,
    }),
  );
  await page.route("**/backend/api/activity", (r) =>
    r.fulfill({
      json: [
        {
          active: true,
          conversation_id: "essai-0",
          engine: "Claude Code",
          label: "Claude Code réfléchit",
          queued: [{ id: "add-telephone", text: "Écrit au téléphone" }],
        },
      ],
    }),
  );
  const recus: string[] = [];
  await page.route("**/backend/api/chat/essai-0/add", (route) => {
    recus.push(route.request().postDataJSON().text);
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto("/?c=essai-0");
  await expect(attente(page)).toContainText("Écrit au téléphone");
  await expect(attente(page)).toContainText("Part quand Claude Code aura fini");
  await champ(page).fill("Lance aussi les tests");
  await champ(page).press("Enter");
  await expect.poll(() => recus).toEqual(["Lance aussi les tests"]);
  await expect(attente(page).getByRole("listitem")).toHaveCount(2);
});

test("page en veille pendant que Nova lisait le message : il ne revient pas dans le champ", async ({
  page,
}) => {
  const f = await commencer(page);
  await champ(page).fill("Lance aussi les tests");
  await champ(page).press("Enter");
  await expect.poll(() => f.ajoutes.length).toBe(1);
  await f.activite({ queued: f.ajoutes });
  f.lire(f.ajoutes[0].id); // lu, mais « user_added » n'est jamais arrivé ici
  await f.finir();
  await f.activite({ active: false });
  await expect(attente(page)).toHaveCount(0);
  await page.waitForTimeout(1800);
  await expect(champ(page)).toHaveValue("");
});

test("conversation rouverte : un message jamais lu revient dans le champ", async ({
  page,
}) => {
  await conversationsSimulees(page, ["Ranger", "Autre"]);
  await page.route("**/backend/api/conversations/essai-0", (route) =>
    route.fulfill({
      json: {
        id: "essai-0",
        title: "Ranger",
        updated_at: Date.now() / 1000,
        messages: [{ role: "user", content: "Range" }],
        meta: {
          unread: [
            { id: "add-00000001", text: "Laisse les photos" },
            { id: "add-00000002", text: "Et les vidéos" },
          ],
        },
      },
    }),
  );
  await page.route("**/backend/api/chat/essai-0/add/*", (route) =>
    route.fulfill({
      json: {
        ok: true,
        text: route.request().url().endsWith("1")
          ? "Laisse les photos"
          : "Et les vidéos",
      },
    }),
  );
  await page.goto("/?c=essai-0");
  await expect(champ(page)).toHaveValue("Laisse les photos\n\nEt les vidéos");
});

test("message pas envoyé d'une conversation quittée : il l'y attend, sans se mêler à ce qu'on écrit ailleurs", async ({
  page,
}) => {
  const f = await commencer(page);
  let couper = () => {};
  await page.route(`**/backend/api/chat/${CID}/add`, async (route) => {
    await new Promise<void>((fini) => (couper = fini));
    return route.abort();
  });
  await page.route(`**/backend/api/conversations/${CID}`, (route) =>
    route.fulfill({
      json: { id: CID, title: "Ranger", updated_at: 0, messages: [], meta: {} },
    }),
  );
  await champ(page).fill("Pousse aussi la branche");
  await champ(page).press("Enter");
  await expect(attente(page)).toContainText("Pousse aussi la branche");
  await page.keyboard.press("ControlOrMeta+Shift+KeyO");
  await champ(page).fill("Acheter du pain");
  couper();
  await expect(toast(page, "Message pas envoyé")).toBeVisible();
  await expect(champ(page)).toHaveValue("Acheter du pain");
  await champ(page).fill("");
  await page.evaluate((c) => {
    window.dispatchEvent(
      new CustomEvent("nova:goto", {
        detail: { view: "chat", conversation: c },
      }),
    );
  }, CID);
  await expect(champ(page)).toHaveValue("Pousse aussi la branche");
  await f.finir();
});

test("dicter pendant une réponse : le micro garde sa place, et un message rendu n'est pas effacé", async ({
  page,
}) => {
  const f = await flux(page);
  await page.route("**/backend/api/voice/stt?live=true*", (route) =>
    route.fulfill({
      json: { segments: [{ end: 1, text: "Et ensuite" }], duration: 1 },
    }),
  );
  let relu = 0;
  await page.route("**/backend/api/voice/stt", (route) => {
    relu += 1;
    return route.fulfill({ json: { text: "Et ensuite les vidéos." } });
  });
  await page.goto("/?new=chat");
  await champ(page).fill("Range mes fichiers");
  await champ(page).press("Enter");
  await f.envoyer({ type: "conversation" });
  await f.envoyer({ type: "start", engine: "PC à GPU" });
  await champ(page).fill("Laisse les photos");
  await champ(page).press("Enter");
  await expect.poll(() => f.ajoutes.length).toBe(1);
  const box = (await page
    .getByRole("button", { name: "Dicter un message" })
    .boundingBox())!;
  const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
  await page.mouse.click(x, y);
  await expect(champ(page)).toHaveValue("Et ensuite");
  await attente(page).getByRole("button", { name: "Reprendre" }).click();
  await expect(champ(page)).toHaveValue(/^Laisse les photos/);
  // Même endroit : la dictée finit, Nova n'est pas arrêtée.
  await page.mouse.click(x, y);
  await expect(champ(page)).toHaveValue(
    /^Laisse les photos\s+Et ensuite les vidéos\.$/,
  );
  expect(relu).toBe(1);
  await expect(
    page.getByRole("button", { name: "Arrêter", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Réponse arrêtée")).toHaveCount(0);
  await f.finir();
});

test("message ajouté en ayant remonté le fil : on le voit", async ({
  page,
}) => {
  const f = await commencer(page);
  await f.envoyer({ type: "token", text: "\n\nligne".repeat(80) });
  const fil = page.getByRole("log", { name: "Conversation" });
  await expect(fil).toContainText("ligne");
  await page.mouse.move(500, 300);
  await page.mouse.wheel(0, -3000);
  await expect(page.getByText("Je regarde le dossier.")).toBeInViewport();
  await champ(page).fill("Laisse les photos");
  await champ(page).press("Enter");
  await expect(
    attente(page).getByRole("button", { name: "Reprendre" }),
  ).toBeInViewport();
});
