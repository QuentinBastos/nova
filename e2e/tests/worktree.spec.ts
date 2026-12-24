import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { type Page, expect, test } from "@playwright/test";
import { toast, unique } from "./aide";

// « /worktree » : une conversation dans une copie du projet, sur sa propre branche. Un vrai dépôt git jetable et le vrai
// Nova des tests ; le travail de l'IA est écrit par le test dans la copie (aucune IA n'est installée ici).
const git = (cwd: string, ...args: string[]) =>
  execFileSync("git", args, { cwd, encoding: "utf8" }).trim();

function depot() {
  const racine = join(
    mkdtempSync(join(tmpdir(), "nova-wt-")),
    unique("projet"),
  );
  mkdirSync(racine);
  git(racine, "init", "-q", "-b", "main");
  git(racine, "config", "user.name", "Essai");
  git(racine, "config", "user.email", "essai@example.org");
  git(racine, "config", "commit.gpgsign", "false");
  writeFileSync(join(racine, "a.txt"), "un\ndeux\n");
  git(racine, "add", "-A");
  git(racine, "commit", "-qm", "départ");
  return racine;
}
const champ = (page: Page) =>
  page.getByRole("textbox", { name: "Message à Nova" });
const panneau = (page: Page) =>
  page.getByRole("complementary", { name: "Session" });
const copieDe = (projet: string) =>
  git(projet, "worktree", "list", "--porcelain")
    .split("\n")
    .filter((l) => l.startsWith("worktree "))[1]
    .slice("worktree ".length);

async function ouvrir(page: Page, projet: string) {
  await page.goto("/?new=chat");
  await champ(page).fill(`/worktree ${projet}`);
  await champ(page).press("Enter");
  await expect(toast(page, "prête")).toBeVisible();
  await page.getByRole("button", { name: /^Copie de travail de/ }).click();
  await expect(panneau(page)).toContainText("nova/projet");
  return copieDe(projet);
}

test("copie, travail de l'IA, fusion : le projet ne change qu'à la fin", async ({
  page,
}) => {
  const projet = depot();
  writeFileSync(join(projet, "brouillon.txt"), "pas commité");
  await page.goto("/?new=chat");
  await champ(page).fill(`/worktree ${projet}`);
  await champ(page).press("Enter");
  await expect(toast(page, "pas encore commitées n’y sont pas")).toBeVisible();
  await page.getByRole("button", { name: /^Copie de travail de/ }).click();
  await expect(panneau(page)).toContainText("Aucune modification");
  const fusionner = panneau(page).getByRole("button", {
    name: "Fusionner dans main",
  });
  await expect(fusionner).toBeDisabled();
  writeFileSync(join(copieDe(projet), "a.txt"), "un\ndeux\ntrois\n");
  await panneau(page).getByRole("button", { name: "Actualiser" }).click();
  await expect(panneau(page)).toContainText("1 fichier à commiter");
  expect(readFileSync(join(projet, "a.txt"), "utf8")).toBe("un\ndeux\n");
  await fusionner.click();
  await expect(toast(page, "Fusionné dans main")).toBeVisible();
  expect(readFileSync(join(projet, "a.txt"), "utf8")).toContain("trois");
  await expect(panneau(page)).toContainText("Fusionnée dans main");
  await expect(page.getByRole("log", { name: "Conversation" })).toContainText(
    "Travail fusionné dans main",
  );
  await expect(
    page.getByRole("button", { name: /^Copie de travail de/ }),
  ).toHaveCount(0);
  expect(git(projet, "branch", "--list", "nova/*")).toBe("");
});

test("conflit : rien n'est fusionné, les fichiers sont dits, et l'IA peut s'en charger", async ({
  page,
}) => {
  const projet = depot();
  const copie = await ouvrir(page, projet);
  writeFileSync(join(copie, "a.txt"), "copie\n");
  writeFileSync(join(projet, "a.txt"), "projet\n");
  git(projet, "commit", "-qam", "projet");
  await panneau(page).getByRole("button", { name: "Actualiser" }).click();
  await expect(panneau(page)).toContainText("main a avancé de 1 commit");
  await panneau(page)
    .getByRole("button", { name: /^Fusionner/ })
    .click();
  const alerte = panneau(page).getByRole("alert");
  await expect(alerte).toContainText("Rien n’a été fusionné");
  await expect(alerte).toContainText("a.txt");
  expect(readFileSync(join(projet, "a.txt"), "utf8")).toBe("projet\n");
  const demandes: string[] = [];
  await page.route("**/backend/api/chat", (route) => {
    demandes.push(route.request().postDataJSON().text);
    return route.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: `data: ${JSON.stringify({ type: "done", engine: "Claude Code" })}\n\n`,
    });
  });
  await alerte.getByRole("button", { name: /^Demander à l’IA/ }).click();
  await expect.poll(() => demandes.length).toBe(1);
  expect(demandes[0]).toContain("règle les conflits (a.txt)");
});

test("jeter se rattrape, et une conversation dont la copie a du travail ne se supprime pas", async ({
  page,
}) => {
  const projet = depot();
  const copie = await ouvrir(page, projet);
  writeFileSync(join(copie, "neuf.txt"), "à garder");
  await panneau(page).getByRole("button", { name: "Actualiser" }).click();
  await panneau(page).getByRole("button", { name: "Jeter" }).click();
  await expect(panneau(page)).toContainText("Jetée");
  expect(git(projet, "worktree", "list")).not.toContain("nova/");
  await toast(page, "Copie jetée")
    .getByRole("button", { name: "Annuler" })
    .click();
  await expect(panneau(page)).toContainText("1 commit");
  expect(readFileSync(join(copieDe(projet), "neuf.txt"), "utf8")).toBe(
    "à garder",
  );
  const cid = copieDe(projet).split("-").pop(); // la copie porte l'identifiant de sa conversation
  const r = await page.request.delete(`/backend/api/conversations/${cid}`);
  expect(r.status()).toBe(409);
});

test("/worktree propose les projets connus, et dit clairement un dossier refusé", async ({
  page,
}) => {
  await page.route("**/backend/api/projects", (route) =>
    route.fulfill({
      json: [
        { name: "appli", path: "/x/appli", short: "~/appli" },
        { name: "site", path: "/x/site", short: "~/site" },
      ],
    }),
  );
  await page.goto("/?new=chat");
  await champ(page).fill("/work");
  await champ(page).press("Enter");
  const menu = page.getByRole("listbox", { name: "Commandes" });
  await expect(menu.getByRole("option")).toHaveCount(2);
  await champ(page).fill("/worktree si");
  await expect(menu.getByRole("option")).toHaveText(/site/);
  await champ(page).press("Enter");
  await expect(toast(page, "Dossier introuvable")).toBeVisible();
  await expect(champ(page)).toHaveValue("/worktree /x/site");
});

test("/worktree : le nom exact passe devant, un nom inconnu ne part pas à l'IA", async ({
  page,
}) => {
  const demandes: string[] = [];
  const voulus: string[] = [];
  await page.route("**/backend/api/projects", (route) =>
    route.fulfill({
      json: [
        { name: "appli-site", path: "/x/appli-site", short: "~/appli-site" },
        { name: "appli", path: "/x/appli", short: "~/appli" },
      ],
    }),
  );
  await page.route("**/backend/api/worktrees", (route) => {
    voulus.push(route.request().postDataJSON().project);
    return route.fulfill({ status: 409, json: { detail: "Refus d'essai" } });
  });
  await page.route("**/backend/api/chat", (route) => {
    demandes.push(route.request().postDataJSON().text);
    return route.abort();
  });
  await page.goto("/?new=chat");
  await champ(page).fill("/worktree appli");
  await expect(page.getByRole("option").first()).toHaveText(/^appli~/);
  await champ(page).press("Enter");
  await expect(toast(page, "Refus d'essai")).toBeVisible();
  expect(voulus).toEqual(["/x/appli"]);
  await champ(page).fill("/worktree jamais-vu");
  await champ(page).press("Enter");
  await expect(toast(page, "Projet inconnu")).toBeVisible();
  await expect(champ(page)).toHaveValue("/worktree jamais-vu");
  expect(demandes).toEqual([]);
});

test("message écrit pendant la préparation de la copie : il l'attend, il ne part pas dans l'original", async ({
  page,
}) => {
  const projet = depot();
  const demandes: { text: string; conversation_id: string }[] = [];
  let laisser = () => {};
  await page.route("**/backend/api/worktrees", async (route) => {
    await new Promise<void>((ok) => (laisser = ok));
    return route.continue();
  });
  await page.route("**/backend/api/chat", (route) => {
    demandes.push(route.request().postDataJSON());
    return route.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: `data: ${JSON.stringify({ type: "done", engine: "Claude Code" })}\n\n`,
    });
  });
  await page.goto("/?new=chat");
  await champ(page).fill(`/worktree ${projet}`);
  await champ(page).press("Enter");
  await champ(page).fill("Refais le module");
  await champ(page).press("Enter");
  await expect(toast(page, "La copie se prépare")).toBeVisible();
  expect(demandes).toEqual([]);
  laisser();
  const pastille = page.getByRole("button", { name: /^Copie de travail de/ });
  await expect(pastille).toBeVisible();
  await expect(champ(page)).toHaveValue("Refais le module");
  await champ(page).press("Enter");
  await expect.poll(() => demandes.length).toBe(1);
  expect(copieDe(projet)).toContain(demandes[0].conversation_id);
  // Panneau déjà ouvert : la pastille ne le referme pas.
  await pastille.click();
  await expect(panneau(page)).toBeVisible();
  await pastille.click();
  await expect(panneau(page)).toBeVisible();
});

test("conflit quand le panneau est déjà refermé : il est dit quand même", async ({
  page,
}) => {
  const projet = depot();
  const copie = await ouvrir(page, projet);
  writeFileSync(join(copie, "a.txt"), "copie\n");
  writeFileSync(join(projet, "a.txt"), "projet\n");
  git(projet, "commit", "-qam", "projet");
  let laisser = () => {};
  await page.route("**/backend/api/conversations/*/worktree", async (route) => {
    await new Promise<void>((ok) => (laisser = ok));
    return route.continue();
  });
  await panneau(page).getByRole("button", { name: "Actualiser" }).click();
  await panneau(page)
    .getByRole("button", { name: /^Fusionner/ })
    .click();
  await panneau(page)
    .getByRole("button", { name: "Masquer le panneau Session" })
    .click();
  laisser();
  await expect(toast(page, "Rien n'a été fusionné")).toBeVisible();
});

test("connexion aux évènements coupée : la conversation dit quand même que c'est fusionné", async ({
  page,
}) => {
  await page.route("**/backend/api/events", (route) =>
    route.fulfill({
      headers: { "Content-Type": "text/event-stream" },
      body: "retry: 600000\n\n",
    }),
  );
  const projet = depot();
  const copie = await ouvrir(page, projet);
  writeFileSync(join(copie, "neuf.txt"), "neuf");
  await panneau(page).getByRole("button", { name: "Actualiser" }).click();
  await panneau(page)
    .getByRole("button", { name: /^Fusionner/ })
    .click();
  await expect(page.getByRole("log", { name: "Conversation" })).toContainText(
    "Travail fusionné dans main",
  );
  await expect(panneau(page)).toContainText("Fusionnée dans main");
});
