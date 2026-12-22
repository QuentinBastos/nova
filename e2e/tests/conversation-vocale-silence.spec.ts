import { expect, test } from "@playwright/test";
import { toast } from "./aide";
import { bandeau, micro, simuler } from "./voix";

// Conversation vocale sans un mot (micro simulé silencieux) : elle s'arrête sans rien envoyer. Aides : voix.ts.
test.use(micro("silence.wav"));

test("silence : la conversation vocale s’arrête sans rien envoyer", async ({
  page,
}) => {
  const asked = await simuler(page);
  await page.goto("/?new=chat&voice=1");
  await expect(bandeau(page)).toBeVisible();
  await expect(toast(page, "Conversation vocale terminée")).toBeVisible({
    timeout: 15_000,
  });
  await expect(bandeau(page)).toHaveCount(0);
  expect(asked.stt).toBe(0);
  expect(asked.chat).toEqual([]);
});
