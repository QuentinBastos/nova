import { type Page, expect, test } from "@playwright/test";
import { toast } from "./aide";

// Appli Android : sa mise à jour est proposée à l'ouverture, même quand Android a gardé l'appli en mémoire (la page
// n'est alors pas rechargée) ou que Nova ne répond pas tout de suite. Fausse appli, manifeste donné par le test.
// Sans service worker : ses requêtes échapperaient à page.route.
test.use({ serviceWorkers: "block" });

const fenetre = (page: Page) =>
  page.getByRole("dialog", { name: "Mise à jour de l’appli Nova" });

async function ouvrir(page: Page, publiee: number, echecs = 0) {
  await page.clock.install();
  await page.addInitScript(() => {
    (window as unknown as { __novaShell: object }).__novaShell = {
      version: "0.1.0",
      build: "ancienne",
      platform: "android",
      version_code: 100100,
      key: "cle-de-test",
      install: true,
    };
  });
  // Adresses réservées : interceptées par l'appli, la page ne change pas (204).
  await page.route("**/__nova_shell__/**", (route) =>
    route.fulfill({ status: 204 }),
  );
  await page.route("**/backend/api/native", async (route) => {
    if (echecs-- > 0) return route.abort();
    await route.fulfill({
      json: {
        platforms: {
          android: {
            build: "nouvelle",
            version: "0.1.0",
            version_code: publiee,
            file: "nova-studio-android.apk",
            size: 1,
            sha256: "0".repeat(64),
          },
        },
        source_build: "nouvelle",
        status: { state: "ok" },
        supported: true,
        reason: "",
      },
    });
  });
  await page.goto("/?view=todo");
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toBeVisible();
}

/** L'appli passe en arrière-plan pendant `minutes`, puis revient à l'écran sans que la page se recharge. */
async function rouvrir(page: Page, minutes: number) {
  const montrer = (etat: string) =>
    page.evaluate((v) => {
      Object.defineProperty(document, "visibilityState", {
        value: v,
        configurable: true,
      });
      document.dispatchEvent(new Event("visibilitychange"));
    }, etat);
  await montrer("hidden");
  await page.clock.fastForward(minutes * 60_000);
  await montrer("visible");
}

test("proposée à l'ouverture, « Plus tard » jusqu'à la prochaine", async ({
  page,
}) => {
  await ouvrir(page, 100200);
  await expect(fenetre(page)).toContainText("100200");
  await expect(fenetre(page)).toContainText("100100");
  await fenetre(page).getByRole("button", { name: "Plus tard" }).last().click();
  await expect(fenetre(page)).toBeHidden();
  // Un aller-retour rapide dans une autre appli : pas reproposée.
  const relu = page.waitForResponse("**/backend/api/native");
  await rouvrir(page, 2);
  await relu;
  await expect(fenetre(page)).toBeHidden();
  await rouvrir(page, 20);
  await expect(
    fenetre(page).getByRole("button", { name: "Mettre à jour maintenant" }),
  ).toBeVisible();
});

test("Nova injoignable à l'ouverture : proposée dès qu'il répond", async ({
  page,
}) => {
  await ouvrir(page, 100200, 2);
  await expect(fenetre(page)).toBeHidden();
  await page.clock.runFor(20_000);
  await expect(fenetre(page)).toBeVisible();
});

test("appli déjà à jour : rien", async ({ page }) => {
  const relu = page.waitForResponse("**/backend/api/native");
  await ouvrir(page, 100100);
  await relu;
  await rouvrir(page, 20);
  await expect(fenetre(page)).toBeHidden();
});

test("appli rouverte après un changement d'interface : la page se recharge", async ({
  page,
}) => {
  // La vérification du chargement est passée : seule la réouverture peut voir le changement.
  const premiere = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname === "/" &&
      r.request().resourceType() === "fetch",
  );
  await ouvrir(page, 100100);
  await (await premiere).finished();
  await page.route(
    (url) => url.pathname === "/",
    (route) =>
      route.request().resourceType() === "fetch"
        ? route.fulfill({
            contentType: "text/html",
            body: '<script src="/_next/static/chunks/autre.js"></script>',
          })
        : route.continue(),
  );
  await rouvrir(page, 5);
  await expect(toast(page, "Nova a été mise à jour")).toBeVisible();
});

test("interface changée depuis la dernière ouverture : dit une fois", async ({
  page,
}) => {
  const verifiee = () =>
    page.waitForResponse(
      (r) =>
        new URL(r.url()).pathname === "/" &&
        r.request().resourceType() === "fetch",
    );
  const message = toast(page, "Nova a été mise à jour");
  let vue = verifiee();
  await page.goto("/?view=todo");
  await vue;
  await expect(message).toBeHidden(); // première ouverture sur cet appareil
  await page.evaluate(() =>
    localStorage.setItem("nova.build.seen", "/_next/static/ancienne.js"),
  );
  await page.reload();
  await expect(message).toBeVisible();
  vue = verifiee();
  await page.reload();
  await vue;
  await expect(message).toBeHidden();
});

test("l'appli dit sa version, montrée dans Réglages > Appareils", async ({
  page,
}) => {
  const dite = page.waitForResponse("**/backend/api/native/seen");
  await ouvrir(page, 100100);
  expect(await (await dite).json()).toEqual({ ok: true });
  const appareils = await page.request.get("/backend/api/devices");
  const { devices, current } = await appareils.json();
  expect(
    devices.find((d: { id: string }) => d.id === current).app,
  ).toMatchObject({ platform: "android", version_code: 100100 });
});
