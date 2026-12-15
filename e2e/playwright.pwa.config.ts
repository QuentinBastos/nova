import { defineConfig, devices } from '@playwright/test';

// Studio en appli du téléphone (PWA) et hors connexion : service worker, file des tâches ajoutées pendant une
// coupure, bandeaux, boutons des notifications. Nova jetable à part (serve-backend.sh), sur ses propres ports et
// son propre build : les tests coupent et relancent CE backend-là (trouvé par son port), jamais un autre.
//
//   E2E_API_PORT=8720 E2E_UI_PORT=8730 E2E_DIR=/tmp/nova-e2e-pwa E2E_DIST_DIR=.next-e2e-pwa \
//     npx playwright test -c playwright.pwa.config.ts
//
// Pas de global-setup : chaque test ouvre son propre contexte (appairé dans le fichier de tests), pour ne pas
// écraser .auth/state.json d'une autre série qui tournerait en même temps.
const API = Number(process.env.E2E_API_PORT ?? 8720);
const UI = Number(process.env.E2E_UI_PORT ?? 8730);
const env = {
  ...process.env,
  E2E_API_PORT: String(API),
  E2E_UI_PORT: String(UI),
  NOVA_BACKEND_URL: `http://127.0.0.1:${API}`,
  NOVA_DIST_DIR: process.env.E2E_DIST_DIR ?? '.next-e2e-pwa',
  NOVA_UI_HOST: '127.0.0.1',
} as Record<string, string>;

export default defineConfig({
  testDir: './tests',
  testMatch: /pwa-hors-connexion\.spec\.ts/,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  workers: 1,
  fullyParallel: false,
  retries: 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: `http://127.0.0.1:${UI}`,
    locale: 'fr-FR',
    timezoneId: 'Europe/Paris',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'pwa',
      // Chromium complet : le « headless shell » refuse les notifications au service worker.
      use: { ...devices['Pixel 7'], viewport: { width: 412, height: 915 }, channel: 'chromium' },
    },
  ],
  webServer: [
    {
      command: './serve-backend.sh',
      url: `http://127.0.0.1:${API}/api/health`,
      timeout: 120_000,
      reuseExistingServer: process.env.E2E_REUSE === '1',
      env,
    },
    {
      command: `cd ../livekit_app && npx next build && npx next start -H 127.0.0.1 -p ${UI}`,
      url: `http://127.0.0.1:${UI}/`,
      timeout: 600_000,
      reuseExistingServer: process.env.E2E_REUSE === '1',
      env,
    },
  ],
});
