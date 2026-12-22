import { type Page, expect } from "@playwright/test";

/** Titre unique : les tests partagent le même Nova jetable. */
export const unique = (base: string) =>
  `${base} ${Math.random().toString(36).slice(2, 6)}`;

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

/** Date locale AAAA-MM-JJ décalée de `days` jours. */
export function isoDay(days = 0) {
  const d = new Date();
  d.setDate(d.getDate() + days);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
