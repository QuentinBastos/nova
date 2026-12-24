import { expect, test } from "@playwright/test";
import { carte, ticketsSimules, unique } from "./aide";

// Ce qui vaut pour toute l'appli : l'aide des raccourcis dit vrai, et un lecteur d'écran sait ce qui se passe.

test("aide des raccourcis : la recherche y est, les tickets seulement s'il y en a", async ({
  page,
}) => {
  await page.goto("/?view=today");
  await expect(page.getByText("Ta semaine")).toBeVisible();
  await page.keyboard.press("?");
  const aide = page.getByRole("dialog", { name: "Raccourcis clavier" });
  const ligne = (nom: string) =>
    aide.getByRole("listitem").filter({ hasText: nom });
  await expect(ligne("Rechercher partout")).toContainText("K");
  await expect(ligne("Notes")).toContainText("4");
  await expect(ligne("Sessions des IA")).toContainText("5");
  await expect(aide.getByText("Nouveau ticket")).toHaveCount(0);
  await page.goBack();
  await expect(aide).toHaveCount(0);
  await expect(page.getByText("Ta semaine")).toBeVisible();

  await ticketsSimules(page, [carte(1, "Un ticket")]);
  await page.reload();
  await expect(page.getByText("Ta semaine")).toBeVisible();
  await expect(
    page.getByRole("button", { name: /^Tickets/ }).first(),
  ).toBeVisible();
  await page.keyboard.press("?");
  await expect(ligne("Nouveau ticket")).toContainText("N");
  await expect(ligne("Notes")).toContainText("5");
  await page.keyboard.press("?");
  await expect(aide).toHaveCount(0);
});

test("Chat : la fin d'une réponse est annoncée aux lecteurs d'écran, et chaque message dit qui parle", async ({
  page,
}) => {
  await page.goto("/?new=chat");
  const champ = page.getByRole("textbox", { name: "Message à Nova" });
  await champ.fill("Une question de test");
  await champ.press("Enter");
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: /Nova a répondu|La réponse a échoué/ }),
  ).toBeAttached({ timeout: 45_000 });
  const fil = page.getByRole("log", { name: "Conversation" });
  await expect(fil.getByText("Toi :")).toBeAttached();
  await expect(fil.getByText("Nova :", { exact: true })).toBeAttached();
  // Ces libellés cachés ne partent pas avec un texte copié, et restent dans le fil qui défile.
  expect(
    await fil.evaluate((el) => {
      getSelection()!.selectAllChildren(el);
      const texte = getSelection()!.toString();
      getSelection()!.removeAllRanges();
      return texte;
    }),
  ).not.toMatch(/Toi :|Nova :/);
  await expect(
    page.getByRole("heading", { name: "Conversation", level: 1 }),
  ).toBeAttached();
});

test("arbre des pages : la page ouverte est dite, et seul ce qui se déplie a un bouton", async ({
  page,
}) => {
  const parente = unique("Parente");
  const creer = async (data: object) =>
    (
      await (
        await page.request.post("/backend/api/notes", {
          data: { source: "texte", markdown: "", ...data },
        })
      ).json()
    ).id as string;
  const id = await creer({ title: parente });
  const fille = unique("Fille");
  await creer({ title: fille, parent: id });
  await page.goto("/?view=notes");
  const arbre = page.getByRole("list", { name: "Pages" });
  await arbre.getByRole("button", { name: `Déplier « ${parente} »` }).click();
  await expect(
    arbre.getByRole("button", { name: `Replier « ${parente} »` }),
  ).toHaveAttribute("aria-expanded", "true");
  await expect(
    arbre.getByRole("button", { name: `Déplier « ${fille} »` }),
  ).toHaveCount(0);
  await arbre.getByRole("button", { name: fille, exact: true }).click();
  await expect(
    arbre.getByRole("button", { name: fille, exact: true }),
  ).toHaveAttribute("aria-current", "page");
});

test("Chat : pendant la réponse, « Arrêter » reste là ; la fin et l'arrêt sont annoncés, pas le début", async ({
  page,
}) => {
  // Réponse envoyée en plusieurs fois, comme la vraie : page.route rendrait tout d'un bloc.
  await page.addInitScript(() => {
    const vrai = window.fetch.bind(window);
    const w = window as unknown as {
      envoyer: (ev: object) => void;
      finir: () => void;
    };
    window.fetch = (input, init) => {
      const url = String(input instanceof Request ? input.url : input);
      if (/\/chat\/essai-flux\/stop/.test(url))
        return Promise.resolve(Response.json({ ok: true }));
      if (!url.endsWith("/backend/api/chat")) return vrai(input, init);
      const corps = new ReadableStream({
        start(c) {
          const enc = new TextEncoder();
          w.envoyer = (ev) =>
            c.enqueue(enc.encode(`data: ${JSON.stringify(ev)}\n\n`));
          w.finir = () => c.close();
          init?.signal?.addEventListener("abort", () =>
            c.error(new DOMException("arrêt", "AbortError")),
          );
        },
      });
      return Promise.resolve(
        new Response(corps, {
          headers: { "Content-Type": "text/event-stream" },
        }),
      );
    };
  });
  const envoyer = (ev: object) =>
    page.evaluate(
      (e) => (window as unknown as { envoyer: (x: object) => void }).envoyer(e),
      ev,
    );
  await page.goto("/?new=chat");
  const champ = page.getByRole("textbox", { name: "Message à Nova" });
  const arreter = page.getByRole("button", { name: /^Arrêter/ }).first();
  const dit = (texte: string) =>
    page.getByRole("status").filter({ hasText: texte });
  const demander = async (texte: string, id: string) => {
    await champ.fill(texte);
    await champ.press("Enter");
    const base = { conversation_id: "essai-flux", message_id: id };
    await envoyer({ type: "conversation", ...base });
    await envoyer({ type: "start", engine: "IA locale", ...base });
    await envoyer({ type: "token", text: "Un début ", message_id: id });
    await expect(page.getByText("Un début").last()).toBeVisible();
    await envoyer({ type: "token", text: "puis la suite", message_id: id });
    await expect(page.getByText("puis la suite").last()).toBeVisible();
    await expect(arreter).toBeVisible();
    await expect(dit("Nova a répondu")).toHaveCount(0);
  };
  await demander("Première question", "m1");
  await envoyer({
    type: "done",
    conversation_id: "essai-flux",
    message_id: "m1",
  });
  await page.evaluate(() =>
    (window as unknown as { finir: () => void }).finir(),
  );
  await expect(dit("Nova a répondu")).toBeAttached();
  await demander("Deuxième question", "m2");
  await arreter.click();
  await expect(dit("Réponse arrêtée")).toBeAttached();
});
