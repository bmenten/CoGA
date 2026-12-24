import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import EmbryoResultsCard from '../EmbryoResultsCard';
import { PgtAnalysisSection } from '../SignedPgtSection';
import type { SignedReport } from '../signedReportRecord';
import type { PgtAnalysisOut, PgtEmbryoConclusionOut, ServedPgtAnalysisOut } from '../../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../../lib/apiTypes';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { indicationsAt } from '../../../test/familyIndication';
import { familyMember } from '../../../test/familyMember';
import { pgtAnalysis, pgtConclusion, pgtConclusionChoices, pgtEmbryo } from '../../../test/pgtAnalysis';
import { SIGNED_PGT_ANALYSIS } from '../../../test/signedAnalysisFixture';

// The analyst's conclusion per embryo (REQ-PGT-017) as the family page, the live report and the signed view
// show it, and the dialog that makes one. Which conclusion may follow which call is the server's table
// (test_pgt_conclusion_rules.py); the dialog shows what it is served. Synthetic.

const apiMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const FAMILY = {
  family_id: 'F1',
  members: ['E1', 'E2'].map((sample_id) => familyMember({ sample_id, role: 'embryo', affected: false, sex: 'female' })),
  indications: indicationsAt({ chr: '7', start: 1_000, end: 2_000, label: 'GENE1', query: 'GENE1' }, 'AD'),
  metadata: {},
} as unknown as ApiFamilyRecord;

/** E1 with `conclusion`, read as `reading`; E2 with none. */
const served = (conclusion: PgtEmbryoConclusionOut | null, reading = 'reading-1'): ServedPgtAnalysisOut => {
  const analysis = pgtAnalysis([pgtEmbryo({ sample: 'E1' }), pgtEmbryo({ sample: 'E2' })]);
  const [e1, e2] = analysis.combined;
  return {
    ...analysis,
    combined: [{ ...e1, conclusion }, e2],
    conclusion_choices: [pgtConclusionChoices({ reading }), pgtConclusionChoices({ sample: 'E2' })],
  };
};

const renderCard = (readOnly = false) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>
        <EmbryoResultsCard family={FAMILY} readOnly={readOnly} />
      </MemoryRouter>
    </QueryClientProvider>,
  );

const row = async (sample: string) => (await screen.findByRole('rowheader', { name: sample })).closest('tr')!;
const resultSelect = () => screen.getByRole<HTMLSelectElement>('combobox', { name: 'E1: genetic result at GENE1' });
const chromosomesSelect = () => screen.getByRole<HTMLSelectElement>('combobox', { name: 'E1: chromosomes' });
const saveButton = () => screen.getByRole('button', { name: 'Save conclusion' });
const choose = (select: HTMLSelectElement, value: string) => fireEvent.change(select, { target: { value } });
const options = (select: HTMLSelectElement) => within(select).getAllByRole('option').map(({ textContent }) => textContent);

const renderSigned = (analysis: PgtAnalysisOut) =>
  render(
    <PgtAnalysisSection
      record={{ pgtAnalysis: { state: 'recorded', value: analysis }, indicationsConfirmed: true } as SignedReport}
      version={2}
      signedBy="lab-signer"
    />,
  );
const signedRows = () =>
  within(screen.getByRole('table', { name: 'Conclusion per embryo' }))
    .getAllByRole('row')
    .map(({ textContent }) => textContent);

describe('an embryo’s conclusion', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
    apiMock.put.mockReset();
  });

  it('stands in the embryo results beside the calls, with its note, by whom, and what “No abnormality seen” does not say', async () => {
    apiMock.get.mockResolvedValue({
      data: served(
        pgtConclusion({
          results: [{ position: 1, label: 'GENE1', call: 'unaffected_non_carrier', one_side: null, result: 'inconclusive' }],
          note: 'Too few markers.',
        }),
      ),
    });
    renderCard(true);

    const concluded = await row('E1');
    expect(concluded).toHaveTextContent(
      'Inconclusive (CoGA: Unaffected)Chromosomes: No abnormality seen“Too few markers.”lab-analyst, 2026-10-02 09:30 UTC',
    );
    // CoGA's own call is still what it was.
    expect(within(concluded).getAllByText('Unaffected')[0]).toHaveClass('segregation-badge');
    expect((await row('E2')).lastElementChild).toHaveTextContent('none');
    expect(screen.getByText(/a biopsy is not the whole embryo/)).toHaveTextContent(
      '“No abnormality seen”: the analyst saw no gain or loss of more than 10 Mb on the embryo’s tracks. It does not mean normal chromosomes, and a biopsy is not the whole embryo.',
    );
    // The live report is read only.
    expect(screen.queryByRole('button', { name: /[Cc]onclu/ })).not.toBeInTheDocument();
  });

  it('made of an earlier result is not shown as standing, and is concluded anew with nothing chosen', async () => {
    apiMock.get.mockResolvedValue({ data: served(pgtConclusion({ current: false })) });
    renderCard();

    const stale = within(await row('E1')).getByText('⚠ made of an earlier result');
    fireEvent.focus(stale);
    expect(stale).toHaveAccessibleDescription(
      'CoGA’s results of this embryo changed since it was concluded: Unaffected (CoGA then: Unaffected); chromosomes: No abnormality seen. (lab-analyst, 2026-10-02 09:30 UTC)',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Conclude E1' }));
    expect(within(screen.getByRole('dialog')).getByRole('note')).toHaveTextContent(/changed since it was concluded/);
    expect(resultSelect()).toHaveValue('');
    expect(chromosomesSelect()).toHaveValue('');
  });

  it('is made of the served choices alone, none chosen beforehand, and asks a note where the server does', async () => {
    apiMock.get.mockResolvedValue({ data: served(null) });
    const saved = pgtConclusion({ chromosomes: 'abnormal', note: 'Trisomy 21.' });
    apiMock.put.mockResolvedValue({ data: served(saved) });
    renderCard();
    await row('E1');
    fireEvent.click(screen.getByRole('button', { name: 'Conclude E1' }));

    expect(resultSelect()).toHaveFocus();
    expect(options(resultSelect())).toEqual([
      'Choose…',
      'Unaffected',
      'Inconclusive (results, but no diagnosis)',
    ]);
    expect(options(chromosomesSelect())).toEqual(['Choose…', 'No abnormality seen', 'Abnormal', 'Not part of this request']);
    expect(resultSelect()).toHaveValue('');
    expect(chromosomesSelect()).toHaveValue('');
    expect(screen.getByRole('dialog')).toHaveTextContent(
      'A conclusion stands beside CoGA’s calls and never changes them. The signed record holds both.',
    );
    expect(saveButton()).toBeDisabled();

    choose(resultSelect(), 'unaffected_non_carrier');
    expect(saveButton()).toBeDisabled();
    choose(chromosomesSelect(), 'no_abnormality_seen');
    expect(saveButton()).toBeEnabled();
    // The limits of this embryo's calls stand beside the choice.
    expect(screen.getByRole('dialog')).toHaveTextContent(/a biopsy is not the whole embryo\. Limits of QDNAseq, as log2 ratio/);
    expect(screen.getByRole('dialog')).not.toHaveTextContent(/no copy-number calls of/);

    choose(chromosomesSelect(), 'abnormal');
    expect(screen.getByText('Needed: what you saw of the chromosomes, such as “trisomy 21”.')).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
    fireEvent.change(screen.getByRole('textbox', { name: 'Note' }), { target: { value: ' Trisomy 21. ' } });
    fireEvent.click(saveButton());

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(apiMock.put).toHaveBeenCalledExactlyOnceWith('/families/F1/pgt-analysis/conclusion', {
      sample: 'E1',
      conclusion: {
        results: [{ position: 1, result: 'unaffected_non_carrier' }],
        chromosomes: 'abnormal',
        note: 'Trisomy 21.',
      },
      reading: 'reading-1',
      expected_updated_at: null,
    });
    // The answer takes the place of the analysis: no second read of the calls.
    expect(await row('E1')).toHaveTextContent('Chromosomes: Abnormal“Trisomy 21.”');
    expect(apiMock.get).toHaveBeenCalledTimes(1);
  });

  it('is changed from what stands, or removed, against the version it was opened with', async () => {
    const standing = pgtConclusion({ chromosomes: 'not_requested' });
    apiMock.get.mockResolvedValue({ data: served(standing) });
    apiMock.put.mockResolvedValue({ data: served(null) });
    renderCard();
    await row('E1');
    fireEvent.click(screen.getByRole('button', { name: 'Change the conclusion of E1' }));

    expect(resultSelect()).toHaveValue('unaffected_non_carrier');
    expect(chromosomesSelect()).toHaveValue('not_requested');
    choose(resultSelect(), 'inconclusive');
    expect(screen.getByText('Needed: why this result, where CoGA called another or none.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove the conclusion' }));

    await waitFor(() =>
      expect(apiMock.put).toHaveBeenCalledExactlyOnceWith('/families/F1/pgt-analysis/conclusion', {
        sample: 'E1',
        conclusion: null,
        reading: 'reading-1',
        expected_updated_at: standing.updated_at,
      }),
    );
    expect((await row('E1')).lastElementChild).toHaveTextContent('none');
  });

  it('refused because CoGA reads the embryo otherwise by now starts again from the new reading', async () => {
    apiMock.get
      .mockResolvedValueOnce({ data: served(null) })
      .mockResolvedValue({ data: served(null, 'reading-2') });
    const detail = { code: 'review_conflict', message: 'The embryo changed since it was opened.', current: null };
    apiMock.put.mockRejectedValue({ response: { status: 409, data: { detail } } });
    renderCard();
    await row('E1');
    fireEvent.click(screen.getByRole('button', { name: 'Conclude E1' }));
    choose(resultSelect(), 'unaffected_non_carrier');
    choose(chromosomesSelect(), 'not_requested');
    fireEvent.click(saveButton());

    expect(await screen.findByRole('alert')).toHaveTextContent('The embryo changed since it was opened.');
    await waitFor(() => expect(resultSelect()).toHaveValue(''));
    expect(chromosomesSelect()).toHaveValue('');
    expect(saveButton()).toBeDisabled();
  });

  it('opens the signed embryo results: a row per embryo with who concluded and who signed, the calls after it', () => {
    const { container } = renderSigned(SIGNED_PGT_ANALYSIS);

    expect(container).toHaveTextContent(
      'What the analyst concluded of each embryo. A conclusion stands beside CoGA’s calls and never changes them. The signed record holds both. Version 2 was signed out by lab-signer.',
    );
    const table = screen.getByRole('table', { name: 'Conclusion per embryo' });
    expect(signedRows()).toEqual([
      'EmbryoGenetic resultChromosomesNoteConcluded by',
      'E1GENE1: Affected / at riskAbnormalTrisomy 21.lab-analyst, 2026-10-02 09:30 UTC',
      'E2No conclusion was recorded for this embryo.',
      'E3GENE1: UnaffectedNo abnormality seenlab-signer, 2026-10-02 09:30 UTC, who also signed',
    ]);
    const calls = screen.getByRole('heading', { name: /Indication/ });
    expect(table.compareDocumentPosition(calls) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  // Signed past the gate: CoGA called E1 unaffected when it was concluded, and calls it at risk in this record.
  it('made of an earlier result does not stand in the signed table, which names CoGA’s call beside it', () => {
    const [e1, ...others] = SIGNED_PGT_ANALYSIS.combined;
    renderSigned({
      ...SIGNED_PGT_ANALYSIS,
      combined: [{ ...e1, conclusion: pgtConclusion({ current: false, updated_by: 'lab-signer' }) }, ...others],
    });
    expect(signedRows()[1]).toBe(
      'E1⚠ Made of an earlier result than this record holds, so it does not stand. CoGA’s combined call in this record: Affected / at risk (GENE1). Concluded earlier: Unaffected (CoGA then: Unaffected); chromosomes: No abnormality seen. (lab-signer, 2026-10-02 09:30 UTC), who also signed',
    );
  });

  it.each([
    [
      'names the embryos CoGA had no calls of beside the limits of the others',
      SIGNED_PGT_ANALYSIS.copy_number,
      /not the whole embryo\. Limits of QDNAseq, as log2 ratio .* CoGA had no copy-number calls of E3\.$/,
    ],
    [
      'says that the calls could not be read',
      { unavailable: 'The embryos’ copy-number calls could not be read.' },
      /not the whole embryo\. The embryos’ copy-number calls could not be read\.$/,
    ],
  ])('“No abnormality seen” in the signed view %s', (_what, copy_number, limits) => {
    renderSigned({
      ...SIGNED_PGT_ANALYSIS,
      combined: SIGNED_PGT_ANALYSIS.combined.map((embryo) => ({ ...embryo, conclusion: pgtConclusion() })),
      copy_number,
    });
    expect(screen.getByText(/a biopsy is not the whole embryo/)).toHaveTextContent(limits);
  });
});
