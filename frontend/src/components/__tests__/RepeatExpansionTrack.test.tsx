import { fireEvent, render, screen } from '@testing-library/react';
import { vi } from 'vitest';

const { useQueryMock } = vi.hoisted(() => ({
  useQueryMock: vi.fn(),
}));

vi.mock('@tanstack/react-query', () => ({
  useQuery: useQueryMock,
  keepPreviousData: (previous: unknown) => previous,
}));

import RepeatExpansionTrack from '../visualizations/RepeatExpansionTrack';

describe('RepeatExpansionTrack', () => {
  beforeEach(() => {
    useQueryMock.mockReset();
  });

  it('renders chromosome-wide loci in chromosome view mode', () => {
    useQueryMock.mockReturnValue({
      data: {
        items: [
          {
            sample: 'S1',
            locus_id: 'locus-a',
            gene: 'GENE1',
            display_name: 'Locus A',
            disease: 'Disease A',
            chr: '1',
            start: 100,
            end: 110,
            status: 'normal',
            allele_repeat_counts: [20],
            allele_bp_lengths: [60],
          },
          {
            sample: 'S1',
            locus_id: 'locus-b',
            gene: 'GENE2',
            display_name: 'Locus B',
            disease: 'Disease B',
            chr: '1',
            start: 700,
            end: 710,
            status: 'pathogenic',
            allele_repeat_counts: [120],
            allele_bp_lengths: [360],
          },
        ],
      },
      isLoading: false,
    });

    const { container } = render(
      <RepeatExpansionTrack
        familyId="F1"
        sampleId="S1"
        chrom="1"
        regionStart={0}
        regionEnd={200}
        width={100}
        height={20}
        chromosomeSize={1000}
      />,
    );

    const locusA = container.querySelector('[data-repeat-locus-id="locus-a"]');
    const locusB = container.querySelector('[data-repeat-locus-id="locus-b"]');

    expect(locusA).not.toBeNull();
    expect(locusB).not.toBeNull();
    expect(Number(locusA?.getAttribute('x'))).toBeLessThan(Number(locusB?.getAttribute('x')));
  });

  it('renders region message when no loci overlap the visible region', () => {
    useQueryMock.mockReturnValue({
      data: {
        items: [
          {
            sample: 'S1',
            locus_id: 'locus-a',
            gene: 'GENE1',
            display_name: 'Locus A',
            disease: 'Disease A',
            chr: '1',
            start: 500,
            end: 510,
            status: 'normal',
            allele_repeat_counts: [20],
            allele_bp_lengths: [60],
          },
        ],
      },
      isLoading: false,
    });

    render(
      <RepeatExpansionTrack
        familyId="F1"
        sampleId="S1"
        chrom="1"
        regionStart={0}
        regionEnd={200}
        width={100}
        height={20}
      />,
    );

    expect(screen.getByText(/no repeat loci in this region/i)).toBeInTheDocument();
  });

  // The chart's accessible name summarises what it draws now.
  const locus = (locusId: string, start: number, status: string, chr = '1') => ({
    sample: 'S1',
    locus_id: locusId,
    gene: locusId,
    display_name: locusId,
    disease: `Disease ${locusId}`,
    chr,
    start,
    end: start + 10,
    status,
    allele_repeat_counts: [20],
    allele_bp_lengths: [60],
  });

  const regionTrack = (regionStart = 0, extra: { chromosomeSize?: number } = {}) => (
    <RepeatExpansionTrack
      familyId="F1"
      sampleId="S1"
      chrom="1"
      regionStart={regionStart}
      regionEnd={regionStart + 200}
      width={100}
      height={20}
      {...extra}
    />
  );

  it('names the loci of the whole chromosome in chromosome view mode', () => {
    useQueryMock.mockReturnValue({
      data: {
        items: [
          locus('ATXN1', 100, 'normal'),
          locus('FMR1', 700, 'pathogenic'),
          locus('AFF2', 800, 'intermediate'),
          // Another chromosome's locus is not drawn, so not counted.
          locus('HTT', 300, 'pathogenic', '4'),
        ],
      },
      isLoading: false,
    });
    render(regionTrack(0, { chromosomeSize: 1000 }));

    expect(
      screen.getByRole('img', {
        name: 'Repeat loci of S1 on chr1: 3, 1 pathogenic (FMR1), 1 intermediate',
      }),
    ).toBeInTheDocument();
  });

  // A locus on the mitochondrion is drawn in the view of MT however it is stored: MT, M, chrM
  // and chrMT are one chromosome, as the API reads them.
  it.each(['chrM', 'M', 'MT', 'chrMT'])('draws a locus on the mitochondrion stored as %s', (chr) => {
    useQueryMock.mockReturnValue({
      data: { items: [locus('MT_LOCUS', 3_000, 'pathogenic', chr)] },
      isLoading: false,
    });
    const { container } = render(
      <RepeatExpansionTrack
        familyId="F1"
        sampleId="S1"
        chrom="MT"
        regionStart={0}
        regionEnd={16_569}
        width={100}
        height={20}
        chromosomeSize={16_569}
      />,
    );

    expect(container.querySelector('[data-repeat-locus-id="MT_LOCUS"]')).not.toBeNull();
    expect(
      screen.getByRole('img', { name: 'Repeat loci of S1 on chrM: 1, 1 pathogenic (MT_LOCUS)' }),
    ).toBeInTheDocument();
  });

  it('counts a premutation as one, not as unknown', () => {
    useQueryMock.mockReturnValue({
      data: {
        items: [
          locus('FMR1', 100, 'premutation', 'X'),
          locus('AFF2', 800, 'intermediate', 'X'),
        ],
      },
      isLoading: false,
    });
    render(
      <RepeatExpansionTrack
        familyId="F1"
        sampleId="S1"
        chrom="X"
        regionStart={0}
        regionEnd={200}
        width={100}
        height={20}
        chromosomeSize={1000}
      />,
    );

    expect(
      screen.getByRole('img', { name: 'Repeat loci of S1 on chrX: 2, 1 premutation, 1 intermediate' }),
    ).toBeInTheDocument();
  });

  it('counts a locus without thresholds as not assessed, not as unknown', () => {
    useQueryMock.mockReturnValue({
      data: {
        items: [
          locus('chr1_100_110_CAG', 100, 'not_assessed'),
          locus('ATXN1', 300, 'normal'),
        ],
      },
      isLoading: false,
    });
    const { container } = render(regionTrack(0, { chromosomeSize: 1000 }));

    expect(
      screen.getByRole('img', { name: 'Repeat loci of S1 on chr1: 2, 1 not assessed' }),
    ).toBeInTheDocument();
    expect(container.querySelector('[data-repeat-locus-id="chr1_100_110_CAG"]')).not.toBeNull();
  });

  it('counts the loci with a count near a boundary', () => {
    useQueryMock.mockReturnValue({
      data: {
        items: [
          {
            ...locus('HTT', 100, 'normal'),
            allele_repeat_counts: [17, 26],
            count_unit_warnings: [
              { repeat_count: 26, margin: 3, boundaries: [{ repeat_count: 27, status: 'intermediate' }] },
            ],
          },
          { ...locus('ATXN1', 300, 'normal'), count_unit_warnings: [] },
        ],
      },
      isLoading: false,
    });
    render(regionTrack(0, { chromosomeSize: 1000 }));

    expect(
      screen.getByRole('img', { name: 'Repeat loci of S1 on chr1: 2, all normal, 1 near a boundary' }),
    ).toBeInTheDocument();
  });

  it('draws one of two alleles at a recessive locus amber, and names it so', () => {
    document.documentElement.style.setProperty('--color-repeat-intermediate', '#d97706');
    document.documentElement.style.setProperty('--color-repeat-pathogenic', '#b42318');
    useQueryMock.mockReturnValue({
      data: {
        items: [
          { ...locus('FXN', 100, 'pathogenic'), inheritance_reading: 'one_of_two' },
          { ...locus('RFC1', 300, 'pathogenic'), inheritance_reading: 'biallelic' },
        ],
      },
      isLoading: false,
    });
    const { container } = render(regionTrack(0, { chromosomeSize: 1000 }));
    document.documentElement.style.removeProperty('--color-repeat-intermediate');
    document.documentElement.style.removeProperty('--color-repeat-pathogenic');

    expect(container.querySelector('[data-repeat-locus-id="FXN"]')).toHaveAttribute('fill', '#d97706');
    expect(container.querySelector('[data-repeat-locus-id="RFC1"]')).toHaveAttribute('fill', '#b42318');
    expect(
      screen.getByRole('img', { name: 'Repeat loci of S1 on chr1: 2, 2 pathogenic (FXN: one of two alleles, RFC1)' }),
    ).toBeInTheDocument();
  });

  // QA's count correction (CLIN-57): the counts drawn are the ones classified, TRGT's own beside them.
  it('says each corrected count with TRGT’s own and the correction in the tooltip', () => {
    useQueryMock.mockReturnValue({
      data: {
        items: [
          {
            ...locus('HTT', 100, 'pathogenic'),
            allele_repeat_counts: [17, 36],
            allele_trgt_repeat_counts: [18, 37],
            count_offset: -1,
          },
          { ...locus('ATXN1', 300, 'normal'), allele_repeat_counts: [29], allele_trgt_repeat_counts: [29] },
        ],
      },
      isLoading: false,
    });
    const { container } = render(regionTrack(0, { chromosomeSize: 1000 }));

    fireEvent.mouseMove(container.querySelector('[data-repeat-locus-id="HTT"]') as Element, { clientX: 10, clientY: 10 });
    expect(screen.getByText('17 / 36 (TRGT 18 / 37) repeats')).toBeInTheDocument();
    expect(screen.getByText('QA’s count correction: TRGT’s count −1')).toBeInTheDocument();

    fireEvent.mouseMove(container.querySelector('[data-repeat-locus-id="ATXN1"]') as Element, { clientX: 30, clientY: 10 });
    expect(screen.getByText('29 repeats')).toBeInTheDocument();
    expect(screen.queryByText(/QA’s count correction/)).not.toBeInTheDocument();
  });

  it('names only the loci in the region outside chromosome view mode', () => {
    useQueryMock.mockReturnValue({
      data: { items: [locus('ATXN1', 100, 'normal'), locus('FMR1', 700, 'pathogenic')] },
      isLoading: false,
    });
    render(regionTrack());

    expect(
      screen.getByRole('img', { name: 'Repeat loci of S1 on chr1:0–200: 1, all normal' }),
    ).toBeInTheDocument();
  });

  it('an empty region is named as empty', () => {
    useQueryMock.mockReturnValue({ data: { items: [] }, isLoading: false });
    render(regionTrack());

    expect(
      screen.getByRole('img', { name: 'Repeat loci of S1 on chr1:0–200: none' }),
    ).toBeInTheDocument();
  });

  it('a load or a failure is named as such, never as the held window’s loci', () => {
    useQueryMock.mockReturnValue({
      data: { items: [locus('FMR1', 250, 'pathogenic')] },
      isLoading: false,
    });
    const { rerender } = render(regionTrack(200));
    expect(
      screen.getByRole('img', { name: 'Repeat loci of S1 on chr1:200–400: 1, 1 pathogenic (FMR1)' }),
    ).toBeInTheDocument();

    // A pan keeps the previous window's loci on hand while the next one loads…
    useQueryMock.mockReturnValue({ data: undefined, isLoading: true, isError: false, refetch: vi.fn() });
    rerender(regionTrack(100));
    expect(
      screen.getByRole('img', { name: 'Repeat loci of S1 on chr1:100–300: loading' }),
    ).toBeInTheDocument();

    // …and a failed request is a failure, not those loci and not "none".
    useQueryMock.mockReturnValue({ data: undefined, isLoading: false, isError: true, refetch: vi.fn() });
    rerender(regionTrack(100));
    expect(
      screen.getByRole('img', { name: 'Repeat loci of S1 on chr1:100–300: failed to load' }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/no repeat loci in this region/i)).not.toBeInTheDocument();
  });

  it('a failed pan draws nothing from the previous window', () => {
    useQueryMock.mockReturnValue({ data: { items: [locus('FMR1', 250, 'pathogenic')] }, isLoading: false });
    const { container, rerender } = render(regionTrack(200));
    expect(container.querySelectorAll('[data-repeat-locus-id]')).toHaveLength(1);

    // Same span, 100 bp left: while the new window loads, the held locus stays drawn…
    useQueryMock.mockReturnValue({ data: undefined, isLoading: true, isError: false, refetch: vi.fn() });
    rerender(regionTrack(100));
    expect(container.querySelectorAll('[data-repeat-locus-id]')).toHaveLength(1);

    // …but not under the failure.
    useQueryMock.mockReturnValue({ data: undefined, isLoading: false, isError: true, refetch: vi.fn() });
    rerender(regionTrack(100));
    expect(container.querySelectorAll('[data-repeat-locus-id]')).toHaveLength(0);
  });
});
