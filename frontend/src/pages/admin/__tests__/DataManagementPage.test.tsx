import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi, type Mock } from 'vitest';
import DataManagementPage from '../DataManagementPage';
import api from '../../../lib/api';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import {
  answerFamilyCatalog,
  answerFamilyCatalogFilters,
  catalogFamily,
  catalogProject,
} from '../../../test/familyCatalog';

// The embedded Family Workspace is exercised by its own test suite; stub it here
// so this page test does not depend on the full family-detail query graph.
vi.mock('../../families/FamilyDetailPage', () => ({
  default: ({ familyId }: { familyId?: string }) => (
    <div data-testid="embedded-family-detail">Workspace {familyId}</div>
  ),
}));

vi.mock('../../../lib/api', () => ({
  default: {
    get: vi.fn(),
    delete: vi.fn(),
    put: vi.fn(),
    post: vi.fn(),
  },
}));

const familyDetail = {
  family_id: 'F1',
  metadata: { demo: true },
  projects: ['P1'],
  sample_count: 2,
  track_counts: {
    small_variants: 5000,
    structural_variants: 1200,
    repeat_expansions: 0,
    coverage: 4000,
    segments: 18,
    apcad: 900,
    apcad_pcf: 44,
    haplotype: 22,
  },
  total_records: 11140,
  small_variants_state: 'counted',
  samples: [
    {
      sample_id: 'S1',
      role: 'proband',
      affected: true,
      sex: 'male',
      projects: ['P1'],
      track_counts: {
        coverage: 2000,
        segments: 9,
        apcad: 450,
        apcad_pcf: 22,
        haplotype: 11,
        structural_variants: 610,
        repeat_expansions: 0,
      },
      // A long-read sample's coverage from two callers; its segments from one.
      track_source_counts: {
        coverage: { wisecondorx: 500, qdnaseq: 1500 },
        segments: { wisecondorx: 9 },
      },
      total_records: 3080,
    },
    {
      sample_id: 'S2',
      role: 'mother',
      affected: false,
      sex: 'female',
      projects: ['P1'],
      track_counts: {
        coverage: 2000,
        segments: 9,
        apcad: 450,
        apcad_pcf: 22,
        haplotype: 11,
        structural_variants: 590,
        repeat_expansions: 0,
      },
      total_records: 3060,
    },
  ],
};

const rawFiles = {
  family_id: 'F1',
  family_files: [
    {
      id: 'rf1',
      scope: 'family',
      dataset: 'snv',
      file_name: 'F1.annotated.vcf.gz',
      file_type: 'VCF',
      sample_id: null,
      storage_path: '/data/F1/snv/F1.annotated.vcf.gz',
      file_size: 3221225472,
      sha256: 'a8d3f1bc00112233445566778899aabbccddeeff00112233445566778899aabb',
      source: 'family_package',
      created_at: '2026-06-01T00:00:00+00:00',
      exists: true,
      download_available: true,
    },
  ],
  individual_files: [
    {
      id: 'rf2',
      scope: 'individual',
      dataset: 'wisecondorx',
      file_name: 'S1_bins.bed',
      file_type: 'BED',
      sample_id: 'S1',
      storage_path: '/data/F1/wisecondorx/S1/bins.bed',
      file_size: 1048576,
      sha256: 'ffeeddccbbaa00998877665544332211ffeeddccbbaa00998877665544332211',
      source: 'family_package',
      created_at: '2026-06-01T00:00:00+00:00',
      exists: true,
      download_available: true,
    },
  ],
};

const mockResponses = (detail: object = familyDetail) => {
  (api.get as unknown as Mock).mockImplementation((url: string) => {
    // The catalogue the workspace lists (F1 in Proj1), and the project list the access
    // checkboxes read.
    if (url === '/projects') {
      return Promise.resolve({
        data: [
          catalogProject('P1', 'Proj1', { family_count: 1, sample_count: 2 }),
          catalogProject('P2', 'Proj2'),
        ],
      });
    }
    if (url === '/projects/summaries') {
      return Promise.resolve({ data: [{ id: 'P1', name: 'Proj1' }, { id: 'P2', name: 'Proj2' }] });
    }
    const families = [catalogFamily('F1', ['S1', 'S2'], ['P1'])];
    const catalog = answerFamilyCatalog(url, families) ?? answerFamilyCatalogFilters(url, families);
    if (catalog) return Promise.resolve({ data: catalog });
    if (url === '/admin/data/families/F1') {
      return Promise.resolve({ data: detail });
    }
    if (url === '/admin/data/families/F1/files') {
      return Promise.resolve({ data: rawFiles });
    }
    return Promise.resolve({ data: [] });
  });
};

const renderPage = () => {
  const queryClient = createTestQueryClient();
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <DataManagementPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return queryClient;
};

const selectFamily = async () => {
  fireEvent.click(await screen.findByRole('button', { name: /proj1/i }));
  const familyButton = await screen.findByRole('button', { name: 'F1' });
  fireEvent.click(familyButton);
};

/** The family statistics' value under each label, once they show. */
const familyStatistics = async () => {
  const summary = await screen.findByLabelText('Family statistics');
  return (label: string) =>
    [...summary.querySelectorAll('.admin-data-summary-item')]
      .find((item) => item.querySelector('.admin-data-summary-label')?.textContent === label)
      ?.querySelector('.admin-data-summary-value')?.textContent;
};

describe('DataManagementPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('drives an in-page family workspace from the grouped catalog selector', async () => {
    mockResponses();
    renderPage();

    expect(
      await screen.findByText('Family and sample data management'),
    ).toBeInTheDocument();

    await selectFamily();

    // Embedded, editable family workspace is reused for the overview.
    expect(await screen.findByTestId('embedded-family-detail')).toBeInTheDocument();

    // The one deletion action is the whole family's; no per-dataset deletion, and no links to
    // edit or open the family workspace.
    expect(screen.getByRole('button', { name: 'Delete entire family' })).toBeInTheDocument();
    expect(screen.queryByText('Delete family small variants')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: /edit family details/i }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: /open family workspace/i }),
    ).not.toBeInTheDocument();

    // Consolidated sample management + family-level project access.
    expect(screen.getByText('Family statistics & sample management')).toBeInTheDocument();
    expect(screen.getAllByText('Delete sample').length).toBeGreaterThan(0);
    expect(screen.getByText('Link family to projects')).toBeInTheDocument();
    expect(screen.getAllByText('Proj1').length).toBeGreaterThan(0);

    // Raw data provenance with grouped family/individual files.
    expect(await screen.findByText('Raw data provenance')).toBeInTheDocument();
    expect(screen.getByText('Family-level files')).toBeInTheDocument();
    expect(screen.getByText('Individual-level files')).toBeInTheDocument();
    expect(screen.getByText('F1.annotated.vcf.gz')).toBeInTheDocument();
    expect(screen.getByText('S1_bins.bed')).toBeInTheDocument();
  });

  it("shows the family's kept small-variant count, and an import's state in its place", async () => {
    mockResponses();
    renderPage();
    await selectFamily();

    const valueOf = await familyStatistics();
    expect(valueOf('Small variants')).toBe('5,000');
    expect(valueOf('Total records')).toBe('11,140');
  });

  it.each([
    ['import_running', 'Import running'],
    ['import_incomplete', 'Import incomplete'],
  ])('shows %s in place of the small-variant count and the total', async (state, label) => {
    const otherCounts: Record<string, number> = { ...familyDetail.track_counts };
    delete otherCounts.small_variants;
    mockResponses({
      ...familyDetail,
      track_counts: otherCounts,
      total_records: 6140,
      small_variants_state: state,
    });
    renderPage();
    await selectFamily();

    const valueOf = await familyStatistics();
    expect(valueOf('Small variants')).toBe(label);
    expect(valueOf('Total records')).toBe(label);
    expect(valueOf('Structural variants')).toBe('1,200');
  });

  it('heads each sample column with what it holds', async () => {
    mockResponses();
    renderPage();
    await selectFamily();

    const table = (await screen.findAllByText('Delete sample'))[0].closest('table') as HTMLTableElement;
    const headings = [...table.querySelectorAll('thead th')].map((cell) => cell.textContent);
    const row = [...table.querySelectorAll('tbody tr')].find((tr) => tr.textContent?.includes('S1'));
    const cells = [...(row?.querySelectorAll('td') ?? [])].map((cell) => cell.textContent);
    const under = (heading: string) => cells[headings.indexOf(heading)];

    expect([under('Sample'), under('Role'), under('Sex'), under('Status')]).toEqual(['S1', 'Proband', 'male', 'Affected']);
    expect(headings).not.toContain('Sample type');
    expect(headings).not.toContain('Metadata');
  });

  it('requires the family name and a reason before the entire family can be deleted', async () => {
    mockResponses();
    (api.delete as unknown as Mock).mockResolvedValue({ data: { ok: true } });
    renderPage();

    await selectFamily();

    fireEvent.click(await screen.findByRole('button', { name: 'Delete entire family' }));

    const continueButton = screen.getByRole('button', { name: 'Continue' });
    expect(continueButton).toBeDisabled();

    fireEvent.change(screen.getByPlaceholderText('F1'), { target: { value: 'F1' } });
    // The name alone is not enough: the deletion's reason is required.
    expect(continueButton).toBeDisabled();
    const reason = screen.getByRole('textbox', { name: /reason for the deletion/i });
    fireEvent.change(reason, { target: { value: '   ' } });
    expect(continueButton).toBeDisabled();
    fireEvent.change(reason, { target: { value: ' Duplicate of family F2 ' } });
    expect(continueButton).not.toBeDisabled();
    fireEvent.click(continueButton);

    expect(screen.getByText('Reason: Duplicate of family F2')).toBeInTheDocument();
    const confirmButton = screen.getByRole('button', { name: /permanently delete F1/i });
    fireEvent.click(confirmButton);

    await waitFor(() =>
      expect(api.delete).toHaveBeenCalledWith('/admin/families/F1', {
        params: { confirm: true },
        data: { reason: 'Duplicate of family F2' },
      }),
    );
  });

  it('cancels the family deletion on Escape, with focus starting in the name field', async () => {
    mockResponses();
    renderPage();

    await selectFamily();
    fireEvent.click(await screen.findByRole('button', { name: 'Delete entire family' }));

    const dialog = screen.getByRole('dialog', { name: 'Delete family F1' });
    expect(document.activeElement).toBe(screen.getByPlaceholderText('F1'));
    fireEvent.change(screen.getByPlaceholderText('F1'), { target: { value: 'F1' } });
    fireEvent.keyDown(document, { key: 'Escape' });

    expect(dialog).not.toBeInTheDocument();
    expect(api.delete).not.toHaveBeenCalled();
  });

  it('deletes one caller\'s track of a sample, keeping the other callers\' tracks of that type', async () => {
    mockResponses();
    (api.delete as unknown as Mock).mockResolvedValue({ data: { deleted: 500 } });
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    renderPage();
    await selectFamily();

    // Each caller's coverage of S1, in the order the genome view stacks them, with its rows.
    const callers = await screen.findByRole('list', { name: 'Coverage bins per caller' });
    expect([...callers.querySelectorAll('li')].map((item) => item.textContent)).toEqual([
      'WisecondorX500Delete',
      'QDNAseq1,500Delete',
    ]);
    // One caller's segments: deleted as a whole, without a list per caller.
    expect(screen.queryByRole('list', { name: 'Segments per caller' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Delete segments of S1' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Delete WisecondorX coverage bins of S1' }));

    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("the other callers' coverage bins stay"));
    await waitFor(() =>
      expect(api.delete).toHaveBeenCalledWith('/admin/data/samples/S1/coverage', {
        params: { confirm: true, source: 'wisecondorx' },
      }),
    );
    expect(await screen.findByText('Deleted the WisecondorX coverage bins for sample S1.')).toBeInTheDocument();

    // Every caller's coverage at once is still one action.
    fireEvent.click(screen.getByRole('button', { name: "Delete every caller's coverage bins of S1" }));
    await waitFor(() =>
      expect(api.delete).toHaveBeenLastCalledWith('/admin/data/samples/S1/coverage', {
        params: { confirm: true },
      }),
    );
    confirm.mockRestore();
  });

  // Deleting a sample removes every track and variant record of it: only once confirmed, and a
  // refusal says why.
  it('deletes a sample only once confirmed, and says why a deletion was refused', async () => {
    mockResponses();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    (api.delete as unknown as Mock)
      .mockRejectedValueOnce({ response: { status: 409, data: { detail: 'Sample S1 is in a signed analysis.' } } })
      .mockResolvedValueOnce({ data: { ok: true } });
    renderPage();
    await selectFamily();

    const [deleteS1] = await screen.findAllByRole('button', { name: 'Delete sample' });
    fireEvent.click(deleteS1);
    expect(confirm).toHaveBeenCalledWith(
      'Delete sample S1, all of its tracks, and remove it from family F1? This permanently deletes every track and variant record for this sample.',
    );
    expect(api.delete).not.toHaveBeenCalled();

    confirm.mockReturnValue(true);
    fireEvent.click(deleteS1);
    expect(await screen.findByText('Sample S1 is in a signed analysis.')).toHaveClass('status-note--error');

    fireEvent.click(deleteS1);
    expect(await screen.findByText('Deleted sample S1 and removed it from F1.')).toHaveClass('status-note--success');
    expect(api.delete).toHaveBeenLastCalledWith('/admin/samples/S1', { params: { confirm: true } });
    confirm.mockRestore();
  });

  it('says why the entire family could not be deleted, and keeps it selected', async () => {
    mockResponses();
    (api.delete as unknown as Mock).mockRejectedValue({
      response: { status: 409, data: { detail: 'Family F1 has a signed analysis.' } },
    });
    renderPage();
    await selectFamily();

    fireEvent.click(await screen.findByRole('button', { name: 'Delete entire family' }));
    fireEvent.change(screen.getByPlaceholderText('F1'), { target: { value: 'F1' } });
    fireEvent.change(screen.getByRole('textbox', { name: /reason for the deletion/i }), {
      target: { value: 'Duplicate' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    fireEvent.click(screen.getByRole('button', { name: /permanently delete F1/i }));

    expect(await screen.findByText('Family F1 has a signed analysis.')).toHaveClass('status-note--error');
    expect(screen.getByTestId('embedded-family-detail')).toHaveTextContent('Workspace F1');
  });

  it("downloads the family's pedigree as a PED file named after it", async () => {
    mockResponses();
    const original = { createObjectURL: window.URL.createObjectURL, revokeObjectURL: window.URL.revokeObjectURL };
    const revokeObjectURL = vi.fn();
    Object.assign(window.URL, { createObjectURL: vi.fn(() => 'blob:ped'), revokeObjectURL });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    try {
      renderPage();
      await selectFamily();

      fireEvent.click(await screen.findByRole('button', { name: 'Download PED' }));

      await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
      expect(api.get).toHaveBeenCalledWith('/admin/families/F1/ped', { responseType: 'blob' });
      expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe('F1.ped');
      expect(revokeObjectURL).toHaveBeenCalledWith('blob:ped');
    } finally {
      Object.assign(window.URL, original);
      click.mockRestore();
    }
  });

  it('says so when the PED file could not be downloaded', async () => {
    mockResponses();
    const served = (api.get as unknown as Mock).getMockImplementation()!;
    (api.get as unknown as Mock).mockImplementation((url: string, config?: unknown) =>
      url === '/admin/families/F1/ped'
        ? Promise.reject({ response: { status: 500 } })
        : served(url, config),
    );
    renderPage();
    await selectFamily();

    fireEvent.click(await screen.findByRole('button', { name: 'Download PED' }));

    expect(
      await screen.findByText('The PED file of family F1 could not be downloaded.'),
    ).toHaveClass('status-note--error');
  });

  it("says the family's detail could not be loaded, not that it has no data", async () => {
    mockResponses();
    const served = (api.get as unknown as Mock).getMockImplementation()!;
    (api.get as unknown as Mock).mockImplementation((url: string, config?: unknown) =>
      url === '/admin/data/families/F1'
        ? Promise.reject({ response: { status: 500, data: { detail: 'Inventory unavailable' } } })
        : served(url, config),
    );
    renderPage();
    await selectFamily();

    expect(await screen.findByRole('heading', { name: 'Could not load family detail' })).toBeInTheDocument();
    expect(screen.getByText('Inventory unavailable')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Delete sample' })).not.toBeInTheDocument();
  });

  it('invalidates shared project and family catalogs after saving family project access', async () => {
    mockResponses();
    (api.put as unknown as Mock).mockResolvedValue({ data: { ok: true } });

    const queryClient = createTestQueryClient();
    const invalidateSpy = vi
      .spyOn(queryClient, 'invalidateQueries')
      .mockResolvedValue(undefined);

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <DataManagementPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await selectFamily();

    expect(await screen.findByText('Save project access')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Proj2' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save project access' }));

    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/admin/families/F1/projects', {
        project_ids: ['P1', 'P2'],
      }),
    );

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['admin', 'data-inventory'] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['projects'] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['families'] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['family', 'F1'] });
  });
});
