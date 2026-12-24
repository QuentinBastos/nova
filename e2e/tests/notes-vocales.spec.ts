import {
  type APIRequestContext,
  type Page,
  expect,
  test,
} from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { toast, unique } from "./aide";

// Notes vocales (cours, réunions) sur le Nova jetable : enregistrement au micro (micro simulé par Chromium),
// import d'un fichier, file de traitement, erreurs et reprise.
//
// Jamais de vraie transcription ici : le Nova jetable n'a aucun modèle Whisper (son dossier personnel est vide, et la
// CI n'installe pas l'extra « voice »), et en charger un voudrait dire télécharger ~1,6 Go. Chaque enregistrement
// envoyé au backend dure donc moins d'une seconde : il échoue AVANT le chargement du modèle (« Enregistrement vide
// ou illisible »), ce qui suffit pour suivre tout le parcours (file, étape, erreur, Réessayer, Supprimer).

const FIX = join(__dirname, "..", "fixtures");
const COURT = readFileSync(join(FIX, "court-0.3s.wav")); // 0,3 s de son pur (généré par ffmpeg)
const API = "/backend/api";

type Note = {
  id: string;
  step: string;
  error: string;
  title: string;
  transcript?: string;
};

async function createNote(
  req: APIRequestContext,
  title: string,
): Promise<Note> {
  const r = await req.post(`${API}/notes`, {
    data: { title, subject: "Tests" },
  });
  expect(r.ok()).toBeTruthy();
  return r.json();
}

async function note(req: APIRequestContext, id: string): Promise<Note> {
  return (await req.get(`${API}/notes/${id}`)).json();
}

/** Attend la fin du traitement (« done » ou « error ») et rend la note. */
async function settled(req: APIRequestContext, id: string): Promise<Note> {
  // La note vue terminée est rendue telle quelle : la relire ensuite pourrait tomber sur une relance déjà partie.
  let last: Note | null = null;
  await expect
    .poll(async () => (last = await note(req, id)).step, { timeout: 30_000 })
    .toMatch(/^(done|error)$/);
  return last!;
}

/** La transcription est-elle installée sur ce Nova (extra « voice » : faster-whisper et PyAV) ? */
async function sttInstalled(req: APIRequestContext): Promise<boolean> {
  return (await (await req.get(`${API}/notes`)).json()).stt === true;
}

/** Message attendu pour un enregistrement de moins d'une seconde. Sans l'extra « voice » (CI), le décodage
 *  lui-même manque : seule l'existence d'une erreur est vérifiée. */
function expectTooShort(n: Note, stt: boolean) {
  expect(n.step).toBe("error");
  if (stt) expect(n.error).toBe("Enregistrement vide ou illisible");
  else expect(n.error).not.toBe("");
}

// Micro simulé par Chromium (pour tout le fichier : les options de lancement ne se changent pas par groupe).
test.use({
  permissions: ["microphone"],
  launchOptions: {
    args: [
      "--use-fake-ui-for-media-stream",
      "--use-fake-device-for-media-stream",
      `--use-file-for-fake-audio-capture=${join(FIX, "micro-parole.wav")}`,
    ],
  },
});

/** Fait dire à la page que la transcription est installée (elle ne l'est pas dans la CI). Dans la page plutôt que par
 *  une route relue : la réponse pouvait être jetée pendant qu'on la lisait, à la fin d'un test. */
const avecTranscription = (page: Page) =>
  page.addInitScript(() => {
    const vrai = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const res = await vrai(input, init);
      const url = typeof input === "string" ? input : input.toString();
      if (
        !/\/backend\/api\/notes$/.test(url) ||
        (init?.method ?? "GET") !== "GET"
      )
        return res;
      if (!res.ok) return res;
      return new Response(
        JSON.stringify({ ...(await res.json()), stt: true }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };
  });

/** Bouton du micro : sous le pouce au téléphone, à côté de la recherche sur grand écran. */
const enregistrer = (page: Page) =>
  page
    .getByRole("button", { name: "Enregistrer un cours ou une réunion" })
    .filter({ visible: true });

const errorBox = (page: Page) =>
  page.getByRole("alert").filter({ hasText: "Réessayer" });

// ---------------------------------------------------------------- import et file, par l'API
test("import trop court : erreur lisible, jamais bloquée, Réessayer relance", async ({
  page,
}) => {
  const req = page.request;
  const stt = await sttInstalled(req);
  const n = await createNote(req, unique("Import court"));
  const r = await req.post(`${API}/notes/${n.id}/import`, {
    headers: { "X-Nova": "1" },
    multipart: {
      file: { name: "court.wav", mimeType: "audio/wav", buffer: COURT },
    },
  });
  expect(r.ok()).toBeTruthy();
  expect((await r.json()).step).toBe("queued");
  expectTooShort(await settled(req, n.id), stt);

  // Pendant ou après le traitement, l'enregistrement est clos : ni morceau ni second import.
  const late = await req.post(`${API}/notes/${n.id}/audio?seq=1`, {
    headers: { "X-Nova": "1" },
    data: COURT,
  });
  expect(late.status()).toBe(400);
  expect((await late.json()).detail).toBe("Enregistrement déjà terminé");

  // Réessayer : la note repart dans la file puis retombe en erreur (même cause), sans rester coincée.
  const retry = await req.post(`${API}/notes/${n.id}/retry`, {
    data: { step: "transcribing" },
  });
  expect(retry.ok()).toBeTruthy();
  expectTooShort(await settled(req, n.id), stt);
});

test("fin sans audio refusée, morceau vide refusé, fichier vide refusé", async ({
  page,
}) => {
  const req = page.request;
  const n = await createNote(req, unique("Sans audio"));
  const fin = await req.post(`${API}/notes/${n.id}/finish`, {
    headers: { "X-Nova": "1" },
  });
  expect(fin.status()).toBe(400);
  expect((await fin.json()).detail).toBe(
    "Aucun audio reçu : rien à transcrire",
  );
  const empty = await req.post(`${API}/notes/${n.id}/import`, {
    headers: { "X-Nova": "1" },
    multipart: {
      file: {
        name: "vide.wav",
        mimeType: "audio/wav",
        buffer: Buffer.alloc(0),
      },
    },
  });
  expect(empty.status()).toBe(400);
  expect((await empty.json()).detail).toBe("Fichier vide");
  expect((await note(req, n.id)).step).toBe("recording");
  await req.delete(`${API}/notes/${n.id}`);
});

test("supprimée en erreur puis restaurée depuis la corbeille : reste en erreur, relançable", async ({
  page,
}) => {
  const req = page.request;
  const stt = await sttInstalled(req);
  const n = await createNote(req, unique("Corbeille vocale"));
  await req.post(`${API}/notes/${n.id}/audio?seq=0`, {
    headers: { "X-Nova": "1" },
    data: COURT,
  });
  await req.post(`${API}/notes/${n.id}/finish`, { headers: { "X-Nova": "1" } });
  expectTooShort(await settled(req, n.id), stt);
  expect(
    (await (await req.delete(`${API}/notes/${n.id}`)).json()).trashed,
  ).toBe(1);
  expect((await req.get(`${API}/notes/${n.id}`)).status()).toBe(404);
  const back = await req.post(`${API}/notes/trash/${n.id}/restore`, {
    headers: { "X-Nova": "1" },
  });
  expect(back.ok()).toBeTruthy();
  expect((await note(req, n.id)).step).toBe("error");
  // L'audio est resté (hors de la corbeille) : la relance le retrouve.
  await req.post(`${API}/notes/${n.id}/retry`, {
    data: { step: "transcribing" },
  });
  expectTooShort(await settled(req, n.id), stt);
});

// ---------------------------------------------------------------- au navigateur
test("enregistrement interrompu : « Transcrire ce qui a été reçu », erreur, Réessayer, Supprimer", async ({
  page,
}) => {
  const req = page.request;
  const stt = await sttInstalled(req);
  const title = unique("Cours interrompu");
  const n = await createNote(req, title);
  // Un morceau reçu, puis plus rien (page fermée pendant l'enregistrement).
  await req.post(`${API}/notes/${n.id}/audio?seq=0`, {
    headers: { "X-Nova": "1" },
    data: COURT,
  });
  // Dernier morceau reçu il y a plus de deux minutes (sinon la note est « en cours sur un autre appareil ») :
  // la date de la note est vieillie dans la réponse lue par le Studio.
  await page.route(`**/backend/api/notes/${n.id}`, async (route) => {
    const resp = await route.fetch();
    const body = await resp.json();
    await route.fulfill({
      response: resp,
      json: { ...body, updated: (body.updated ?? body.created) - 600 },
    });
  });
  await page.goto(`/?note=${n.id}`);
  await expect(
    page.getByText(
      "Enregistrement interrompu (page fermée ou téléphone éteint).",
    ),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Transcrire ce qui a été reçu" })
    .click();
  const box = errorBox(page);
  await expect(box).toBeVisible();
  if (stt) await expect(box).toContainText("Enregistrement vide ou illisible");
  // La relance arrivée à Nova avant d'attendre la fin : sinon l'erreur d'avant passerait pour la nouvelle.
  await Promise.all([
    page.waitForResponse((r) => r.url().includes(`/notes/${n.id}/retry`)),
    box.getByRole("button", { name: "Réessayer" }).click(),
  ]);
  await expect(box).toBeVisible();
  expectTooShort(await settled(req, n.id), stt);
  // Sans transcription ni notes, le bouton Supprimer est dans l'encadré d'erreur.
  await box.getByRole("button", { name: "Supprimer" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText(`Supprimer « ${title} » ?`);
  await dialog.getByRole("button", { name: "Supprimer", exact: true }).click();
  await expect(toast(page, "Page mise à la corbeille")).toBeVisible();
  expect((await req.get(`${API}/notes/${n.id}`)).status()).toBe(404);
});

test.describe("micro simulé", () => {
  test("enregistrer au micro, terminer : morceaux envoyés, file, état affiché", async ({
    page,
  }) => {
    // La CI n'installe pas la transcription : le Studio cacherait l'enregistrement (« Transcription non
    // installée »). On lui dit qu'elle l'est, pour suivre le parcours jusqu'au backend.
    const stt = await sttInstalled(page.request);
    await avecTranscription(page);
    // Morceaux du navigateur : vrai son du micro simulé (WebM/Opus ou MP4), remplacé par 0,3 s avant d'arriver
    // au backend pour ne jamais charger Whisper (voir en tête du fichier).
    const sent: Buffer[] = [];
    await page.route(`**${API}/notes/*/audio?seq=*`, async (route) => {
      const body = route.request().postDataBuffer();
      if (body) sent.push(body);
      await route.continue({
        postData:
          sent.length === 1 ? COURT : Buffer.from(COURT.subarray(44, 100)),
      });
    });

    await page.goto("/?view=notes");
    const title = unique("Cours au micro");
    await enregistrer(page).click();
    const dialog = page.getByRole("dialog");
    await dialog
      .getByPlaceholder("Ex. Cours de biologie : la photosynthèse")
      .fill(title);
    await dialog.getByRole("button", { name: "Enregistrer au micro" }).click();

    const feuille = page.getByRole("dialog", {
      name: `Enregistrement : ${title}`,
    });
    await expect(feuille).toBeVisible();
    await expect(feuille.getByRole("status")).toContainText(
      "Enregistrement en cours",
    );
    // Micro ouvert et MediaRecorder lancé (l'horloge avance) : avant, Pause n'a encore rien à mettre en pause.
    await expect(page.getByText(/^00:0[1-9]$/)).toBeVisible();
    // Pause puis reprise : l'horloge s'arrête et repart.
    await page.getByRole("button", { name: "Pause" }).click();
    await expect(feuille.getByRole("status")).toContainText("En pause");
    await page.getByRole("button", { name: "Reprendre" }).click();
    await expect(feuille.getByRole("status")).toContainText(
      "Enregistrement en cours",
    );
    // Réduite, l'enregistrement continue ; la capsule dit la durée et rouvre la feuille.
    await page.getByRole("button", { name: "Réduire" }).click();
    await expect(feuille).toHaveCount(0);
    const capsule = page.getByRole("button", {
      name: /^Enregistrement en cours, 00:/,
    });
    const avant = await capsule.textContent();
    await expect.poll(() => capsule.textContent()).not.toBe(avant);
    await capsule.click();
    await expect(feuille).toBeVisible();
    await page.waitForTimeout(500);
    await page.getByRole("button", { name: "Terminer et transcrire" }).click();

    // La note s'ouvre : en file ou déjà en erreur (0,3 s), jamais coincée en « Enregistrement ».
    await expect(
      page.getByRole("textbox", { name: "Titre de la page" }),
    ).toHaveValue(title);
    const box = errorBox(page);
    await expect(box).toBeVisible();
    if (stt)
      await expect(box).toContainText("Enregistrement vide ou illisible");

    // Le navigateur a bien enregistré et envoyé du son : premier morceau non vide, conteneur WebM ou MP4.
    expect(sent.length).toBeGreaterThan(0);
    const head = sent[0].subarray(0, 12);
    const webm = head
      .subarray(0, 4)
      .equals(Buffer.from([0x1a, 0x45, 0xdf, 0xa3]));
    const mp4 = head.subarray(4, 8).toString("latin1") === "ftyp";
    expect(webm || mp4).toBeTruthy();
    expect(sent[0].length).toBeGreaterThan(200);
  });
});

test.describe("micro simulé, réseau lent", () => {
  test("réseau coupé en terminant : la transcription attend le dernier morceau, même après 5 min", async ({
    page,
  }) => {
    await page.clock.install();
    await avecTranscription(page);
    let coupe = false;
    const ordre: string[] = [];
    await page.route(`**${API}/notes/*/audio?seq=*`, async (route) => {
      if (coupe) return route.abort("internetdisconnected");
      ordre.push(
        `morceau ${new URL(route.request().url()).searchParams.get("seq")}`,
      );
      await route.continue({ postData: COURT });
    });
    await page.route(`**${API}/notes/*/finish`, async (route) => {
      ordre.push("fin");
      await route.continue();
    });

    await page.goto("/?view=notes");
    const title = unique("Cours réseau lent");
    await enregistrer(page).click();
    const dialog = page.getByRole("dialog");
    await dialog
      .getByPlaceholder("Ex. Cours de biologie : la photosynthèse")
      .fill(title);
    await dialog.getByRole("button", { name: "Enregistrer au micro" }).click();
    await expect(dialog.getByRole("status")).toContainText(
      "Enregistrement en cours",
    );
    await page.waitForTimeout(1500);

    // Réseau coupé au moment de terminer : le dernier morceau reste en attente.
    coupe = true;
    await page.getByRole("button", { name: "Terminer et transcrire" }).click();
    await expect(dialog.getByRole("status")).toContainText(
      "garde la page ouverte",
    );
    // Six minutes passent (horloge simulée) : toujours pas de transcription lancée sans la fin du cours.
    for (let i = 0; i < 36; i++) {
      await page.clock.runFor(10_000);
      await page.waitForTimeout(20);
    }
    expect(ordre).not.toContain("fin");

    // Le réseau revient : le morceau part, puis seulement la transcription.
    coupe = false;
    await expect(async () => {
      await page.clock.runFor(1_000);
      expect(ordre).toContain("fin");
    }).toPass({ timeout: 20_000 });
    expect(ordre.at(-1)).toBe("fin");
    expect(ordre.filter((x) => x.startsWith("morceau")).length).toBeGreaterThan(
      0,
    );
    // La note quitte l'enregistrement (rien ne reste « en cours » pour les tests suivants).
    await expect
      .poll(async () => {
        // Lecture refaite au besoin (réponse parfois libérée pendant le sondage).
        try {
          const r = await page.request.get(`${API}/notes`);
          const list = JSON.parse(await r.text());
          return list.notes.find((n: Note) => n.title === title)?.step;
        } catch {
          return "?";
        }
      })
      .not.toBe("recording");
    // Routes détachées avant la fin : une interception en cours ne lit pas une réponse déjà libérée.
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });
});

test.describe("micro simulé, Nova en erreur", () => {
  test("Nova refuse les derniers morceaux depuis 2 min : la transcription part avec ce qui est arrivé, et le dit", async ({
    page,
  }) => {
    await page.clock.install();
    await avecTranscription(page);
    let panne = false;
    let fin = 0;
    let recus = 0;
    await page.route(`**${API}/notes/*/audio?seq=*`, async (route) => {
      if (panne)
        return route.fulfill({ status: 500, json: { detail: "Disque plein" } });
      recus += 1;
      await route.continue({ postData: COURT });
    });
    await page.route(`**${API}/notes/*/finish`, async (route) => {
      fin += 1;
      await route.continue();
    });

    const titre = unique("Cours disque plein");
    await page.goto("/?view=notes");
    await enregistrer(page).click();
    const dialog = page.getByRole("dialog");
    await dialog
      .getByPlaceholder("Ex. Cours de biologie : la photosynthèse")
      .fill(titre);
    await dialog.getByRole("button", { name: "Enregistrer au micro" }).click();
    await expect(dialog.getByRole("status")).toContainText(
      "Enregistrement en cours",
    );
    // Un premier morceau arrive (toutes les 30 s), puis Nova tombe en panne.
    await expect(async () => {
      await page.clock.runFor(5_000);
      expect(recus).toBeGreaterThan(0);
    }).toPass({ timeout: 20_000 });
    panne = true;
    await page.getByRole("button", { name: "Terminer et transcrire" }).click();
    await expect(dialog.getByRole("status")).toContainText(
      "garde la page ouverte",
    );
    // Une minute d'erreurs (un redémarrage de Nova, par exemple) : on attend encore.
    for (let i = 0; i < 12; i++) {
      await page.clock.runFor(5_000);
      await page.waitForTimeout(30);
    }
    expect(fin).toBe(0);
    // Puis Nova en erreur depuis ~2 min : la transcription part avec ce qui est arrivé, et un message le dit.
    let vu = false;
    for (let i = 0; i < 80 && !(fin && vu); i++) {
      await page.clock.runFor(2_000);
      await page.waitForTimeout(30);
      if (await toast(page, /Fin de l'enregistrement non reçue/).count())
        vu = true;
    }
    expect(fin).toBe(1);
    expect(vu).toBe(true);
    // La note quitte l'enregistrement (rien ne reste « en cours » pour les tests suivants).
    await expect
      .poll(async () => {
        // Lecture refaite au besoin (réponse parfois libérée pendant le sondage).
        try {
          const r = await page.request.get(`${API}/notes`);
          const list = JSON.parse(await r.text());
          return list.notes.find((n: Note) => n.title === titre)?.step;
        } catch {
          return "?";
        }
      })
      .not.toBe("recording");
    // Routes détachées avant la fin : une interception en cours ne lit pas une réponse déjà libérée.
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });
});

test.describe("micro refusé", () => {
  // Refus du micro par l'utilisateur, simulé : getUserMedia rejette comme le navigateur (NotAllowedError).
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => {
      navigator.mediaDevices.getUserMedia = () =>
        Promise.reject(
          new DOMException("Permission denied", "NotAllowedError"),
        );
    });
  });

  // Bug corrigé, verrouillé ici : micro refusé, l'enregistreur n'avait aucun moyen d'être quitté sans recharger,
  // et une note vide restait « en enregistrement ». « Annuler » ramène aux notes et met la note vide à la corbeille.

  test("micro refusé : on peut revenir aux notes sans recharger", async ({
    page,
  }) => {
    // Celles que d'autres tests ont laissées en enregistrement ne comptent pas.
    const enCours = async () =>
      (await (await page.request.get(`${API}/notes`)).json()).notes.filter(
        (n: Note) => n.step === "recording",
      ).length;
    const avant = await enCours();
    await avecTranscription(page);
    await page.goto("/?view=notes");
    await enregistrer(page).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Enregistrer au micro" })
      .click();
    await expect(
      page.getByText(
        "Micro refusé : autorise-le pour ce site dans le navigateur",
      ),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Terminer et transcrire" }),
    ).toHaveCount(0);
    await page.getByRole("button", { name: "Annuler", exact: true }).click();
    await expect(page.getByText("Micro refusé", { exact: false })).toHaveCount(
      0,
    );
    await expect(
      page.getByRole("button", { name: "Nouvelle page" }).first(),
    ).toBeVisible();
    expect(await enCours()).toBe(avant);
  });
});

test.describe("deux appareils", () => {
  // Bug corrigé, verrouillé ici : pendant qu'un appareil enregistre, tous les autres montrent la note comme « Enregistrement interrompu
  // (page fermée ou téléphone éteint) » avec « Transcrire ce qui a été reçu » et « Supprimer ». Un clic là-dessus
  // ferme l'enregistrement en cours : les morceaux suivants du téléphone sont refusés (400) et renvoyés sans fin,
  // la fin du cours est perdue.
  test("une note en cours d’enregistrement ailleurs n’est pas dite « interrompue »", async ({
    page,
    context,
  }) => {
    await avecTranscription(page);
    await page.goto("/?view=notes");
    const title = unique("Cours sur le téléphone");
    await enregistrer(page).click();
    const dialog = page.getByRole("dialog");
    await dialog
      .getByPlaceholder("Ex. Cours de biologie : la photosynthèse")
      .fill(title);
    await dialog.getByRole("button", { name: "Enregistrer au micro" }).click();
    await expect(page.getByText(/^00:0[1-9]$/)).toBeVisible();
    const list = await (await page.request.get(`${API}/notes`)).json();
    const id = list.notes.find((n: Note) => n.title === title).id;

    const other = await context.newPage(); // l'ordinateur, pendant que le téléphone enregistre
    await other.goto(`/?note=${id}`);
    await expect(
      other.getByRole("textbox", { name: "Titre de la page" }),
    ).toHaveValue(title);
    await expect(
      other.getByText("Enregistrement en cours sur un autre appareil", {
        exact: false,
      }),
    ).toBeVisible();
    await expect(
      other.getByText("Enregistrement interrompu", { exact: false }),
    ).toHaveCount(0);
    // L'enregistrement relit /notes tant que la page est ouverte : une relecture en vol à la fermeture faisait
    // échouer l'interception (« Response has been disposed ») une fois sur deux en suite complète (A-052).
    await context.unrouteAll({ behavior: "ignoreErrors" });
  });
});

test("réduit pendant la fin de l'envoi : la note s'ouvre quand même ; en cours, elle ne se supprime pas", async ({
  page,
}) => {
  await avecTranscription(page);
  let laisser: () => void = () => {};
  const reseau = new Promise<void>((r) => (laisser = r));
  await page.route(`**${API}/notes/*/audio?seq=*`, async (route) => {
    await reseau; // réseau lent : le dernier morceau attend
    await route.continue({ postData: COURT });
  });
  await page.goto("/?view=notes");
  const title = unique("Cours lent");
  await enregistrer(page).click();
  const dialog = page.getByRole("dialog");
  await dialog
    .getByPlaceholder("Ex. Cours de biologie : la photosynthèse")
    .fill(title);
  await dialog.getByRole("button", { name: "Enregistrer au micro" }).click();
  await expect(page.getByText(/^00:0[1-9]$/)).toBeVisible();
  const reduire = page.getByRole("button", { name: "Réduire" });
  await reduire.click();
  const capsule = page.getByRole("button", {
    name: /^Enregistrement en cours, 00:/,
  });
  await expect(capsule).toBeVisible();
  // Sa note est dans la liste : l'ouvrir est permis, la supprimer couperait le micro.
  await page
    .getByRole("region", { name: /Récentes|Pages/ })
    .getByRole("button", { name: new RegExp(`^${title}`) })
    .filter({ visible: true })
    .click();
  await page.getByRole("button", { name: "Actions de la page" }).click();
  await expect(page.getByRole("menuitem", { name: "Dupliquer" })).toHaveCount(
    0,
  );
  await expect(
    page.getByRole("menuitem", { name: "Changer l’icône" }),
  ).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "Supprimer" })).toHaveCount(
    0,
  );
  await page.keyboard.press("Escape");
  await capsule.click();
  await page.getByRole("button", { name: "Terminer et transcrire" }).click();
  await expect(page.getByRole("dialog").getByRole("status")).toContainText(
    "Envoi des derniers",
  );
  await reduire.click();
  await expect(capsule).toBeVisible();
  laisser();
  await expect(capsule).toHaveCount(0);
  await expect(
    page.getByRole("textbox", { name: "Titre de la page" }),
  ).toHaveValue(title);
  await expect(errorBox(page)).toBeVisible();
});

test("enregistrement réduit : revenu aux Notes par la barre, une fenêtre refermée laisse la page ouverte", async ({
  page,
}) => {
  await avecTranscription(page);
  await page.route(`**${API}/notes/*/audio?seq=*`, (route) =>
    route.continue({ postData: COURT }),
  );
  const autre = unique("Page lue");
  await page.request.post(`${API}/notes`, {
    data: { source: "texte", title: autre, markdown: "Du texte." },
  });
  await page.goto("/?view=notes");
  await enregistrer(page).click();
  await page.getByRole("button", { name: "Enregistrer au micro" }).click();
  await expect(page.getByText(/^00:0[1-9]$/)).toBeVisible();
  await page.getByRole("button", { name: "Réduire" }).click();
  await page
    .getByRole("list", { name: "Pages", exact: true })
    .getByRole("button", { name: autre, exact: true })
    .click();
  const titre = page.getByRole("textbox", { name: "Titre de la page" });
  await expect(titre).toHaveValue(autre);
  const vues = page.getByRole("navigation", { name: "Vues" });
  await vues.getByRole("button", { name: /^Todo/ }).click();
  await expect(titre).toBeHidden();
  await vues.getByRole("button", { name: "Notes" }).click();
  await expect(titre).toHaveValue(autre);
  await page.getByRole("button", { name: "Actions de la page" }).click();
  await page.getByRole("menuitem", { name: /^Supprimer/ }).click();
  const fenetre = page.getByRole("dialog", { name: /^Supprimer/ });
  await fenetre.getByText("Annuler", { exact: true }).click();
  await expect(fenetre).toHaveCount(0);
  await page.waitForTimeout(400); // le retour arrière de la fenêtre arrive après elle
  await expect(titre).toHaveValue(autre);
  await page
    .getByRole("button", { name: /^Enregistrement en cours, 00:/ })
    .click();
  await page.getByRole("button", { name: "Terminer et transcrire" }).click();
  await expect(page.getByRole("button", { name: "Réduire" })).toHaveCount(0);
});

test.describe("horloge avant le micro", () => {
  // Bug corrigé, verrouillé ici : tant que le micro n'est pas ouvert (demande d'autorisation affichée, ou micro refusé), startedAt vaut 0
  // et l'horloge affiche le temps écoulé depuis 1970 (« 499271:48:05 »).
  test("l’horloge reste à 00:00 tant que le micro n’est pas ouvert", async ({
    page,
  }) => {
    await page.addInitScript(() => {
      // Demande d'autorisation du micro qui reste affichée (l'utilisateur n'a pas encore répondu).
      navigator.mediaDevices.getUserMedia = () => new Promise(() => {});
    });
    await avecTranscription(page);
    await page.goto("/?view=notes");
    await enregistrer(page).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Enregistrer au micro" })
      .click();
    await expect(
      page.getByRole("button", { name: "Terminer et transcrire" }),
    ).toBeVisible();
    await page.waitForTimeout(1200); // l'horloge se relit toutes les 500 ms
    await expect(page.getByText(/^\d+:\d{2}:\d{2}$/)).toHaveCount(0, {
      timeout: 1000,
    });
  });
});

test.describe("import raté", () => {
  // Bug corrigé, verrouillé ici : le Studio crée la note AVANT d'envoyer le fichier ; un import refusé (fichier vide, trop gros, réseau
  // coupé) laisse une note vide « Enregistrement interrompu » dans la liste.
  test("un import refusé ne laisse pas de note vide", async ({ page }) => {
    await avecTranscription(page);
    await page.goto("/?view=notes");
    const title = unique("Import vide");
    await expect(
      page.getByRole("button", { name: "Nouvelle page" }),
    ).toBeVisible();
    // Un son importé prend le nom de son fichier.
    await page.getByLabel("Fichiers à importer").setInputFiles({
      name: `${title}.wav`,
      mimeType: "audio/wav",
      buffer: Buffer.alloc(0),
    });
    await expect(toast(page, "Impossible : Fichier vide")).toBeVisible();
    const list = await (await page.request.get(`${API}/notes`)).json();
    expect(list.notes.filter((n: Note) => n.title === title)).toHaveLength(0);
  });
});

test("Notes hors connexion : une phrase en français, pas « Failed to fetch »", async ({
  page,
}) => {
  await page.route("**/backend/api/notes**", (route) => route.abort("failed"));
  await page.goto("/?view=notes");
  await expect(page.getByText(/Nova injoignable/).first()).toBeVisible();
  await expect(page.getByText(/Failed to fetch|Load failed/)).toHaveCount(0);
});
