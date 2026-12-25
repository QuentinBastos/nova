import { expect, type Page, test } from "@playwright/test";

// Aucune IA joignable dans ce Nova jetable : la réponse doit le dire en français, la conversation exister, et une
// question d'une IA de code (Claude Code) doit pouvoir recevoir sa réponse depuis n'importe quelle vue.
test("sans moteur : un message clair, la conversation gardée", async ({
  page,
}) => {
  await page.goto("/?view=chat");
  const box = page.getByRole("textbox", { name: "Message à Nova" });
  await box.fill("Bonjour, test de bout en bout");
  await box.press("Enter");
  await expect(
    page
      .getByText(
        /IA locale .* est coupée|Aucun moteur n'a pu répondre|Réponse impossible/,
      )
      .first(),
  ).toBeVisible({
    timeout: 45_000,
  });
  await expect(
    page.getByText("Bonjour, test de bout en bout").first(),
  ).toBeVisible();
});

test("une question de Claude Code reçoit sa réponse depuis la Todo", async ({
  page,
}) => {
  await page.goto("/?view=todo");
  const list = await (
    await page.request.get("/backend/api/conversations?limit=1")
  ).json();
  test.skip(!list.length, "aucune conversation (le test précédent la crée)");
  const asked = page.request.post("/backend/api/agent-permission", {
    timeout: 60_000,
    data: {
      tool_name: "AskUserQuestion",
      conversation_id: list[0].id,
      tool_use_id: `e2e-${Date.now()}`,
      input: {
        questions: [
          {
            question: "Quelle base ?",
            header: "Base",
            options: [{ label: "SQLite" }, { label: "Postgres" }],
          },
        ],
      },
    },
  });
  const card = page.getByRole("region", { name: "Question de Claude Code" });
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: "SQLite" }).click();
  const answer = await (await asked).json();
  expect(answer.allow).toBe(true);
  expect(answer.updated_input.answers).toEqual({ "Quelle base ?": "SQLite" });
  await expect(card).toHaveCount(0);
});

test("message envoyé avant le premier état : le mode du backend, pas « Auto » par défaut", async ({
  page,
}) => {
  // Flux d'état retenu (réseau lent à l'ouverture) : le Studio ne connaît pas encore le mode choisi (ici Locale).
  // Avant, il envoyait « auto », sa valeur de départ : la demande partait vers Claude, même en Privé ou Locale.
  await page.route("**/backend/api/events", () => {});
  await page.goto("/?view=chat");
  const box = page.getByRole("textbox", { name: "Message à Nova" });
  await box.fill("Avant le premier état");
  const sent = page.waitForRequest("**/backend/api/chat");
  await box.press("Enter");
  expect((await sent).postDataJSON().mode).toBeUndefined();
  await expect(
    page
      .getByText(/IA locale .* est coupée|Aucun moteur n'a pu répondre/)
      .first(),
  ).toBeVisible({ timeout: 45_000 });
  await expect(
    page.getByRole("button", { name: "Continuer avec Claude" }),
  ).toHaveCount(0);
});

// Réponse de Nova servie par le navigateur : le Nova jetable n'a pas de modèle pour en écrire.
async function reponse(page: Page, events: Record<string, unknown>[]) {
  await page.route("**/backend/api/chat", (route) =>
    route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: events
        .map(
          (e) =>
            `data: ${JSON.stringify({ conversation_id: "conv-outils", ...e })}\n\n`,
        )
        .join(""),
    }),
  );
  await page.goto("/?view=chat");
  const box = page.getByRole("textbox", { name: "Message à Nova" });
  await box.fill("Regarde ça");
  await box.press("Enter");
}

test("outils de Nova : une ligne au-dessus de la réponse, un refus visible sans l’ouvrir", async ({
  page,
}) => {
  await reponse(page, [
    { type: "start", engine: "PC à GPU", model: "modele-essai" },
    {
      type: "tool",
      name: "memory_search",
      state: "pending",
      args: { query: "appli mobile" },
    },
    { type: "tool", name: "memory_search", state: "done", ms: 120 },
    {
      type: "tool",
      name: "run_shell",
      state: "pending",
      args: { command: "rm essai.txt" },
    },
    { type: "tool", name: "run_shell", state: "denied" },
    { type: "token", text: "Voilà ce que je sais." },
    { type: "done", engine: "PC à GPU", model: "modele-essai" },
  ]);
  const ligne = page.getByRole("button", { name: /^2 outils/ });
  await expect(ligne).toHaveText(/2 outils\s*1 refusé/);
  await expect(ligne).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByText("Voilà ce que je sais.")).toBeVisible();
  await expect(page.getByText("appli mobile")).toHaveCount(0);
  await ligne.click();
  // En clair, pas « memory_search » ; le nom exact reste au toucher.
  const memoire = page.getByRole("button", { name: /^Mémoire : appli mobile/ });
  await expect(memoire).toBeVisible();
  await expect(
    page.getByRole("button", { name: /^Commande : rm essai\.txt\s*Refusé/ }),
  ).toBeVisible();
  await expect(page.getByText("memory_search")).toHaveCount(0);
  await memoire.click();
  await expect(page.getByText("memory_search, 120 ms")).toBeVisible();
});

test("sous-agent : ses lectures tiennent sur une ligne, sa conclusion se lit au toucher", async ({
  page,
}) => {
  const etape = (state: string, reste: object = {}) => ({
    type: "tool",
    name: "explore",
    state,
    ...reste,
  });
  await reponse(page, [
    { type: "start", engine: "PC à GPU", model: "modele-essai" },
    etape("running", { args: { task: "Comprendre le module de paiement" } }),
    etape("progress", { text: "cherche dans tes fichiers · paiement" }),
    etape("progress", { text: "lit un document · paiement.py (2)" }),
    etape("done", {
      ms: 42000,
      preview: "Conclusion du sous-agent (2 lectures) :\nTout part de payer().",
    }),
    { type: "token", text: "Le paiement part de payer()." },
    { type: "done", engine: "PC à GPU", model: "modele-essai" },
  ]);
  await page.getByRole("button", { name: /^1 outil/ }).click();
  const ligne = page.getByRole("button", {
    name: /^Sous-agent : Comprendre le module de paiement/,
  });
  await expect(ligne).toHaveCount(1);
  await ligne.click();
  await expect(page.getByText("Tout part de payer().")).toBeVisible();
});

test("récit d’une IA de code : replié, mais sa question et la limite restent visibles", async ({
  page,
}) => {
  const agent = (event: Record<string, unknown>) => ({
    type: "agent_event",
    event,
  });
  await reponse(page, [
    { type: "start", engine: "Claude Code", model: "/projets/essai" },
    agent({ kind: "note", id: "n1", text: "Je lis le projet." }),
    agent({
      kind: "tool",
      id: "t1",
      name: "Bash",
      category: "command",
      summary: "npm audit",
      state: "error",
    }),
    agent({
      kind: "tool",
      id: "t2",
      name: "Read",
      category: "read",
      summary: "package.json",
      state: "done",
    }),
    agent({
      kind: "question",
      id: "q1",
      state: "expired",
      questions: [
        {
          question: "Quelle version ?",
          options: [{ label: "La 2" }, { label: "La 3" }],
        },
      ],
    }),
    { type: "token", text: "J’attends ton choix." },
    { type: "done", engine: "Claude Code", model: "/projets/essai" },
  ]);
  const ligne = page.getByRole("button", { name: /^2 outils/ });
  await expect(ligne).toHaveText(/1 en échec/);
  await expect(page.getByText("Quelle version ?")).toBeVisible();
  await expect(page.getByRole("button", { name: "La 3" })).toBeVisible();
  await expect(page.getByText("Je lis le projet.")).toHaveCount(0);
  await ligne.click();
  await expect(page.getByText("Je lis le projet.")).toBeVisible();
  // La question n'est pas montrée deux fois.
  await expect(page.getByText("Quelle version ?")).toHaveCount(1);
  // Pour une IA de code, la puce donne le dossier où elle a travaillé.
  await page.getByRole("button", { name: /^Moteur : Claude Code/ }).click();
  const fiche = page.getByRole("group", { name: "Détails de la réponse" });
  await expect(fiche).toContainText("Cette IA passe par internet.");
  await expect(fiche).toContainText("Dossier de travail");
});

test("réponse coupée avant la fin : la dernière phrase de l’IA reste à l’écran", async ({
  page,
}) => {
  await reponse(page, [
    { type: "start", engine: "Claude Code", model: "/projets/essai" },
    {
      type: "agent_event",
      event: { kind: "note", id: "n1", text: "J’ai trouvé la cause." },
    },
  ]);
  await expect(page.getByText(/Réponse interrompue/)).toBeVisible();
  await expect(page.getByText("J’ai trouvé la cause.")).toBeVisible();
});

test("Codex ne dit que son avancée : pas de faux « 1 outil »", async ({
  page,
}) => {
  await reponse(page, [
    { type: "start", engine: "Codex", model: "/projets/essai" },
    { type: "tool", name: "codex", state: "progress", text: "lance les tests" },
    { type: "token", text: "C’est fait." },
    { type: "done", engine: "Codex", model: "/projets/essai" },
  ]);
  await expect(page.getByText("C’est fait.")).toBeVisible();
  await expect(page.getByRole("button", { name: /outil/ })).toHaveCount(0);
  await page.getByRole("button", { name: "Détails", exact: true }).click();
  await expect(
    page.getByRole("button", { name: /^Codex : lance les tests/ }),
  ).toBeVisible();
});

test("demande de validation : la commande se lit sans rien ouvrir, refuser répond à l’IA", async ({
  page,
}) => {
  await page.goto("/?view=todo");
  const command = "npm publish --access public ./paquet-essai";
  const asked = page.request.post("/backend/api/agent-permission", {
    timeout: 60_000,
    data: { tool_name: "Bash", input: { command } },
  });
  const demande = page.getByRole("region", { name: "Demande de validation" });
  await expect(demande).toBeVisible();
  await expect(demande.locator("pre").getByText(command)).toBeVisible();
  const details = demande.getByRole("button", { name: "Détails" });
  await expect(details).toHaveAttribute("aria-expanded", "false");
  await demande.getByRole("button", { name: "Refuser" }).click();
  expect((await (await asked).json()).allow).toBe(false);
  await expect(demande).toHaveCount(0);
});

// Flux d'événements servi par le navigateur : ces demandes de validation, dans l'ordre.
async function demandes(page: Page, list: Record<string, unknown>[]) {
  const body = list
    .map(
      (d) =>
        `data: ${JSON.stringify({ type: "confirm_request", timeout_s: 60, ...d })}\n\n`,
    )
    .join("");
  await page.route("**/backend/api/events", (route) =>
    route.fulfill({
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
      body: `retry: 600000\n${body}`,
    }),
  );
}

test("demande de validation : le dossier de la commande et l’outil se lisent sans rien ouvrir", async ({
  page,
}) => {
  await demandes(page, [
    {
      id: "a",
      tool: "run_shell",
      args: { command: "rm -rf *", cwd: "~/Documents", max_seconds: 0 },
      reason: "Suppression de fichiers",
      risk: "write_local",
      destructive: true,
    },
  ]);
  await page.goto("/?view=chat");
  const demande = page.getByRole("region", { name: "Demande de validation" });
  await expect(demande).toContainText("Dans le dossier ~/Documents");
  await expect(demande).toContainText("run_shell");
  await expect(demande).toContainText("Perte de données possible");
});

test("demande de validation : une saisie dit quel connecteur la demande", async ({
  page,
}) => {
  await demandes(page, [
    {
      id: "a",
      tool: "meteo · saisie",
      args: {},
      reason: "Mot de passe maître",
      risk: "secret",
      fields: [{ name: "password", label: "Mot de passe", secret: true }],
    },
  ]);
  await page.goto("/?view=chat");
  const demande = page.getByRole("region", { name: "Demande de validation" });
  await expect(demande).toContainText("meteo · saisie");
  await expect(demande.getByLabel("Mot de passe")).toHaveAttribute(
    "type",
    "password",
  );
});

test("deux demandes à la suite : un double-clic ne répond qu’à la première", async ({
  page,
}) => {
  const reponses: string[] = [];
  await page.route("**/backend/api/confirm/**", (route) => {
    reponses.push(route.request().url().split("/").pop()!);
    return route.fulfill({ json: { ok: true } });
  });
  const base = { tool: "outil_essai", risk: "write_local", args: {} };
  await demandes(page, [
    { ...base, id: "a", reason: "Première demande" },
    { ...base, id: "b", reason: "Seconde demande" },
  ]);
  await page.goto("/?view=chat");
  const demande = page.getByRole("region", { name: "Demande de validation" });
  await expect(demande).toContainText("Première demande");
  await expect(demande).toContainText("1 autre en attente");
  await demande.getByRole("button", { name: "Autoriser" }).dblclick();
  await expect(demande).toContainText("Seconde demande");
  await page.waitForTimeout(700);
  expect(reponses).toEqual(["a"]);
  await demande.getByRole("button", { name: "Refuser" }).click();
  await expect(demande).toHaveCount(0);
  expect(reponses).toEqual(["a", "b"]);
});

for (const [risk, toujours] of [
  ["write_local", 1],
  ["external_critical", 0],
  ["secret", 0],
] as const)
  test(`demande de validation : « Toujours » ${toujours ? "proposé" : "jamais proposé"} (${risk})`, async ({
    page,
  }) => {
    await demandes(page, [
      {
        id: "essai",
        tool: "outil_essai",
        args: { destinataire: "exemple" },
        reason: "Envoyer un message d’essai",
        risk,
      },
    ]);
    await page.goto("/?view=chat");
    const demande = page.getByRole("region", { name: "Demande de validation" });
    await expect(demande).toContainText("Envoyer un message d’essai");
    // Pas de commande à lire : les arguments sont ouverts d'office.
    await expect(demande).toContainText("destinataire");
    await expect(
      demande.getByRole("button", { name: /^Toujours/ }),
    ).toHaveCount(toujours);
  });

test("saisie sur une rangée : Envoyer n’apparaît qu’avec du texte", async ({
  page,
}) => {
  await page.goto("/?view=chat");
  const box = page.getByRole("textbox", { name: "Message à Nova" });
  const envoyer = page.getByRole("button", { name: "Envoyer", exact: true });
  const cerveau = page.getByRole("button", { name: /^Cerveau :/ });
  await expect(box).toBeVisible();
  await expect(envoyer).toHaveCount(0);
  await box.fill("Bonjour");
  await expect(envoyer).toBeVisible();
  const milieu = async (l: typeof box) => {
    const b = (await l.boundingBox())!;
    return b.y + b.height / 2;
  };
  expect(Math.abs((await milieu(box)) - (await milieu(cerveau)))).toBeLessThan(
    3,
  );
  // Plusieurs lignes : le champ grandit, les boutons restent en bas.
  await box.fill("un\ndeux\ntrois\nquatre");
  expect((await box.boundingBox())!.height).toBeGreaterThan(80);
  await box.fill("");
  await expect(envoyer).toHaveCount(0);
  expect((await box.boundingBox())!.height).toBeLessThan(45);
});

test("conversation vide : un raccourci à compléter attend dans le champ", async ({
  page,
}) => {
  await page.goto("/?view=chat");
  const raccourcis = page.getByRole("group", { name: "Raccourcis" });
  await expect(raccourcis.getByRole("button")).toHaveCount(6);
  await raccourcis.getByRole("button", { name: "Veille sur un sujet" }).click();
  const box = page.getByRole("textbox", { name: "Message à Nova" });
  await expect(box).toHaveValue(/^@claude .* : $/);
  await expect(box).toBeFocused();
});
