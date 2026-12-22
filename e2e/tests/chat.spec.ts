import { expect, test } from "@playwright/test";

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
    page.getByText("Cette conversation est avec Claude", { exact: false }),
  ).toHaveCount(0);
});
