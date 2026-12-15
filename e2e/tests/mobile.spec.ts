import { expect, test } from '@playwright/test';
import { addTodo, unique } from './aide';

// Téléphone (412 × 915) : rien ne déborde en largeur, la barre d'onglets mène aux vues, une tâche s'ajoute.
for (const view of ['today', 'todo', 'notes', 'chat']) {
  test(`aucun débordement horizontal (${view})`, async ({ page }) => {
    await page.goto(`/?view=${view}`);
    await page.waitForLoadState('networkidle');
    const width = await page.evaluate(() => document.documentElement.scrollWidth);
    expect(width).toBeLessThanOrEqual(412);
  });
}

test('ajouter une tâche au téléphone', async ({ page }) => {
  await page.goto('/?view=todo');
  const title = unique('Au téléphone');
  await addTodo(page, title);
  await expect(page.getByRole('checkbox', { name: title, exact: true })).toBeVisible();
});
