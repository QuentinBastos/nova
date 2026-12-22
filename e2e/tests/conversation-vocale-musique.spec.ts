import { expect, test } from "@playwright/test";
import { bandeau, micro, simuler } from "./voix";

// Dans l'appli Android, la musique (Spotify…) est baissée pendant toute la conversation menée par la page, puis
// rendue à son niveau à la fin : la page le demande à l'appli par ses adresses réservées (/__nova_shell__/duck).
test.use(micro("phrase-puis-silence.wav"));
// Sans service worker : ses requêtes échappent à page.route, et les adresses réservées finiraient sur une 404.
test.use({ serviceWorkers: "block" });

test("musique baissée pendant la conversation vocale, rendue à la fin", async ({
  page,
}) => {
  const duck: string[] = [];
  // Fausse coquille de l'appli : elle sait baisser la musique, pas mener la conversation elle-même.
  await page.addInitScript(() => {
    (window as unknown as { __novaShell: object }).__novaShell = {
      version: "test",
      build: "test",
      platform: "android",
      key: "cle-de-test",
      duck: true,
    };
  });
  await page.route("**/__nova_shell__/**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/duck"))
      duck.push(url.searchParams.get("on") ?? "?");
    // 204 : le navigateur reste sur la page, comme l'appli qui intercepte ces adresses.
    return route.fulfill({ status: 204 });
  });
  const asked = await simuler(page);
  await page.goto("/?new=chat&voice=1");
  await expect(bandeau(page)).toContainText("je t’écoute");
  await expect.poll(() => duck, { timeout: 10_000 }).toEqual(["1"]);
  // La conversation va à son terme (une question, puis une réponse simple), puis se coupe seule.
  await expect.poll(() => asked.tts.length, { timeout: 45_000 }).toBe(2);
  await expect(bandeau(page)).toHaveCount(0, { timeout: 10_000 });
  // Une demande par tour d'écoute (deux tours : elle repousse le garde-fou de 3 minutes de l'appli), pas une à
  // chaque changement d'état (réflexion, réponse), puis la musique rendue une fois à la fin.
  await expect.poll(() => duck, { timeout: 10_000 }).toEqual(["1", "1", "0"]);
});
