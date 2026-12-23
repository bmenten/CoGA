import { type Page } from '@playwright/test';

export const E2E_EMAIL = process.env.E2E_USER_EMAIL || 'e2e.playwright@example.com';
export const E2E_PASSWORD = process.env.E2E_USER_PASSWORD || 'e2e-playwright-pw';
export const GOLDEN_FAMILY = 'FAM_TRIO';

/** Sign in with the login form the page shows, and wait until we've left /login. */
export async function submitLogin(page: Page): Promise<void> {
  await page.locator('input[type="email"]').fill(E2E_EMAIL);
  await page.locator('input[type="password"]').fill(E2E_PASSWORD);
  await page.getByRole('button', { name: /login|signing in/i }).click();
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 20_000 });
}

/** Log in via the real login form. */
export async function login(page: Page): Promise<void> {
  await page.goto('/login');
  await submitLogin(page);
}

/** Log in, open the review of the golden family's first repeat locus and type `note` in it. */
export async function openReview(page: Page, note: string) {
  await login(page);
  await page.goto(`/families/${GOLDEN_FAMILY}`);
  await page.locator(`a[href^="/families/${GOLDEN_FAMILY}/repeat-expansions"]`).first().click();
  const card = page.locator('.family-repeat-list article').first();
  await card.getByRole('button', { name: 'Tags & notes' }).click({ timeout: 20_000 });
  const dialog = page.getByRole('dialog');
  const noteField = page.getByPlaceholder('Note or rationale');
  await noteField.fill(note);
  return { card, dialog, noteField };
}
