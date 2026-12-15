import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import FamilyCaseHeader from '../FamilyCaseHeader';
import { createTestQueryClient } from '../../../test/createTestQueryClient';

const apiMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const family = {
  family_id: 'F1',
  pedigree: '',
  members: [{ sample_id: 'P1' }, { sample_id: 'M1' }, { sample_id: 'F1A' }],
  projects: ['p1'],
  metadata: {},
  status: { key: 'in_review', label: 'In review' },
  assigned_to: null,
  reviewed_by: null,
};

// Which kinds of data the family has, as the presence checks answer.
const answer = (url: string) => {
  if (url === '/families/F1') return { data: family };
  if (url === '/family-statuses') return { data: [{ key: 'in_review', label: 'In review' }] };
  if (url === '/families/F1/assignable-users') return { data: [] };
  if (url === '/projects/summaries') return { data: [{ id: 'p1', name: 'Rare disease' }] };
  if (url.startsWith('/families/F1/small-variants?')) return { data: { total: 12 } };
  if (url.startsWith('/families/F1/structural-variants?')) return { data: { total: 0 } };
  if (url.startsWith('/families/F1/repeat-expansions?')) return { data: { loci_count: 3 } };
  if (url.startsWith('/families/F1/paraphase?')) return { data: { genes_count: 0 } };
  if (url.startsWith('/families/F1/mitochondrial-dna?')) return { data: { variant_count: 0, has_coverage: false } };
  return { data: [] };
};

const renderHeader = (current: 'repeat-expansions' | 'paraphase' | 'report' | undefined) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>
        <FamilyCaseHeader
          kicker="Repeat expansions"
          familyId="F1"
          family={family}
          projectId="p1"
          assemblyLabel="GRCh38"
          current={current}
          facts={
            <div className="family-workspace-stat">
              <span className="stat-label">Loci with calls</span>
              <strong className="family-workspace-stat-value">3</strong>
            </div>
          }
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );

// The workspace and every analysis page share one top card: the family's facts on one line, the
// case's workflow fields with Sample QC and the report, and the row of the family's analyses.
describe('FamilyCaseHeader', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
    apiMock.put.mockReset();
    apiMock.get.mockImplementation((url: string) => Promise.resolve(answer(url)));
  });

  it("gives the family's facts, then the page's, on one line", async () => {
    const { container } = renderHeader('repeat-expansions');
    await screen.findByText('Rare disease');
    const facts = container.querySelector('.family-workspace-summary') as HTMLElement;
    expect(
      Array.from(facts.querySelectorAll('.family-workspace-stat')).map((fact) => fact.textContent),
    ).toEqual(['Members3', 'AssemblyGRCh38', 'ProjectsRare disease', 'Loci with calls3']);
  });

  it('offers the case fields, Sample QC and the report on an analysis page', async () => {
    renderHeader('repeat-expansions');
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Family status' })).toHaveValue('in_review'));
    expect(screen.getByRole('combobox', { name: 'Assigned to' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Reviewed by' })).toBeInTheDocument();
    const actions = await screen.findByRole('group', { name: 'Family actions' });
    expect(within(actions).getByRole('link', { name: 'Sample QC' })).toHaveAttribute('href', '/families/F1/qc');
    expect(within(actions).getByRole('link', { name: 'Report' })).toHaveAttribute(
      'href',
      '/families/F1/report?project_id=p1',
    );

    // A field saves as it is picked, from any page.
    apiMock.put.mockResolvedValue({ data: { ...family, status: null } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Family status' }), { target: { value: '' } });
    await waitFor(() =>
      expect(apiMock.put).toHaveBeenCalledWith('/families/F1/metadata', { status_key: null }),
    );
  });

  it("lists the family's analyses with the page it is on marked, and only those with data", async () => {
    renderHeader('repeat-expansions');
    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    // The variant summary summarises any variant data, small variants and repeats too (PROD-1).
    await waitFor(() =>
      expect(within(nav).getAllByRole('link').map((link) => link.textContent)).toEqual([
        'Small variants',
        'Repeat expansions',
        'Variant summary',
      ]),
    );
    expect(within(nav).getByRole('link', { name: 'Variant summary' })).toHaveAttribute(
      'href',
      '/families/F1/variant-summary?project_id=p1',
    );
    expect(within(nav).getByRole('link', { name: 'Repeat expansions' })).toHaveAttribute('aria-current', 'page');
    expect(within(nav).getByRole('link', { name: 'Small variants' })).not.toHaveAttribute('aria-current');
    expect(within(nav).getByRole('link', { name: 'Small variants' })).toHaveAttribute(
      'href',
      '/families/F1/small-variants?project_id=p1',
    );
  });

  it('puts Sample QC and the report at the right of the foot row, as links like the analyses', async () => {
    const { container } = renderHeader('report');
    const actions = await screen.findByRole('group', { name: 'Family actions' });
    const bar = container.querySelector('.family-case-header-bar') as HTMLElement;
    expect(bar).toContainElement(actions);
    expect(bar).toContainElement(await screen.findByRole('navigation', { name: 'Variant analyses' }));
    // After the analyses, at the row's end: not a button above them.
    expect(bar.lastElementChild).toBe(actions);
    for (const link of within(actions).getAllByRole('link')) {
      expect(link).toHaveClass('family-module-link');
      expect(link).not.toHaveClass('button-secondary');
    }
    expect(within(actions).getByRole('link', { name: 'Report' })).toHaveAttribute('aria-current', 'page');
    expect(within(actions).getByRole('link', { name: 'Sample QC' })).not.toHaveAttribute('aria-current');
  });

  it("puts a page's genome views after mtDNA analysis, before the variant summary, in their own colour", async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url.startsWith('/families/F1/structural-variants?')) return Promise.resolve({ data: { total: 4 } });
      if (url.startsWith('/families/F1/mitochondrial-dna?')) {
        return Promise.resolve({ data: { variant_count: 2, has_coverage: true } });
      }
      return Promise.resolve(answer(url));
    });
    const { container } = render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter>
          <FamilyCaseHeader
            kicker="Structural variants"
            familyId="F1"
            family={family}
            projectId="p1"
            assemblyLabel="GRCh38"
            current="structural-variants"
            views={
              <a href="/families/F1/genome" className="family-module-link family-module-link--view">
                Genome
              </a>
            }
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    await waitFor(() => expect(within(nav).getByRole('link', { name: 'Variant summary' })).toBeInTheDocument());
    expect(Array.from(nav.children).map((child) => child.textContent)).toEqual([
      'Small variants',
      'Structural variants',
      'Repeat expansions',
      'mtDNA analysis',
      'Genome',
      'Variant summary',
    ]);
    const views = within(nav).getByRole('group', { name: 'Genome views' });
    expect(within(views).getByRole('link', { name: 'Genome' })).toHaveClass('family-module-link--view');
    // The family's QC and report stay at the row's right end.
    const bar = container.querySelector('.family-case-header-bar') as HTMLElement;
    expect(bar.lastElementChild).toBe(await screen.findByRole('group', { name: 'Family actions' }));
  });

  it("puts a monogenic NIPT family's NIPT report beside its report, with the NIPT page's scope", async () => {
    const nipt = { ...family, metadata: { analyses: ['monogenic_nipt'] } };
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter>
          <FamilyCaseHeader
            kicker="Monogenic NIPT"
            familyId="F1"
            family={nipt}
            projectId="p1"
            assemblyLabel="GRCh38"
            current="nipt"
            niptReportSearch="?project_id=p1&panel_id=panel-1"
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const actions = await screen.findByRole('group', { name: 'Family actions' });
    await waitFor(() =>
      expect(within(actions).getAllByRole('link').map((link) => link.textContent)).toEqual([
        'Sample QC',
        'Report',
        'NIPT report',
      ]),
    );
    expect(within(actions).getByRole('link', { name: 'NIPT report' })).toHaveAttribute(
      'href',
      '/families/F1/nipt/report?project_id=p1&panel_id=panel-1',
    );
    // Its plasma and father calls are read on the NIPT page: the row offers no Small variants.
    const nav = screen.getByRole('navigation', { name: 'Variant analyses' });
    expect(within(nav).getByRole('link', { name: 'Monogenic NIPT' })).toHaveAttribute('aria-current', 'page');
    expect(within(nav).queryByRole('link', { name: 'Small variants' })).not.toBeInTheDocument();
  });

  it("offers a conventional NIPT family's cNIPT result page with the project, before the variant summary", async () => {
    const cnipt = { ...family, metadata: { analyses: ['conventional_nipt'] } };
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter>
          <FamilyCaseHeader kicker="cNIPT" familyId="F1" family={cnipt} projectId="p1" assemblyLabel="GRCh38" current="cnipt" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    await waitFor(() => expect(within(nav).getByRole('link', { name: 'Variant summary' })).toBeInTheDocument());
    const link = within(nav).getByRole('link', { name: 'cNIPT' });
    expect(link).toHaveAttribute('href', '/families/F1/cnipt?project_id=p1');
    expect(link).toHaveAttribute('aria-current', 'page');
    const labels = Array.from(nav.querySelectorAll('a')).map((anchor) => anchor.textContent);
    expect(labels.indexOf('cNIPT')).toBe(labels.indexOf('Variant summary') - 1);
  });

  it('offers both NIPT pages, and the NIPT report, to a family holding both NIPTs of a pregnancy', async () => {
    const both = { ...family, metadata: { analyses: ['conventional_nipt', 'monogenic_nipt'] } };
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter>
          <FamilyCaseHeader kicker="cNIPT" familyId="F1" family={both} projectId="p1" assemblyLabel="GRCh38" current="cnipt" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    expect(await within(nav).findByRole('link', { name: 'Monogenic NIPT' })).toBeInTheDocument();
    expect(within(nav).getByRole('link', { name: 'cNIPT' })).toHaveAttribute('aria-current', 'page');
    const actions = screen.getByRole('group', { name: 'Family actions' });
    expect(within(actions).getByRole('link', { name: 'NIPT report' })).toBeInTheDocument();
  });

  it("offers a PGT family's segments as its structural variants, and no small-variant page", async () => {
    const pgt = { ...family, metadata: { analyses: ['pgt'] } };
    apiMock.get.mockImplementation((url: string, config?: { params?: Record<string, string> }) => {
      if (url === '/families/F1/copy-number-segments') {
        expect(config?.params).toEqual({ project_id: 'p1' });
        return Promise.resolve({
          data: {
            segments: [
              { sample_id: 'EMB1', chrom: '21', start: 1, end: 46_000_000, length: 46_000_000, log2_ratio: 0.58, copies: 2.99, bins: 70 },
            ],
          },
        });
      }
      // No repeat calls: the row holds the segments alone. The small-variant check finds the
      // imputed genotypes, which the Sample QC reads.
      if (url.startsWith('/families/F1/repeat-expansions?')) return Promise.resolve({ data: { loci_count: 0 } });
      return Promise.resolve(answer(url));
    });
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter>
          <FamilyCaseHeader kicker="PGT" familyId="F1" family={pgt} projectId="p1" assemblyLabel="GRCh38" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    await waitFor(() =>
      expect(within(nav).getAllByRole('link').map((link) => link.textContent)).toEqual(['Structural variants']),
    );
    expect(within(nav).getByRole('link', { name: 'Structural variants' })).toHaveAttribute(
      'href',
      '/families/F1/structural-variants?project_id=p1',
    );
    // Its genotypes are still the Sample QC's, and the family still has a report.
    const actions = screen.getByRole('group', { name: 'Family actions' });
    expect(within(actions).getAllByRole('link').map((link) => link.textContent)).toEqual(['Sample QC', 'Report']);
  });

  it('offers a PGT family without segments no structural-variant page', async () => {
    const pgt = { ...family, metadata: { analyses: ['pgt'] } };
    apiMock.get.mockImplementation((url: string) =>
      Promise.resolve(url === '/families/F1/copy-number-segments' ? { data: { segments: [] } } : answer(url)),
    );
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter>
          <FamilyCaseHeader kicker="PGT" familyId="F1" family={pgt} projectId="p1" assemblyLabel="GRCh38" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    await waitFor(() =>
      expect(within(nav).getAllByRole('link').map((link) => link.textContent)).toEqual([
        'Repeat expansions',
        'Variant summary',
      ]),
    );
    expect(apiMock.get).toHaveBeenCalledWith('/families/F1/copy-number-segments', { params: { project_id: 'p1' } });
  });

  it('keeps the page it is on in the row even when the check finds no data there', async () => {
    renderHeader('paraphase');
    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    await waitFor(() => expect(within(nav).getByRole('link', { name: 'Small variants' })).toBeInTheDocument());
    expect(within(nav).getByRole('link', { name: 'Paraphase' })).toHaveAttribute('aria-current', 'page');
  });
});
