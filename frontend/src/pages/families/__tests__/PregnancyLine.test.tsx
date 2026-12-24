// The line on top of a NIPT's page and report: whether its pregnancy lies within the validated
// population, from the facts the package stated or an analyst corrected here. Only shown: nothing
// is asked. All values are synthetic.
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PregnancyOut } from '../../../lib/apiSchema.generated';
import { CIRCUMSTANCE_LABELS } from '../../../lib/pregnancyFacts';
import { APP_QUERY_STALE_TIME_MS } from '../../../lib/queryClient';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { NOT_STATED, aPregnancy } from '../../../test/pregnancy';
import PregnancyLine from '../PregnancyLine';
import { analysisPregnancyKey } from '../useAnalysisPregnancy';

const apiMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const ANALYSIS = 'monogenic_nipt:ZW1';
const failed = (status: number, detail: string) => Object.assign(new Error('failed'), { response: { status, data: { detail } } });

const renderLine = (analysis: string | null = ANALYSIS, readOnly = false, client = createTestQueryClient()) =>
  render(
    <QueryClientProvider client={client}>
      <PregnancyLine familyId="F1" analysis={analysis} readOnly={readOnly} />
    </QueryClientProvider>,
  );

/** The line as the page shows it, from what the server says of the pregnancy. */
const shown = async (pregnancy: Partial<PregnancyOut> = {}, readOnly = false) => {
  apiMock.get.mockResolvedValue({ data: aPregnancy(ANALYSIS, pregnancy) });
  renderLine(ANALYSIS, readOnly);
  return screen.findByRole('note');
};

const openDialog = async (pregnancy: Partial<PregnancyOut> = {}) => {
  await shown(pregnancy);
  fireEvent.click(screen.getByRole('button', { name: 'Correct the facts' }));
  return screen.getByRole('dialog', { name: 'Monogenic NIPT of pregnancy ZW1' });
};

const typeAge = (dialog: HTMLElement, age: string) =>
  fireEvent.change(within(dialog).getByRole('textbox', { name: /Gestational age/ }), { target: { value: age } });
const tick = (dialog: HTMLElement, name: string) => fireEvent.click(within(dialog).getByRole('checkbox', { name }));
const save = (dialog: HTMLElement) => fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));

beforeEach(() => {
  apiMock.get.mockReset();
  apiMock.put.mockReset();
});

describe('the line of a NIPT’s pregnancy', () => {
  it('reads the analysis’s own facts, and is plain when the pregnancy is within the validated population', async () => {
    const line = await shown();
    expect(apiMock.get).toHaveBeenCalledWith('/families/F1/pregnancy?analysis=monogenic_nipt%3AZW1');
    expect(line).toHaveTextContent(
      'Pregnancy ZW1. Within the validated population: 13 weeks + 2 days at sampling; 1 fetus; no special circumstances known.',
    );
    expect(line).not.toHaveClass('status-note--warning');
  });

  it.each(['outside', 'unknown'] as const)('is a warning when the pregnancy is %s', async (population) => {
    expect(await shown({ ...NOT_STATED, population })).toHaveClass('status-note--warning');
  });

  it('says that it could not be loaded, never that the pregnancy is within the population', async () => {
    apiMock.get.mockRejectedValue(failed(500, 'Internal error'));
    renderLine();
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not load what is stated of pregnancy ZW1 — this is not an empty result. Internal error It is not known whether it lies within the validated population.',
    );
  });

  it('reads the facts again when another page opens, whatever an earlier page read', async () => {
    // As the app reads: what was read a moment ago is not read again.
    const client = createTestQueryClient({ defaultOptions: { queries: { staleTime: APP_QUERY_STALE_TIME_MS } } });
    client.setQueryData(analysisPregnancyKey('F1', ANALYSIS), aPregnancy(ANALYSIS));
    apiMock.get.mockResolvedValue({ data: aPregnancy(ANALYSIS, { population: 'outside', statement: 'Corrected since.' }) });
    renderLine(ANALYSIS, false, client);
    await waitFor(() => expect(screen.getByRole('note')).toHaveTextContent('Corrected since.'));
  });

  it('says and requests nothing for an analysis of no pregnancy', () => {
    const { container } = renderLine('short_read_wgs');
    expect(container).toBeEmptyDOMElement();
    expect(apiMock.get).not.toHaveBeenCalled();
  });

  it('offers a reader no correction', async () => {
    await shown({}, true);
    expect(screen.queryByRole('button', { name: 'Correct the facts' })).not.toBeInTheDocument();
  });
});

describe('the correction of a pregnancy’s facts', () => {
  it('saves both facts with those it was made from, and shows what they mean now', async () => {
    const dialog = await openDialog(NOT_STATED);
    const saved = aPregnancy(ANALYSIS, {
      facts: { gestational_age: '11+3', circumstances: ['vanishing_twin', 'egg_donation'] },
      population: 'outside',
      statement: 'Outside the validated population: 11 weeks + 3 days at sampling (validated: more than 12 weeks).',
    });
    apiMock.put.mockResolvedValue({ data: saved });
    typeAge(dialog, '11+3');
    // Whatever the order they are ticked in, they are saved in the list's.
    tick(dialog, CIRCUMSTANCE_LABELS.egg_donation);
    tick(dialog, CIRCUMSTANCE_LABELS.vanishing_twin);
    save(dialog);

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(apiMock.put).toHaveBeenCalledWith('/families/F1/pregnancy', {
      analysis: ANALYSIS,
      facts: saved.facts,
      replaces: NOT_STATED.facts,
    });
    expect(screen.getByRole('note')).toHaveTextContent('Pregnancy ZW1. Outside the validated population: 11 weeks + 3 days');
  });

  it('keeps "none known" apart from circumstances not stated', async () => {
    const dialog = await openDialog(NOT_STATED);
    const none = within(dialog).getByRole('checkbox', { name: 'None known' });
    expect(none).not.toBeChecked();
    tick(dialog, 'None known');
    expect(none).toBeChecked();
    // A circumstance takes the place of "none known"; the last one unticked is not stated again.
    tick(dialog, CIRCUMSTANCE_LABELS.maternal_malignancy);
    expect(none).not.toBeChecked();
    tick(dialog, CIRCUMSTANCE_LABELS.maternal_malignancy);
    expect(none).not.toBeChecked();
    // Back to what it was: nothing to save.
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it.each(['12', '12+7', '12 weeks'])('does not take "%s" for a gestational age', async (age) => {
    const dialog = await openDialog();
    typeAge(dialog, age);
    expect(within(dialog).getByText('Write weeks and days as 12+3; the days run from 0 to 6.')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('shows a colleague’s change behind the dialog when the save is refused, and overwrites nothing on a second save', async () => {
    const dialog = await openDialog();
    apiMock.put.mockRejectedValue(failed(409, 'The facts of this pregnancy were changed after you opened them.'));
    apiMock.get.mockResolvedValue({
      data: aPregnancy(ANALYSIS, { facts: { gestational_age: '14+0', circumstances: [] }, statement: 'Changed by a colleague.' }),
    });
    typeAge(dialog, '15+0');
    save(dialog);

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('were changed after you opened them');
    await waitFor(() => expect(screen.getByTestId('pregnancy-statement')).toHaveTextContent('Changed by a colleague.'));
    save(dialog);
    await waitFor(() => expect(apiMock.put).toHaveBeenCalledTimes(2));
    // Still made from the facts the dialog opened with: the server refuses it again.
    expect(apiMock.put.mock.calls[1][1].replaces).toEqual({ gestational_age: '13+2', circumstances: [] });
  });
});
