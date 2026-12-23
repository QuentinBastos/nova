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
