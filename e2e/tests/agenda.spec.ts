import { expect, test } from '@playwright/test';
import { addTodo, unique } from './aide';

test('l’agenda montre chaque fois d’une tâche répétée, et une ligne rouvre la liste', async ({ page }) => {
  await page.goto('/?view=todo');
  const title = unique('Sport agenda');
  await addTodo(page, `${title} tous les lundis 18h`);
  await page.getByRole('radio', { name: 'Agenda' }).click();
  // Quatorze jours : au moins deux lundis.
  const rows = page.getByRole('button', { name: new RegExp(title) });
  await expect(rows.first()).toBeVisible();
  expect(await rows.count()).toBeGreaterThanOrEqual(2);
  await expect(rows.first()).toContainText('18h00');
  await rows.first().click();
  await expect(page.getByRole('radio', { name: 'Liste' })).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByRole('checkbox', { name: title, exact: true })).toBeVisible();
});
