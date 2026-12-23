import { type Page } from '@playwright/test';

import { expect, test } from './fixtures';

import { GOLDEN_FAMILY, login } from './helpers';

/** Each acknowledge-with-reason dialog that can hold the sign-out, by its reason field. */
const ACKNOWLEDGEMENTS = {
  '#drift-ack-reason': 'e2e drift override — seeded review has no evidence snapshot',
  '#qc-ack-reason': 'e2e QC override — relatedness not assessable on seed data',
  '#unreviewed-ack-reason': 'e2e override — seeded repeat and Paraphase calls are not reviewed',
} as const;
/** The outcome of each sign-out: the report holds the seeded variant, so a finding fits it. */
const OUTCOME = 'input[name="analytical-outcome"] >> nth=0';
const FINDING = 'Reportable finding';
const INCONCLUSIVE = 'Inconclusive';
const OUTCOME_REASON = 'e2e outcome — asked again from the browser';
const AMENDMENT_REASON = '#amendment-reason';
const AMENDMENT = 'e2e amendment — signed again from the browser';

/**
 * The signed version the report names (0 if none yet): the one the live report compares
 * itself with, or the one the page renders from its record.
 */
async function currentVersion(page: Page): Promise<number> {
  const line = page.locator('.report-signout-line').first();
  if (!(await line.isVisible().catch(() => false))) return 0;
  const text = await line.innerText();
  const match = text.match(/version\s+(\d+)/i);
  return match ? Number.parseInt(match[1], 10) : 0;
}

/**
 * The reason field of whichever dialog comes next after a sign-out attempt (the first choice of
 * the one that asks the outcome), or null once the signed version has advanced past `before`.
 */
async function nextReasonField(page: Page, before: number): Promise<string | null> {
  const fields = [...Object.keys(ACKNOWLEDGEMENTS), OUTCOME, AMENDMENT_REASON];
  for (let attempt = 0; attempt < 80; attempt += 1) {
    for (const field of fields) {
      if (await page.locator(field).isVisible().catch(() => false)) return field;
    }
    if ((await currentVersion(page)) > before) return null;
    await page.waitForTimeout(250);
  }
  return null;
}

/** Chooses the outcome, with a reason where the dialog asks one; nothing is chosen beforehand. */
async function chooseOutcome(page: Page, outcome: string): Promise<void> {
  await expect(page.getByRole('radio', { checked: true })).toHaveCount(0);
  await page.getByRole('radio', { name: outcome, exact: true }).check();
  if (outcome === INCONCLUSIVE) await page.locator('#outcome-reason').fill(OUTCOME_REASON);
}

/** Signs the report out from the live report with `outcome`, answering each dialog that appears;
 * the version signed. */
async function signOut(page: Page, outcome: string): Promise<number> {
  // A case is signed out from the live report; a signed case opens on its signed version.
  await page.goto(`/families/${GOLDEN_FAMILY}/report?view=live`);
  // The seed tagged a variant for reporting, so the report is non-empty...
  await expect(page.getByText(/No variants are currently tagged for reporting/i)).toHaveCount(0);
  const signOutButton = page.getByRole('button', { name: /sign out report|amend sign-out/i });
  // ...and sign-out is offered once the page knows whether the case is signed.
  await expect(signOutButton).toBeEnabled({ timeout: 20_000 });

  const before = await currentVersion(page);
  await signOutButton.click();

  // Evidence drift comes first, then the sample-integrity gate — the seeded trio's sparse
  // genotypes leave an asserted relationship unverifiable — then the gate of unfinished reviews,
  // for the abnormal repeat and Paraphase calls nobody reviewed (REQ-TRACE-016), then what the
  // analysis concludes (REQ-TRACE-031), and last, for an analysis with a signed version, why it is
  // signed out again (REQ-TRACE-028). All but the outcome may be absent on a different seed, so
  // each is handled only when it appears.
  for (;;) {
    const field = await nextReasonField(page, before);
    if (field === null) break;
    if (field === '#unreviewed-ack-reason') {
      await expect(page.getByRole('list', { name: 'Unfinished reviews' })).toBeVisible();
    }
    if (field === AMENDMENT_REASON) await page.getByRole('radio', { name: /^Other/ }).check();
    if (field === OUTCOME) {
      await chooseOutcome(page, outcome);
    } else {
      await page
        .locator(field)
        .fill(field === AMENDMENT_REASON ? AMENDMENT : ACKNOWLEDGEMENTS[field as keyof typeof ACKNOWLEDGEMENTS]);
    }
    const goOn = page.getByRole('button', { name: /sign out anyway|sign out with this outcome|sign out the new version/i });
    await expect(goOn).toBeEnabled();
    await goOn.click();
    // The next step is read once this dialog has closed: read while it still shows, it would
    // be taken for the step again, and the dialog after it would never be answered.
    await expect(page.locator(field)).toBeHidden({ timeout: 20_000 });
  }

  // The page then shows the version just signed, rendered from its record.
  await expect(page.getByText(/^Signed version \d+ — signed out by/)).toBeVisible({ timeout: 20_000 });
  await expect.poll(() => currentVersion(page), { timeout: 20_000 }).toBeGreaterThan(before);
  return currentVersion(page);
}

test('signs out the family report from the browser, and signs it out again with a reason', async ({ page }) => {
  await login(page);
  const signed = await signOut(page, FINDING);
  // The signed version opens with the outcome the signer chose.
  await expect(page.locator('.report-signout-outcome')).toHaveText(`Analytical outcome ${FINDING}`);
  // Straight after signing, through the real JSONB round-trip, the family's data still matches it.
  await expect(page.getByText(/The family’s current data still matches this signed version/)).toBeVisible({
    timeout: 20_000,
  });
  // What it shows comes from the record, which holds no variant description.
  await expect(page.getByRole('heading', { name: 'Not in the signed record' })).toBeVisible();

  // Signed again, the new version says what it amends and why, and compares the two records.
  expect(await signOut(page, INCONCLUSIVE)).toBe(signed + 1);
  await expect(page.locator('.report-signout-amendment')).toContainText(`signed version ${signed}`);
  await expect(page.locator('.report-signout-amendment')).toContainText(AMENDMENT);
  const changes = page.getByRole('region', { name: 'Changes since an earlier version' });
  await expect(changes).toContainText(`What changed since signed version ${signed}`);
  await expect(changes).toContainText(`Outcome: ${FINDING} → ${INCONCLUSIVE} — ${OUTCOME_REASON}`);
  await expect(changes).toContainText('The reported findings and their reviews are the same in both versions.');
  await expect(changes).toContainText('Nothing else of the report’s content differs.');
});
