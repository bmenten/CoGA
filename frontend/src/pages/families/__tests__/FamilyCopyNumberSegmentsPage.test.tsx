import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import FamilyStructuralVariantsRoute from '../FamilyStructuralVariantsRoute';
import { filterSegments, NO_SEGMENT_FILTER } from '../copyNumberSegments';
import {
  INCOMPLETE_IMPORT_METADATA,
  findAssemblyScopeBanner,
  findImportIncompleteBanner,
  offScopeProject,
} from '../../../test/familyPageBanners';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { settle } from '../../../test/settle';

const apiMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));
// The SV workbench of every other family: its own tests cover it.
vi.mock('../FamilyStructuralVariantsPage', () => ({ default: () => <p>SV workbench</p> }));

const MB = 1_000_000;
const segment = (sample: string, chrom: string, start: number, end: number, ratio: number, copies: number, bins: number) => ({
  sample_id: sample,
  chrom,
  start,
  end,
  length: end - start + 1,
  log2_ratio: ratio,
  copies,
  bins,
});
// Every segment of each sample, as the backend serves them: by sample, in karyotype order.
const SEGMENTS = [
  segment('EMB1', '1', 1, 120 * MB, 0.01, 2.01, 230),
  segment('EMB1', '21', 1, 46 * MB, 0.58, 2.99, 70),
  segment('EMB1', 'X', 1, 156 * MB, -0.004, 1.99, 300),
  segment('EMB2', '7', 50 * MB + 1, 54 * MB, -0.42, 1.5, 8),
];

let analyses: string[] = ['pgt'];
const familyRecord = (metadata: Record<string, unknown> = {}) => ({
  family_id: 'F1',
  pedigree: '',
  members: [{ sample_id: 'EMB1' }, { sample_id: 'EMB2' }],
  projects: ['p1'],
  metadata: { analyses, ...metadata },
  status: null,
  assigned_to: null,
  reviewed_by: null,
});
const answer = (url: string) => {
  if (url === '/families/F1') return { data: familyRecord() };
  if (url === '/projects/summaries') return { data: [{ id: 'p1', name: 'PGT', species_id: 'sp1', assembly_id: 'asm1' }] };
  if (url === '/species') return { data: [{ id: 'sp1', name: 'Homo sapiens', common_name: 'human' }] };
  if (url === '/assemblies/sp1') return { data: [{ id: 'asm1', assembly_name: 'GRCh38', version: 'p14' }] };
  if (url === '/families/F1/copy-number-segments') return { data: { segments: SEGMENTS } };
  return { data: [] };
};

const renderRoute = () =>
  renderFamilyRoute('/families/:familyId/structural-variants', '/families/F1/structural-variants', <FamilyStructuralVariantsRoute />);

const rows = (table: HTMLElement) =>
  within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell').map((cell) => cell.textContent));

describe("A PGT's structural-variant page", () => {
  beforeEach(() => {
    analyses = ['pgt'];
    apiMock.get.mockReset();
    apiMock.get.mockImplementation((url: string) => Promise.resolve(answer(url)));
  });

  it('lists every QDNAseq segment of each sample, with its length, ratio, copies and bins', async () => {
    renderRoute();
    const table = await screen.findByRole('table');
    expect(rows(table)).toEqual([
      ['EMB1', 'chr1:1–120,000,000', '120.0 Mb', '0.01', '2.01', '230'],
      ['EMB1', 'chr21:1–46,000,000', '46.0 Mb', '0.58', '2.99', '70'],
      // A ratio that rounds to nought reads without a minus sign.
      ['EMB1', 'chrX:1–156,000,000', '156.0 Mb', '0.00', '1.99', '300'],
      ['EMB2', 'chr7:50,000,001–54,000,000', '4.0 Mb', '-0.42', '1.50', '8'],
    ]);
    expect(within(table).getByRole('link', { name: 'chr21:1–46,000,000' })).toHaveAttribute(
      'href',
      '/families/F1/chromosome/21?start=1&end=46000000&project_id=p1',
    );
    expect(apiMock.get).toHaveBeenCalledWith('/families/F1/copy-number-segments', { params: { project_id: 'p1' } });
    // The page is the family's structural variants, in its row of analyses.
    const nav = screen.getByRole('navigation', { name: 'Variant analyses' });
    expect(within(nav).getByRole('link', { name: 'Structural variants' })).toHaveAttribute('aria-current', 'page');
    expect(within(nav).queryByRole('link', { name: 'Small variants' })).not.toBeInTheDocument();
  });

  it('keeps the segments of one sample, of a least length and of a least |log2 ratio|', async () => {
    renderRoute();
    const table = await screen.findByRole('table');
    fireEvent.change(screen.getByLabelText('Min length (Mb)'), { target: { value: '10' } });
    fireEvent.change(screen.getByLabelText('Min |log2 ratio|'), { target: { value: '0.3' } });
    expect(rows(table)).toEqual([['EMB1', 'chr21:1–46,000,000', '46.0 Mb', '0.58', '2.99', '70']]);
    expect(screen.getByText('1 of 4 segments')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Min length (Mb)'), { target: { value: '' } });
    fireEvent.change(screen.getByLabelText('Sample'), { target: { value: 'EMB2' } });
    expect(rows(screen.getByRole('table'))).toEqual([['EMB2', 'chr7:50,000,001–54,000,000', '4.0 Mb', '-0.42', '1.50', '8']]);

    fireEvent.change(screen.getByLabelText('Min |log2 ratio|'), { target: { value: '0.5' } });
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.getByText('No segment reaches these filters.')).toBeInTheDocument();
  });

  it('says a failed read is a failure, not an empty list', async () => {
    apiMock.get.mockImplementation((url: string) =>
      url === '/families/F1/copy-number-segments' ? Promise.reject(new Error('down')) : Promise.resolve(answer(url)),
    );
    renderRoute();
    expect(await screen.findByText(/Could not load the copy-number segments/)).toBeInTheDocument();
    expect(screen.queryByText(/No QDNAseq segment is stored/)).not.toBeInTheDocument();
    // Read once, by the page and its header's presence check together: the failure stays put.
    await settle(apiMock.get);
    expect(apiMock.get.mock.calls.filter(([url]) => url === '/families/F1/copy-number-segments')).toHaveLength(1);
    // The family's other links stay: a failed check leaves the page's link up.
    const nav = screen.getByRole('navigation', { name: 'Variant analyses' });
    expect(within(nav).getByRole('link', { name: 'Structural variants' })).toBeInTheDocument();
  });

  it('warns of an incomplete import and an assembly outside the validated scope, as every family page does', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') return Promise.resolve({ data: familyRecord(INCOMPLETE_IMPORT_METADATA) });
      if (url === '/projects/summaries') return Promise.resolve({ data: [offScopeProject('p1')] });
      return Promise.resolve(answer(url));
    });
    renderRoute();
    await findImportIncompleteBanner();
    await findAssemblyScopeBanner();
    expect(await screen.findByRole('table')).toBeInTheDocument();
  });

  it("is every other family's SV workbench", async () => {
    analyses = ['short_read_wgs'];
    renderRoute();
    expect(await screen.findByText('SV workbench')).toBeInTheDocument();
    await waitFor(() => expect(apiMock.get).toHaveBeenCalledWith('/families/F1'));
    expect(apiMock.get).not.toHaveBeenCalledWith('/families/F1/copy-number-segments', expect.anything());
  });
});

describe('filterSegments', () => {
  it('keeps a segment at exactly the least length, and reads an unreadable field as none', () => {
    const tenMb = segment('EMB1', '4', 1, 10 * MB, 0.6, 3.03, 20);
    expect(filterSegments([tenMb], { ...NO_SEGMENT_FILTER, minLengthMb: '10' })).toEqual([tenMb]);
    expect(filterSegments([tenMb], { ...NO_SEGMENT_FILTER, minLengthMb: '10.01' })).toEqual([]);
    expect(filterSegments([tenMb], { ...NO_SEGMENT_FILTER, minAbsLog2Ratio: 'x' })).toEqual([tenMb]);
  });
});
