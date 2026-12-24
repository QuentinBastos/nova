import { type Page, expect, test } from "@playwright/test";
import { toast } from "./aide";
import { micro, simuler } from "./voix";

// Appli Mac : macOS écrit le texte pendant qu'on dicte (listen.rs), la page enregistre, et la machine maison relit une
// seule fois à la fin. Fausse appli : ses adresses réservées sont interceptées, ses évènements envoyés par le test.
test.use(micro("micro-parole.wav"));
test.use({ serviceWorkers: "block" });

const champ = (page: Page) =>
  page.getByRole("textbox", { name: "Message à Nova" });

/** `sait` : l'appli écoute (vrai), refuse (faux), ne répond pas (null) ou échoue avant d'avoir commencé. */
async function appli(page: Page, sait: boolean | null | "échoue") {
  await page.addInitScript(() => {
    (window as unknown as { __novaShell: object }).__novaShell = {
      version: "test",
      build: "test",
      platform: "macos",
      key: "cle-de-test",
      listen: true,
    };
  });
  const ops: string[] = [];
  let id = "";
  let derniers = "";
  const dire = (action: string, ok: boolean, text = "", pour = id) =>
    page.evaluate(
      (d) => {
        window.dispatchEvent(new CustomEvent("nova-shell", { detail: d }));
      },
      { action, ok, message: "", data: { id: pour, text } },
    );
  await page.route("**/__nova_shell__/**", async (route) => {
    const url = new URL(route.request().url());
    await route.fulfill({ status: 204 });
    if (!url.pathname.endsWith("/listen")) return;
    const op = url.searchParams.get("op") ?? "";
    id = url.searchParams.get("id") ?? "";
    ops.push(op);
    if (op === "start" && sait === "échoue") await dire("listen-end", false);
    else if (op === "start" && sait !== null) await dire("listen", sait);
    if (op === "stop" && derniers) await dire("listen-end", true, derniers);
  });
  const asked = await simuler(page);
  const chargements: string[] = [];
  await page.route("**/backend/api/voice/preload*", (route) => {
    chargements.push(new URL(route.request().url()).search);
    return route.fulfill({ json: { ok: true } });
  });
  // Texte en direct demandé à la machine maison (l'adresse porte ?live=true : pas celle de la relecture).
  const directs: string[] = [];
  await page.route("**/backend/api/voice/stt?live=true*", (route) => {
    directs.push(route.request().url());
    return route.fulfill({
      json: { segments: [{ end: 1, text: "Par Whisper" }], duration: 1 },
    });
  });
  await page.goto("/?view=chat");
  return {
    asked,
    ops,
    directs,
    chargements,
    texte: (t: string, pour?: string) => dire("listen-text", true, t, pour),
    interrompue: (t: string) => dire("listen-end", false, t),
    finira: (t: string) => (derniers = t),
  };
}
const dicter = async (page: Page) => {
  await page.getByRole("button", { name: "Dicter un message" }).click();
  await expect(
    page.getByRole("button", { name: /^Arrêter la dictée/ }),
  ).toBeVisible();
};
const arreter = async (page: Page) => {
  // Le temps d'une phrase : arrêté aussitôt, l'enregistrement de la page serait vide, et rien ne partirait.
  await page.waitForTimeout(500);
  await page.getByRole("button", { name: /^Arrêter la dictée/ }).click();
};

test("macOS écrit en direct, la machine maison ne relit qu'une fois, à la fin", async ({
  page,
}) => {
  const a = await appli(page, true);
  await champ(page).fill("Salut.");
  await dicter(page);
  await expect.poll(() => a.ops).toEqual(["start"]);
  await a.texte("quel temps");
  await expect(champ(page)).toHaveValue("Salut. quel temps");
  await a.texte("intrus", "autre-dictee"); // page rechargée entre-temps
  await a.texte("quel temps fait-il");
  await expect(champ(page)).toHaveValue("Salut. quel temps fait-il");
  await page.waitForTimeout(1200); // la machine maison aurait déjà été sollicitée
  expect(a.directs).toHaveLength(0);
  a.finira("quel temps fait-il à Lyon");
  await arreter(page);
  await expect(champ(page)).toHaveValue("Salut. Quel temps fait-il à Lyon ?");
  expect(a.asked.stt).toBe(1);
  expect(a.ops).toEqual(["start", "stop"]);
  expect(a.chargements).toEqual(["?stt=true"]); // Whisper prêt pour la relecture
});

for (const [cas, sait] of [
  ["refuse", false],
  ["ne répond pas", null],
  ["échoue au démarrage", "échoue"],
] as const)
  test(`l'appli ${cas} : la machine maison écrit en direct, comme avant`, async ({
    page,
  }) => {
    const a = await appli(page, sait);
    await dicter(page);
    await expect(champ(page)).toHaveValue("Par Whisper");
    await arreter(page);
    await expect(champ(page)).toHaveValue("Quel temps fait-il à Lyon ?");
    // Sans réponse, l'appli est prévenue : si elle se réveille, elle n'ouvre pas le micro.
    expect(a.ops).toEqual(sait === null ? ["start", "cancel"] : ["start"]);
  });

test("macOS s'interrompt pendant qu'on parle : la machine maison prend la suite", async ({
  page,
}) => {
  const a = await appli(page, true);
  await dicter(page);
  await a.texte("quel temps");
  await expect(champ(page)).toHaveValue("quel temps");
  await a.interrompue("quel temps");
  await expect(champ(page)).toHaveValue("Par Whisper");
});

test("sans transcription sur la machine maison : le texte de macOS est gardé, derniers mots compris", async ({
  page,
}) => {
  const a = await appli(page, true);
  await page.route("**/backend/api/voice/stt", (r) =>
    r.fulfill({ status: 503, json: { detail: "absente" } }),
  );
  await dicter(page);
  await a.texte("achète du");
  await expect(champ(page)).toHaveValue("achète du");
  a.finira("Achète du pain.");
  await arreter(page);
  await expect(champ(page)).toHaveValue("Achète du pain.");
  await expect(toast(page, /Dictée/)).toHaveCount(0);
});

test("machine maison injoignable à la relecture : le texte de macOS reste, à vérifier", async ({
  page,
}) => {
  const a = await appli(page, true);
  await page.route("**/backend/api/voice/stt", (r) => r.abort());
  await dicter(page);
  await a.texte("achète du");
  await expect(champ(page)).toHaveValue("achète du");
  a.finira("Achète du pain.");
  await arreter(page);
  await expect(champ(page)).toHaveValue("Achète du pain.");
  await expect(toast(page, /^Dictée pas relue/)).toBeVisible();
});

test("relecture qui n'entend rien : ce que macOS a écrit reste, à vérifier", async ({
  page,
}) => {
  const a = await appli(page, true);
  await page.route("**/backend/api/voice/stt", (r) =>
    r.fulfill({ json: { text: "" } }),
  );
  await dicter(page);
  await a.texte("appelle Paul");
  await expect(champ(page)).toHaveValue("appelle Paul");
  a.finira("Appelle Paul.");
  await arreter(page);
  await expect(champ(page)).toHaveValue("Appelle Paul.");
  await expect(toast(page, /rien entendu à la relecture/)).toBeVisible();
});

test("page quittée pendant la dictée : le micro de l'appli est rendu", async ({
  page,
}) => {
  const a = await appli(page, true);
  await dicter(page);
  await a.texte("quel temps");
  await expect(champ(page)).toHaveValue("quel temps");
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "hidden",
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect.poll(() => a.ops).toEqual(["start", "stop"]);
});

test("enregistrement de la page vide : le texte de macOS reste, derniers mots compris, à vérifier", async ({
  page,
}) => {
  await page.addInitScript(() => {
    // Micro qui ne donne aucun son à la page.
    Object.defineProperty(MediaRecorder.prototype, "ondataavailable", {
      set() {},
      get: () => null,
    });
  });
  const a = await appli(page, true);
  await dicter(page);
  await a.texte("achète du");
  await expect(champ(page)).toHaveValue("achète du");
  a.finira("Achète du pain.");
  await arreter(page);
  await expect(champ(page)).toHaveValue("Achète du pain.");
  await expect(toast(page, /enregistrement vide/)).toBeVisible();
  expect(a.asked.stt).toBe(0);
});
