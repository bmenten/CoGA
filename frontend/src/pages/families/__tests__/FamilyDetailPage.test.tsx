import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, it, vi, type Mock } from 'vitest';

import FamilyDetailPage from '../FamilyDetailPage';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { asksBeforeUnload } from '../../../test/leavingPage';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import api from '../../../lib/api';
import { indicationsAt } from '../../../test/familyIndication';
import { pgtEmbryoCopyNumber } from '../../../test/pgtAnalysis';
import { reviewedVariantChange } from '../../../test/reviewedVariantChange';

/**
 * The dashboard's variant links/buttons load behind a separate
 * "Checking available family data…" query than the family record. Tests that
 * assert on those must wait for this gate to clear after the family name appears
 * — otherwise the assertion races the variant-availability load, which failed on
 * the slower CI runner twice. Call this right after awaiting the
 * family name, then query variant links/buttons synchronously.
 */
const waitForVariantWorkspaceReady = () =>
  waitFor(() =>
    expect(screen.queryByText(/Checking available family data/i)).not.toBeInTheDocument(),
  );

const mockApiState = vi.hoisted(() => ({
  smallVariantTotal: 1,
  structuralVariantTotal: 1,
  hpoAnnotations: [] as unknown[],
  // The reviewed variants whose data an overwrite import changed.
  reviewedVariantChanges: [] as unknown[],
  members: [{ sample_id: 'S1', role: 'proband', affected: true, sex: 'male' }] as unknown[],
  relationships: [] as unknown[],
  analysisType: null as string | null,
  // The caller is a reader in the family's projects.
  readOnly: false,
  // Whom the case pickers offer: the family's analysts and the administrators.
  assignableUsers: [] as unknown[],
  // How many repeat loci the family has calls at (the presence check).
  repeatLociCount: 0,
  // The family's analyses and their package records, when it holds several.
  analysesMetadata: null as Record<string, unknown> | null,
}));

const ANN = { id: 'u1', username: 'ann', email: 'ann@example.com', first_name: 'Ann', last_name: 'Lee' };
const BOB = { id: 'u2', username: 'bob', email: 'bob@example.com', first_name: 'Bob', last_name: 'Ng' };

vi.mock('../../../lib/api', () => ({
  default: {
    get: vi.fn((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({
          data: {
            id: 'fam1',
            family_id: 'F1',
            requests: [], requested_panels: [],
            members: mockApiState.members,
            relationships: mockApiState.relationships,
            pedigree: null,
            projects: ['p1'],
            read_only: mockApiState.readOnly,
            metadata: {
              pipeline: { long_read_wgs: { genome: 'GRCh38', snv_caller: 'deepvariant' } },
              ...(mockApiState.analysisType ? { analyses: [mockApiState.analysisType] } : {}),
              ...(mockApiState.analysesMetadata ?? {}),
            },
            status: { key: 'analysis_in_progress', label: 'Analysis in progress', color: '#2f6fb0' },
            assigned_to: {
              id: 'u1',
              username: 'ann',
              email: 'ann@example.com',
              first_name: 'Ann',
              last_name: 'Lee',
            },
            reviewed_by: null,
            indications: indicationsAt({
              query: 'GENE1',
              label: 'GENE1',
              source: 'gene',
              assembly_id: 'asm1',
              chr: '17',
              start: 43044295,
              end: 43125482,
            }),
            indications_version: 'v1',
            case_version: 'case-v1',
          },
        });
      }
      if (url === '/families/F1/hpo') {
        return Promise.resolve({ data: mockApiState.hpoAnnotations });
      }
      if (url === '/families/F1/reviewed-variant-changes') {
        return Promise.resolve({ data: mockApiState.reviewedVariantChanges });
      }
      if (url === '/families/F1/members/S1') {
        return Promise.resolve({
          data: {
            member: {
              sample_id: 'S1',
              role: 'proband',
              affected: true,
              sex: 'male',
              clinical_status: 'affected',
              carrier_status: 'unknown',
            },
            father_id: null,
            mother_id: null,
            hpo_annotations: mockApiState.hpoAnnotations,
            impact: {
              sample_id: 'S1',
              pedigree_references: {},
              data_counts: {},
              affected_analysis_scopes: [],
              stale_analysis_scopes: [],
              warnings: [],
              destructive: false,
              requires_manual_recalculation: false,
            },
          },
        });
      }
      if (url === '/hpo/search') {
        return Promise.resolve({
          data: [{ hpo_id: 'HP:0001250', label: 'Seizure', definition: null, is_obsolete: false }],
        });
      }
      if (url.startsWith('/families/F1/structural-variants')) {
        return Promise.resolve({ data: { total: mockApiState.structuralVariantTotal, variants: [] } });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { total: mockApiState.smallVariantTotal, variants: [] } });
      }
      if (url.split('?')[0] === '/families/F1/small-variant-review-summary') {
        return Promise.resolve({
          data: {
            reviewed_variant_count: 3,
            note_count: 2,
            tag_counts: {
              review: 2,
              send_for_validation: 1,
              acmg_class_4: 1,
            },
          },
        });
      }
      if (url === '/families/F1/small-variant-tags') {
        return Promise.resolve({
          data: [
            {
              key: 'review',
              label: 'Review',
              group: 'collaboration',
              color: '#2563eb',
              sort_order: 10,
              scope: 'system',
              is_custom: false,
            },
            {
              key: 'send_for_validation',
              label: 'Send for validation',
              group: 'collaboration',
              color: '#b7791f',
              sort_order: 20,
              scope: 'system',
              is_custom: false,
            },
            {
              key: 'acmg_class_4',
              label: 'Likely pathogenic - class 4',
              group: 'classification',
              color: '#ea580c',
              sort_order: 120,
              scope: 'system',
              is_custom: false,
            },
            {
              key: 'needs_segmentation_review',
              label: 'Needs segmentation review',
              group: 'collaboration',
              color: '#7c3aed',
              sort_order: 25,
              scope: 'family',
              is_custom: true,
            },
          ],
        });
      }
      if (url.split('?')[0] === '/families/F1/structural-variant-review-summary') {
        return Promise.resolve({
          data: {
            reviewed_variant_count: 2,
            note_count: 1,
            tag_counts: {
              review: 1,
              needs_segmentation_review: 1,
            },
          },
        });
      }
      if (url === '/families/F1/pgt-analysis') {
        // A family with embryos and no indication: no embryo is called.
        return Promise.resolve({
          data: {
            indications: [],
            combined: [],
            copy_number: { longer_than: 10_000_000, embryos: [] },
            inputs: { haplotype_sources: [], blocks_outdated: false },
          },
        });
      }
      if (url === '/projects/summaries') {
        return Promise.resolve({
          data: [{ id: 'p1', name: 'Oncology pilot', species_id: 'sp1', assembly_id: 'asm1' }],
        });
      }
      if (url === '/species') {
        return Promise.resolve({
          data: [{ id: 'sp1', name: 'Homo sapiens', common_name: 'human' }],
        });
      }
      if (url === '/assemblies/sp1') {
        return Promise.resolve({
          data: [{ id: 'asm1', assembly_name: 'GRCh38', version: 'p14' }],
        });
      }
      if (url === '/family-statuses') {
        return Promise.resolve({
          data: [
            { id: 'st1', key: 'solved', label: 'Solved', color: '#1f9d57', sort_order: 10, is_active: true },
            {
              id: 'st2',
              key: 'analysis_in_progress',
              label: 'Analysis in progress',
              color: '#2f6fb0',
              sort_order: 50,
              is_active: true,
            },
          ],
        });
      }
      if (url === '/families/F1/assignable-users') {
        return Promise.resolve({ data: mockApiState.assignableUsers });
      }
      if (url.startsWith('/families/F1/repeat-expansions')) {
        return Promise.resolve({ data: { samples: [], loci: [], loci_count: mockApiState.repeatLociCount } });
      }
      if (url === '/families/F1/finding-review-summary') {
        return Promise.resolve({
          data: {
            repeat: { reviewed_count: 2, classified_count: 1, note_count: 1, tag_counts: { review: 2 } },
            paraphase: { reviewed_count: 0, classified_count: 0, note_count: 0, tag_counts: {} },
          },
        });
      }
      return Promise.resolve({ data: [] });
    }),
    put: vi.fn(),
    post: vi.fn(),
    delete: vi.fn(),
  },
}));

/** The page of family F1, at `url`. */
const renderPage = (url = '/families/F1') => renderFamilyRoute('/families/:familyId', url, <FamilyDetailPage />);
/** The family's page, its members table turned into the editor (an administrator's Edit members). */
const renderMembersEditor = async () => {
  localStorage.setItem('role', 'admin');
  renderPage();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit members' }));
};

describe('FamilyDetailPage', () => {
  beforeEach(() => {
    localStorage.clear();
    mockApiState.smallVariantTotal = 1;
    mockApiState.structuralVariantTotal = 1;
    mockApiState.hpoAnnotations = [];
    mockApiState.reviewedVariantChanges = [];
    mockApiState.members = [
      { sample_id: 'S1', role: 'proband', affected: true, sex: 'male' },
    ];
    mockApiState.relationships = [];
    mockApiState.analysisType = null;
    mockApiState.readOnly = false;
    mockApiState.assignableUsers = [ANN, BOB];
    mockApiState.repeatLociCount = 0;
    mockApiState.analysesMetadata = null;
    vi.mocked(api.put).mockReset();
    vi.mocked(api.post).mockReset();
    vi.mocked(api.delete).mockReset();
  });

  it('shows the analysis-pipeline settings last, collapsed', async () => {
    renderPage();

    // The pipeline block is recorded on the family at package import. The panel is a
    // closed <details> here, so its content is in the DOM but not shown until opened.
    const panel = await screen.findByTestId('pipeline-settings');
    expect((panel as HTMLDetailsElement).open).toBe(false);
    expect(panel).toHaveTextContent('GRCh38');
    expect(panel).toHaveTextContent('deepvariant');
    // Last on the page: context for what is above it, not a starting point.
    const members = screen.getByText('Family members').closest('section');
    expect(members).not.toBeNull();
    expect(members!.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('names the reviewed variants whose data an overwrite import changed', async () => {
    mockApiState.reviewedVariantChanges = [
      reviewedVariantChange({
        status: 'gone',
        changes: ['clair3: no longer called (was S1 0/1)'],
        class_shown: 'Likely pathogenic - class 4',
        tags: ['acmg_class_4'],
      }),
    ];
    renderPage();

    const notice = (await screen.findByText(/An overwrite import changed the data of 1 reviewed variant/)).closest('section')!;
    expect(notice).toHaveTextContent('1-1000-A-G: not in the data now — clair3: no longer called (was S1 0/1)');
  });

  it('lets a signed-in user change and save the family status', async () => {
    localStorage.setItem('role', 'viewer');
    vi.mocked(api.put).mockResolvedValue({
      data: {
        id: 'fam1',
        family_id: 'F1',
        requests: [], requested_panels: [],
        members: [{ sample_id: 'S1', role: 'proband', affected: true, sex: 'male' }],
        projects: ['p1'],
        indications: [],
        metadata: {},
        status: { key: 'solved', label: 'Solved', color: '#1f9d57' },
        assigned_to: { id: 'u1', username: 'ann', email: 'ann@example.com', first_name: 'Ann', last_name: 'Lee' },
        reviewed_by: null,
      },
    });
    renderPage();

    const statusSelect = (await screen.findByLabelText('Family status')) as HTMLSelectElement;
    await waitFor(() => expect(statusSelect.value).toBe('analysis_in_progress'));
    // Changing a picker auto-saves just that field (no explicit save button).
    fireEvent.change(statusSelect, { target: { value: 'solved' } });

    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith(
        '/families/F1/metadata',
        { status_key: 'solved', case_version: 'case-v1' },
      ),
    );
  });

  const renderFamily = () =>
    renderPage();

  const optionTexts = (select: HTMLElement) =>
    Array.from((select as HTMLSelectElement).options).map((option) => option.textContent);

  it("offers the family's analysts and administrators in the assignee and reviewer pickers", async () => {
    renderFamily();

    const assigned = await screen.findByRole('combobox', { name: 'Assigned to' });
    await waitFor(() => expect(optionTexts(assigned)).toEqual(['Unassigned', 'Ann Lee', 'Bob Ng']));
    expect(optionTexts(screen.getByRole('combobox', { name: 'Reviewed by' }))).toEqual([
      'Not reviewed',
      'Ann Lee',
      'Bob Ng',
    ]);
    // The family's own list, not every user of CoGA (a reader among them).
    expect(api.get).toHaveBeenCalledWith('/families/F1/assignable-users');
    expect(api.get).not.toHaveBeenCalledWith('/users');
    expect(assigned).not.toHaveAttribute('title');
  });

  it('keeps an assignee who is no longer eligible, marked, until it is changed', async () => {
    // Ann was assigned before she became a reader: the family's list no longer holds her.
    mockApiState.assignableUsers = [BOB];
    vi.mocked(api.put).mockResolvedValue({ data: { id: 'fam1', family_id: 'F1', requests: [], requested_panels: [], members: [], projects: ['p1'], indications: [] } });
    renderFamily();

    const assigned = await screen.findByRole('combobox', { name: 'Assigned to' });
    await waitFor(() => expect(assigned).toHaveDisplayValue('Ann Lee (not eligible)'));
    expect(assigned).toHaveValue('u1');
    expect(assigned).toBeEnabled();
    expect(assigned).toHaveAttribute('title', expect.stringMatching(/^Not eligible: .* It stays until you change it\.$/));
    expect(optionTexts(assigned)).toEqual(['Unassigned', 'Bob Ng', 'Ann Lee (not eligible)']);
    // Nobody chose her again: the reviewer picker offers the list alone.
    expect(optionTexts(screen.getByRole('combobox', { name: 'Reviewed by' }))).toEqual(['Not reviewed', 'Bob Ng']);
    expect(api.put).not.toHaveBeenCalled();

    fireEvent.change(assigned, { target: { value: 'u2' } });
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/families/F1/metadata', { assigned_to: 'u2', case_version: 'case-v1' }),
    );
  });

  it('says why the server refused an assignee, and keeps the stored one', async () => {
    vi.mocked(api.put).mockRejectedValue({
      isAxiosError: true,
      response: {
        status: 422,
        data: {
          detail:
            "Bob Ng cannot be assigned this case: they are a reader in this family's projects. Choose an analyst of one of the family's projects or an administrator.",
        },
      },
    });
    renderFamily();

    const assigned = await screen.findByRole('combobox', { name: 'Assigned to' });
    await waitFor(() => expect(assigned).toHaveValue('u1'));
    fireEvent.change(assigned, { target: { value: 'u2' } });

    expect(await screen.findByText(/Bob Ng cannot be assigned this case: they are a reader/)).toBeInTheDocument();
    await waitFor(() => expect(assigned).toHaveValue('u1'));
  });

  it('lets admins edit the indication from the family dashboard without structure edit controls', async () => {
    localStorage.setItem('role', 'admin');
    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    await waitForVariantWorkspaceReady();
    expect(screen.getByText(/GENE1/i)).toBeInTheDocument();
    expect(screen.getByText(/chr17:43,044,295-43,125,482/i)).toBeInTheDocument();
    expect(screen.getByText(/Oncology pilot/i)).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: /structural variants/i })
    ).toHaveAttribute('href', '/families/F1/structural-variants?project_id=p1');
    expect(
      screen.getByRole('link', { name: /small variants/i })
    ).toHaveAttribute('href', '/families/F1/small-variants?project_id=p1');
    // The indication is editable from the family dashboard for admins.
    expect(screen.getByRole('button', { name: 'Edit indication 1' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove indication 1' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add indication' })).toBeInTheDocument();
    // The members are read until an administrator turns the table into the editor.
    expect(screen.queryByLabelText('Carrier status for S1')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Edit members' })).toBeInTheDocument();
    // Curation is shown beneath each variant type's link, scoped to that type.
    await waitFor(() => {
      const smallVariantCuration = screen.getByLabelText(/small variant curation/i);
      expect(
        within(smallVariantCuration).getByText((_, element) => element?.textContent?.trim() === 'Reviewed 3'),
      ).toBeInTheDocument();
      expect(
        within(smallVariantCuration).getByText((_, element) => element?.textContent?.trim() === 'Notes 2'),
      ).toBeInTheDocument();
      expect(
        within(smallVariantCuration).getByText((_, element) => element?.textContent?.trim() === 'Review 2'),
      ).toBeInTheDocument();
      expect(
        within(smallVariantCuration).getByText(
          (_, element) => element?.textContent?.trim() === 'Send for validation 1',
        ),
      ).toBeInTheDocument();
      const structuralVariantCuration = screen.getByLabelText(/structural variant curation/i);
      expect(
        within(structuralVariantCuration).getByText((_, element) => element?.textContent?.trim() === 'Reviewed 2'),
      ).toBeInTheDocument();
      expect(
        within(structuralVariantCuration).getByText(
          (_, element) => element?.textContent?.trim() === 'Needs segmentation review 1',
        ),
      ).toBeInTheDocument();
    });
    // A tag's count opens its page searched on that one tag, in the project read.
    expect(
      within(screen.getByLabelText(/small variant curation/i)).getByRole('link', { name: 'Send for validation 1' }),
    ).toHaveAttribute('href', '/families/F1/small-variants?review_tag=send_for_validation&project_id=p1');
    expect(
      within(screen.getByLabelText(/structural variant curation/i)).getByRole('link', {
        name: 'Needs segmentation review 1',
      }),
    ).toHaveAttribute('href', '/families/F1/structural-variants?review_tag=needs_segmentation_review&project_id=p1');
  });

  it('does not expose ROI edit controls to non-admin viewers', async () => {
    localStorage.setItem('role', 'viewer');
    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    // ROI summary is visible, but the edit controls are admin-only.
    expect(screen.getByText(/chr17:43,044,295-43,125,482/i)).toBeInTheDocument();
    expect(
      screen.queryByPlaceholderText(/BRCA1 or chr17:43044295-43125482/i),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /save roi/i })).not.toBeInTheDocument();
  });

  // A variant workspace is offered only where the family has its data: never a link, nor a
  // button, to an empty one. The variant summary summarises every kind of variant data, so any
  // offers it; a NIPT family's data is its NIPT analysis.
  const WORKSPACES = {
    small: /small variants/i,
    structural: /structural variants/i,
    repeats: /repeat expansions/i,
    paraphase: /paraphase/i,
    mtDNA: /mtDNA analysis/i,
    nipt: /monogenic nipt/i,
    summary: /variant summary/i,
  };
  it.each([
    {
      family: 'without variant data',
      small: 0,
      structural: 0,
      analysisType: null,
      offered: {},
      noDataNote: true,
    },
    {
      family: 'whose analysis type is monogenic_nipt',
      small: 0,
      structural: 0,
      analysisType: 'monogenic_nipt',
      offered: { nipt: '/families/F1/nipt' },
      noDataNote: false,
    },
    {
      family: 'with small variants only',
      small: 2,
      structural: 0,
      analysisType: null,
      // The variant summary summarises every kind of variant data (PROD-1).
      offered: {
        small: '/families/F1/small-variants?project_id=p1',
        summary: '/families/F1/variant-summary?project_id=p1',
      },
      noDataNote: false,
    },
    {
      family: 'with structural variants only',
      small: 0,
      structural: 2,
      analysisType: null,
      offered: {
        structural: '/families/F1/structural-variants?project_id=p1',
        summary: '/families/F1/variant-summary?project_id=p1',
      },
      noDataNote: false,
    },
  ] as const)('offers a family $family only the workspaces backed by its data', async ({ small, structural, analysisType, offered, noDataNote }) => {
    mockApiState.smallVariantTotal = small;
    mockApiState.structuralVariantTotal = structural;
    mockApiState.analysisType = analysisType;
    localStorage.setItem('role', 'viewer');
    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    await waitForVariantWorkspaceReady();
    for (const [key, name] of Object.entries(WORKSPACES)) {
      const href = (offered as Record<string, string>)[key];
      if (href) {
        expect(screen.getByRole('link', { name })).toHaveAttribute('href', href);
      } else {
        expect(screen.queryByRole('link', { name })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
      }
    }
    // Told that no variant data is loaded only when none is, a NIPT analysis counting as data.
    if (noDataNote) expect(screen.getByText(/No variant data is loaded for this family yet/i)).toBeInTheDocument();
    else expect(screen.queryByText(/No variant data is loaded for this family yet/i)).not.toBeInTheDocument();
  });

  it('lays the analyses out as one row, curation below it and the family actions in the header', async () => {
    mockApiState.smallVariantTotal = 2;
    mockApiState.structuralVariantTotal = 2;
    localStorage.setItem('role', 'viewer');

    const { container } = renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    await waitForVariantWorkspaceReady();

    // One row of equal entries, in order; the variant summary comes last, at the row's
    // right end.
    const analyses = screen.getByRole('navigation', { name: 'Variant analyses' });
    expect(within(analyses).getAllByRole('link').map((link) => link.textContent?.trim())).toEqual([
      'Small variants',
      'Structural variants',
      'Variant summary',
    ]);
    for (const link of within(analyses).getAllByRole('link')) {
      expect(link).toHaveClass('family-module-link');
    }
    expect(within(analyses).getByRole('link', { name: 'Variant summary' })).toHaveClass('family-module-link--end');

    // The curation is its own block after the row, not interleaved with its links: its only
    // links are its tag counts.
    const curation = container.querySelector('.family-curation-summary') as HTMLElement;
    expect(curation).not.toBeNull();
    for (const link of within(curation).queryAllByRole('link')) {
      expect(link).toHaveClass('family-review-summary-chip');
    }
    expect(analyses.compareDocumentPosition(curation) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    // Sample QC and the report are family-level: in the header, beside the workflow fields.
    const actions = screen.getByRole('group', { name: 'Family actions' });
    expect(actions.closest('.page-top-card')).not.toBeNull();
    expect(within(actions).getAllByRole('link').map((link) => link.textContent?.trim())).toEqual([
      'Sample QC',
      'Report',
    ]);
    expect(within(actions).getByRole('link', { name: 'Sample QC' })).toHaveAttribute('href', '/families/F1/qc');
    expect(within(analyses).queryByRole('link', { name: /sample qc|report/i })).toBeNull();
  });

  it("reads the family's review tags once for all its curation lines", async () => {
    mockApiState.smallVariantTotal = 2;
    mockApiState.structuralVariantTotal = 2;
    mockApiState.repeatLociCount = 3;
    localStorage.setItem('role', 'viewer');
    vi.mocked(api.get).mockClear();
    renderPage();

    // Each line shows its tags by the label of that one list.
    for (const name of ['Small variant curation', 'Structural variant curation', 'Repeat expansions curation']) {
      const line = await screen.findByRole('group', { name });
      await waitFor(() => expect(within(line).getByText('Review')).toBeInTheDocument());
    }
    const asked = vi.mocked(api.get).mock.calls.filter(([url]) => url === '/families/F1/small-variant-tags');
    expect(asked).toHaveLength(1);
  });

  it('counts the repeat reviews on a curation line of their own', async () => {
    mockApiState.repeatLociCount = 3;
    localStorage.setItem('role', 'viewer');
    renderPage();

    const line = await screen.findByRole('group', { name: 'Repeat expansions curation' });
    await waitFor(() => expect(line).toHaveTextContent('Reviewed 2'));
    expect(line).toHaveTextContent('Classified 1');
    expect(line).toHaveTextContent('Notes 1');
    expect(within(line).getByText('Review')).toBeInTheDocument();
    // No Paraphase results: no line for them.
    expect(screen.queryByRole('group', { name: 'Paraphase curation' })).not.toBeInTheDocument();
  });

  // The monogenic and the conventional NIPT of each of two pregnancies: the small variants are the
  // monogenic NIPTs', the SVs the conventional NIPTs'. Each curation line counts one analysis's
  // reviews, the one the URL names or else the one imported last, and says which.
  it("names the analysis each curation line counts, and keeps the URL's analysis on the analyses' links", async () => {
    const record = (smallVariants: string[], structuralVariants: string[], registeredAt: string) => ({
      sources: {
        small_variants: smallVariants,
        structural_variants: structuralVariants,
        tracks: [],
        repeats: [],
        paraphase: [],
      },
      registered_at: registeredAt,
    });
    mockApiState.analysesMetadata = {
      analyses: ['conventional_nipt:ZW1', 'conventional_nipt:ZW2', 'monogenic_nipt:ZW1', 'monogenic_nipt:ZW2'],
      package_imports: {
        'monogenic_nipt:ZW1': record(['nipt_p1'], [], '2026-11-01T10:00:00'),
        'conventional_nipt:ZW1': record([], ['ccnv_p1'], '2026-11-02T10:00:00'),
        'monogenic_nipt:ZW2': record(['nipt_p2'], [], '2026-11-03T10:00:00'),
        'conventional_nipt:ZW2': record([], ['ccnv_p2'], '2026-11-04T10:00:00'),
      },
    };
    localStorage.setItem('role', 'viewer');
    renderPage(`/families/F1?analysis=${encodeURIComponent('monogenic_nipt:ZW1')}`);

    const small = await screen.findByRole('group', { name: 'Small variant curation' });
    expect(small).toHaveTextContent('Small variants (monogenic NIPT of pregnancy ZW1)');
    await waitFor(() => expect(small).toHaveTextContent('Reviewed 3'));
    const structural = screen.getByRole('group', { name: 'Structural variant curation' });
    // The URL names no analysis with SVs: the conventional NIPT imported last is counted.
    expect(structural).toHaveTextContent('Structural variants (conventional NIPT of pregnancy ZW2)');
    await waitFor(() => expect(structural).toHaveTextContent('Reviewed 2'));
    const asked = vi.mocked(api.get).mock.calls.map(([url]) => String(url));
    expect(asked).toContain('/families/F1/small-variant-review-summary?analysis=monogenic_nipt%3AZW1');
    expect(asked).toContain('/families/F1/structural-variant-review-summary?analysis=conventional_nipt%3AZW2');
    // The presence checks name the analyses too: neither reads across them.
    expect(asked).toContainEqual(expect.stringMatching(/structural-variants\?count_only=true.*analysis=conventional_nipt%3AZW2/));
    expect(asked).toContainEqual(expect.stringMatching(/small-variants\?count_only=true.*analysis=monogenic_nipt%3AZW1/));

    // The analyses' links keep the analysis read, where the page they open reads one. A
    // monogenic NIPT family's calls are read on the NIPT page: no Small variants link.
    await waitForVariantWorkspaceReady();
    const analyses = screen.getByRole('navigation', { name: 'Variant analyses' });
    expect(within(analyses).queryByRole('link', { name: 'Small variants' })).not.toBeInTheDocument();
    expect(within(analyses).getByRole('link', { name: 'Monogenic NIPT' })).toHaveAttribute(
      'href',
      '/families/F1/nipt?analysis=monogenic_nipt%3AZW1',
    );
    expect(within(analyses).getByRole('link', { name: 'Variant summary' })).toHaveAttribute(
      'href',
      '/families/F1/variant-summary?project_id=p1&analysis=monogenic_nipt%3AZW1',
    );
    // A tag count opens the tagged variants in the analysis its line counts; the monogenic NIPT's
    // calls have no list page with a tag search, so their counts open nothing.
    expect(within(small).queryAllByRole('link')).toHaveLength(0);
    expect(within(structural).getByRole('link', { name: 'Review 1' })).toHaveAttribute(
      'href',
      '/families/F1/structural-variants?review_tag=review&project_id=p1&analysis=conventional_nipt%3AZW2',
    );
  });

  it('offers the report but not Sample QC without small variants', async () => {
    mockApiState.smallVariantTotal = 0;
    mockApiState.structuralVariantTotal = 2;
    localStorage.setItem('role', 'viewer');

    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    await waitForVariantWorkspaceReady();

    const actions = screen.getByRole('group', { name: 'Family actions' });
    expect(within(actions).getByRole('link', { name: 'Report' })).toBeInTheDocument();
    expect(within(actions).queryByRole('link', { name: 'Sample QC' })).toBeNull();
    expect(screen.queryByLabelText(/small variant curation/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/structural variant curation/i)).toBeInTheDocument();
  });

  it("offers a PGT family's structural variants and no small-variant curation", async () => {
    // Its small variants are the imputed genotypes of its haplotypes; its SVs are the gain and
    // loss calls of its QDNAseq segments.
    mockApiState.analysisType = 'pgt';
    mockApiState.smallVariantTotal = 5;
    mockApiState.structuralVariantTotal = 2;
    localStorage.setItem('role', 'viewer');

    renderPage();

    const nav = await screen.findByRole('navigation', { name: 'Variant analyses' });
    await waitFor(() =>
      expect(within(nav).getByRole('link', { name: 'Structural variants' })).toHaveAttribute(
        'href',
        '/families/F1/structural-variants?project_id=p1',
      ),
    );
    await waitForVariantWorkspaceReady();
    expect(within(nav).queryByRole('link', { name: 'Small variants' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/small variant curation/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/structural variant curation/i)).toBeInTheDocument();
    const actions = screen.getByRole('group', { name: 'Family actions' });
    expect(within(actions).getAllByRole('link').map((link) => link.textContent)).toEqual(['Sample QC', 'Report']);
  });

  it('offers the report to a family with repeat expansions only', async () => {
    mockApiState.smallVariantTotal = 0;
    mockApiState.structuralVariantTotal = 0;
    mockApiState.repeatLociCount = 1;
    localStorage.setItem('role', 'viewer');

    renderPage();

    // A repeat locus marked Report is on the report, so the family reaches it; Sample QC
    // reads the small-variant genotypes, which this family has none of.
    const actions = await screen.findByRole('group', { name: 'Family actions' });
    expect(within(actions).getByRole('link', { name: 'Report' })).toHaveAttribute(
      'href',
      '/families/F1/report?project_id=p1',
    );
    expect(within(actions).queryByRole('link', { name: 'Sample QC' })).toBeNull();
  });

  it('gives the visualization links the same row look as the analyses', async () => {
    mockApiState.smallVariantTotal = 2;
    localStorage.setItem('role', 'viewer');

    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    await waitForVariantWorkspaceReady();

    // Genome, Chromosome, Circos and IGV are the same control as the analyses' row.
    const views = screen.getByRole('navigation', { name: 'Genome views' });
    for (const name of [/genome/i, /chromosome/i, /circos/i, /igv/i]) {
      expect(within(views).getByRole('link', { name })).toHaveClass('family-module-link');
    }
  });

  it('states the indication and its region on the title line and hides ROI markers off a PGT case', async () => {
    localStorage.setItem('role', 'viewer');
    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());

    // With a region set the card says so beside its own heading rather than below it.
    const heading = await screen.findByText('Indication');
    const headline = heading.closest('.family-roi-headline') as HTMLElement;
    expect(headline).not.toBeNull();
    expect(within(headline).getByText('GENE1')).toBeInTheDocument();
    expect(within(headline).getByRole('link', { name: 'chr17:43,044,295-43,125,482' })).toBeInTheDocument();

    // This family has no embryo, so there are no phased markers to review.
    expect(screen.queryByRole('link', { name: /review roi markers/i })).not.toBeInTheDocument();
  });

  it('offers ROI markers on a PGT case', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'S1', role: 'mother', affected: false, sex: 'female' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'unknown' },
    ];
    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    expect(await screen.findByRole('link', { name: /review roi markers/i })).toHaveAttribute(
      'href',
      '/families/F1/roi-markers/1?project_id=p1',
    );
  });

  // The embryo calls the backend makes (GET /families/{id}/pgt-analysis), as a sign-out freezes
  // them: the page shows each embryo's call at each indication, with its warnings, and its calls
  // read together, as served. The rules behind the calls are tested in
  // backend/tests/test_pgt_embryo_calls.py, the combined call in test_pgt_analysis.py.
  const pgtAnalysis = (
    embryos: ({ sample: string; call: string | null } & Record<string, unknown>)[],
    indication: Record<string, unknown> = {},
    overrides: Record<string, unknown> = {},
  ): Record<string, unknown> => {
    const called = embryos.map((embryo) => ({
      sex: 'female',
      roi_not_covered: false,
      undecided_sides: [],
      sex_dependent: null,
      one_side: null,
      inherited: [],
      recombinations: [],
      qc: null,
      qc_verdict: null,
      mixed_homologs: [],
      markers_off_block: [],
      sides_without_markers: [],
      ...embryo,
    }));
    return {
      indications: [
        {
          position: 1,
          label: 'GENE1',
          region_of_interest: { query: 'GENE1', label: 'GENE1', source: 'gene', chrom: '17', start: 43044295, end: 43125482 },
          window: { chrom: '17', start: 42044295, end: 44125482 },
          inheritance_model: 'AD',
          clear_donor: null,
          causal_variants: [],
          causal_variants_outside: [],
          members: [],
          disease_haplotype_resolved: true,
          disease_haplotypes: [{ origin: 'paternal', homolog: '1', kind: 'dominant', read_from: [] }],
          contradictions: [],
          gated_members: [],
          unused_relatives: [],
          carrier_tests_of: [],
          phase_corrections: [],
          embryos: called,
          blocks_read: 0,
          blocks_digest: null,
          markers_truncated: false,
          ...indication,
        },
      ],
      combined: called.map((embryo) => ({
        sample: embryo.sample,
        sex: embryo.sex,
        call: embryo.call ?? null,
        indications: embryo.call ? [1] : [],
      })),
      copy_number: {
        longer_than: 10_000_000,
        embryos: called.map(({ sample }) => pgtEmbryoCopyNumber({ sample: String(sample) })),
      },
      inputs: { haplotype_sources: [], blocks_outdated: false },
      rules: {
        window_flank: 1_000_000,
        recombination_flank: 250_000,
        phase_switch_uncertainty: 2_000_000,
        qc_thresholds: {
          min_informative_sites: 50,
          max_mendel_rate: 0.02,
          min_markers_per_flank: 6,
          max_marker_discordance: 0.1,
          min_discordance_markers: 20,
        },
      },
      ...overrides,
    };
  };

  const renderWithAnalysis = (analysis: Record<string, unknown> | Error) => {
    const get = api.get as unknown as Mock;
    const working = get.getMockImplementation()!;
    get.mockImplementation((url: string, config?: unknown) =>
      url === '/families/F1/pgt-analysis'
        ? analysis instanceof Error
          ? Promise.reject(analysis)
          : Promise.resolve({ data: analysis })
        : working(url, config),
    );
    renderPage();
    return () => get.mockImplementation(working);
  };

  // An embryo's row in the Embryo results table, and its cells: its call at indication 1, then
  // its calls read together and its copy number (EmbryoCopyNumber.test.tsx).
  const embryoRow = async (sampleId: string) =>
    (await screen.findByRole('rowheader', { name: sampleId })).closest('tr') as HTMLElement;
  const callAt = async (sampleId: string) => within(await embryoRow(sampleId)).getAllByRole('cell')[0];

  it("leaves an embryo uncalled where its markers mix both of a parent's homologs, and says why", async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis([
        {
          sample: 'E1',
          call: 'uninformative',
          mixed_homologs: ['paternal'],
          markers_off_block: [],
          qc: {
            informative_sites: 300,
            mendel_errors: 0,
            mendel_rate: 0,
            paternal_markers: 120,
            maternal_markers: 110,
            paternal_markers_left: 60,
            paternal_markers_right: 60,
            maternal_markers_left: 55,
            maternal_markers_right: 55,
            paternal_discordance: 0.3,
            maternal_discordance: 0.01,
            paternal_block_markers: 0,
            maternal_block_markers: 0,
            paternal_block_discordance: 0,
            maternal_block_discordance: 0,
          },
          qc_verdict: { status: 'pass', sides: ['paternal'], findings: [] },
        },
      ]),
    );
    try {
      const e1 = await callAt('E1');
      expect(await within(e1).findByText('Uninformative')).toHaveClass('segregation-badge--uninformative');
      expect(
        within(e1).getByRole('button', { name: /mix both of the father's homologs \(30% of 120 markers .*above 10%\)/ }),
      ).toHaveTextContent('⚠ both homologs');
      // The reason is the markers, not an unresolved haplotype: no second, wrong reason.
      expect(within(e1).queryByText('⚠ uninformative')).not.toBeInTheDocument();
    } finally {
      restore();
    }
  });

  it('leaves an embryo uncalled where its markers near the ROI are off its block, and says why', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis([
        {
          sample: 'E1',
          call: 'uninformative',
          markers_off_block: ['paternal'],
          qc: {
            informative_sites: 300,
            mendel_errors: 0,
            mendel_rate: 0,
            paternal_markers: 120,
            maternal_markers: 110,
            paternal_markers_left: 60,
            paternal_markers_right: 60,
            maternal_markers_left: 55,
            maternal_markers_right: 55,
            paternal_discordance: 0.02,
            maternal_discordance: 0.01,
            paternal_block_markers: 50,
            maternal_block_markers: 45,
            paternal_block_discordance: 0.9,
            maternal_block_discordance: 0,
          },
          qc_verdict: { status: 'pass', sides: ['paternal'], findings: [] },
        },
      ]),
    );
    try {
      const e1 = await callAt('E1');
      expect(await within(e1).findByText('Uninformative')).toHaveClass('segregation-badge--uninformative');
      expect(
        within(e1).getByRole('button', { name: /disagree with its haplotype block on the father's side \(90% of 50 markers off the block; above 10%\)/ }),
      ).toHaveTextContent('⚠ markers off block');
      expect(within(e1).queryByText('⚠ both homologs')).not.toBeInTheDocument();
      expect(within(e1).queryByText('⚠ uninformative')).not.toBeInTheDocument();
    } finally {
      restore();
    }
  });

  it('calls no embryo without a single marker on a side its call reads, and does not say a call stands', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis([
        {
          sample: 'E1',
          call: 'uninformative',
          sides_without_markers: ['paternal'],
          qc_verdict: {
            status: 'warning',
            sides: ['paternal'],
            findings: [{ measure: 'informative_sites', value: 0, threshold: 50, flank: null }],
          },
        },
      ]),
    );
    try {
      const e1 = await callAt('E1');
      expect(await within(e1).findByText('Uninformative')).toHaveClass('segregation-badge--uninformative');
      expect(
        within(e1).getByRole('button', { name: /^This embryo has no marker on the father's side at the ROI or its flanks/ }),
      ).toHaveTextContent('⚠ no markers');
      expect(within(e1).queryByText('⚠ uninformative')).not.toBeInTheDocument();
      expect(within(e1).getByRole('button', { name: /does not meet its thresholds/ })).toHaveAccessibleName(
        'The phasing QC at the ROI does not meet its thresholds: 0 informative sites (fewer than 50). Review the ROI markers.',
      );
    } finally {
      restore();
    }
  });

  it.each([
    { resolved: true, said: /^⚠ GENE1: Haplotype block not used for the disease haplotype: AUNT\. AUNT has 3 markers/, chips: 0 },
    { resolved: false, said: /^⚠ GENE1: No disease haplotype is resolved at the ROI, .*: AUNT has 3 markers/, chips: 1 },
  ])('names a relative the calls do not rest on (resolved without her: $resolved)', async ({ resolved, said, chips }) => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'MOTHER', role: 'mother', affected: true, sex: 'female' },
      { sample_id: 'AUNT', role: 'relative', affected: true, sex: 'female' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis([{ sample: 'E1', call: resolved ? 'unaffected_non_carrier' : 'uninformative' }], {
        disease_haplotype_resolved: resolved,
        unused_relatives: [
          { sample: 'AUNT', side: 'maternal', reason: 'too_few_markers', flank: 'left', markers: 3, discordance: null },
        ],
      }),
    );
    try {
      expect(await screen.findByText((_, node) => node?.tagName === 'P' && said.test(node.textContent ?? ''))).toHaveAttribute(
        'role',
        'note',
      );
      expect(within(await callAt('E1')).queryAllByText('⚠ reference markers')).toHaveLength(chips);
    } finally {
      restore();
    }
  });

  it('calls no embryo where a member the disease haplotype is read from is off its block, and says why', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'INDEX', role: 'proband', affected: true, sex: 'female' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis([{ sample: 'E1', call: 'uninformative' }], {
        disease_haplotype_resolved: false,
        disease_haplotypes: [],
        gated_members: [
          {
            sample: 'INDEX',
            qc: {
              informative_sites: 300,
              mendel_errors: 0,
              mendel_rate: 0,
              paternal_markers: 120,
              maternal_markers: 110,
              paternal_markers_left: 60,
              paternal_markers_right: 60,
              maternal_markers_left: 55,
              maternal_markers_right: 55,
              paternal_discordance: 0.02,
              maternal_discordance: 0.01,
              paternal_block_markers: 50,
              maternal_block_markers: 45,
              paternal_block_discordance: 0.9,
              maternal_block_discordance: 0,
            },
            mixed_homologs: [],
            markers_off_block: ['paternal'],
            sides_without_markers: [],
          },
        ],
      }),
    );
    try {
      const reason = /^No disease haplotype is resolved at the ROI, so no embryo is called: INDEX's markers near the ROI disagree with its haplotype block on the father's side \(90% of 50 markers off the block; above 10%\)/;
      // Said once for the indication, and on each embryo's call there.
      expect(
        await screen.findByText(
          (_, node) => node?.tagName === 'P' && /^⚠ GENE1: No disease haplotype is resolved/.test(node.textContent ?? ''),
        ),
      ).toHaveAttribute('role', 'note');
      const e1 = await callAt('E1');
      expect(within(e1).getByText('Uninformative')).toHaveClass('segregation-badge--uninformative');
      expect(within(e1).getByRole('button', { name: reason })).toHaveTextContent('⚠ reference markers');
      // The reason is the member's markers: no second, generic reason.
      expect(within(e1).queryByText('⚠ uninformative')).not.toBeInTheDocument();
    } finally {
      restore();
    }
  });

  // The embryos' recombination and uninformative warnings come with the calls: a
  // failed request is not an embryo without warnings.
  it('says the embryo calls could not be loaded, and shows none, when they fail', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'S1', role: 'mother', affected: false, sex: 'female' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'unknown' },
    ];
    const restore = renderWithAnalysis(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));
    try {
      expect(await screen.findByText(/Could not load the embryo calls — this is not an empty result/)).toHaveTextContent(
        /calls, and any recombination or uninformative warning, are not shown/,
      );
      // No table of calls: no embryo reads as one without warnings.
      expect(screen.queryByRole('rowheader', { name: 'E1' })).not.toBeInTheDocument();
    } finally {
      restore();
    }
  });

  it('asks for the embryo calls only for a family with embryos', async () => {
    localStorage.setItem('role', 'viewer');
    (api.get as unknown as Mock).mockClear();
    const restore = renderWithAnalysis(pgtAnalysis([]));
    try {
      await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
      await waitForVariantWorkspaceReady();
      expect((api.get as unknown as Mock).mock.calls.some(([url]) => url === '/families/F1/pgt-analysis')).toBe(false);
    } finally {
      restore();
    }
  });

  // A row per embryo, a column per indication and the calls read together, the worst winning:
  // the combined call names the indications whose call it is.
  it("shows each embryo's call at each indication and its calls read together", async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
      { sample_id: 'E2', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis([
        { sample: 'E1', call: 'carrier' },
        { sample: 'E2', call: 'unaffected_non_carrier' },
      ]),
    );
    try {
      const table = await screen.findByRole('table', { name: 'Embryo results' });
      expect(within(table).getAllByRole('columnheader').map((header) => header.textContent)).toEqual([
        'Embryo',
        'GENE1 AD',
        'Combined (indications only)',
        'Copy number',
        'Conclusion (analyst)',
      ]);
      const [, e1Combined] = within(await embryoRow('E1')).getAllByRole('cell');
      expect(within(e1Combined).getByText('Carrier')).toHaveClass('segregation-badge--carrier');
      expect(within(e1Combined).getByText('GENE1')).toBeInTheDocument();
      const [, e2Combined] = within(await embryoRow('E2')).getAllByRole('cell');
      expect(within(e2Combined).getByText('Unaffected')).toHaveClass('segregation-badge--unaffected_non_carrier');
      expect(within(e2Combined).getByText('1 of 1')).toBeInTheDocument();
      // The haplotype the column's calls were made against; no reading of the pipeline's was imported.
      expect(
        within(within(table).getByRole('row', { name: /^Disease haplotype/ })).getAllByRole('cell')[0],
      ).toHaveTextContent('P2 (dominant)');
      expect(screen.queryByText(/The PGT pipeline read/)).not.toBeInTheDocument();
      // The calls are in the Embryo results table alone, not in the Family members table.
      const members = screen.getByRole('heading', { name: 'Family members' }).closest('section') as HTMLElement;
      expect(within(members).queryByText('Carrier')).not.toBeInTheDocument();
    } finally {
      restore();
    }
  });

  it("shows the PGT pipeline's own reading of the parent's haplotypes under the calls", async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis({
      ...pgtAnalysis([{ sample: 'E1', call: 'uninformative' }], {
        disease_haplotype_resolved: false,
        disease_haplotypes: [],
      }),
      pipeline_reading: {
        parent: 'FATHER',
        haplotypes: [{ haplotype: 'H1', affected: 0, normal: 500 }],
        conclusion: 'FATHER: H1 is normal haplotype and H2 is affected haplotype.',
      },
    });
    try {
      expect(await screen.findByRole('row', { name: 'Disease haplotype none resolved' })).toBeInTheDocument();
      expect(screen.getByText(/^The PGT pipeline read/)).toHaveTextContent(
        'Its conclusion: “FATHER: H1 is normal haplotype and H2 is affected haplotype.” Sites shared with the index’s affected and normal haplotype: H1 0 and 500. This is a second reading of the same genotypes, not independent proof.',
      );
    } finally {
      restore();
    }
  });

  it('says an embryo was not called at an indication without a region of interest, and gives no combined call', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis([{ sample: 'E1', call: null }], { region_of_interest: null, window: null, disease_haplotype_resolved: false }),
    );
    try {
      const [atGene, combined] = within(await embryoRow('E1')).getAllByRole('cell');
      // The reason is the word's tip, read once it has focus.
      const notCalled = within(atGene).getByText('not called');
      fireEvent.focus(notCalled);
      expect(notCalled).toHaveAccessibleDescription('Not called: the indication has no region of interest.');
      expect(within(combined).getByText('not called')).toBeInTheDocument();
      expect(within(combined).queryByText(/Unaffected|Uninformative/)).not.toBeInTheDocument();
    } finally {
      restore();
    }
  });

  // Its gains and losses stand all the same: no indication is read for them.
  it('says the family has no indication, so no embryo is called', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis({ ...pgtAnalysis([{ sample: 'E1', call: null }]), indications: [] });
    try {
      expect(await screen.findByText('The family has no indication, so no embryo is called.')).toBeInTheDocument();
      const [combined, copyNumber] = within(await embryoRow('E1')).getAllByRole('cell');
      expect(combined).toHaveTextContent('not called');
      expect(copyNumber).toHaveTextContent('None of more than 10 Mb called');
      expect(screen.queryByRole('row', { name: /^Disease haplotype/ })).not.toBeInTheDocument();
    } finally {
      restore();
    }
  });

  // Blocks built for another pedigree or other sexes: the page warns, and each embryo's
  // uninformative call says why.
  it('warns that the haplotype blocks are outdated and says so beside each embryo', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis(
        [{ sample: 'E1', call: 'uninformative' }],
        { disease_haplotype_resolved: false, disease_haplotypes: [], blocks_read: 4, blocks_digest: 'abc' },
        { inputs: { haplotype_sources: [], blocks_outdated: true } },
      ),
    );
    try {
      const warning =
        "The haplotype blocks were built for another pedigree or other sexes than the family's, so no embryo is called from them: import the phased genotypes again.";
      expect(await screen.findByText(`⚠ ${warning}`)).toHaveClass('status-note--warning');
      const e1 = await callAt('E1');
      expect(await within(e1).findByText('Uninformative')).toHaveClass('segregation-badge--uninformative');
      expect(within(e1).getByRole('button', { name: warning })).toHaveTextContent('⚠ uninformative');
    } finally {
      restore();
    }
  });

  it('says that the calls may still change while a relative of unknown degree is not read yet', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [{ sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' }];
    const restore = renderWithAnalysis(
      pgtAnalysis([{ sample: 'E1', call: 'unaffected_non_carrier' }], {}, { relatives_unread: true }),
    );
    try {
      expect(await screen.findByText(/a relative of unknown degree is not read again yet/)).toHaveClass('status-note--warning');
      expect(await within(await callAt('E1')).findByText('Unaffected')).toBeInTheDocument();
    } finally {
      restore();
    }
  });

  // No data at the ROI is not an unaffected embryo: an embryo whose haplotype has no block over
  // the ROI reads uninformative, never "Unaffected".
  it('reads an embryo the backend calls uninformative for missing data as such, not unaffected', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
      { sample_id: 'E2', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis([
        { sample: 'E1', call: 'uninformative', roi_not_covered: true },
        { sample: 'E2', call: 'unaffected_non_carrier' },
      ]),
    );
    try {
      const e1 = await callAt('E1');
      expect(await within(e1).findByText('Uninformative')).toHaveClass('segregation-badge--uninformative');
      expect(within(e1).queryByText('Unaffected')).not.toBeInTheDocument();
      // The warning says why: this embryo's data, not an unresolved disease haplotype.
      expect(
        within(e1).getByRole('button', { name: /this embryo's haplotype does not cover the ROI/i }),
      ).toHaveTextContent('⚠ uninformative');

      // An embryo seen across the ROI keeps its call.
      expect(within(await callAt('E2')).getByText('Unaffected')).toHaveClass(
        'segregation-badge--unaffected_non_carrier',
      );
    } finally {
      restore();
    }
  });

  it('says when no disease haplotype was resolved, and warns of a recombination near the ROI', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
      { sample_id: 'E2', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis(
        [
          { sample: 'E1', call: 'uninformative' },
          { sample: 'E2', call: 'uninformative', recombinations: [43_100_000] },
        ],
        { disease_haplotype_resolved: false, disease_haplotypes: [] },
      ),
    );
    try {
      const e1 = await callAt('E1');
      const e2 = await callAt('E2');
      // The recombination does not take the place of the reason.
      for (const call of [e1, e2]) {
        expect(
          await within(call).findByRole('button', { name: /No disease haplotype could be resolved at the ROI/ }),
        ).toHaveTextContent('⚠ uninformative');
      }
      expect(within(e1).queryByText('⚠ recombination')).not.toBeInTheDocument();
      expect(within(e2).getByRole('button', { name: /A recombination falls inside or close to the ROI/ })).toHaveTextContent(
        '⚠ recombination',
      );
    } finally {
      restore();
    }
  });

  // X-linked recessive: an embryo whose sex is not recorded and which carries the mother's
  // risk X is affected if male and a carrier if female: its badge never reads "Carrier".
  it("does not call an X-linked embryo of unrecorded sex a carrier when a son would be affected", async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'SON', role: 'proband', affected: true, sex: 'male' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'unknown' },
      { sample_id: 'E2', role: 'embryo', affected: false, sex: 'unknown' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis(
        [
          {
            sample: 'E1',
            sex: 'und',
            call: 'affected_or_at_risk',
            sex_dependent: { if_male: 'affected_or_at_risk', if_female: 'carrier' },
          },
          { sample: 'E2', sex: 'und', call: 'unaffected_non_carrier' },
        ],
        {
          inheritance_model: 'XLR',
          disease_haplotypes: [{ origin: 'maternal', homolog: '1', kind: 'x-linked', read_from: [] }],
        },
      ),
    );
    try {
      const e1 = await callAt('E1');
      expect(await within(e1).findByText('Affected / at risk')).toHaveClass('segregation-badge--affected_or_at_risk');
      expect(within(e1).queryByText('Carrier')).not.toBeInTheDocument();
      // The warning gives both calls, so recording the sex resolves it.
      const bothCalls = /sex is not recorded.*affected \/ at risk if male, carrier if female/i;
      expect(within(e1).getByRole('button', { name: bothCalls })).toHaveTextContent('⚠ sex unknown');

      // The other maternal X is unaffected whatever the sex: no warning.
      const e2 = await callAt('E2');
      expect(within(e2).getByText('Unaffected')).toHaveClass('segregation-badge--unaffected_non_carrier');
      expect(within(e2).queryByText('⚠ sex unknown')).not.toBeInTheDocument();
    } finally {
      restore();
    }
  });

  // A parent's phase switch the blocks undid lies next to the ROI: the embryos' calls stand,
  // but where the phase switched is known only to within the children's switches.
  it("warns on every embryo when a parent's phase was corrected next to the ROI", async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'DAD', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'KID', role: 'proband', affected: true, sex: 'female' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
      { sample_id: 'E2', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis(
        [
          { sample: 'E1', call: 'affected_or_at_risk' },
          { sample: 'E2', call: 'unaffected_non_carrier' },
        ],
        {
          phase_corrections: [
            { parent: 'DAD', side: 'father', chr: '7', position: 30_400_000, end: 30_450_000, children_switching: 3, children: 3 },
          ],
        },
      ),
    );
    try {
      for (const embryo of ['E1', 'E2']) {
        const row = await callAt(embryo);
        const warning = await within(row).findByRole('button', { name: /Phase corrected: 3 of 3 children switched together on the father's side/ });
        expect(warning).toHaveTextContent('⚠ phase corrected');
      }
      // The call itself stands: E1 shares the affected haplotype, E2 does not.
      expect(within(await callAt('E1')).getByText('Affected / at risk')).toBeInTheDocument();
      expect(within(await callAt('E2')).getByText('Unaffected')).toBeInTheDocument();
    } finally {
      restore();
    }
  });

  // The owner's decision of 2026-10-20: an embryo call whose phasing QC at the ROI does not meet
  // its thresholds (backend/app/services/pgt_embryo_qc.py) gets a clear warning beside it; the
  // call stays shown and the analyst decides.
  it('warns beside an embryo call whose phasing QC does not meet its thresholds, and keeps the call', async () => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
      { sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' },
      { sample_id: 'E2', role: 'embryo', affected: false, sex: 'female' },
      { sample_id: 'E3', role: 'embryo', affected: false, sex: 'female' },
    ];
    const restore = renderWithAnalysis(
      pgtAnalysis([
        {
          sample: 'E1',
          call: 'affected_or_at_risk',
          qc: {
            informative_sites: 6,
            mendel_errors: 1,
            mendel_rate: 1 / 6,
            paternal_markers: 9,
            maternal_markers: 3,
            paternal_markers_left: 3,
            paternal_markers_right: 6,
            maternal_markers_left: 1,
            maternal_markers_right: 2,
          },
          qc_verdict: {
            status: 'warning',
            sides: ['paternal'],
            findings: [
              { measure: 'informative_sites', value: 6, threshold: 50, flank: null },
              { measure: 'mendel_rate', value: 1 / 6, threshold: 0.02, flank: null },
              { measure: 'paternal_markers', value: 3, threshold: 6, flank: 'left' },
            ],
          },
        },
        { sample: 'E2', call: 'unaffected_non_carrier', qc_verdict: { status: 'pass', sides: ['paternal'], findings: [] } },
        { sample: 'E3', call: 'uninformative', qc_verdict: { status: 'not_counted', sides: ['paternal'], findings: [] } },
      ]),
    );
    try {
      const e1 = await callAt('E1');
      // The call is shown as made, with the warning beside it.
      expect(await within(e1).findByText('Affected / at risk')).toHaveClass('segregation-badge--affected_or_at_risk');
      // In words, not colour alone: the chip says it, and its accessible name names each
      // measure with its value and its threshold.
      const warning = within(e1).getByRole('button', { name: /The phasing QC at the ROI does not meet its thresholds/ });
      expect(warning).toHaveTextContent('⚠ phasing QC');
      expect(warning).toHaveAccessibleName(
        "The phasing QC at the ROI does not meet its thresholds: 6 informative sites (fewer than 50); Mendelian error rate 16.7% (above 2%); 3 markers on the father's side left of the ROI (fewer than 6). The call stands: review the ROI markers before relying on it.",
      );

      // A QC that meets its thresholds raises nothing.
      const e2 = await callAt('E2');
      expect(within(e2).getByText('Unaffected')).toBeInTheDocument();
      expect(within(e2).queryByText(/phasing QC|QC not counted/)).not.toBeInTheDocument();

      // A QC that was not counted is no pass: no call is made, for that reason alone.
      const e3 = await callAt('E3');
      expect(within(e3).getByText('Uninformative')).toBeInTheDocument();
      expect(within(e3).queryByText('⚠ uninformative')).not.toBeInTheDocument();
      expect(
        within(e3).getByRole('button', {
          name: /QC at the ROI was not counted \(the embryo is not recorded as a child of the couple\), so nothing checks a call there and none is made/,
        }),
      ).toHaveTextContent('⚠ QC not counted');
    } finally {
      restore();
    }
  });

  // An uncounted QC beside another reason for no call: both are true, so both are shown.
  it.each<[string, Record<string, unknown>, Record<string, unknown>, RegExp]>([
    [
      'its haplotype does not cover the ROI',
      { roi_not_covered: true, qc_verdict: { status: 'not_counted', sides: ['paternal'], findings: [] } },
      {},
      /this embryo's haplotype does not cover the ROI/i,
    ],
    [
      'no disease haplotype was resolved',
      { qc_verdict: { status: 'not_counted', sides: [], findings: [] } },
      { disease_haplotype_resolved: false, disease_haplotypes: [] },
      /No disease haplotype could be resolved at the ROI/,
    ],
    [
      "only one parent's haplotype was resolved for a recessive disorder",
      {
        undecided_sides: ['maternal'],
        qc_verdict: { status: 'not_counted', sides: ['paternal'], findings: [] },
      },
      {
        inheritance_model: 'AR',
        disease_haplotypes: [{ origin: 'paternal', homolog: '1', kind: 'recessive-paternal', read_from: [] }],
      },
      /resolved at the ROI on the father's side only, and a recessive call needs both parents'/,
    ],
  ])('shows beside an uncounted QC that %s', async (_reason, embryo, indication, reason) => {
    localStorage.setItem('role', 'viewer');
    mockApiState.members = [{ sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' }];
    const restore = renderWithAnalysis(
      pgtAnalysis([{ sample: 'E1', call: 'uninformative', ...embryo }], indication),
    );
    try {
      const e1 = await callAt('E1');
      expect(await within(e1).findByRole('button', { name: reason })).toHaveTextContent('⚠ uninformative');
      expect(within(e1).getByRole('button', { name: /QC at the ROI was not counted/ })).toHaveTextContent(
        '⚠ QC not counted',
      );
    } finally {
      restore();
    }
  });

  // A failed request on the family page is said as such, never as missing data.
  describe('when a request fails', () => {
    const renderWithFailing = (matches: (url: string) => boolean) => {
      const get = api.get as unknown as Mock;
      const working = get.getMockImplementation()!;
      get.mockImplementation((url: string, config?: unknown) =>
        matches(url)
          ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
          : working(url, config),
      );
      renderPage();
      return () => get.mockImplementation(working);
    };

    it('shows a workspace whose presence check failed, and says the check failed', async () => {
      mockApiState.structuralVariantTotal = 0;
      const restore = renderWithFailing((url) => url.startsWith('/families/F1/structural-variants?count_only'));
      try {
        expect(
          await screen.findByText(/Could not load whether this family has structural variants — this is not an empty result/),
        ).toHaveTextContent(/Their links are shown, so you can open them/);
        // Unknown, not absent: the link is offered, and the check does not "run" for good.
        expect(screen.getByRole('link', { name: 'Structural variants' })).toBeInTheDocument();
        expect(screen.queryByText('Checking available family data…')).not.toBeInTheDocument();
      } finally {
        restore();
      }
    });

    it('offers the variant summary when the structural-variant check failed, even without small variants', async () => {
      mockApiState.smallVariantTotal = 0;
      const restore = renderWithFailing((url) => url.startsWith('/families/F1/structural-variants?count_only'));
      try {
        await screen.findByText(/Could not load whether this family has structural variants/);
        // Whether there is anything to summarise is unknown, so the page is offered to say so.
        expect(screen.getByRole('link', { name: 'Variant summary' })).toBeInTheDocument();
      } finally {
        restore();
      }
    });

    it('reads failed curation counts and HPO terms as unknown, not as none', async () => {
      const restore = renderWithFailing(
        (url) => url === '/families/F1/small-variant-review-summary' || url === '/families/F1/hpo',
      );
      try {
        const curation = await screen.findByLabelText('Small variant curation');
        await waitFor(() => expect(curation).toHaveTextContent('Reviewed —'));
        expect(curation).toHaveTextContent('Notes —');
        expect(await screen.findByText('could not be loaded')).toBeInTheDocument();
      } finally {
        restore();
      }
    });

    it('keeps the current status shown, and unchangeable, when the status list failed', async () => {
      const restore = renderWithFailing((url) => url === '/family-statuses');
      try {
        expect(await screen.findByText(/Could not load the status list — this is not an empty result/)).toHaveTextContent(
          /The current values are shown, and cannot be changed until it loads/,
        );
        const status = screen.getByRole('combobox', { name: 'Family status' });
        expect(status).toHaveValue('analysis_in_progress');
        expect(status).toHaveDisplayValue('Analysis in progress');
        expect(status).toBeDisabled();
      } finally {
        restore();
      }
    });

    it('marks no assignee as not eligible when the list of eligible users failed', async () => {
      const restore = renderWithFailing((url) => url === '/families/F1/assignable-users');
      try {
        expect(await screen.findByText(/Could not load the user list — this is not an empty result/)).toBeInTheDocument();
        const assigned = screen.getByRole('combobox', { name: 'Assigned to' });
        // Whether Ann is still eligible is unknown: she is shown as she is stored.
        expect(assigned).toHaveDisplayValue('Ann Lee');
        expect(assigned).toBeDisabled();
      } finally {
        restore();
      }
    });

    // A server error is not a family that does not exist.
    it('says the family could not be loaded, not that it was not found, and retries', async () => {
      const restore = renderWithFailing((url) => url === '/families/F1');
      try {
        expect(await screen.findByRole('heading', { name: 'Family could not be loaded' })).toBeInTheDocument();
        expect(screen.getByText('HTTP 500 This is a failed request, not a missing family.')).toBeInTheDocument();
        expect(screen.queryByText('Family not found')).not.toBeInTheDocument();
      } finally {
        restore();
      }
      fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
      expect(await screen.findByText(/Family F1/i)).toBeInTheDocument();
    });

    it('says the member details could not be loaded, instead of loading for good', async () => {
      const restore = renderWithFailing((url) => url === '/families/F1/members/S1');
      try {
        await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
        fireEvent.click(screen.getByRole('button', { name: 'S1' }));
        const dialog = await screen.findByRole('dialog', { name: /family member details/i });
        expect(
          await within(dialog).findByText(/Could not load the member's details — this is not an empty result/),
        ).toBeInTheDocument();
        expect(within(dialog).queryByText('Loading member details.')).not.toBeInTheDocument();
      } finally {
        restore();
      }
    });
  });

  it('shows HPO phenotype annotations in the family members overview', async () => {
    mockApiState.hpoAnnotations = [
      {
        id: 'hpo1',
        sample_id: 'S1',
        hpo_id: 'HP:0001250',
        label: 'Seizure',
        definition: 'A seizure phenotype.',
        status: 'present',
        onset: null,
        evidence: null,
        source: 'manual',
        note: 'Observed',
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ];
    localStorage.setItem('role', 'viewer');
    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    expect(screen.queryByRole('heading', { name: /phenotypes/i })).not.toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /hpo terms/i })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText('Seizure')).toBeInTheDocument();
      expect(screen.getByTitle(/HP:0001250: A seizure phenotype/i)).toBeInTheDocument();
    });
  });

  it('opens family member details with editable HPO controls for admins', async () => {
    mockApiState.hpoAnnotations = [
      {
        id: 'hpo1',
        sample_id: 'S1',
        hpo_id: 'HP:0001250',
        label: 'Seizure',
        definition: 'A seizure phenotype.',
        status: 'present',
        onset: null,
        evidence: null,
        source: 'manual',
        note: null,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ];
    localStorage.setItem('role', 'admin');
    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'S1' }));

    expect(await screen.findByRole('dialog', { name: /family member details/i })).toBeInTheDocument();
    expect(await screen.findByLabelText(/identifier/i)).toHaveValue('S1');
    expect(screen.getByLabelText('Affected status')).toHaveValue('affected');
    expect(screen.getByLabelText('Carrier status')).toHaveValue('unknown');
    // The same pedigree fields as the table's.
    for (const field of ['Father', 'Mother', 'Partner', 'Related to']) {
      expect(screen.getByLabelText(field)).toBeEnabled();
    }
    // No partner, so no couple to say anything of.
    expect(screen.queryByLabelText('Couple context')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /hpo phenotypes/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /add phenotype/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /remove member/i })).toBeInTheDocument();
  });

  /** What the server answers a structure save: the family as `members` leaves it. */
  const savedFamily = (members: unknown[], relationships: unknown[] = []) => ({
    data: {
      family: {
        id: 'fam1',
        family_id: 'F1',
        requests: [], requested_panels: [],
        members,
        relationships,
        structure_version: { version: 2 },
        pedigree: null,
        projects: ['p1'],
        metadata: {},
        indications: [],
      },
      warnings: [],
    },
  });
  const structurePayload = () =>
    vi.mocked(api.put).mock.calls.find(([url]) => url === '/families/F1/structure')?.[1] as {
      members: Array<Record<string, unknown>>;
      add_members: Array<Record<string, unknown>>;
      remove_members: string[];
      relationships: unknown;
    };

  it('edits a member in the dialog, shows the change in the table and saves it with the family members', async () => {
    localStorage.setItem('role', 'admin');
    vi.mocked(api.put).mockResolvedValueOnce(
      savedFamily([{ sample_id: 'S1', role: 'proband', affected: true, sex: 'male', carrier_status: 'carrier' }]),
    );
    const queryClient = createTestQueryClient();
    const invalidated = vi.spyOn(queryClient, 'invalidateQueries');
    renderFamilyRoute('/families/:familyId', '/families/F1', <FamilyDetailPage />, queryClient);

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'S1' }));
    fireEvent.change(await screen.findByLabelText('Carrier status'), { target: { value: 'carrier' } });
    // The change is the family members' edit already: closing the dialog keeps it, unasked.
    const confirm = vi.spyOn(window, 'confirm');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(confirm).not.toHaveBeenCalled();
    confirm.mockRestore();
    expect(screen.queryByRole('dialog', { name: /family member details/i })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Carrier status for S1')).toHaveValue('carrier');
    expect(screen.getByTitle('Changed, not saved yet')).toBeInTheDocument();
    expect(screen.getByText('1 member changed')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith(
        '/families/F1/structure',
        expect.objectContaining({
          change_reason: 'family_members_edit',
          add_members: [],
          remove_members: [],
          members: [expect.objectContaining({ sample_id: 'S1', carrier_status: 'carrier' })],
          // No link changed: the family's links stay as they are.
          relationships: null,
        }),
      ),
    );
    // The import's note of how a carrier status was derived is never sent, so it stays.
    expect(structurePayload().members[0]).not.toHaveProperty('carrier_evidence');
    expect(structurePayload().members[0]).not.toHaveProperty('new_sample_id');
    expect(await screen.findByText('Family members saved.')).toBeInTheDocument();
    expect(screen.queryByLabelText('Carrier status for S1')).not.toBeInTheDocument();
    // The admin inventory lists the same members, with their role, sex and status.
    expect(invalidated).toHaveBeenCalledWith({ queryKey: ['admin', 'data-inventory'] });
  });

  it("renames a member in the dialog and saves the new ID with the family's other changes", async () => {
    localStorage.setItem('role', 'admin');
    vi.mocked(api.put).mockResolvedValueOnce(savedFamily([{ sample_id: 'S1B', role: 'proband', affected: true, sex: 'male' }]));
    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'S1' }));
    fireEvent.change(await screen.findByLabelText(/identifier/i), { target: { value: 'S1B' } });
    fireEvent.keyDown(document, { key: 'Escape' });
    // The table names the member by its new ID, stored under the old one until the save.
    expect(screen.getByRole('button', { name: 'S1B' })).toHaveAttribute('title', expect.stringContaining('Stored as S1'));
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(structurePayload()).toBeDefined());
    expect(structurePayload().members).toEqual([expect.objectContaining({ sample_id: 'S1', new_sample_id: 'S1B' })]);
  });

  it('refuses to save a member renamed to the ID of another', async () => {
    mockApiState.members = [
      { sample_id: 'S1', role: 'proband', affected: true, sex: 'male' },
      { sample_id: 'S2', role: 'mother', affected: false, sex: 'female' },
    ];
    localStorage.setItem('role', 'admin');
    renderPage();

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'S1' }));
    fireEvent.change(await screen.findByLabelText(/identifier/i), { target: { value: 's2' } });
    fireEvent.keyDown(document, { key: 'Escape' });

    expect(screen.getByText('S1 and S2 would both be S2.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  });

  it('discards the edit, after asking, and reads the family as stored again', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await renderMembersEditor();
    expect(screen.getByText('No changes yet')).toBeInTheDocument();
    fireEvent.change(await screen.findByLabelText('Affected status for S1'), { target: { value: 'unaffected' } });
    expect(asksBeforeUnload()).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));

    expect(confirm).toHaveBeenCalledWith('Discard the changes to the family members?');
    expect(screen.queryByLabelText('Affected status for S1')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Edit members' })).toBeInTheDocument();
    expect(api.put).not.toHaveBeenCalled();
    expect(asksBeforeUnload()).toBe(false);
    confirm.mockRestore();
  });

  // The member dialog's own flows, opened from the family page.
  const openS1AsAdmin = async () => {
    localStorage.setItem('role', 'admin');
    renderPage();
    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'S1' }));
    const dialog = await screen.findByRole('dialog', { name: /family member details/i });
    // The member's details load after the dialog opens.
    await within(dialog).findByLabelText(/identifier/i);
    return dialog;
  };

  it('adds a phenotype to a member from the HPO search', async () => {
    vi.mocked(api.post).mockResolvedValueOnce({ data: {} });
    const dialog = await openS1AsAdmin();

    // A term is picked once the search has answered: type, then choose the match.
    fireEvent.change(within(dialog).getByLabelText('HPO term'), { target: { value: 'HP:000125' } });
    await waitFor(() =>
      expect(dialog.querySelector('datalist option[value]')).not.toBeNull(),
    );
    fireEvent.change(within(dialog).getByLabelText('HPO term'), { target: { value: 'HP:0001250' } });
    fireEvent.change(within(dialog).getByLabelText(/^note$/i), { target: { value: ' seen at 4 y ' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /add phenotype/i }));

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/families/F1/members/S1/hpo', {
        hpo_id: 'HP:0001250',
        status: 'present',
        source: 'manual',
        note: 'seen at 4 y',
      }),
    );
    expect(await within(dialog).findByText('Phenotype annotation saved.')).toBeInTheDocument();
    expect(within(dialog).getByLabelText('HPO term')).toHaveValue('');
  });

  it('says so when a phenotype cannot be saved', async () => {
    vi.mocked(api.post).mockRejectedValueOnce(new Error('boom'));
    const dialog = await openS1AsAdmin();
    fireEvent.change(within(dialog).getByLabelText('HPO term'), { target: { value: 'HP:000125' } });
    await waitFor(() => expect(dialog.querySelector('datalist option[value]')).not.toBeNull());
    fireEvent.change(within(dialog).getByLabelText('HPO term'), { target: { value: 'HP:0001250' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /add phenotype/i }));

    expect(await within(dialog).findByText(/boom|Failed to save phenotype annotation/)).toBeInTheDocument();
  });

  it('removes a phenotype from a member', async () => {
    mockApiState.hpoAnnotations = [
      {
        id: 'hpo1',
        sample_id: 'S1',
        hpo_id: 'HP:0001250',
        label: 'Seizure',
        definition: null,
        status: 'present',
        onset: null,
        evidence: null,
        source: 'manual',
        note: null,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ];
    vi.mocked(api.delete).mockResolvedValueOnce({ data: {} });
    const dialog = await openS1AsAdmin();

    fireEvent.click(await within(dialog).findByRole('button', { name: /^remove$/i }));

    await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/families/F1/hpo/hpo1'));
    expect(await within(dialog).findByText('Phenotype annotation removed.')).toBeInTheDocument();
  });

  // An analyst of the family's project, no admin, adds and removes phenotypes; a reader
  // sees them and the workflow fields but changes neither.
  const openS1As = async (role: string) => {
    localStorage.setItem('role', role);
    renderPage();
    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'S1' }));
    const dialog = await screen.findByRole('dialog', { name: /family member details/i });
    await within(dialog).findByLabelText(/identifier/i);
    return dialog;
  };
  const seizure = {
    id: 'hpo1',
    sample_id: 'S1',
    hpo_id: 'HP:0001250',
    label: 'Seizure',
    definition: null,
    status: 'present',
    onset: null,
    evidence: null,
    source: 'manual',
    note: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  };

  // A phenotype's status and note are changed in place; the term stays.
  const editSeizure = async (dialog: HTMLElement) => {
    fireEvent.click(await within(dialog).findByRole('button', { name: /^edit$/i }));
    return within(dialog).getByRole('group', { name: 'Edit HP:0001250 Seizure' });
  };

  it("changes a phenotype's status and note", async () => {
    mockApiState.hpoAnnotations = [{ ...seizure, note: 'from the referral' }];
    vi.mocked(api.put).mockResolvedValueOnce({ data: {} });
    const dialog = await openS1AsAdmin();
    const editor = await editSeizure(dialog);

    // It starts from what the phenotype holds.
    expect(within(editor).getByLabelText('Status')).toHaveValue('present');
    expect(within(editor).getByLabelText('Note')).toHaveValue('from the referral');
    fireEvent.change(within(editor).getByLabelText('Status'), { target: { value: 'absent' } });
    fireEvent.change(within(editor).getByLabelText('Note'), { target: { value: ' ruled out at 4 y ' } });
    fireEvent.click(within(editor).getByRole('button', { name: /save change/i }));

    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/families/F1/hpo/hpo1', { status: 'absent', note: 'ruled out at 4 y' }),
    );
    expect(await within(dialog).findByText('Phenotype annotation updated.')).toBeInTheDocument();
    expect(within(dialog).queryByRole('group', { name: /^edit /i })).not.toBeInTheDocument();
  });

  it('clears a phenotype note, and saves nothing until something changed', async () => {
    mockApiState.hpoAnnotations = [{ ...seizure, note: 'from the referral' }];
    vi.mocked(api.put).mockResolvedValueOnce({ data: {} });
    const dialog = await openS1AsAdmin();
    const editor = await editSeizure(dialog);
    const save = within(editor).getByRole('button', { name: /save change/i });

    expect(save).toBeDisabled();
    // Spaces alone change nothing.
    fireEvent.change(within(editor).getByLabelText('Note'), { target: { value: 'from the referral  ' } });
    expect(save).toBeDisabled();
    fireEvent.change(within(editor).getByLabelText('Note'), { target: { value: '' } });
    fireEvent.click(save);

    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/families/F1/hpo/hpo1', { status: 'present', note: null }),
    );
  });

  it('cancels a phenotype change without saving it', async () => {
    mockApiState.hpoAnnotations = [seizure];
    const dialog = await openS1AsAdmin();
    const editor = await editSeizure(dialog);

    fireEvent.change(within(editor).getByLabelText('Status'), { target: { value: 'unknown' } });
    fireEvent.click(within(editor).getByRole('button', { name: /cancel/i }));

    expect(within(dialog).queryByRole('group', { name: /^edit /i })).not.toBeInTheDocument();
    expect(api.put).not.toHaveBeenCalled();
  });

  it('says why a phenotype change is refused, and keeps it to correct', async () => {
    mockApiState.hpoAnnotations = [seizure];
    vi.mocked(api.put).mockRejectedValueOnce({
      response: { status: 409, data: { detail: 'An annotation with this HPO term and status already exists for this sample' } },
    });
    const dialog = await openS1AsAdmin();
    const editor = await editSeizure(dialog);

    fireEvent.change(within(editor).getByLabelText('Status'), { target: { value: 'absent' } });
    fireEvent.click(within(editor).getByRole('button', { name: /save change/i }));

    expect(
      await within(dialog).findByText(/already exists for this sample|Failed to update phenotype annotation/),
    ).toBeInTheDocument();
    expect(within(editor).getByLabelText('Status')).toHaveValue('absent');
  });

  it('asks before closing on a phenotype change not saved', async () => {
    mockApiState.hpoAnnotations = [seizure];
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const dialog = await openS1AsAdmin();
    const editor = await editSeizure(dialog);

    fireEvent.change(within(editor).getByLabelText('Status'), { target: { value: 'absent' } });
    fireEvent.keyDown(document, { key: 'Escape' });

    expect(confirm).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('dialog', { name: /family member details/i })).toBeInTheDocument();
    confirm.mockRestore();
  });

  it('lets an analyst who is no administrator add and remove phenotypes', async () => {
    mockApiState.hpoAnnotations = [seizure];
    const dialog = await openS1As('viewer');

    expect(await within(dialog).findByRole('button', { name: /^remove$/i })).toBeEnabled();
    expect(within(dialog).getByRole('button', { name: /^edit$/i })).toBeEnabled();
    expect(within(dialog).getByRole('button', { name: /add phenotype/i })).toBeInTheDocument();
    expect(within(dialog).getByLabelText('HPO term')).toBeInTheDocument();
    // The member's own fields stay an administrator's, and the dialog says so.
    expect(within(dialog).getByLabelText('Carrier status')).toBeDisabled();
    expect(within(dialog).getByLabelText(/identifier/i)).toBeDisabled();
    expect(
      within(dialog).getByText("Only an administrator changes a member's sample, pedigree and status. You can add, change and remove its HPO terms."),
    ).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /remove member/i })).not.toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('button', { name: 'Edit members' })).not.toBeInTheDocument();
  });

  it('shows a reader the phenotypes and the workflow fields but no control to change them', async () => {
    mockApiState.readOnly = true;
    mockApiState.hpoAnnotations = [seizure];
    const dialog = await openS1As('viewer');

    expect(await within(dialog).findByText('Seizure')).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /^remove$/i })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /^edit$/i })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /add phenotype/i })).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText('HPO term')).not.toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });

    for (const name of ['Family status', 'Assigned to', 'Reviewed by']) {
      expect(screen.getByRole('combobox', { name })).toBeDisabled();
    }
    expect(screen.getByText('Read-only access')).toBeInTheDocument();
  });

  it('does not offer to remove the family’s last member', async () => {
    const dialog = await openS1AsAdmin();
    expect(within(dialog).getByRole('button', { name: /remove member/i })).toBeDisabled();
  });

  it('removes a member on save, once the removal is confirmed with what it affects', async () => {
    mockApiState.members = [
      { sample_id: 'S1', role: 'proband', affected: true, sex: 'male' },
      { sample_id: 'S2', role: 'mother', affected: false, sex: 'female' },
    ];
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    vi.mocked(api.put).mockResolvedValueOnce(savedFamily([{ sample_id: 'S2', role: 'mother', affected: false, sex: 'female' }]));
    const dialog = await openS1AsAdmin();

    // Removing is part of the edit: nothing is sent yet.
    fireEvent.click(within(dialog).getByRole('button', { name: /remove member/i }));
    expect(api.delete).not.toHaveBeenCalled();
    expect(within(dialog).getByText('S1 is taken out of the family when you save the family members.')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Restore member' })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.getByText('removed on save')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0][0]).toContain('Remove S1 from the family?');
    expect(api.put).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(structurePayload()).toBeDefined());
    expect(structurePayload().remove_members).toEqual(['S1']);
    expect(structurePayload().members).toEqual([expect.objectContaining({ sample_id: 'S2' })]);
    expect(api.delete).not.toHaveBeenCalled();
    confirm.mockRestore();
  });

  it('preserves the selected project in variant workspace links', async () => {
    localStorage.setItem('role', 'viewer');
    renderPage('/families/F1?project_id=p1');

    await waitFor(() => expect(screen.getByText(/Family F1/i)).toBeInTheDocument());
    await waitForVariantWorkspaceReady();
    expect(
      screen.getByRole('link', { name: /structural variants/i })
    ).toHaveAttribute('href', '/families/F1/structural-variants?project_id=p1');
    expect(
      screen.getByRole('link', { name: /small variants/i })
    ).toHaveAttribute('href', '/families/F1/small-variants?project_id=p1');
  });

  it('saves family structure edits with carrier state and explicit couples', async () => {
    localStorage.setItem('role', 'admin');
    vi.mocked(api.put).mockResolvedValueOnce({
      data: {
        family: {
          id: 'fam1',
          family_id: 'F1',
          requests: [], requested_panels: [],
          members: [
            {
              sample_id: 'S1',
              role: 'proband',
              affected: true,
              sex: 'male',
              clinical_status: 'affected',
              carrier_status: 'carrier',
              carrier_type: 'proven',
            },
            {
              sample_id: 'S2',
              role: 'relative',
              affected: false,
              sex: 'female',
              clinical_status: 'unknown',
              carrier_status: 'unknown',
            },
          ],
          relationships: [
            {
              id: 'r1',
              relationship_type: 'couple',
              sample_id_a: 'S1',
              sample_id_b: 'S2',
              role_a: 'partner',
              role_b: 'partner',
              metadata: {},
            },
          ],
          structure_version: { version: 2 },
          pedigree: null,
          projects: ['p1'],
          metadata: {},
          indications: [],
        },
        warnings: ['Relationship-dependent analyses should be rerun before clinical review.'],
      },
    });
    await renderMembersEditor();

    fireEvent.change(await screen.findByLabelText('Carrier status for S1'), {
      target: { value: 'carrier' },
    });
    fireEvent.change(screen.getByLabelText('Carrier type for S1'), { target: { value: 'proven' } });
    fireEvent.change(screen.getByLabelText('New member sample ID'), { target: { value: 'S2' } });
    fireEvent.change(screen.getByLabelText('New member sex'), { target: { value: 'female' } });
    fireEvent.click(screen.getByRole('button', { name: /add member/i }));
    expect(screen.getByText('new')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Partner for S1'), { target: { value: 'S2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      '/families/F1/structure',
      expect.objectContaining({
        clear_existing_genomic_data: false,
        add_members: [
          expect.objectContaining({
            sample_id: 'S2',
            sex: 'female',
          }),
        ],
        members: [
          expect.objectContaining({
            sample_id: 'S1',
            carrier_status: 'carrier',
            carrier_type: 'proven',
          }),
        ],
        relationships: expect.objectContaining({
          couples: [
            expect.objectContaining({
              partners: ['S1', 'S2'],
            }),
          ],
        }),
      }),
    ));
    expect(await screen.findByText(/Family members saved/i)).toBeInTheDocument();
  });

  it('shows a link of unknown degree and saves it to both parents', async () => {
    localStorage.setItem('role', 'admin');
    mockApiState.members = [
      { sample_id: 'DAD', role: 'father', affected: false, sex: 'male' },
      { sample_id: 'MOM', role: 'mother', affected: true, sex: 'female' },
      { sample_id: 'EMB1', role: 'embryo', affected: false, sex: 'und' },
      { sample_id: 'INDEX1', role: 'relative', affected: true, sex: 'female' },
    ];
    const parentChild = (parent: string, role: string) => ({
      id: `pc-${parent}`,
      relationship_type: 'parent_child',
      sample_id_a: parent,
      sample_id_b: 'EMB1',
      role_a: role,
      role_b: 'child',
      metadata: {},
    });
    mockApiState.relationships = [
      parentChild('DAD', 'father'),
      parentChild('MOM', 'mother'),
      {
        id: 'rel-1',
        relationship_type: 'relative',
        sample_id_a: 'MOM',
        sample_id_b: 'INDEX1',
        role_a: 'relative',
        role_b: 'relative',
        metadata: {},
      },
    ];
    vi.mocked(api.put).mockResolvedValueOnce({
      data: { family: { id: 'fam1', family_id: 'F1', requests: [], requested_panels: [], members: mockApiState.members, projects: ['p1'], indications: [], metadata: {} } },
    });
    await renderMembersEditor();

    const related = (await screen.findByLabelText('Related to, for INDEX1')) as HTMLSelectElement;
    await waitFor(() => expect(related.value).toBe('MOM'));
    fireEvent.change(related, { target: { value: 'DAD,MOM' } });
    expect(related.selectedOptions[0].textContent).toBe('both parents');
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      '/families/F1/structure',
      expect.objectContaining({
        relationships: expect.objectContaining({
          relatives: [
            { member: 'INDEX1', related_to: 'DAD', metadata: {} },
            { member: 'INDEX1', related_to: 'MOM', metadata: {} },
          ],
        }),
      }),
    ));
  });

  it("records in a member's details that the couple is consanguineous", async () => {
    localStorage.setItem('role', 'admin');
    mockApiState.members = [
      { sample_id: 'S1', role: 'father', affected: false, sex: 'male' },
      { sample_id: 'MOM', role: 'mother', affected: true, sex: 'female' },
      { sample_id: 'EMB1', role: 'embryo', affected: false, sex: 'und' },
    ];
    mockApiState.relationships = [
      {
        id: 'couple-1', relationship_type: 'couple', sample_id_a: 'S1', sample_id_b: 'MOM', role_a: 'partner',
        role_b: 'partner', metadata: { has_children: true },
      },
    ];
    vi.mocked(api.put).mockResolvedValueOnce(savedFamily(mockApiState.members, mockApiState.relationships));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'S1' }));
    fireEvent.change(await screen.findByLabelText('Couple context'), { target: { value: 'consanguineous' } });
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      '/families/F1/structure',
      expect.objectContaining({
        relationships: expect.objectContaining({
          couples: [{ partners: ['S1', 'MOM'], context: 'consanguineous', metadata: {} }],
        }),
      }),
    ));
  });

  it('shows two samples of one person in a Same individual column and saves the link taken away', async () => {
    localStorage.setItem('role', 'admin');
    mockApiState.members = [
      { sample_id: 'DAD', role: 'father', affected: false, sex: 'male' },
      { sample_id: 'PLASMA1', role: 'mother', affected: false, sex: 'female' },
      { sample_id: 'PLASMA2', role: 'mother', affected: false, sex: 'female' },
    ];
    mockApiState.relationships = [
      {
        id: 'same-1',
        relationship_type: 'same_individual',
        sample_id_a: 'PLASMA1',
        sample_id_b: 'PLASMA2',
        role_a: null,
        role_b: null,
        metadata: {},
      },
    ];
    vi.mocked(api.put).mockResolvedValueOnce({
      data: { family: { id: 'fam1', family_id: 'F1', requests: [], requested_panels: [], members: mockApiState.members, projects: ['p1'], indications: [], metadata: {} } },
    });
    renderPage();

    // Read, the column is there for a family with such a link.
    expect(await screen.findByRole('columnheader', { name: 'Same individual' })).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Edit members' }));
    const second = (await screen.findByLabelText('Same individual as PLASMA2')) as HTMLSelectElement;
    expect(second.value).toBe('PLASMA1');
    // The father is no choice: another known sex.
    expect([...second.options].map((option) => option.value)).toEqual(['', 'PLASMA1']);
    // For the member being added, the choices follow the sex chosen for it.
    const added = screen.getByLabelText('New member same individual as') as HTMLSelectElement;
    expect([...added.options].map((option) => option.value)).toEqual(['', 'DAD', 'PLASMA1', 'PLASMA2']);
    fireEvent.change(screen.getByLabelText('New member sex'), { target: { value: 'male' } });
    expect([...added.options].map((option) => option.value)).toEqual(['', 'DAD']);
    fireEvent.change(second, { target: { value: '' } });
    expect((screen.getByLabelText('Same individual as PLASMA1') as HTMLSelectElement).value).toBe('');
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      '/families/F1/structure',
      expect.objectContaining({
        relationships: expect.objectContaining({ same_individual: [] }),
      }),
    ));
  });

  it('saves the indication its editor holds in one request, and leaves its note with the family', async () => {
    localStorage.setItem('role', 'admin');
    vi.mocked(api.put).mockResolvedValueOnce({
      data: {
        id: 'fam1',
        family_id: 'F1',
        requests: [], requested_panels: [],
        members: mockApiState.members,
        projects: ['p1'],
        metadata: {},
        indications: indicationsAt(
          { query: 'BRCA2', label: 'BRCA2', source: 'gene', assembly_id: 'asm1', chr: '13', start: 1, end: 2 },
          'AR',
        ),
      },
    });
    const queryClient = createTestQueryClient();
    const { rerender } = renderFamilyRoute(
      '/families/:familyId',
      '/families/F1',
      <FamilyDetailPage familyId="F1" />,
      queryClient,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Edit indication 1' }));
    fireEvent.change(screen.getByLabelText('Region of interest gene or locus'), { target: { value: ' BRCA2 ' } });
    fireEvent.change(screen.getByLabelText('Inheritance model'), { target: { value: 'AR' } });
    // A carrier type only once the member is a carrier.
    expect(screen.getByLabelText('S1 carrier type')).toBeDisabled();
    fireEvent.change(screen.getByLabelText('S1 carrier status'), { target: { value: 'carrier' } });
    fireEvent.change(screen.getByLabelText('S1 carrier type'), { target: { value: 'proven' } });
    fireEvent.change(screen.getByLabelText('S1 PGT role'), { target: { value: 'affected_parent' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Indication saved.')).toBeInTheDocument();
    expect(api.put).toHaveBeenCalledWith('/families/F1/indications', {
      project_id: 'p1',
      // The version of the indications the page read: a save from an older one is refused.
      indications_version: 'v1',
      // Only a second indication beside the family's one confirms indication 1's statuses.
      first_indication_confirmed: false,
      indications: [
        {
          position: 1,
          // GENE1 was the label its region gave it: the save names it by the new region.
          label: '',
          roi_query: 'BRCA2',
          inheritance_model: 'AR',
          clear_donor: null,
          causal_variants: [],
          members: [
            {
              sample_id: 'S1',
              clinical_status: 'unknown',
              carrier_status: 'carrier',
              carrier_type: 'proven',
              carrier_test: null,
              pgt_role: 'affected_parent',
            },
          ],
        },
      ],
    });

    rerender(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/families/F2']}>
          <FamilyDetailPage familyId="F2" />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.queryByText('Indication saved.')).not.toBeInTheDocument());
  });
});
