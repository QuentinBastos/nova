import { expect, test } from "@playwright/test";
import { bandeau, micro, simuler } from "./voix";

// Conversation vocale : on parle (1,5 s de bruit modulé après 1 s de silence, aucune voix) puis on se tait. Aides et explications : voix.ts.
test.use(micro("phrase-puis-silence.wav"));

test("le message part seul, la réponse est lue ; une question relance l’écoute, sinon le micro se coupe", async ({
  page,
}) => {
  const asked = await simuler(page);
  await page.goto("/?new=chat&voice=1");
  await expect(bandeau(page)).toContainText("je t’écoute");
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
  await expect(bandeau(page)).toContainText("je t’écoute");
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
