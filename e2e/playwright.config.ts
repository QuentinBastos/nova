import { defineConfig, devices } from '@playwright/test';

// Tests de bout en bout du Studio : un Nova jetable (serve-backend.sh : données vides, aucun connecteur) et son
// interface construite à part (.next-e2e), sur des ports à part. Jamais le vrai Nova ni ses données.
const API = Number(process.env.E2E_API_PORT ?? 8520);
const UI = Number(process.env.E2E_UI_PORT ?? 8530);
const env = {
  ...process.env,
  NOVA_BACKEND_URL: `http://127.0.0.1:${API}`,
  // Build à part (E2E_DIST_DIR) : plusieurs séries de tests peuvent tourner en même temps sans se gêner.
  NOVA_DIST_DIR: process.env.E2E_DIST_DIR ?? '.next-e2e',
  // Interface qui n'écoute que sur 127.0.0.1 : le navigateur de test s'appaire sans code (comme celui de la
  // machine maison), une fois, dans global-setup.
  NOVA_UI_HOST: '127.0.0.1',
} as Record<string, string>;

export default defineConfig({
  testDir: './tests',
  timeout: 60_000,
  expect: { timeout: 15_000 },
  // Un seul Nova pour tous : les tests se suivent (chacun avec ses propres titres).
  workers: 1,
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  globalSetup: './global-setup.ts',
  use: {
    baseURL: `http://127.0.0.1:${UI}`,
    // À part elle aussi (E2E_AUTH) quand plusieurs séries tournent en même temps : chacune a son Nova et son appareil.
    storageState: process.env.E2E_AUTH ?? '.auth/state.json',
    locale: 'fr-FR',
    timezoneId: 'Europe/Paris',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'bureau',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 } },
      // Le hors-connexion a sa propre config (playwright.pwa.config.ts), avec son Nova qu'il coupe et relance.
      testIgnore: /(mobile|pwa-hors-connexion)\.spec\.ts/,
    },
    {
      name: 'telephone',
      use: { ...devices['Pixel 7'], viewport: { width: 412, height: 915 } },
      testMatch: /mobile\.spec\.ts/,
    },
  ],
  webServer: [
    {
      command: './serve-backend.sh',
      url: `http://127.0.0.1:${API}/api/health`,
      timeout: 120_000,
      reuseExistingServer: false,
      env,
    },
    {
      command: `cd ../livekit_app && npx next build && npx next start -H 127.0.0.1 -p ${UI}`,
      url: `http://127.0.0.1:${UI}/`,
      timeout: 600_000,
      reuseExistingServer: false,
      env,
    },
  ],
});
