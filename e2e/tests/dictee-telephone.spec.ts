import { type Page, expect, test } from "@playwright/test";
import { toast } from "./aide";
import { micro, simuler } from "./voix";

// Appli Android : le téléphone ouvre le micro et écrit la dictée lui-même (NovaDictate.kt), puis la machine maison la
// relit. Fausse appli : ses adresses réservées sont interceptées, ses évènements envoyés par le test.
test.use(micro("micro-parole.wav"));
// Sans service worker : ses requêtes échappent à page.route, et les adresses réservées finiraient sur une 404.
test.use({ serviceWorkers: "block" });

const champ = (page: Page) =>
  page.getByRole("textbox", { name: "Message à Nova" });

async function appli(page: Page, sait: boolean | null) {
  const ops: string[] = [];
  const ids = new Set<string>();
  const micros: unknown[] = [];
  await page.exposeFunction("noterMicro", (c: unknown) => micros.push(c));
  await page.addInitScript(() => {
    const w = window as unknown as {
      __novaShell: object;
      noterMicro: (c: unknown) => void;
    };
    w.__novaShell = {
      version: "test",
      build: "test",
      platform: "android",
      key: "cle-de-test",
      dictate: true,
    };
    const real = navigator.mediaDevices.getUserMedia.bind(
      navigator.mediaDevices,
    );
    navigator.mediaDevices.getUserMedia = (c) => {
      w.noterMicro(c);
      return real(c);
    };
  });
  const dire = (detail: object) =>
    page.evaluate((d) => {
      window.dispatchEvent(new CustomEvent("nova-shell", { detail: d }));
    }, detail);
  await page.route("**/__nova_shell__/**", async (route) => {
    const url = new URL(route.request().url());
    // 204 : le navigateur reste sur la page, comme l'appli qui intercepte ces adresses.
    await route.fulfill({ status: 204 });
    if (!url.pathname.endsWith("/dictate")) return;
    const op = url.searchParams.get("op") ?? "";
    const id = url.searchParams.get("id") ?? "";
    ops.push(op);
    ids.add(id);
    if (op === "start" && sait !== null)
      await dire({ action: "dictate", ok: sait, message: "", data: { id } });
  });
  const asked = await simuler(page);
  await page.goto("/?view=chat");
  const id = () => [...ids][0];
  return {
    asked,
    ops,
    ids,
    micros,
    texte: (text: string) =>
      dire({ action: "dictate-text", ok: true, id: id(), text }),
    fin: (end: object) =>
      dire({
        action: "dictate-end",
        ok: true,
        id: id(),
        text: "",
        sure: true,
        error: "",
        cancelled: false,
        ...end,
      }),
    dire,
  };
}

const dicter = async (page: Page) => {
  await page.getByRole("button", { name: "Dicter un message" }).click();
  // Micro ouvert par l'appli : son texte peut arriver.
  await expect(
    page.getByRole("button", { name: /^Arrêter la dictée/ }),
  ).toBeVisible();
};
const arreter = (page: Page) =>
  page.getByRole("button", { name: /^Arrêter la dictée/ }).click();

test("le téléphone écrit en direct, puis la relecture remplace son texte", async ({
  page,
}) => {
  const a = await appli(page, true);
  await champ(page).fill("Salut.");
  await dicter(page);
  await a.texte("rappelle-moi");
  await expect(champ(page)).toHaveValue("Salut. rappelle-moi");
  // Une autre dictée (page rechargée entre-temps) n'écrit rien ici.
  await a.dire({
    action: "dictate-text",
    ok: true,
    id: "autre",
    text: "intrus",
  });
  await a.texte("rappelle-moi demain");
  await expect(champ(page)).toHaveValue("Salut. rappelle-moi demain");
  await expect(champ(page)).not.toBeEditable();
  expect(
    await page.evaluate(
      () => (window as unknown as { __novaDictation?: string }).__novaDictation,
    ),
  ).toBe([...a.ids][0]);
  await arreter(page);
  await expect.poll(() => a.ops).toEqual(["start", "stop"]);
  expect(a.ids.size).toBe(1);
  await a.fin({ text: "Rappelle-moi demain matin." });
  await expect(champ(page)).toHaveValue("Salut. Rappelle-moi demain matin.");
  await expect(champ(page)).toBeEditable();
  // La page n'a ni ouvert le micro ni transcrit elle-même ; l'appli voit que plus rien n'est attendu.
  expect(a.micros).toHaveLength(0);
  expect(a.asked.stt).toBe(0);
  expect(a.asked.chat).toHaveLength(0);
  expect(await page.evaluate(() => "__novaDictation" in window)).toBe(false);
  await expect(
    page.getByRole("button", { name: "Dicter un message" }),
  ).toBeVisible();
});

test("le téléphone ne sait pas : la page dicte elle-même, comme avant", async ({
  page,
}) => {
  const a = await appli(page, false);
  await dicter(page);
  await arreter(page);
  await expect.poll(() => a.asked.stt).toBe(1);
  await expect(champ(page)).not.toHaveValue("");
  expect(a.micros).toHaveLength(1);
  expect(a.ops).toEqual(["start"]);
});

test("« Envoyer » pendant la dictée du téléphone : le message part relu", async ({
  page,
}) => {
  const a = await appli(page, true);
  await dicter(page);
  await a.texte("rappelle-moi demain");
  await expect(champ(page)).toHaveValue("rappelle-moi demain");
  await page.getByRole("button", { name: "Envoyer", exact: true }).click();
  await expect.poll(() => a.ops).toEqual(["start", "stop"]);
  expect(a.asked.chat).toHaveLength(0);
  await a.fin({ text: "Rappelle-moi demain matin." });
  await expect.poll(() => a.asked.chat.length).toBe(1);
  expect(a.asked.chat[0]).toMatchObject({ text: "Rappelle-moi demain matin." });
});

test("Nova injoignable à la relecture : le texte du téléphone reste, et rien ne part", async ({
  page,
}) => {
  const a = await appli(page, true);
  await dicter(page);
  await a.texte("rappelle-moi demain");
  await page.getByRole("button", { name: "Envoyer", exact: true }).click();
  await expect.poll(() => a.ops).toEqual(["start", "stop"]);
  await a.fin({
    text: "rappelle-moi demain matin",
    sure: false,
    error: "Nova injoignable",
  });
  await expect(
    toast(page, "Dictée pas relue (Nova injoignable)"),
  ).toBeVisible();
  await expect(champ(page)).toHaveValue("rappelle-moi demain matin");
  await expect(champ(page)).toBeEditable();
  expect(a.asked.chat).toHaveLength(0);
});

test("dictée jetée par l’appli : le champ retrouve ce qu’il contenait", async ({
  page,
}) => {
  const a = await appli(page, true);
  await champ(page).fill("Brouillon");
  await dicter(page);
  await a.texte("bla bla");
  await expect(champ(page)).toHaveValue("Brouillon bla bla");
  await a.fin({ cancelled: true });
  await expect(champ(page)).toHaveValue("Brouillon");
  await expect(champ(page)).toBeEditable();
});

test("autre appli ouverte juste après l’appui : aucun micro ne s’ouvre derrière", async ({
  page,
}) => {
  const a = await appli(page, null);
  await page.getByRole("button", { name: "Dicter un message" }).click();
  await expect.poll(() => a.ops).toEqual(["start"]);
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "hidden",
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  // L'appli, en arrière-plan, refuse : la page ne prend pas le relais tant qu'elle est cachée.
  await a.dire({
    action: "dictate",
    ok: false,
    message: "",
    data: { id: [...a.ids][0] },
  });
  await page.waitForTimeout(1000);
  expect(a.micros).toHaveLength(0);
  await expect(
    page.getByRole("button", { name: "Dicter un message" }),
  ).toBeVisible();
});

test("l’appli ne répond pas : la page dicte elle-même après 4 s", async ({
  page,
}) => {
  const a = await appli(page, null);
  await dicter(page);
  expect(a.micros).toHaveLength(1);
  // L'appli est prévenue : si elle se réveille, elle n'ouvre pas le micro en plus.
  await expect.poll(() => a.ops).toEqual(["start", "cancel"]);
});
