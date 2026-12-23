import { type FullConfig, chromium } from '@playwright/test';
import { mkdirSync } from 'node:fs';

// Appairage une seule fois (le backend en limite le nombre sans code) : le cookie de l'appareil est gardé dans
// .auth/state.json et resservi à chaque test.
export default async function globalSetup(config: FullConfig) {
  const { baseURL } = config.projects[0].use;
  mkdirSync('.auth', { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ locale: 'fr-FR', timezoneId: 'Europe/Paris' });
  await page.goto(`${baseURL}/?view=todo`);
  await page.getByRole('textbox', { name: 'Nouvelle tâche' }).waitFor({ timeout: 60_000 });
  await page.context().storageState({ path: process.env.E2E_AUTH ?? '.auth/state.json' });
  await browser.close();
}
