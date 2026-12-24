import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import EmbryoCopyNumber, { CopyNumberLimits } from '../EmbryoCopyNumber';
import { PgtAnalysisSection } from '../SignedPgtSection';
import type { SignedReport } from '../signedReportRecord';
import type { PgtAnalysisOut, PgtEmbryoCopyNumberOut } from '../../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../../lib/apiTypes';
import { TRISOMY_21, pgtAnalysis, pgtEmbryoCopyNumber, pgtSegmentCaller } from '../../../test/pgtAnalysis';

// Each embryo's gains and losses of more than 10 Mb (REQ-PGT-015) as the family page, the live report
// and the signed view show them. No text may read as "the chromosomes are normal".

type CopyNumber = PgtAnalysisOut['copy_number'];

const copyNumberOf = (...embryos: Partial<PgtEmbryoCopyNumberOut>[]): CopyNumber => ({
  longer_than: 10_000_000,
  embryos: embryos.map(pgtEmbryoCopyNumber),
});
const UNREAD: CopyNumber = {
  unavailable: "The embryos' copy-number calls could not be read.",
};

const retry = vi.fn();
const renderCell = (copyNumber: CopyNumber, metadata: Record<string, unknown> = {}) =>
  render(
    <MemoryRouter>
      <EmbryoCopyNumber
        family={{ family_id: 'F1', metadata } as unknown as ApiFamilyRecord}
        sample="E1"
        copyNumber={copyNumber}
      />
      <CopyNumberLimits copyNumber={copyNumber} onRetry={retry} />
    </MemoryRouter>,
  );

const BOUNDS =
  'as log2 ratio against the level expected: a gain above +0.35 (provisional), a third copy from about 55% of the cells on; a loss below −0.35 (provisional), one of two copies lost from about 43% of the cells on; both of at least 10 kb (provisional).';
const LIMITS = `Limits of QDNAseq, ${BOUNDS}`;

describe('an embryo’s gains and losses', () => {
  it('name each change by its ISCN code and its callers, one change where both call it', () => {
    renderCell(copyNumberOf({ changes: [TRISOMY_21] }));

    const change = screen.getByText('QDNAseq and WisecondorX').parentElement!;
    expect(change).toHaveTextContent('gain seq[GRCh38](21)x3 QDNAseq and WisecondorX');
    // Each caller's own code, place and ratio are in the tip.
    fireEvent.focus(change);
    expect(change).toHaveAccessibleDescription(
      'Gain: QDNAseq seq[GRCh38] (21)x3, chr21:5,010,000-46,710,000, 41.70 Mb, log2 ratio +0.58 (0 expected); WisecondorX seq[GRCh38] (21)x2~3, chr21:5,020,000-46,700,000, 41.68 Mb, log2 ratio +0.45 (0 expected)',
    );
    expect(screen.queryByText(/None of more than/)).not.toBeInTheDocument();
  });

  it('name a change without an ISCN code by its place', () => {
    const [call] = TRISOMY_21.calls;
    renderCell(
      copyNumberOf({
        changes: [
          {
            chr: 'X',
            change: 'loss',
            calls: [{ ...call, iscn: null, expected_log2: -1 }],
          },
        ],
      }),
    );

    const change = screen.getByText('QDNAseq').parentElement!;
    expect(change).toHaveTextContent('loss chrX:5,010,000-46,710,000 QDNAseq');
    fireEvent.focus(change);
    expect(change).toHaveAccessibleDescription(/^Loss: QDNAseq without an ISCN code, .*\(−1 expected\)$/);
  });

  it('say that none was called within the callers’ limits, never that the chromosomes are normal', () => {
    const { container } = renderCell(copyNumberOf({}));

    const none = screen.getByText('None of more than 10 Mb called');
    fireEvent.focus(none);
    expect(none).toHaveAccessibleDescription(LIMITS);
    expect(container).toHaveTextContent(
      `Copy number: gains and losses of more than 10 Mb. None called does not mean normal chromosomes: a mosaic change below the limits given here, one called in shorter pieces, triploidy and a balanced rearrangement are not listed. ${LIMITS} Judge each embryo’s tracks in its genome view.`,
    );
    expect(container).not.toHaveTextContent(/euploid/i);
  });

  it('tell an embryo without segments, a list that could not be read and a chromosome not read from none', () => {
    const { unmount } = renderCell(copyNumberOf({ callers: [] }));
    const noData = screen.getByText('No copy-number data');
    fireEvent.focus(noData);
    expect(noData).toHaveAccessibleDescription('No QDNAseq or WisecondorX segments of this embryo were imported.');
    expect(screen.queryByText(/None of more than/)).not.toBeInTheDocument();
    unmount();

    const failed = renderCell(UNREAD);
    expect(screen.getByText('Could not be read')).toBeInTheDocument();
    expect(screen.getByRole('note')).toHaveTextContent("⚠ The embryos' copy-number calls could not be read.");
    expect(screen.queryByText(/None/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledOnce();
    failed.unmount();

    renderCell(
      copyNumberOf({
        callers: [pgtSegmentCaller({ unread_chromosomes: ['13', '22'] })],
      }),
    );
    expect(screen.getByText('chr13 and chr22 not read by QDNAseq')).toBeInTheDocument();
  });

  it('link the number of the shorter calls to the embryo’s calls, and the embryo to its genome view', () => {
    const { unmount } = renderCell(copyNumberOf({ shorter_calls: 7 }));
    const calls = new URL(
      screen.getByRole('link', { name: /^7 shorter calls/ }).getAttribute('href')!,
      'http://coga',
    );
    expect(calls.pathname).toBe('/families/F1/structural-variants');
    expect(calls.searchParams.getAll('sample_filter')).toEqual(['E1:0/1|1/0|0|1|1|0|1/1|1|1:::']);
    expect(screen.getByRole('link', { name: /genome view of E1/ })).toHaveAttribute(
      'href',
      '/families/F1/genome?sample=E1',
    );
    unmount();

    // Of a family with several analyses with structural variants, the PGT's are opened.
    const record = (source: string) => ({
      sources: { structural_variants: [source] },
    });
    renderCell(copyNumberOf({ shorter_calls: 1 }), {
      analyses: ['pgt', 'long_read_wgs'],
      package_imports: {
        pgt: record('qdnaseq'),
        long_read_wgs: record('hificnv'),
      },
    });
    expect(screen.getByRole('link', { name: /^1 shorter call:/ }).getAttribute('href')).toContain('analysis=pgt');
    expect(screen.getByRole('link', { name: /genome view of E1/ }).getAttribute('href')).toContain('analysis=pgt');
  });

  it('give the stored bounds once for the callers alike, and by embryo where they differ', () => {
    const wisecondorx = pgtSegmentCaller({ source: 'wisecondorx' });
    const alike = renderCell(copyNumberOf({ callers: [pgtSegmentCaller(), wisecondorx] }, { sample: 'E2' }));
    expect(alike.container).toHaveTextContent(`Limits of QDNAseq and WisecondorX, ${BOUNDS}`);
    alike.unmount();

    const strict = pgtSegmentCaller({
      gain_log2: 0.7,
      gain_mosaic_percent: null,
      bound_profiles: { ...pgtSegmentCaller().bound_profiles, 'segment_calls.gain_log2': 'pgt' },
    });
    const { container } = renderCell(
      copyNumberOf({}, { sample: 'E2' }, { sample: 'E3', callers: [strict, wisecondorx] }),
    );
    expect(container).toHaveTextContent(`Limits of QDNAseq (E1 and E2) and WisecondorX (E3), ${BOUNDS}`);
    expect(container).toHaveTextContent(
      'Limits of QDNAseq (E3), as log2 ratio against the level expected: a gain above +0.7 (pgt), a third copy not even when every cell has it;',
    );
  });
});

describe('the gains and losses in the signed view', () => {
  const signedAnalysis: PgtAnalysisOut = pgtAnalysis([]);
  const renderSigned = (copyNumber: CopyNumber) =>
    render(
      <PgtAnalysisSection
        record={
          {
            pgtAnalysis: {
              state: 'recorded',
              value: { ...signedAnalysis, copy_number: copyNumber },
            },
            indicationsConfirmed: false,
          } as SignedReport
        }
        version={2}
        signedBy="lab-signer"
      />,
    );

  it('read as frozen, with the calls, the limits and what was not read', () => {
    renderSigned(
      copyNumberOf(
        { changes: [TRISOMY_21], shorter_calls: 2 },
        {
          sample: 'E2',
          callers: [pgtSegmentCaller({ karyotype: 'XY', unread_chromosomes: ['22'] })],
        },
        { sample: 'E3', callers: [] },
      ),
    );

    const section = screen
      .getByRole('heading', {
        name: 'Copy number: gains and losses of more than 10 Mb',
      })
      .closest('section')!;
    expect(section).toHaveTextContent('None called does not mean normal chromosomes');
    expect(section).toHaveTextContent(LIMITS);
    const [e1, e2, e3] = within(section).getAllByRole('listitem').slice(-3);
    expect(e1).toHaveTextContent(
      /^E1: Gain: QDNAseq seq\[GRCh38\] \(21\)x3, chr21:5,010,000-46,710,000, 41\.70 Mb, log2 ratio \+0\.58 \(0 expected\); WisecondorX .*\. 2 shorter calls\. Sex chromosomes read as XX by QDNAseq\.$/,
    );
    expect(e2).toHaveTextContent(
      'E2: None of more than 10 Mb called. chr22 not read by QDNAseq. Sex chromosomes read as XY by QDNAseq.',
    );
    expect(e3).toHaveTextContent(
      'E3: No copy-number data. No QDNAseq or WisecondorX segments of this embryo were imported.',
    );
  });

  it('say so when they could not be read at the sign-out, beside the embryos’ calls', () => {
    renderSigned(UNREAD);
    expect(screen.getByRole('note')).toHaveTextContent(
      "Not captured: The embryos' copy-number calls could not be read.",
    );
    expect(screen.getByRole('heading', { name: 'Combined (indications only)' })).toBeInTheDocument();
  });
});
