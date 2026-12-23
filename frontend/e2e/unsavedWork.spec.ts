import { type Page } from '@playwright/test';

import { expect, test } from './fixtures';
import { E2E_EMAIL, E2E_PASSWORD, GOLDEN_FAMILY, login } from './helpers';

/**
 * A half-written review in a real browser: Back and a reload ask before they lose it, and a
 * session that ends meanwhile keeps it, to be saved once the same account is signed in again in
 * another tab.
 */
const openReview = async (page: Page, note: string) => {
  await login(page);
  await page.goto(`/families/${GOLDEN_FAMILY}`);
  await page.locator(`a[href^="/families/${GOLDEN_FAMILY}/repeat-expansions"]`).first().click();
  const card = page.locator('.family-repeat-list article').first();
  await card.getByRole('button', { name: 'Tags & notes' }).click({ timeout: 20_000 });
  const dialog = page.getByRole('dialog');
  await dialog.getByPlaceholder('Note or rationale').fill(note);
  return { card, dialog, noteField: dialog.getByPlaceholder('Note or rationale') };
};

test('asks before a half-written review is left by Back or a reload', async ({ page }) => {
  const { noteField } = await openReview(page, 'half a note');
  const asked: string[] = [];
  let leave = false;
  page.on('dialog', async (dialog) => {
    asked.push(dialog.type());
    await (leave ? dialog.accept() : dialog.dismiss());
  });

  // The user stays: the page and the note are still there.
  await page.evaluate(() => window.history.back());
  await expect.poll(() => asked).toEqual(['confirm']);
  await page.evaluate(() => window.location.reload());
  await expect.poll(() => asked).toEqual(['confirm', 'beforeunload']);
  await expect(page).toHaveURL(/repeat-expansions/);
  await expect(noteField).toHaveValue('half a note');

  // The user gives it up.
  leave = true;
  await page.evaluate(() => window.history.back());
  await expect(page).not.toHaveURL(/repeat-expansions/);
  expect(asked).toEqual(['confirm', 'beforeunload', 'confirm']);
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('keeps a half-written review when the session ends, and saves it after a new sign-in', async ({ page, context }) => {
  const { card, dialog } = await openReview(page, 'e2e written over an ended session');
  // The session the API no longer takes.
  await page.evaluate(() => window.localStorage.setItem('token', 'ended'));
  await dialog.getByRole('button', { name: 'Save review' }).click();

  const ended = page.getByRole('dialog', { name: 'Your session has ended' });
  await expect(ended).toBeVisible({ timeout: 20_000 });
  const [signIn] = await Promise.all([
    context.waitForEvent('page'),
    ended.getByRole('link', { name: 'Sign in in a new tab' }).click(),
  ]);
  await signIn.locator('input[type="email"]').fill(E2E_EMAIL);
  await signIn.locator('input[type="password"]').fill(E2E_PASSWORD);
  await signIn.getByRole('button', { name: /login|signing in/i }).click();
  await signIn.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 20_000 });

  const signedIn = page.getByRole('dialog', { name: 'You are signed in again' });
  await signedIn.getByRole('button', { name: 'Back to my changes' }).click();
  await dialog.getByRole('button', { name: 'Save review' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0, { timeout: 20_000 });
  await expect(card.getByText('e2e written over an ended session')).toBeVisible();
});
