import { expect, test } from "@playwright/test";
import { bandeau, micro, simuler } from "./voix";

// Conversation vocale : on parle (1,5 s de bruit modulé après 1 s de silence, aucune voix) puis on se tait. Aides et explications : voix.ts.
test.use(micro("phrase-puis-silence.wav"));

test("le message part seul, la réponse est lue ; une question relance l’écoute, sinon le micro se coupe", async ({
  page,
}) => {
  const asked = await simuler(page);
  await page.goto("/?new=chat&voice=1");
  await expect(bandeau(page)).toContainText("Je t’écoute");
  // 1,5 s de son puis le silence : le message part sans appui, en demandant une réponse faite pour être lue.
  await expect.poll(() => asked.chat.length, { timeout: 20_000 }).toBe(1);
  expect(asked.chat[0]).toMatchObject({
    text: "Quel temps fait-il à Lyon ?",
    spoken: true,
  });
  // Lue à voix haute, sans le Markdown.
  await expect
    .poll(() => asked.tts, { timeout: 15_000 })
    .toEqual(["Il pleut à Lyon, tu veux un rappel pour le parapluie ?"]);
  // Nova a posé une question : le micro écoute de nouveau, et un deuxième message part.
  await expect.poll(() => asked.chat.length, { timeout: 25_000 }).toBe(2);
  // Réponse simple : comme Siri, la conversation se coupe seule, plus rien n'est écouté.
  await expect.poll(() => asked.tts.length, { timeout: 15_000 }).toBe(2);
  await expect(bandeau(page)).toHaveCount(0, { timeout: 10_000 });
  const after = asked.stt;
  await page.waitForTimeout(4000);
  expect(asked.stt).toBe(after);
});

test("le bouton micro reste une simple dictée : le texte attend dans le champ", async ({
  page,
}) => {
  // Hors conversation vocale, rien ne part tout seul (comportement d'avant).
  await page.goto("/?view=chat");
  await expect(
    page.getByRole("button", { name: "Dicter un message" }),
  ).toBeVisible();
  await expect(bandeau(page)).toHaveCount(0);
});

test("Nova passe en arrière-plan : la conversation s’arrête et rend le micro", async ({
  page,
}) => {
  const asked = await simuler(page);
  await page.goto("/?new=chat&voice=1");
  await expect(bandeau(page)).toContainText("Je t’écoute");
  // Autre appli ouverte : la page est cachée. Le micro ouvert derrière gardait les écouteurs en mode « appel ».
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "hidden",
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(bandeau(page)).toHaveCount(0);
  await page.waitForTimeout(3000);
  expect(asked.stt).toBe(0); // rien d'envoyé
});

test("au téléphone, le bouton central arrête la conversation, et le champ revient entier", async ({
  page,
}) => {
  await simuler(page);
  await page.setViewportSize({ width: 412, height: 915 });
  await page.goto("/?new=chat&voice=1");
  await expect(bandeau(page)).toContainText("Je t’écoute");
  const champ = page.getByRole("textbox", { name: "Message à Nova" });
  await expect(champ).toBeHidden();
  await page.getByRole("button", { name: "Arrêter Nova" }).click();
  await expect(bandeau(page)).toHaveCount(0);
  await expect(champ).toBeVisible();
  expect((await champ.boundingBox())!.height).toBeGreaterThan(30);
});

test("les mots entendus s’affichent pendant l’écoute, et s’effacent au tour suivant", async ({
  page,
}) => {
  const asked = await simuler(page);
  await page.route("**/backend/api/voice/stt?live=true*", (route) =>
    route.fulfill({
      json: { segments: [{ end: 1, text: "Quel temps" }], duration: 1 },
    }),
  );
  await page.goto("/?new=chat&voice=1");
  const consigne = page.getByText("Le message part quand tu te tais");
  await expect(
    page.getByRole("paragraph").filter({ hasText: /^Quel temps$/ }),
  ).toBeVisible();
  await expect(consigne).toHaveCount(0);
  await expect
    .poll(() => asked.tts.length, { timeout: 25_000 })
    .toBeGreaterThan(0);
  // Nova a posé une question et réécoute : la consigne est revenue.
  await expect(consigne).toBeVisible({ timeout: 10_000 });
});

test("transcription en panne : la conversation s’arrête et le champ revient", async ({
  page,
}) => {
  const asked = await simuler(page);
  await page.route("**/backend/api/voice/stt", (route) =>
    route.fulfill({ status: 503, json: {} }),
  );
  await page.goto("/?new=chat&voice=1");
  await expect(bandeau(page)).toBeVisible();
  await expect(bandeau(page)).toHaveCount(0, { timeout: 20_000 });
  const champ = page.getByRole("textbox", { name: "Message à Nova" });
  await expect(champ).toBeVisible();
  await expect(champ).toBeFocused();
  expect(asked.chat).toEqual([]);
});
