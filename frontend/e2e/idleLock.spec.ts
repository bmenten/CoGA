import { expect, test } from './fixtures';
import { GOLDEN_FAMILY, login, openReview, submitLogin } from './helpers';

/**
 * The idle lock (REQ-SEC-009) in a real browser: after an hour without use the session is over in
 * every tab, a half-written review stays behind a cover that shows nothing of it, and only a new
 * sign-in brings it back. The computer sleeps by the page's own clock, which skips the hour.
 */
const SIGN_IN_AGAIN = /CoGA locked after 60 minutes without use/;

test('locks a page left open for an hour, and returns to it after a new sign-in', async ({ page }) => {
  await page.clock.install();
  await login(page);
  await page.goto(`/families/${GOLDEN_FAMILY}`);
  await expect(page.getByText(GOLDEN_FAMILY).first()).toBeVisible();

  await page.clock.fastForward('59:30');
  await expect(page.getByText(/CoGA locks in less than a minute/)).toBeVisible();
  await page.keyboard.press('Shift');
  await expect(page.getByText(/CoGA locks in less than a minute/)).toHaveCount(0);

  await page.clock.fastForward('01:00:00');
  await page.waitForURL(/\/login\?next=/);
  await expect(page.getByText(GOLDEN_FAMILY)).toHaveCount(0);
  await expect(page.getByText(SIGN_IN_AGAIN)).toBeVisible();
  await submitLogin(page);
  await page.waitForURL((url) => url.pathname === `/families/${GOLDEN_FAMILY}`);
});

test('asks to sign in when a tab is opened again after an hour', async ({ page, context }) => {
  await login(page);
  await page.close();

  const reopened = await context.newPage();
  await reopened.clock.install({ time: Date.now() + 61 * 60_000 });
  await reopened.goto(`/families/${GOLDEN_FAMILY}`);

  await reopened.waitForURL(/\/login\?next=/);
  await expect(reopened.getByText(SIGN_IN_AGAIN)).toBeVisible();
});

test('covers a half-written review, and saves it once the same user signed in again', async ({ page, context }) => {
  const { card, noteField } = await openReview(page, 'e2e written before the lock');

  // An hour ago by the clock of every tab.
  await page.evaluate(() => window.localStorage.setItem('last_use', String(Date.now() - 60 * 60_000)));

  const locked = page.getByRole('dialog', { name: 'CoGA is locked' });
  await expect(locked).toBeVisible();
  await expect(noteField).toBeHidden();
  await expect(card).toBeHidden();
  await expect(page).toHaveTitle('CoGA is locked');
  await page.keyboard.press('Escape');
  await expect(locked).toBeVisible();

  const [signIn] = await Promise.all([
    context.waitForEvent('page'),
    locked.getByRole('link', { name: 'Sign in in a new tab' }).click(),
  ]);
  await expect(signIn.getByText(SIGN_IN_AGAIN)).toBeVisible();
  await submitLogin(signIn);

  await page
    .getByRole('dialog', { name: 'You are signed in again' })
    .getByRole('button', { name: 'Back to my changes' })
    .click();
  await expect(noteField).toHaveValue('e2e written before the lock');
  await page.getByRole('button', { name: 'Save review' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0, { timeout: 20_000 });
  await expect(card.getByText('e2e written before the lock')).toBeVisible();
});
