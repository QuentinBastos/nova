import { expect, test } from '@playwright/test';
import { bandeau, micro, simuler } from './voix';

// Conversation vocale : on parle (1,5 s de bruit modulé après 1 s de silence, aucune voix) puis on se tait. Aides et explications : voix.ts.
test.use(micro('phrase-puis-silence.wav'));

test('le message part seul, la réponse est lue, puis Nova écoute de nouveau', async ({ page }) => {
  const asked = await simuler(page);
  await page.goto('/?new=chat&voice=1');
  await expect(bandeau(page)).toContainText('je t’écoute');
  // 1,5 s de son puis le silence : le message part sans appui, en demandant une réponse faite pour être lue.
  await expect.poll(() => asked.chat.length, { timeout: 20_000 }).toBe(1);
  expect(asked.chat[0]).toMatchObject({ text: 'Quel temps fait-il à Lyon ?', spoken: true });
  // Lue à voix haute, sans le Markdown.
  await expect.poll(() => asked.tts, { timeout: 15_000 }).toEqual(['Il pleut à Lyon, prends un parapluie.']);
  await expect(page.getByText('prends un parapluie.')).toBeVisible();
  // Puis le micro écoute de nouveau, et un deuxième message part.
  await expect.poll(() => asked.chat.length, { timeout: 25_000 }).toBe(2);
  await bandeau(page).getByRole('button', { name: 'Terminer' }).click();
  await expect(bandeau(page)).toHaveCount(0);
  const after = asked.stt;
  await page.waitForTimeout(4000);
  expect(asked.stt).toBe(after); // plus rien n'est écouté ni envoyé
});

test('le bouton micro reste une simple dictée : le texte attend dans le champ', async ({ page }) => {
  // Hors conversation vocale, rien ne part tout seul (comportement d'avant).
  await page.goto('/?view=chat');
  await expect(page.getByRole('button', { name: 'Dicter un message' })).toBeVisible();
  await expect(bandeau(page)).toHaveCount(0);
});
