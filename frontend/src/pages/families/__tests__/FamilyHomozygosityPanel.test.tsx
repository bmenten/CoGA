import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, waitForElementToBeRemoved, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { FamilyHomozygosityOut } from '../../../lib/apiSchema.generated';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { SIGNED_HOMOZYGOSITY } from '../../../test/signedAnalysisFixture';
import FamilyHomozygosityPanel from '../FamilyHomozygosityPanel';

// The Sample QC panel that shows a family's long homozygous stretches and the regions where a child
// shows one parent's alleles alone: the server's sentences, a strip per member, a row per stretch
// that opens the region, and the three states told apart (nothing marked, not read, not assessed).

const api = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: api }));

const reading = (overrides: Partial<FamilyHomozygosityOut> = {}): FamilyHomozygosityOut => ({
  ...SIGNED_HOMOZYGOSITY,
  ...overrides,
});

/** The panel on a family of one whole-genome analysis, unless `family` and the URL say otherwise. */
const show = (
  body: FamilyHomozygosityOut | Error,
  { metadata = { analyses: ['short_read_wgs'] }, qcAnalysis = null as string | null, url = '/' } = {},
) => {
  if (body instanceof Error) api.get.mockRejectedValueOnce(body);
  else api.get.mockResolvedValue({ data: body });
  return render(
    <MemoryRouter initialEntries={[url]}>
      <QueryClientProvider client={createTestQueryClient()}>
        <FamilyHomozygosityPanel familyId="FAM 1" projectId="p1" metadata={metadata} qcAnalysis={qcAnalysis} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
};

/** The panel once the reading is in. */
const panel = async () => {
  const shown = (await screen.findByRole('heading', { name: 'Homozygous stretches and parental origin' }))
    .closest('section') as HTMLElement;
  await waitForElementToBeRemoved(() => within(shown).queryByText('Reading the genotypes of the whole genome…'));
  return shown;
};

describe('FamilyHomozygosityPanel', () => {
  beforeEach(() => api.get.mockReset());

  it('lists each member’s stretches with a strip, and a stretch opens its region', async () => {
    show(reading());
    const shown = await panel();

    expect(api.get).toHaveBeenCalledWith('/families/FAM%201/qc/homozygosity', { params: undefined });
    expect(shown).toHaveTextContent('Read from the Direct calls (GATK HaplotypeCaller) SNVs of chromosomes 1 to 22.');
    expect(shown).toHaveTextContent('1 homozygous stretch of 5 Mb or more: 102.0 Mb, 3.5% of the 2,875.0 Mb read.');
    // Nothing marked, not read and the whole reading are three different sentences.
    expect(shown).toHaveTextContent('No homozygous stretch of 5 Mb or more.');
    expect(shown).toHaveTextContent('Not read: the callset holds no call of this sample.');
    expect(shown).toHaveTextContent('Too little to name a relationship of the parents, which does not show that they are unrelated.');
    expect(within(shown).getByLabelText(/Homozygous stretches of PROBAND along the autosomes/)).toBeInTheDocument();

    const stretches = within(shown).getByRole('table', { name: 'Homozygous stretches of PROBAND' });
    expect(within(stretches).getAllByRole('row')[1].textContent).toContain('15:1-101,991,189');
    expect(within(stretches).getByRole('link', { name: '15:1-101,991,189' })).toHaveAttribute(
      'href',
      '/families/FAM%201/chromosome/15?start=1&end=101991189&project_id=p1',
    );
    expect(shown).toHaveTextContent('Not shown: mosaic uniparental disomy');
    expect(shown).toHaveTextContent('Provisional limits:');
  });

  it('names the region that fits uniparental disomy and the one that fits a deletion', async () => {
    const [trio] = SIGNED_HOMOZYGOSITY.trios;
    const [region] = trio.regions;
    show(
      reading({
        trios: [
          {
            ...trio,
            regions: [region, { ...region, chromosome: '7', reading: 'deletion', message: 'Depth there: 0.47.' }],
          },
        ],
      }),
    );
    const shown = await panel();

    const notes = within(shown).getAllByRole('note').map((note) => note.textContent);
    expect(notes.some((note) => note?.startsWith('Possible uniparental disomy.'))).toBe(true);
    expect(notes.some((note) => note?.startsWith('Possible deletion. Depth there: 0.47.'))).toBe(true);
    expect(shown).toHaveTextContent("Both parents' alleles are seen on the other 21 autosomes read.");
  });

  it('marks a relatedness finding as sensitive and names a range of relationships', async () => {
    const [proband, ...rest] = SIGNED_HOMOZYGOSITY.members;
    show(
      reading({
        members: [
          {
            ...proband,
            relationships: ['first cousins', 'first cousins once removed'],
            relatedness: 'This share fits a child whose parents are first cousins, or first cousins once removed.',
            warning: 'Sensitive finding: follow the laboratory’s written policy before you discuss or report it.',
          },
          ...rest,
        ],
      }),
    );
    const shown = await panel();

    expect(shown).toHaveTextContent('This share fits a child whose parents are first cousins, or first cousins once removed.');
    expect(
      within(shown).getByText(/Sensitive finding: follow the laboratory’s written policy/),
    ).toHaveClass('status-note--warning');
  });

  it('says why a family was not assessed, and asks for the analysis read', async () => {
    show(
      reading({ status: 'not_assessed', message: 'Not assessed in PGT: an embryo’s genotypes are imputed.', callset: null, members: [], trios: [] }),
      { metadata: { analyses: ['monogenic_nipt:ZW1', 'monogenic_nipt:ZW2'] }, qcAnalysis: 'monogenic_nipt:ZW1' },
    );
    const shown = await panel();

    expect(shown).toHaveTextContent('Not assessed in PGT: an embryo’s genotypes are imputed.');
    expect(within(shown).queryByRole('table')).not.toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/families/FAM%201/qc/homozygosity', {
      params: { analysis: 'monogenic_nipt:ZW1' },
    });
  });

  // Short-read and then long-read WGS of the same DNA: each is signed out with its own reading.
  it('reads one whole-genome analysis of several: the one the URL names, else the last imported', async () => {
    const record = (registeredAt: string) => ({ sources: {}, registered_at: registeredAt });
    const metadata = {
      analyses: ['long_read_wgs', 'monogenic_nipt:ZW1', 'short_read_wgs'],
      package_imports: { long_read_wgs: record('2026-11-02'), short_read_wgs: record('2026-11-01') },
    };
    show(reading(), { metadata, url: '/families/FAM%201/qc?analysis=short_read_wgs' });
    const shown = await panel();
    expect(api.get).toHaveBeenLastCalledWith('/families/FAM%201/qc/homozygosity', {
      params: { analysis: 'short_read_wgs' },
    });

    const select = within(shown).getByRole('combobox', { name: 'Analysis whose data are shown' });
    expect(within(select).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'short-read WGS',
      'long-read WGS',
    ]);
    fireEvent.change(select, { target: { value: 'long_read_wgs' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/families/FAM%201/qc/homozygosity', {
        params: { analysis: 'long_read_wgs' },
      }),
    );
  });

  // The UI events hold a click's name: the finding is sensitive and stands in no log.
  it('names every click without the member or the region', async () => {
    show(reading());
    const shown = await panel();

    const clicks = [...shown.querySelectorAll<HTMLElement>('a, summary')];
    expect(new Set(clicks.map((click) => click.dataset.auditLabel))).toEqual(
      new Set(['Homozygous stretches of a member', 'Region of the parental origin or a homozygous stretch']),
    );
  });

  it('says when a child has no sampled parents, and offers a retry when the read fails', async () => {
    const { unmount } = show(reading({ trios: [] }));
    expect(await panel()).toHaveTextContent('Not read: no member has both parents sampled.');
    unmount();

    api.get.mockResolvedValue({ data: reading() });
    show(new Error('ClickHouse is away'));
    expect(await screen.findByRole('alert')).toHaveTextContent('ClickHouse is away');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText(/1 homozygous stretch of 5 Mb or more/)).toBeInTheDocument();
  });
});
