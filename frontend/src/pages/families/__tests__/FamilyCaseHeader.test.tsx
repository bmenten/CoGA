import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import FamilyCaseControls from '../FamilyCaseControls';
import FamilyCaseHeader from '../FamilyCaseHeader';
import { familyQueryKey } from '../../../lib/useFamilyRecord';
import { createTestQueryClient } from '../../../test/createTestQueryClient';

const apiMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const family = {
  family_id: 'F1',
  requests: [], requested_panels: [],
  pedigree: '',
  members: [{ sample_id: 'P1' }, { sample_id: 'M1' }, { sample_id: 'F1A' }],
  projects: ['p1'],
  metadata: {},
  purpose: 'patient' as const,
  status: { key: 'in_review', label: 'In review' },
  assigned_to: null,
  reviewed_by: null,
  case_version: 'case-v1',
};

// Which kinds of data the family has, as the presence checks answer.
const answer = (url: string) => {
  if (url === '/families/F1') return { data: family };
  if (url === '/family-statuses') {
    return { data: [{ key: 'in_review', label: 'In review' }, { key: 'solved', label: 'Solved' }] };
  }
  if (url === '/families/F1/assignable-users') return { data: [] };
  if (url === '/projects/summaries') return { data: [{ id: 'p1', name: 'Rare disease' }] };
  if (url.startsWith('/families/F1/small-variants?')) return { data: { total: 12 } };
  if (url.startsWith('/families/F1/structural-variants?')) return { data: { total: 0 } };
  if (url.startsWith('/families/F1/repeat-expansions?')) return { data: { loci_count: 3 } };
  if (url.startsWith('/families/F1/paraphase?')) return { data: { genes_count: 0 } };
  if (url.startsWith('/families/F1/mitochondrial-dna?')) return { data: { variant_count: 0, has_coverage: false } };
  return { data: [] };
};

const REFUSAL =
  'The status, assignee or reviewer of this family was changed after you opened it; your change was not saved. ' +
  'Check the current values and make the change again.';

const renderHeader = (
  current: 'repeat-expansions' | 'paraphase' | 'report' | undefined,
  client = createTestQueryClient(),
) =>
  render(
    <QueryClientProvider client={client}>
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
      expect(apiMock.put).toHaveBeenCalledWith('/families/F1/metadata', { status_key: null, case_version: 'case-v1' }),
    );
  });

  it('saves what the family is in CoGA for, and says on the page that it is no patient’s', async () => {
    renderHeader('repeat-expansions');
    const purpose = screen.getByRole('combobox', { name: 'Family purpose' });
    await waitFor(() => expect(purpose).toBeEnabled());
    expect(within(purpose).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Patient',
      'Control',
      'EQA',
      'Training',
    ]);
    expect(purpose).toHaveValue('patient');

    apiMock.put.mockResolvedValue({ data: { ...family, purpose: 'control' } });
    fireEvent.change(purpose, { target: { value: 'control' } });
    await waitFor(() =>
      expect(apiMock.put).toHaveBeenCalledWith('/families/F1/metadata', { purpose: 'control', case_version: 'case-v1' }),
    );
    await waitFor(() => expect(purpose).toHaveValue('control'));
  });

  it('offers no case field to pick before the family is read', async () => {
    // The family's record does not answer: a save would name no version of the case.
    apiMock.get.mockImplementation((url: string) =>
      url === '/families/F1' ? new Promise(() => {}) : Promise.resolve(answer(url)),
    );
    renderHeader('repeat-expansions');
    await screen.findByRole('option', { name: 'Solved' });
    for (const name of ['Family purpose', 'Family status', 'Assigned to', 'Reviewed by']) {
      expect(screen.getByRole('combobox', { name })).toBeDisabled();
    }
  });

  it('shows the case as a colleague left it when a save made from the case before is refused', async () => {
    renderHeader('repeat-expansions');
    const status = screen.getByRole('combobox', { name: 'Family status' });
    await waitFor(() => expect(status).toHaveValue('in_review'));

    // A colleague set the status to Solved after this page read the family.
    const current = { ...family, status: { key: 'solved', label: 'Solved' }, case_version: 'case-v2' };
    apiMock.get.mockImplementation((url: string) =>
      Promise.resolve(url === '/families/F1' ? { data: current } : answer(url)),
    );
    apiMock.put.mockRejectedValueOnce({ response: { status: 409, data: { detail: REFUSAL } } });
    fireEvent.change(status, { target: { value: '' } });

    // The family is read again, and the refusal stays beside the case as it is now.
    await waitFor(() => expect(status).toHaveValue('solved'));
    expect(screen.getByRole('status')).toHaveTextContent(REFUSAL);
    expect(apiMock.put).toHaveBeenCalledTimes(1);
    expect(apiMock.put).toHaveBeenLastCalledWith('/families/F1/metadata', { status_key: null, case_version: 'case-v1' });
    await waitFor(() => expect(status).toBeEnabled());
    // The family's record alone is read again, not what else is kept under the family's key.
    expect(apiMock.get.mock.calls.filter(([url]) => url === '/families/F1/assignable-users')).toHaveLength(1);

    // The change made again is made from the case as it was read again; its message goes.
    apiMock.put.mockResolvedValueOnce({ data: { ...current, status: null, case_version: 'case-v3' } });
    fireEvent.change(status, { target: { value: '' } });
    await waitFor(() =>
      expect(apiMock.put).toHaveBeenLastCalledWith('/families/F1/metadata', { status_key: null, case_version: 'case-v2' }),
    );
    await waitFor(() => expect(status).toHaveValue(''));
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('shows the case as it is when the family was read again while the refused save was on its way', async () => {
    const client = createTestQueryClient();
    renderHeader('repeat-expansions', client);
    const status = screen.getByRole('combobox', { name: 'Family status' });
    await waitFor(() => expect(status).toHaveValue('in_review'));

    let refuse: (reason: unknown) => void = () => {};
    apiMock.put.mockReturnValueOnce(new Promise((_resolve, reject) => (refuse = reject)));
    fireEvent.change(status, { target: { value: '' } });
    await waitFor(() => expect(apiMock.put).toHaveBeenCalledTimes(1));

    // The record is read again with a colleague's status while the save is on its way; then the
    // save is refused.
    const current = { ...family, status: { key: 'solved', label: 'Solved' }, case_version: 'case-v2' };
    apiMock.get.mockImplementation((url: string) =>
      Promise.resolve(url === '/families/F1' ? { data: current } : answer(url)),
    );
    await act(async () => {
      client.setQueryData(familyQueryKey('F1'), current);
    });
    await act(async () => {
      refuse({ response: { status: 409, data: { detail: REFUSAL } } });
    });

    await waitFor(() => expect(status).toBeEnabled());
    expect(status).toHaveValue('solved');
    expect(screen.getByRole('status')).toHaveTextContent(REFUSAL);
  });

  it("refreshes the family's clinical audit trail once a change of the case is saved", async () => {
    const client = createTestQueryClient();
    const invalidated = vi.spyOn(client, 'invalidateQueries');
    renderHeader('repeat-expansions', client);
    const status = screen.getByRole('combobox', { name: 'Family status' });
    await waitFor(() => expect(status).toHaveValue('in_review'));

    apiMock.put.mockResolvedValueOnce({ data: { ...family, status: null, case_version: 'case-v2' } });
    fireEvent.change(status, { target: { value: '' } });

    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: familyQueryKey('F1', 'clinical-audit') }));
    await waitFor(() => expect(status).toHaveValue(''));
  });

  describe('the request numbers', () => {
    const changed = 'The request number of this analysis was changed after you opened it; your change was not saved.';
    const holding = (record: object) =>
      apiMock.get.mockImplementation((url: string) =>
        Promise.resolve(url === '/families/F1' ? { data: { ...family, ...record } } : answer(url)),
      );
    const several = {
      metadata: { analyses: ['long_read_wgs', 'short_read_wgs'] },
      requests: [{ analysis: 'short_read_wgs', request_id: 'SR-1' }],
    };
    const enter = (field: HTMLElement, value: string) => {
      fireEvent.change(field, { target: { value } });
      fireEvent.blur(field);
    };

    it('saves the number of a family of one analysis or none when the field is left', async () => {
      renderHeader('repeat-expansions');
      const field = await screen.findByRole('textbox', { name: 'Request' });
      expect(field).toHaveValue('');
      fireEvent.blur(field);
      enter(field, '  ');
      expect(apiMock.put).not.toHaveBeenCalled();

      const saved = { ...family, requests: [{ analysis: null, request_id: 'REQ-1' }] };
      holding(saved);
      apiMock.put.mockResolvedValueOnce({ data: saved });
      enter(field, ' REQ-1 ');
      await waitFor(() =>
        expect(apiMock.put).toHaveBeenCalledWith('/families/F1/request', {
          analysis: null,
          request_id: 'REQ-1',
          replaces: null,
        }),
      );
      await waitFor(() => expect(screen.getByRole('textbox', { name: 'Request' })).toHaveValue('REQ-1'));

      apiMock.put.mockResolvedValueOnce({ data: family });
      holding({});
      enter(screen.getByRole('textbox', { name: 'Request' }), '');
      await waitFor(() =>
        expect(apiMock.put).toHaveBeenLastCalledWith('/families/F1/request', {
          analysis: null,
          request_id: null,
          replaces: 'REQ-1',
        }),
      );
    });

    it('gives each analysis of a family of several its own field', async () => {
      holding(several);
      renderHeader('repeat-expansions');
      expect(await screen.findByRole('textbox', { name: 'Request, Short-read WGS' })).toHaveValue('SR-1');
      const field = screen.getByRole('textbox', { name: 'Request, Long-read WGS' });
      expect(field).toHaveValue('');
      apiMock.put.mockResolvedValueOnce({ data: { ...family, ...several } });
      field.focus();
      fireEvent.change(field, { target: { value: 'LR-1' } });
      fireEvent.keyDown(field, { key: 'Enter' });
      await waitFor(() =>
        expect(apiMock.put).toHaveBeenCalledWith('/families/F1/request', {
          analysis: 'long_read_wgs',
          request_id: 'LR-1',
          replaces: null,
        }),
      );
    });

    it('shows the number a colleague saved meanwhile, and why the save was refused', async () => {
      holding(several);
      renderHeader('repeat-expansions');
      const field = await screen.findByRole('textbox', { name: 'Request, Short-read WGS' });
      holding({ ...several, requests: [{ analysis: 'short_read_wgs', request_id: 'SR-2' }] });
      apiMock.put.mockRejectedValueOnce({ response: { status: 409, data: { detail: changed } } });
      enter(field, 'SR-3');
      expect(await screen.findByRole('status')).toHaveTextContent(changed);
      await waitFor(() => expect(screen.getByRole('textbox', { name: 'Request, Short-read WGS' })).toHaveValue('SR-2'));
    });

    it('keeps what was typed when the number itself is refused, and a reader changes none', async () => {
      const { unmount } = renderHeader('repeat-expansions');
      const field = await screen.findByRole('textbox', { name: 'Request' });
      apiMock.put.mockRejectedValueOnce({ response: { status: 422, data: { detail: 'Not a request number' } } });
      enter(field, 'REQ 1');
      expect(await screen.findByRole('status')).toHaveTextContent('Not a request number');
      expect(field).toHaveValue('REQ 1');
      unmount();

      holding({ read_only: true });
      renderHeader('repeat-expansions');
      expect(await screen.findByRole('textbox', { name: 'Request' })).toBeDisabled();
    });
  });

  it("drops a refused save's message when the page goes to another family", async () => {
    const client = createTestQueryClient();
    client.setQueryData(familyQueryKey('F2'), { ...family, family_id: 'F2', case_version: 'case-f2' });
    const controls = (familyId: string) => (
      <QueryClientProvider client={client}>
        <FamilyCaseControls familyId={familyId} />
      </QueryClientProvider>
    );
    const { rerender } = render(controls('F1'));
    const status = screen.getByRole('combobox', { name: 'Family status' });
    await waitFor(() => expect(status).toHaveValue('in_review'));
    apiMock.put.mockRejectedValueOnce({ response: { status: 409, data: { detail: REFUSAL } } });
    fireEvent.change(status, { target: { value: '' } });
    expect(await screen.findByRole('status')).toHaveTextContent(REFUSAL);
    await waitFor(() => expect(status).toBeEnabled());

    rerender(controls('F2'));

    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument());
  });

  it('keeps the stored case, without reading the family again, when a save fails otherwise', async () => {
    renderHeader('repeat-expansions');
    const status = screen.getByRole('combobox', { name: 'Family status' });
    await waitFor(() => expect(status).toHaveValue('in_review'));
    const familyReads = () => apiMock.get.mock.calls.filter(([url]) => url === '/families/F1').length;
    const readsBefore = familyReads();

    apiMock.put.mockRejectedValueOnce({ response: { status: 404, data: { detail: 'Unknown family status: solved' } } });
    fireEvent.change(status, { target: { value: 'solved' } });

    expect(await screen.findByRole('status')).toHaveTextContent('Unknown family status: solved');
    expect(status).toHaveValue('in_review');
    expect(familyReads()).toBe(readsBefore);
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

  it('offers the couple of an expanded carrier screening first, and of no other family', async () => {
    const screened = { ...family, metadata: { analyses: ['expanded_carrier_screening'] } };
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <MemoryRouter>
          <FamilyCaseHeader kicker="Report" familyId="F1" family={screened} projectId="p1" assemblyLabel="GRCh38" />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    const [first] = within(nav).getAllByRole('link');
    expect(first).toHaveTextContent('Carrier couple');
    expect(first).toHaveAttribute('href', '/families/F1/carrier-couple?project_id=p1');
    cleanup();
    renderHeader('report');
    const other = await screen.findByRole('navigation', { name: 'Variant analyses' });
    expect(within(other).queryByRole('link', { name: 'Carrier couple' })).not.toBeInTheDocument();
  });

  it("offers a PGT family's structural variants and no small-variant page", async () => {
    const pgt = { ...family, metadata: { analyses: ['pgt'] } };
    apiMock.get.mockImplementation((url: string) => {
      // Its QDNAseq segments' gain and loss calls. No repeat calls: the row holds the SVs alone.
      // The small-variant check finds the imputed genotypes, which the Sample QC reads.
      if (url.startsWith('/families/F1/structural-variants?')) return Promise.resolve({ data: { total: 2 } });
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
      expect(within(nav).getAllByRole('link').map((link) => link.textContent)).toEqual([
        'Structural variants',
        'Variant summary',
      ]),
    );
    expect(within(nav).getByRole('link', { name: 'Structural variants' })).toHaveAttribute(
      'href',
      '/families/F1/structural-variants?project_id=p1',
    );
    // Its genotypes are still the Sample QC's, and the family still has a report.
    const actions = screen.getByRole('group', { name: 'Family actions' });
    expect(within(actions).getAllByRole('link').map((link) => link.textContent)).toEqual(['Sample QC', 'Report']);
  });

  it('offers the gene coverage of a family whose samples hold a depth per gene, which is no variant data', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url.startsWith('/families/F1/gene-coverage?')) {
        return Promise.resolve({ data: { samples: [{ sample_id: 'P1' }] } });
      }
      if (url.startsWith('/families/F1/small-variants?')) return Promise.resolve({ data: { total: 0 } });
      if (url.startsWith('/families/F1/repeat-expansions?')) return Promise.resolve({ data: { loci_count: 0 } });
      return Promise.resolve(answer(url));
    });
    renderHeader('report');
    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    expect(within(nav).getAllByRole('link').map((link) => link.textContent)).toEqual(['Gene coverage']);
    expect(within(nav).getByRole('link')).toHaveAttribute('href', '/families/F1/gene-coverage?project_id=p1');
  });

  it('keeps the page it is on in the row even when the check finds no data there', async () => {
    renderHeader('paraphase');
    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    await waitFor(() => expect(within(nav).getByRole('link', { name: 'Small variants' })).toBeInTheDocument());
    expect(within(nav).getByRole('link', { name: 'Paraphase' })).toHaveAttribute('aria-current', 'page');
  });
});
