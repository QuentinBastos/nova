import {
  type Browser,
  type BrowserContext,
  type Page,
  type Worker,
  devices,
  expect,
  test,
} from "@playwright/test";
import { execFileSync, spawn } from "node:child_process";
import path from "node:path";
import { toast, unique } from "./aide";

// Studio en appli du téléphone (PWA) quand Nova ne répond pas : file des tâches ajoutées pendant la coupure,
// bandeau « Hors connexion », page du service worker, boutons des notifications (Fait, Reporter 1 h).
//
// Seulement avec playwright.pwa.config.ts (projet « pwa ») : ces tests coupent et relancent le backend jetable,
// ce que la série principale (un seul Nova pour tous ses tests) ne supporte pas.
test.describe.configure({ mode: "serial" });

const API_PORT = Number(process.env.E2E_API_PORT ?? 8720);
const UI_PORT = Number(process.env.E2E_UI_PORT ?? 8730);
const ORIGIN = `http://127.0.0.1:${UI_PORT}`;
const ROOT = path.resolve(__dirname, "../..");
const DIR = process.env.E2E_DIR ?? path.resolve(__dirname, "../.data");
const STATE = path.join(DIR, "pwa-state.json");

// ------------------------------------------------------------------ backend jetable : couper, relancer
/** Processus qui écoute sur le port du backend jetable, et seulement s'il s'agit bien de lui. */
function backendPid(): number | null {
  let out = "";
  try {
    out = execFileSync("lsof", [
      "-nP",
      "-t",
      `-iTCP:${API_PORT}`,
      "-sTCP:LISTEN",
    ])
      .toString()
      .trim();
  } catch {
    return null; // personne n'écoute
  }
  const pid = Number(out.split("\n")[0]);
  const cmd = execFileSync("ps", [
    "-o",
    "command=",
    "-p",
    String(pid),
  ]).toString();
  if (
    !cmd.includes("uvicorn backend.main:app") ||
    !cmd.includes(`--port ${API_PORT}`)
  )
    throw new Error(
      `Port ${API_PORT} tenu par autre chose que le backend jetable : ${cmd}`,
    );
  return pid;
}

async function healthy(): Promise<boolean> {
  try {
    return (await fetch(`http://127.0.0.1:${API_PORT}/api/health`)).ok;
  } catch {
    return false;
  }
}

async function stopBackend() {
  const pid = backendPid();
  if (pid) process.kill(pid, "SIGTERM");
  await expect.poll(healthy, { timeout: 15_000 }).toBe(false);
  await expect.poll(() => backendPid(), { timeout: 15_000 }).toBeNull();
}

let relaunched: number | null = null;
/** Relance comme serve-backend.sh, mais sans effacer les données (appairage et tâches gardés). */
async function startBackend() {
  const env = {
    ...process.env,
    PATH: "/usr/bin:/bin:/usr/sbin:/sbin",
    HOME: path.join(DIR, "home"),
    // Comme serve-backend.sh : jamais de mise à jour ni de relance des services depuis ce Nova de test.
    NOVA_UPDATES_OFF: "1",
    NOVA_UPDATE_NO_RESTART: "1",
    NOVA_CONFIG_DEFAULTS: path.join(DIR, "defaults.yaml"),
    NOVA_CONFIG_LOCAL: path.join(DIR, "local.yaml"),
    NOVA_MCP_CONFIG: path.join(DIR, "mcp.yaml"),
  };
  const child = spawn(
    path.join(ROOT, ".venv/bin/python"),
    [
      "-m",
      "uvicorn",
      "backend.main:app",
      "--host",
      "127.0.0.1",
      "--port",
      String(API_PORT),
    ],
    { cwd: ROOT, env, stdio: "ignore", detached: true },
  );
  child.unref();
  relaunched = child.pid ?? null;
  await expect.poll(healthy, { timeout: 60_000, intervals: [250] }).toBe(true);
}

test.afterAll(async () => {
  // Le backend relancé ici n'est pas celui de Playwright : il ne l'arrêterait pas.
  if (relaunched) {
    try {
      process.kill(relaunched, "SIGTERM");
    } catch {
      /* déjà arrêté */
    }
  }
});

// ------------------------------------------------------------------ téléphone appairé
const PHONE = {
  ...devices["Pixel 7"],
  viewport: { width: 412, height: 915 },
  locale: "fr-FR",
  timezoneId: "Europe/Paris",
};

test.beforeAll(async ({ browser }, testInfo) => {
  test.skip(
    testInfo.project.name !== "pwa",
    "série PWA : npx playwright test -c playwright.pwa.config.ts",
  );
  // Un seul appairage automatique (le backend en limite le nombre) : son cookie sert à tous les contextes.
  const ctx = await browser.newContext(PHONE);
  const page = await ctx.newPage();
  await page.goto(`${ORIGIN}/?view=todo`);
  await page
    .getByRole("textbox", { name: "Nouvelle tâche" })
    .waitFor({ timeout: 60_000 });
  await ctx.storageState({ path: STATE });
  await ctx.close();
});

async function phone(
  browser: Browser,
): Promise<{ ctx: BrowserContext; page: Page }> {
  const ctx = await browser.newContext({ ...PHONE, storageState: STATE });
  const page = await ctx.newPage();
  await page.goto(`${ORIGIN}/?view=todo`);
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toBeVisible();
  // Service worker actif et maître de la page : sans lui, ni page « Nova ne répond pas » ni notifications.
  await page.evaluate(() => navigator.serviceWorker.ready);
  await expect
    .poll(() =>
      page.evaluate(() => Boolean(navigator.serviceWorker.controller)),
    )
    .toBe(true);
  return { ctx, page };
}

type Row = {
  id: number;
  title: string;
  done: boolean;
  remind_at: string;
  recur?: string;
};
async function api<T>(
  page: Page,
  p: string,
  init?: { method?: string; body?: unknown },
): Promise<T> {
  return page.evaluate(
    async ([p, init]) => {
      const r = await fetch(`/backend/api${p}`, {
        method: init?.method ?? "GET",
        headers: init?.body
          ? { "Content-Type": "application/json" }
          : undefined,
        body: init?.body ? JSON.stringify(init.body) : undefined,
      });
      if (!r.ok) throw new Error(`${p} : ${r.status}`);
      return r.json();
    },
    [p, init] as const,
  ) as Promise<T>;
}
const allTodos = (page: Page) => api<Row[]>(page, "/todos?include_done=true");
const countTitled = async (page: Page, title: string) =>
  (await allTodos(page)).filter((t) => t.title === title).length;

async function addTodo(page: Page, text: string) {
  const field = page.getByRole("textbox", { name: "Nouvelle tâche" });
  await field.fill(text);
  await field.press("Enter");
  await expect(field).toHaveValue("");
}

const pendingSection = (page: Page) =>
  page.locator("section").filter({ hasText: "En attente d'envoi" });

// ------------------------------------------------------------------ appli installable
test("service worker, manifeste et icônes", async ({ browser }) => {
  const { ctx, page } = await phone(browser);
  const sw = await page.evaluate(async () => {
    const reg = await navigator.serviceWorker.getRegistration();
    return {
      scope: reg?.scope,
      script: reg?.active?.scriptURL,
      secure: isSecureContext,
    };
  });
  expect(sw).toEqual({
    scope: `${ORIGIN}/`,
    script: `${ORIGIN}/sw.js`,
    secure: true,
  });
  // Le service worker se met à jour : jamais gardé en cache HTTP (sinon une nouvelle version attendrait 24 h).
  const swResp = await page.request.get(`${ORIGIN}/sw.js`);
  expect(swResp.headers()["cache-control"]).toMatch(
    /max-age=0|no-cache|no-store/,
  );

  const href = await page.locator('link[rel="manifest"]').getAttribute("href");
  const manifest = await (
    await page.request.get(new URL(href!, ORIGIN).href)
  ).json();
  expect(manifest).toMatchObject({
    start_url: "/",
    scope: "/",
    display: "standalone",
    lang: "fr",
  });
  for (const icon of manifest.icons as { src: string }[]) {
    const r = await page.request.get(`${ORIGIN}${icon.src}`);
    expect(r.status(), icon.src).toBe(200);
    expect(r.headers()["content-type"]).toBe("image/png");
  }
  expect(
    (manifest.icons as { purpose: string }[]).some(
      (i) => i.purpose === "maskable",
    ),
  ).toBe(true);
  // Installable aux yeux de Chrome (la seule objection : le contexte de test est en navigation privée).
  const cdp = await ctx.newCDPSession(page);
  const { installabilityErrors } = await cdp.send(
    "Page.getInstallabilityErrors",
  );
  expect(
    installabilityErrors
      .map((e) => e.errorId)
      .filter((id) => id !== "in-incognito"),
  ).toEqual([]);
  // Partager vers Nova (share_target) : la page existe.
  expect((await page.request.get(`${ORIGIN}/share?text=coucou`)).status()).toBe(
    200,
  );
  await ctx.close();
});

// ------------------------------------------------------------------ backend arrêté
test("tâches ajoutées pendant que Nova est arrêté : en attente, puis envoyées une seule fois", async ({
  browser,
}) => {
  const { ctx, page } = await phone(browser);
  const a = unique("Coupure A");
  const b = unique("Coupure B");
  try {
    await stopBackend();
    await addTodo(page, a);
    await expect(
      toast(page, "Hors connexion : la tâche sera ajoutée dès que Nova répond"),
    ).toBeVisible();
    await addTodo(page, `${b} lundi 9h`);
    const pending = pendingSection(page);
    await expect(pending.getByText(a, { exact: true })).toBeVisible();
    await expect(pending.getByText(b, { exact: true })).toBeVisible();
    await expect(
      pending.getByText(/Envoyée dès que Nova répond · rappel .* à\s9\sh/),
    ).toBeVisible();

    // Rechargée pendant la coupure : la file et le bandeau sont là.
    await page.reload();
    await expect(
      pendingSection(page).getByText(a, { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("status").filter({ hasText: "Hors connexion" }),
    ).toBeVisible();
  } finally {
    await startBackend();
  }
  await page
    .getByRole("status")
    .getByRole("button", { name: "Réessayer" })
    .click();
  await expect(
    toast(page, "2 tâches ajoutées hors connexion, envoyées à Nova"),
  ).toBeVisible();
  await expect(pendingSection(page)).toHaveCount(0);
  await expect(
    page.getByRole("status").filter({ hasText: "Hors connexion" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("checkbox", { name: a, exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("checkbox", { name: b, exact: true }),
  ).toBeVisible();
  expect(
    await page.evaluate(() => localStorage.getItem("nova.pending.todos")),
  ).toBeNull();

  // Un second passage (autre onglet, rechargement) ne recrée rien.
  await page.reload();
  await expect(
    page.getByRole("checkbox", { name: a, exact: true }),
  ).toBeVisible();
  expect(await countTitled(page, a)).toBe(1);
  expect(await countTitled(page, b)).toBe(1);
  await ctx.close();
});

test("réponse perdue à l’ajout : la tâche renvoyée depuis la file n’est pas créée deux fois", async ({
  browser,
}) => {
  const { ctx, page } = await phone(browser);
  const title = unique("Réponse perdue");
  // Nova crée la tâche, mais la réponse n'arrive jamais (réseau coupé au retour).
  let cut = false;
  let aborted!: () => void;
  const abortDone = new Promise<void>((resolve) => (aborted = resolve));
  await ctx.route("**/backend/api/todos", async (route) => {
    // Seulement le premier envoi : le renvoi depuis la file passe normalement.
    if (route.request().method() !== "POST" || cut) return route.fallback();
    cut = true;
    // Même requête envoyée à côté (cookie de l'appareil compris), puis la connexion de la page coupée.
    const sent = await ctx.request.post(route.request().url(), {
      headers: { "Content-Type": "application/json" },
      data: route.request().postData() ?? "",
    });
    expect(sent.ok()).toBe(true);
    await route.abort("connectionreset");
    aborted();
  });
  await addTodo(page, title);
  // Gardée dans la file (son passage dans « En attente d'envoi » peut être trop bref pour être vu : la relecture
  // déclenchée par l'envoi d'à côté la renvoie aussitôt, sans doublon grâce à son identifiant).
  await abortDone;
  await ctx.unroute("**/backend/api/todos");
  // Renvoyée à la relecture suivante (événement « work » de l'envoi d'à côté, ou rechargement).
  await page.reload();
  await expect(pendingSection(page)).toHaveCount(0);
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toBeVisible();
  expect(
    await page.evaluate(() => localStorage.getItem("nova.pending.todos")),
  ).toBeNull();
  expect(await countTitled(page, title)).toBe(1);
  await ctx.close();
});

test("tâche de la file refusée par Nova : on le dit, elle n’est pas créée", async ({
  browser,
}) => {
  const { ctx, page } = await phone(browser);
  // Titre trop long (500 caractères au plus) : en ligne l'ajout est refusé et la saisie revient ; hors ligne,
  // la tâche attend, puis Nova la refuse à l'envoi.
  const title = `${unique("Trop long")} ${"x".repeat(520)}`;
  try {
    await stopBackend();
    await addTodo(page, title);
    await expect(
      pendingSection(page).getByText(title, { exact: true }),
    ).toBeVisible();
  } finally {
    await startBackend();
  }
  await page.reload();
  await expect(
    toast(page, /Tâche refusée par Nova : Trop long .*Titre trop long/),
  ).toBeVisible();
  await expect(pendingSection(page)).toHaveCount(0);
  expect(await countTitled(page, title)).toBe(0);
  await ctx.close();
});

// ------------------------------------------------------------------ réseau coupé (téléphone hors ligne)
test("réseau coupé : tâche en attente, page « Nova ne répond pas », retour tout seul et envoi", async ({
  browser,
}) => {
  const { ctx, page } = await phone(browser);
  const title = unique("Hors ligne");
  await ctx.setOffline(true);
  await addTodo(page, title);
  await expect(
    toast(page, "Hors connexion : la tâche sera ajoutée dès que Nova répond"),
  ).toBeVisible();
  await expect(
    pendingSection(page).getByText(title, { exact: true }),
  ).toBeVisible();

  // Rechargée hors ligne : le service worker remplace l'erreur du navigateur par sa page (503).
  const resp = await page.reload();
  expect(resp?.status()).toBe(503);
  await expect(
    page.getByRole("heading", { name: "Nova ne répond pas" }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Réessayer" })).toBeVisible();

  // Réseau revenu : la page se recharge seule (essai toutes les 2 s) et la file part.
  await ctx.setOffline(false);
  await expect(
    page.getByRole("textbox", { name: "Nouvelle tâche" }),
  ).toBeVisible({
    timeout: 20_000,
  });
  await expect(
    toast(page, "Tâche ajoutée hors connexion, envoyée à Nova"),
  ).toBeVisible();
  await expect(
    page.getByRole("checkbox", { name: title, exact: true }),
  ).toBeVisible();
  expect(await countTitled(page, title)).toBe(1);
  await ctx.close();
});

// Ailleurs que sur la machine maison, l'appli elle-même est gardée. Ces tests passent par 127.0.0.1 (la machine
// maison, où la page d'aide reste) : le service worker est mis dans le cas du téléphone.
test("téléphone sans réseau : l’appli s’ouvre avec les dernières données, puis se remet à jour", async ({
  browser,
}) => {
  const { ctx, page } = await phone(browser);
  const known = unique("Déjà connue");
  const added = unique("Ajoutée hors ligne");
  await addTodo(page, known);
  await expect(
    page.getByRole("checkbox", { name: known, exact: true }),
  ).toBeVisible();
  await expect.poll(() => ctx.serviceWorkers().length).toBeGreaterThan(0);
  await ctx
    .serviceWorkers()
    .at(-1)!
    .evaluate(() => {
      (self as unknown as { onHomeMachine: () => boolean }).onHomeMachine =
        () => false;
    });
  await page.reload();
  await expect
    .poll(() => page.evaluate(async () => Boolean(await caches.match("/"))), {
      timeout: 30_000,
    })
    .toBe(true);

  await ctx.setOffline(true);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const resp = await page.reload();
  expect(resp?.status()).toBe(200);
  expect(resp?.fromServiceWorker()).toBe(true);
  await expect(
    page.getByRole("checkbox", { name: known, exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("status").filter({ hasText: "Hors connexion" }),
  ).toContainText(/données de \d{1,2}\sh\s\d\d/);
  await addTodo(page, added);
  await expect(
    pendingSection(page).getByText(added, { exact: true }),
  ).toBeVisible();
  // Jamais une réponse du backend dans ce qui est gardé.
  const urls = await page.evaluate(async () => {
    const out: string[] = [];
    for (const name of await caches.keys())
      for (const r of await (await caches.open(name)).keys())
        out.push(new URL(r.url).pathname);
    return out;
  });
  expect(urls.filter((u) => u.startsWith("/backend"))).toEqual([]);

  // Les notes ne sont pas gardées : on le dit, sans « Ta première page ».
  await page.goto(`${ORIGIN}/?view=notes`);
  await expect(
    page.getByText("Tes notes sont sur la machine maison, qui ne répond pas."),
  ).toBeVisible();
  await expect(page.getByText("Ta première page")).toHaveCount(0);
  expect(errors).toEqual([]);

  await ctx.setOffline(false);
  await page.goto(`${ORIGIN}/?view=todo`);
  await expect(
    page.getByRole("checkbox", { name: added, exact: true }),
  ).toBeVisible();
  expect(await countTitled(page, added)).toBe(1);
  await ctx.close();
});

// ------------------------------------------------------------------ notifications (service worker)
/** Le service worker de la page, avec ses `waitUntil` recueillis (un événement fabriqué n'y a pas droit). */
async function worker(ctx: BrowserContext): Promise<Worker> {
  await expect.poll(() => ctx.serviceWorkers().length).toBeGreaterThan(0);
  const sw = ctx.serviceWorkers().at(-1)!;
  await sw.evaluate(() => {
    const g = self as unknown as { __waits: Promise<unknown>[] };
    g.__waits = [];
    ExtendableEvent.prototype.waitUntil = function (p: Promise<unknown>) {
      g.__waits.push(Promise.resolve(p).catch((e) => `ERR ${e}`));
    };
  });
  return sw;
}

/** Rappel reçu (push), puis bouton touché sur la notification ; rend les notifications restantes. */
async function pushThenClick(
  sw: Worker,
  todoId: number,
  body: string,
  action: string,
) {
  return sw.evaluate(
    async ([todoId, body, action]) => {
      const g = self as unknown as { __waits: Promise<unknown>[] };
      const drain = async () => {
        while (g.__waits.length) await Promise.all(g.__waits.splice(0));
      };
      const sw = self as unknown as ServiceWorkerGlobalScope;
      const tag = `todo-${todoId}`;
      sw.dispatchEvent(
        new PushEvent("push", {
          data: JSON.stringify({
            title: "Rappel",
            body,
            tag,
            todo_id: todoId,
            url: "/?view=work",
          }),
        }),
      );
      await drain();
      const shown = (await sw.registration.getNotifications({ tag }))[0];
      const actions = shown.actions.map((a) => a.title);
      sw.dispatchEvent(
        new NotificationEvent("notificationclick", {
          notification: shown,
          action,
        }),
      );
      await drain();
      const left = (await sw.registration.getNotifications({ tag })).map(
        (n) => ({
          title: n.title,
          body: n.body,
        }),
      );
      return { actions, left };
    },
    [todoId, body, action] as const,
  );
}

test.describe("boutons des rappels", () => {
  test("Fait et Reporter 1 h depuis la notification", async ({ browser }) => {
    const { ctx, page } = await phone(browser);
    await ctx.grantPermissions(["notifications"], { origin: ORIGIN });
    const done = await api<Row>(page, "/todos", {
      method: "POST",
      body: { title: unique("Notif fait") },
    });
    const later = await api<Row>(page, "/todos", {
      method: "POST",
      body: { title: unique("Notif reporter") },
    });
    const sw = await worker(ctx);

    const r1 = await pushThenClick(sw, done.id, done.title, "todo-done");
    expect(r1.actions).toEqual(["Fait", "Reporter 1 h"]);
    expect(r1.left).toEqual([]);
    const r2 = await pushThenClick(sw, later.id, later.title, "todo-snooze");
    expect(r2.left).toEqual([]);

    const rows = await allTodos(page);
    expect(rows.find((t) => t.id === done.id)?.done).toBe(true);
    const snoozed = rows.find((t) => t.id === later.id)!;
    expect(snoozed.done).toBe(false);
    // Une heure plus tard, à la minute près (heure du Mac).
    const inOneHour = Date.now() + 3600_000;
    const at = new Date(snoozed.remind_at).getTime();
    expect(Math.abs(at - inOneHour)).toBeLessThan(3 * 60_000);
    await ctx.close();
  });

  test("tâche répétée déjà cochée ailleurs : la vieille notification ne fait rien", async ({
    browser,
  }) => {
    const { ctx, page } = await phone(browser);
    await ctx.grantPermissions(["notifications"], { origin: ORIGIN });
    const t = await api<Row>(page, "/todos", {
      method: "POST",
      body: {
        title: unique("Chaque jour"),
        remind_at: "2099-01-07T09:00",
        recur: "jour",
      },
    });
    // Cochée dans le Studio : la tâche repart au lendemain.
    const next = await api<Row>(page, `/todos/${t.id}`, {
      method: "PATCH",
      body: { done: true },
    });
    expect(next.remind_at).toBe("2099-01-08T09:00");
    const sw = await worker(ctx);
    for (const action of ["todo-done", "todo-snooze"]) {
      const r = await pushThenClick(sw, t.id, t.title, action);
      expect(r.left).toEqual([]);
      const row = (await allTodos(page)).find((x) => x.id === t.id)!;
      expect(row).toMatchObject({ done: false, remind_at: "2099-01-08T09:00" });
    }
    await ctx.close();
  });

  test("Nova arrêté : la notification dit que rien n’a été fait", async ({
    browser,
  }) => {
    const { ctx, page } = await phone(browser);
    await ctx.grantPermissions(["notifications"], { origin: ORIGIN });
    const t = await api<Row>(page, "/todos", {
      method: "POST",
      body: { title: unique("Notif coupée") },
    });
    const sw = await worker(ctx);
    try {
      await stopBackend();
      const r = await pushThenClick(sw, t.id, t.title, "todo-done");
      expect(r.left).toEqual([
        {
          title: "Rappel non mis à jour",
          body: `${t.title} : Nova est injoignable, réessaie depuis l'appli.`,
        },
      ]);
    } finally {
      await startBackend();
    }
    expect((await allTodos(page)).find((x) => x.id === t.id)?.done).toBe(false);
    await ctx.close();
  });

  // Bug corrigé (sw.js, todoAction) : un 404 (tâche supprimée ailleurs) est pris pour « Nova injoignable ».
  test("tâche supprimée entre-temps : pas de faux « Nova injoignable »", async ({
    browser,
  }) => {
    const { ctx, page } = await phone(browser);
    await ctx.grantPermissions(["notifications"], { origin: ORIGIN });
    const t = await api<Row>(page, "/todos", {
      method: "POST",
      body: { title: unique("Supprimée") },
    });
    await api(page, `/todos/${t.id}`, { method: "DELETE" });
    const sw = await worker(ctx);
    const r = await pushThenClick(sw, t.id, t.title, "todo-done");
    expect(r.left.map((n) => n.body).join(" ")).not.toContain("injoignable");
    await ctx.close();
  });
});

// ------------------------------------------------------------------ gestes hors connexion (bogues connus)
test.describe("gestes pendant la coupure", () => {
  // Bug corrigé (TodoRail.tsx, patch) : l'état posé d'avance n'est pas défait quand l'enregistrement échoue.
  test("cochée hors connexion : la case ne reste pas cochée", async ({
    browser,
  }) => {
    const { ctx, page } = await phone(browser);
    const title = unique("Cocher coupé");
    await addTodo(page, title);
    const box = page.getByRole("checkbox", { name: title, exact: true });
    await expect(box).toBeVisible();
    await ctx.setOffline(true);
    await box.click();
    await expect(toast(page, /Tâche non enregistrée/)).toBeVisible();
    await expect(box).toHaveAttribute("aria-checked", "false", {
      timeout: 3000,
    });
    await ctx.close();
  });

  // Bug corrigé (TodoRail.tsx, « Me le rappeler ») : « Rappel : … » s'affiche avant l'enregistrement, même raté.
  test("reportée hors connexion : pas de « Rappel : … » de réussite", async ({
    browser,
  }) => {
    const { ctx, page } = await phone(browser);
    const title = unique("Reporter coupé");
    await addTodo(page, title);
    await page.getByRole("button", { name: title, exact: true }).click();
    await ctx.setOffline(true);
    await page
      .getByRole("group", { name: "Reporter le rappel" })
      .getByRole("button", { name: "Dans 1 h" })
      .click();
    await expect(toast(page, /Tâche non enregistrée/)).toBeVisible();
    await expect(toast(page, /^Rappel : /)).toHaveCount(0, { timeout: 2000 });
    await ctx.close();
  });
});
