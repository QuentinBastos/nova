import { expect, test } from "@playwright/test";

// En-têtes de sécurité du Studio : filet sous le rendu Markdown, pas de cadre, adresse de Nova jamais transmise aux
// sites ouverts depuis une réponse.
test("en-têtes de sécurité de la page", async ({ request }) => {
  const res = await request.get("/");
  const h = res.headers();
  const csp = h["content-security-policy"] ?? "";
  for (const d of [
    "frame-ancestors 'none'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "font-src 'self' data:",
    "media-src 'self' data: blob:",
  ])
    expect(csp, d).toContain(d);
  expect(h["x-frame-options"]).toBe("DENY");
  expect(h["referrer-policy"]).toBe("no-referrer");
  expect(h["x-content-type-options"]).toBe("nosniff");
});
