import { type Page, expect, test } from "@playwright/test";
import { toast } from "./aide";
import { micro, simuler } from "./voix";

// Dictée dans le Chat : le texte s'écrit pendant qu'on parle, puis la relecture finale le remplace. Micro simulé,
// transcription simulée (le Nova jetable n'a pas Whisper).
test.use(micro("micro-parole.wav"));

const DIRECT = [
  "Rappelle-moi",
  "Rappelle-moi demain",
  "Rappelle-moi demain matin",
];
const champ = (page: Page) =>
  page.getByRole("textbox", { name: "Message à Nova" });

async function dicter(
  page: Page,
  final: { status?: number; json: unknown } = {
    json: { text: "Rappelle-moi demain matin à 9 h." },
  },
) {
  const asked = { ...(await simuler(page)), direct: 0, micro: [] as unknown[] };
  await page.route("**/backend/api/voice/stt?live=true*", (route) => {
    const text = DIRECT[Math.min(asked.direct, DIRECT.length - 1)];
    asked.direct += 1;
    return route.fulfill({
      json: { segments: [{ end: asked.direct, text }], duration: asked.direct },
    });
  });
  await page.route("**/backend/api/voice/stt", (route) =>
    route.fulfill({ status: final.status ?? 200, json: final.json }),
  );
  await page.exposeFunction("noterMicro", (c: unknown) => asked.micro.push(c));
  await page.addInitScript(() => {
    const real = navigator.mediaDevices.getUserMedia.bind(
      navigator.mediaDevices,
    );
    navigator.mediaDevices.getUserMedia = (c) => {
      (window as unknown as { noterMicro: (c: unknown) => void }).noterMicro(c);
      return real(c);
    };
  });
  await page.goto("/?view=chat");
  return asked;
}

test("le texte dicté s’écrit en direct à la suite du champ, puis la relecture le remplace", async ({
  page,
}) => {
  const asked = await dicter(page);
  await champ(page).fill("Salut.");
  await page.getByRole("button", { name: "Dicter un message" }).click();
  await expect(champ(page)).toHaveValue(/^Salut\. Rappelle-moi/);
  await expect(champ(page)).toHaveValue("Salut. Rappelle-moi demain matin");
  // Pas de frappe en même temps que la dictée : elle serait écrasée au mot suivant.
  await expect(champ(page)).not.toBeEditable();
  await page.getByRole("button", { name: /^Arrêter la dictée/ }).click();
  await expect(champ(page)).toHaveValue(
    "Salut. Rappelle-moi demain matin à 9 h.",
  );
  await expect(champ(page)).toBeEditable();
  expect(asked.chat).toHaveLength(0); // rien ne part tout seul
  // Micro ouvert sans annulation d'écho : elle passe un téléphone Android en mode « appel », et la musique hurle dans
  // les écouteurs avant de se couper.
  expect(asked.micro).toEqual([
    {
      audio: {
        echoCancellation: false,
        noiseSuppression: true,
        autoGainControl: true,
      },
    },
  ]);
  const essais = asked.direct;
  await page.waitForTimeout(1500);
  expect(asked.direct).toBe(essais); // plus d'essai une fois la dictée finie
});

test("« Envoyer » pendant la dictée : le message part avec le texte relu", async ({
  page,
}) => {
  const asked = await dicter(page);
  await page.getByRole("button", { name: "Dicter un message" }).click();
  await expect(champ(page)).toHaveValue(/demain/);
  await page.getByRole("button", { name: "Envoyer", exact: true }).click();
  await expect.poll(() => asked.chat.length).toBe(1);
  expect(asked.chat[0]).toMatchObject({
    text: "Rappelle-moi demain matin à 9 h.",
  });
  await expect(champ(page)).toHaveValue("");
});

test("relecture impossible : le texte écrit en direct reste, et rien ne part", async ({
  page,
}) => {
  const asked = await dicter(page, { status: 500, json: {} });
  await page.getByRole("button", { name: "Dicter un message" }).click();
  await expect(champ(page)).toHaveValue(/matin/);
  await page.getByRole("button", { name: "Envoyer", exact: true }).click();
  await expect(toast(page, "vérifie le texte écrit en direct")).toBeVisible();
  await expect(champ(page)).toHaveValue("Rappelle-moi demain matin");
  await expect(champ(page)).toBeEditable();
  expect(asked.chat).toHaveLength(0);
});

test("rien d’entendu à la relecture : le champ retrouve ce qu’il contenait", async ({
  page,
}) => {
  await dicter(page, { json: { text: "" } });
  await champ(page).fill("Brouillon");
  await page.getByRole("button", { name: "Dicter un message" }).click();
  await expect(champ(page)).toHaveValue(/Brouillon Rappelle-moi/);
  await page.getByRole("button", { name: /^Arrêter la dictée/ }).click();
  await expect(toast(page, "Rien entendu")).toBeVisible();
  await expect(champ(page)).toHaveValue("Brouillon");
});

test("un second appui au même endroit arrête la dictée, il n’envoie rien", async ({
  page,
}) => {
  const asked = await dicter(page);
  const box = (await page
    .getByRole("button", { name: "Dicter un message" })
    .boundingBox())!;
  const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
  await page.mouse.click(x, y);
  await expect(champ(page)).toHaveValue(/^Rappelle-moi/);
  await page.mouse.click(x, y);
  await expect(champ(page)).toHaveValue("Rappelle-moi demain matin à 9 h.");
  await page.waitForTimeout(500);
  expect(asked.chat).toEqual([]);
});

test("commande finie à la voix puis « Envoyer » : elle se lance, rien ne part à Nova", async ({
  page,
}) => {
  const asked = await dicter(page);
  await champ(page).fill("/compact ");
  await page.getByRole("button", { name: "Dicter un message" }).click();
  await expect(champ(page)).toHaveValue(/^\/compact Rappelle-moi/);
  await page.getByRole("button", { name: "Envoyer", exact: true }).click();
  await expect(toast(page, "Rien à résumer")).toBeVisible();
  await expect(champ(page)).toHaveValue("");
  expect(asked.chat).toHaveLength(0);
});
