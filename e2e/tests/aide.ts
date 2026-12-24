import { deflateSync } from "node:zlib";
import { type Page, expect } from "@playwright/test";

/** Titre unique : les tests partagent le même Nova jetable. Des consonnes seulement : un suffixe tiré au hasard comme
 *  « 7h50 » ou « midi » était lu comme une heure par la Todo, qui le retirait du titre. */
export const unique = (base: string) =>
  `${base} ${Array.from({ length: 5 }, () => "bcdfgjkmnpqrstvwxz"[Math.floor(Math.random() * 18)]).join("")}`;

/** Ajoute une tâche depuis le champ de la Todo et attend qu'elle soit enregistrée. */
export async function addTodo(page: Page, text: string) {
  const field = page.getByRole("textbox", { name: "Nouvelle tâche" });
  await field.fill(text);
  await field.press("Enter");
  await expect(field).toHaveValue("");
}

/** Message (sonner) contenant ce texte. */
export const toast = (page: Page, text: string | RegExp) =>
  page.locator("[data-sonner-toast]").filter({ hasText: text });

// Les dates se calculent à l'heure de Paris, le fuseau du navigateur des tests (timezoneId), jamais à celle de la
// machine qui les lance : la CI tourne en UTC, et entre 23 h et minuit UTC ce n'est plus le même jour.
const PARIS = "Europe/Paris";

/** Jour AAAA-MM-JJ à Paris, décalé de `days` jours. */
export function isoDay(days = 0) {
  const today = new Intl.DateTimeFormat("sv-SE", { timeZone: PARIS }).format(
    new Date(),
  );
  const d = new Date(`${today}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/** Instant où il est `hour` h `minute` à Paris, aujourd'hui ou `days` jours plus tard (heure d'hiver comme d'été). */
export function parisAt(hour: number, minute = 0, days = 0): Date {
  const [y, m, d] = isoDay(days).split("-").map(Number);
  const noon = new Date(Date.UTC(y, m - 1, d, 12));
  const parisNoon = Number(
    new Intl.DateTimeFormat("en-GB", {
      timeZone: PARIS,
      hour: "2-digit",
      hourCycle: "h23",
    }).format(noon),
  );
  return new Date(Date.UTC(y, m - 1, d, hour - (parisNoon - 12), minute));
}

/** Carte de ticket telle que le backend la rend, à compléter. */
export const carte = (
  number: number,
  title: string,
  more: Record<string, unknown> = {},
) => ({
  number,
  title,
  status: "à faire",
  labels: [] as string[],
  steps_done: 0,
  steps_total: 0,
  updated_at: "2026-12-01T10:00:00Z",
  url: `https://github.com/moi/nova/issues/${number}`,
  parent: null,
  children_total: 0,
  children_done: 0,
  blocked_by: [] as unknown[],
  files: 0,
  todos: 0,
  next_step: null,
  ...more,
});

/** Tableau et fiches simulés : le Nova jetable n'a pas de dépôt GitHub. `fiches` complète la fiche d'un numéro. */
export async function ticketsSimules(
  page: Page,
  cartes: ReturnType<typeof carte>[],
  fiches: Record<number, Record<string, unknown>> = {},
) {
  const profil = await (await page.request.get("/backend/api/profile")).json();
  await page.route("**/backend/api/profile", (route) =>
    route.fulfill({
      json: { ...profil, tickets_enabled: true, tickets_repo: "moi/nova" },
    }),
  );
  await page.route("**/backend/api/tickets/board*", (route) =>
    route.fulfill({ json: cartes }),
  );
  await page.route(/\/backend\/api\/tickets\/\d+$/, (route) => {
    const n = Number(route.request().url().split("/").pop());
    const c = cartes.find((x) => x.number === n);
    return route.fulfill({
      json: {
        ...c,
        body: "",
        steps: [],
        children: [],
        blocking: [],
        blocked_by_all: c?.blocked_by ?? [],
        file_list: [],
        todo_list: [],
        comments: [],
        prs: [],
        activity: [],
        ...fiches[n],
      },
    });
  });
  await page.route(/\/backend\/api\/tickets\/\d+\/sessions/, (route) =>
    route.fulfill({ json: [] }),
  );
}

type Json = Record<string, unknown>;

/** Machines simulées (PC à GPU, IA locale, Claude, mémoire) : le Nova jetable n'a ni PC ni IA locale. */
export async function machinesSimulees(
  page: Page,
  desktop: Json,
  services: Json = {},
) {
  const vrai = await (await page.request.get("/backend/api/status")).json();
  const etat = {
    ...vrai,
    type: "status",
    services: {
      ollama: {
        running: true,
        all_running: true,
        installed: true,
        manageable: true,
      },
      ...services,
    },
    nodes: {
      ...vrai.nodes,
      mac: {
        ...vrai.nodes.mac,
        online: true,
        model_installed: true,
        embed_installed: true,
      },
      claude: { label: "Claude Code", online: true, model: "" },
      gemini: { label: "Gemini", online: false, model: "" },
      desktop: {
        ...vrai.nodes.desktop,
        configured: true,
        model: "hf.co/auteur/Modele-35B-Instruct-GGUF:IQ3_M",
        private_model: "",
        busy: false,
        waking: false,
        ...desktop,
      },
    },
  };
  await page.route("**/backend/api/status*", (route) =>
    route.fulfill({ json: etat }),
  );
  await page.route("**/backend/api/events", (route) =>
    route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: `retry: 600000\ndata: ${JSON.stringify(etat)}\n\n`,
    }),
  );
  await page.route("**/backend/api/apps/memory", (route) =>
    route.fulfill({
      json: {
        available: true,
        total_gb: 16,
        used_gb: 11.2,
        swap_gb: 0,
        apps: [
          {
            name: "Navigateur",
            gb: 2.4,
            kind: "app",
            processes: 3,
            protected: null,
          },
          {
            name: "Nova",
            gb: 1,
            kind: "app",
            processes: 2,
            protected: "c'est Nova",
          },
        ],
      },
    }),
  );
}
/** Liste et conversations simulées : celles du Nova jetable dépendent des autres tests. */
export async function conversationsSimulees(
  page: Page,
  titres: string[],
  ages: number[] = [],
) {
  const now = Date.now() / 1000;
  const supprimees: string[] = [];
  await page.route(/\/backend\/api\/conversations(\?.*)?$/, (route) =>
    route.fulfill({
      json: {
        conversations: titres.map((title, i) => ({
          id: `essai-${i}`,
          title,
          updated_at: now - i * 60 - (ages[i] ?? 0) * 86400,
        })),
        next: null,
      },
    }),
  );
  await page.route(/\/backend\/api\/conversations\/essai-\d+$/, (route) => {
    const id = route.request().url().split("/").pop()!;
    if (route.request().method() === "DELETE") {
      supprimees.push(id);
      return route.fulfill({ json: { ok: true } });
    }
    return route.fulfill({
      json: {
        id,
        title: titres[Number(id.split("-")[1])],
        updated_at: now,
        messages: [{ role: "user", content: `Message de ${id}` }],
        meta: {},
      },
    });
  });
  return supprimees;
}

/** Image PNG en bandes de couleur, du haut (rouge) vers le bas (bleu), pour les envois de fichiers. */
export function image(width: number, height: number): Buffer {
  const crc = (b: Buffer) => {
    let c = ~0;
    for (const x of b) {
      c ^= x;
      for (let k = 0; k < 8; k++) c = c & 1 ? (c >>> 1) ^ 0xedb88320 : c >>> 1;
    }
    return ~c >>> 0;
  };
  const part = (type: string, data: Buffer) => {
    const body = Buffer.concat([Buffer.from(type), data]);
    const out = Buffer.alloc(body.length + 8);
    out.writeUInt32BE(data.length, 0);
    body.copy(out, 4);
    out.writeUInt32BE(crc(body), body.length + 4);
    return out;
  };
  const head = Buffer.alloc(13);
  head.writeUInt32BE(width, 0);
  head.writeUInt32BE(height, 4);
  head.set([8, 2, 0, 0, 0], 8);
  const rows = Buffer.alloc((width * 3 + 1) * height);
  for (let y = 0; y < height; y++)
    for (let x = 0; x < width; x++) {
      const blue = Math.round((y / height) * 220);
      rows.set([220 - blue, 60, blue], y * (width * 3 + 1) + 1 + x * 3);
    }
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    part("IHDR", head),
    part("IDAT", deflateSync(rows)),
    part("IEND", Buffer.alloc(0)),
  ]);
}
