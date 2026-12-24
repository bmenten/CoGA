import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route } from 'react-router';
import { QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import GenePanelDetailPage from '../GenePanelDetailPage';
import api from '../../../lib/api';
import { asksBeforeUnload } from '../../../test/leavingPage';
import type { GeneSymbolCheckOut } from '../../../lib/apiSchema.generated';
import { hasSuperuserRights } from '../../../lib/auth';
import { createTestQueryClient } from '../../../test/createTestQueryClient';

const panelData = {
  id: '1',
  name: 'PanelA',
  version: 2,
  genes: ['BRCA1', 'BRCA2'],
  gene_symbols: {},
  gene_count: 2,
  regions: [
    { gene: 'BRCA1', chr: 'chr1', start: 1, end: 2 },
    { gene: 'BRCA2', chr: 'chr2', start: 3, end: 4 },
  ],
  created_by: 'admin-id',
  created_by_email: 'admin@example.com',
  created_at: '2026-04-28T08:00:00Z',
  description: 'Hereditary cancer genes',
  source: 'local',
};

vi.mock('../../../lib/api', () => ({
  default: { get: vi.fn(), put: vi.fn(), post: vi.fn() },
}));
// Gene panels are a superuser's or an admin's to change.
vi.mock('../../../lib/auth', () => ({ hasSuperuserRights: vi.fn(() => false) }));

const versionsPayload = {
  panel_id: '1',
  current_version: 2,
  versions: [
    {
      version: 2,
      name: 'PanelA',
      source: 'local',
      external_version: null,
      gene_count: 2,
      created_by_email: 'admin@example.com',
      created_at: '2026-04-28T08:00:00Z',
    },
    {
      version: 1,
      name: 'PanelA',
      source: 'local',
      external_version: null,
      gene_count: 1,
      created_by_email: 'admin@example.com',
      created_at: '2026-04-27T08:00:00Z',
    },
  ],
};

/** The answer of the panel's gene check: every name found and none replaced, but for `answer`. */
const checked = (answer: Partial<GeneSymbolCheckOut>): GeneSymbolCheckOut => ({
  found: [],
  missing: [],
  symbols: {},
  saved_as: {},
  to_choose: [],
  name_notes: [],
  ...answer,
});

const renderPage = () =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter initialEntries={['/panels/1']}>
        <Routes>
          <Route path="/panels/:panelId" element={<GenePanelDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe('GenePanelDetailPage', () => {
  beforeEach(() => {
    vi.mocked(hasSuperuserRights).mockReturnValue(false);
    vi.mocked(api.get).mockImplementation((url: string) =>
      url.endsWith('/versions')
        ? Promise.resolve({ data: versionsPayload })
        : Promise.resolve({ data: panelData }),
    );
  });

  it('allows sorting and filtering', async () => {
    renderPage();

    await waitFor(() => expect(screen.getByText('BRCA1')).toBeInTheDocument());

    // Scope to the regions table (the version-history table also has rows).
    const regionsTable = screen.getByPlaceholderText('Filter gene').closest('table') as HTMLElement;
    const firstDataRow = within(regionsTable).getAllByRole('row')[2];
    expect(within(firstDataRow).getByText('BRCA1')).toBeInTheDocument();

    await userEvent.click(within(regionsTable).getByText(/Gene/));
    const firstAfterSort = within(regionsTable).getAllByRole('row')[2];
    expect(within(firstAfterSort).getByText('BRCA2')).toBeInTheDocument();

    await userEvent.type(screen.getByPlaceholderText('Filter gene'), 'BRCA2');
    await waitFor(() => expect(within(regionsTable).queryByText('BRCA1')).not.toBeInTheDocument());
    expect(within(regionsTable).getByText('BRCA2')).toBeInTheDocument();
  });

  it('shows which assembly each region belongs to', async () => {
    vi.mocked(api.get).mockImplementation((url: string) =>
      url.endsWith('/versions')
        ? Promise.resolve({ data: versionsPayload })
        : Promise.resolve({
            data: {
              ...panelData,
              regions: [
                { gene: 'BRCA1', chr: '17', start: 43044295, end: 43125483, assembly_id: 'a', assembly: 'GRCh38' },
                { gene: 'BRCA1', chr: '17', start: 44000000, end: 44100000, assembly_id: 'b', assembly: 'T2T-CHM13v2.0' },
              ],
            },
          }),
    );
    renderPage();

    const regionsTable = (await screen.findByPlaceholderText('Filter gene')).closest('table') as HTMLElement;
    await waitFor(() => expect(within(regionsTable).getByText('GRCh38')).toBeInTheDocument());
    expect(within(regionsTable).getByText('T2T-CHM13v2.0')).toBeInTheDocument();

    await userEvent.type(screen.getByPlaceholderText('Filter assembly'), 'T2T');
    await waitFor(() => expect(within(regionsTable).queryByText('GRCh38')).not.toBeInTheDocument());
    expect(within(regionsTable).getByText('44000000')).toBeInTheDocument();
  });

  it('paginates large panels at 100 rows per page', async () => {
    const manyRegions = Array.from({ length: 135 }, (_, idx) => ({
      gene: `GENE${String(idx + 1).padStart(3, '0')}`,
      chr: '1',
      start: idx * 100 + 1,
      end: idx * 100 + 50,
      assembly: 'GRCh38',
    }));
    vi.mocked(api.get).mockImplementation((url: string) =>
      url.endsWith('/versions')
        ? Promise.resolve({ data: versionsPayload })
        : Promise.resolve({
            data: {
              ...panelData,
              genes: manyRegions.map((r) => r.gene),
              gene_count: manyRegions.length,
              regions: manyRegions,
            },
          }),
    );
    renderPage();

    expect(await screen.findByText('GENE001')).toBeInTheDocument();
    expect(screen.queryByText('GENE101')).not.toBeInTheDocument();
    expect(screen.getByText(/Showing 1–100 of 135 regions/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('GENE101')).toBeInTheDocument();
    expect(screen.queryByText('GENE001')).not.toBeInTheDocument();
    expect(screen.getByText(/Showing 101–135 of 135 regions/)).toBeInTheDocument();
  });

  it('shows the version chip and archived version history', async () => {
    renderPage();

    // Version chip in the title.
    const heading = await screen.findByRole('heading', { name: /PanelA/ });
    expect(within(heading).getByText('v2')).toBeInTheDocument();
    // Version-history section lists both archived versions (current + prior).
    expect(await screen.findByRole('heading', { name: /Version history/i })).toBeInTheDocument();
    expect(screen.getByText('v1')).toBeInTheDocument();
  });

  describe('editing a local panel', () => {
    beforeEach(() => {
      vi.mocked(hasSuperuserRights).mockReturnValue(true);
      vi.mocked(api.put).mockReset();
      vi.mocked(api.post).mockReset();
      vi.mocked(api.put).mockResolvedValue({
        data: { panel: { ...panelData, version: 3 }, message: 'Panel updated to version 3: 1 of 1 genes', missing_genes: [] },
      });
      vi.mocked(api.post).mockImplementation((_url: string, body?: unknown) => {
        const genes = (body as { genes: string[] }).genes;
        const missing = genes.filter((gene) => gene.toUpperCase().startsWith('NOTAGENE'));
        return Promise.resolve({
          data: checked({ found: genes.filter((gene) => !missing.includes(gene)), missing }),
        });
      });
    });

    const changes = () => screen.getByRole('region', { name: 'Changes for version 3' });

    it('says which gene a former name is saved as, and counts a gene the panel holds once', async () => {
      const note = 'BRCC1 is a former name of BRCA1: the panel keeps BRCA1.';
      vi.mocked(api.post).mockResolvedValue({
        data: checked({
          found: ['BRCA1'],
          missing: ['GENEX'],
          saved_as: { BRCC1: 'BRCA1', OLDX: 'GENEX' },
          name_notes: [{ text: note, warning: false }],
        }),
      });
      renderPage();

      await userEvent.type(await screen.findByLabelText('Genes to add'), 'BRCC1 OLDX');
      await userEvent.click(screen.getByRole('button', { name: 'Add to changes' }));

      expect(await within(changes()).findByText(note)).toBeInTheDocument();
      // A former name of a gene no loaded assembly has is flagged as that gene.
      expect(within(changes()).getByText(/OLDX matches no gene in a loaded assembly/)).toBeInTheDocument();
      await userEvent.click(within(changes()).getByRole('button', { name: 'Leave it out' }));
      expect(await within(changes()).findByText(/Confirming saves version 3 with 2 genes/)).toBeInTheDocument();

      // Saved as typed: the server keeps the present symbol and records the name.
      await userEvent.click(within(changes()).getByRole('button', { name: 'Confirm and save version 3' }));
      await waitFor(() =>
        expect(api.put).toHaveBeenCalledWith('/panels/1', { genes: ['BRCA1', 'BRCA2', 'BRCC1'], expected_version: 2 }),
      );
    });

    it('asks which gene is meant by a name several genes have, before it can be saved', async () => {
      vi.mocked(api.post).mockImplementation((_url: string, body?: unknown) => {
        const { genes } = body as { genes: string[] };
        const meaning = 'MLL2 is a former name of KMT2D and another name of KMT2B';
        return Promise.resolve({
          data: genes.includes('MLL2')
            ? checked({ to_choose: [{ name: 'MLL2', meaning, symbols: ['KMT2D', 'KMT2B'] }] })
            : checked({ found: genes }),
        });
      });
      renderPage();

      await userEvent.type(await screen.findByLabelText('Genes to add'), 'MLL2');
      await userEvent.click(screen.getByRole('button', { name: 'Add to changes' }));

      const choice = await within(changes()).findByRole('note', { name: 'Genes named MLL2' });
      expect(choice).toHaveTextContent('MLL2 is a former name of KMT2D and another name of KMT2B. Choose the gene meant:');
      const save = within(changes()).getByRole('button', { name: 'Confirm and save version 3' });
      expect(save).toBeDisabled();

      await userEvent.click(within(choice).getByRole('button', { name: 'KMT2B' }));
      await waitFor(() => expect(save).toBeEnabled());
      expect(screen.queryByRole('note', { name: 'Genes named MLL2' })).not.toBeInTheDocument();
      await userEvent.click(save);
      await waitFor(() =>
        expect(api.put).toHaveBeenCalledWith('/panels/1', { genes: ['BRCA1', 'BRCA2', 'KMT2B'], expected_version: 2 }),
      );
    });

    it('lists a gene removed with its bin, and removes it only when the list is confirmed', async () => {
      renderPage();

      await userEvent.click(await screen.findByRole('button', { name: 'Remove BRCA1 from the next version' }));

      // Listed, its row struck through, nothing saved.
      expect(within(changes()).getByText('Remove (1)')).toBeInTheDocument();
      expect(asksBeforeUnload()).toBe(true);
      expect(within(screen.getByRole('list', { name: 'Genes to remove in version 3' })).getByText('BRCA1')).toBeInTheDocument();
      const regionsTable = screen.getByPlaceholderText('Filter gene').closest('table') as HTMLElement;
      expect(within(regionsTable).getByText('BRCA1').closest('tr')).toHaveClass('panel-gene-row--removed');
      expect(within(changes()).getByText(/Nothing is saved yet\. Confirming saves version 3 with 1 gene; version 2 stays/)).toBeInTheDocument();
      expect(api.put).not.toHaveBeenCalled();

      await userEvent.click(within(changes()).getByRole('button', { name: 'Confirm and save version 3' }));

      // The whole list as it will be, made on version 2.
      await waitFor(() =>
        expect(api.put).toHaveBeenCalledWith('/panels/1', { genes: ['BRCA2'], expected_version: 2 }),
      );
      expect(await screen.findByText('Panel updated to version 3: 1 of 1 genes')).toBeInTheDocument();
      expect(asksBeforeUnload()).toBe(false);
      expect(screen.queryByRole('region', { name: /Changes for version/ })).not.toBeInTheDocument();
    });

    it('keeps a gene listed for removal, from its row or from the list, and discards the changes', async () => {
      renderPage();

      await userEvent.click(await screen.findByRole('button', { name: 'Remove BRCA1 from the next version' }));
      await userEvent.click(screen.getAllByRole('button', { name: 'Keep BRCA1' })[0]);
      expect(screen.queryByRole('region', { name: /Changes for version/ })).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole('button', { name: 'Remove BRCA2 from the next version' }));
      await userEvent.click(within(changes()).getByRole('button', { name: 'Discard changes' }));
      expect(screen.queryByRole('region', { name: /Changes for version/ })).not.toBeInTheDocument();
      expect(api.put).not.toHaveBeenCalled();
    });

    it('adds genes typed in the box, flags a name no assembly knows, and leaves it out on request', async () => {
      renderPage();

      await userEvent.type(await screen.findByLabelText('Genes to add'), 'TP53, notagene1 brca1;TP53');
      await userEvent.click(screen.getByRole('button', { name: 'Add to changes' }));

      // A gene the panel holds is not added twice, in any letter case.
      expect(screen.getByText('Already in the panel: brca1.')).toBeInTheDocument();
      const added = screen.getByRole('list', { name: 'Genes to add in version 3' });
      expect(within(added).getAllByRole('listitem').map((item) => item.firstChild?.textContent)).toEqual([
        'TP53',
        'notagene1',
      ]);
      expect(api.post).toHaveBeenCalledWith('/panels/genes/check', { genes: ['TP53', 'notagene1'] });
      expect(await within(changes()).findByText(/notagene1 matches no gene in a loaded assembly/)).toBeInTheDocument();
      expect(within(added).getByText('not found')).toBeInTheDocument();

      await userEvent.click(within(changes()).getByRole('button', { name: 'Leave it out' }));
      expect(within(screen.getByRole('list', { name: 'Genes to add in version 3' })).queryByText('notagene1')).not.toBeInTheDocument();

      await userEvent.click(within(changes()).getByRole('button', { name: 'Confirm and save version 3' }));
      await waitFor(() =>
        expect(api.put).toHaveBeenCalledWith('/panels/1', { genes: ['BRCA1', 'BRCA2', 'TP53'], expected_version: 2 }),
      );
    });

    it('adds a gene by its Ensembl gene ID, shown after its symbol, in place of the symbol the panel holds', async () => {
      vi.mocked(api.post).mockResolvedValue({
        data: checked({
          found: ['ENSG00000012048', 'ENSG00000141510'],
          symbols: { ENSG00000012048: 'BRCA1', ENSG00000141510: 'TP53' },
        }),
      });
      renderPage();

      await userEvent.type(await screen.findByLabelText('Genes to add'), 'ensg00000012048.24 ENSG00000141510');
      await userEvent.click(screen.getByRole('button', { name: 'Add to changes' }));

      // Kept as the panel keeps an ID: in capitals, without its version.
      expect(api.post).toHaveBeenCalledWith('/panels/genes/check', { genes: ['ENSG00000012048', 'ENSG00000141510'] });
      const added = screen.getByRole('list', { name: 'Genes to add in version 3' });
      expect(await within(added).findByText('BRCA1 (ENSG00000012048)')).toBeInTheDocument();
      expect(within(added).getByText('TP53 (ENSG00000141510)')).toBeInTheDocument();
      // The panel's BRCA1 is the gene of the first ID: the panel keeps it once, by its ID.
      expect(within(added).getByText('replaces BRCA1')).toBeInTheDocument();
      expect(within(changes()).getByText(/Confirming saves version 3 with 3 genes/)).toBeInTheDocument();

      await userEvent.click(within(changes()).getByRole('button', { name: 'Confirm and save version 3' }));
      await waitFor(() =>
        expect(api.put).toHaveBeenCalledWith('/panels/1', {
          genes: ['BRCA2', 'ENSG00000012048', 'ENSG00000141510'],
          expected_version: 2,
        }),
      );
    });

    it('shows a gene the panel names by its Ensembl gene ID after its symbol, and holds that symbol', async () => {
      vi.mocked(api.get).mockImplementation((url: string) =>
        url.endsWith('/versions')
          ? Promise.resolve({ data: versionsPayload })
          : Promise.resolve({
              data: {
                ...panelData,
                genes: ['BRCA2', 'ENSG00000012048'],
                gene_symbols: { ENSG00000012048: 'BRCA1' },
                regions: [
                  { gene: 'ENSG00000012048', chr: 'chr17', start: 5, end: 6 },
                  { gene: 'BRCA2', chr: 'chr13', start: 3, end: 4 },
                ],
              },
            }),
      );
      renderPage();

      const regionsTable = (await screen.findByPlaceholderText('Filter gene')).closest('table') as HTMLElement;
      // Sorted as shown: by the symbol.
      await waitFor(() =>
        expect(within(within(regionsTable).getAllByRole('row')[2]).getByText('BRCA1 (ENSG00000012048)')).toBeInTheDocument(),
      );
      await userEvent.type(screen.getByPlaceholderText('Filter gene'), 'brca1');
      await waitFor(() => expect(within(regionsTable).queryByText('BRCA2')).not.toBeInTheDocument());
      expect(screen.getByRole('button', { name: 'Remove BRCA1 (ENSG00000012048) from the next version' })).toBeInTheDocument();

      // Its symbol names a gene the panel holds.
      await userEvent.type(screen.getByLabelText('Genes to add'), 'brca1');
      await userEvent.click(screen.getByRole('button', { name: 'Add to changes' }));
      expect(screen.getByText('Already in the panel: brca1.')).toBeInTheDocument();
      expect(screen.queryByRole('region', { name: /Changes for version/ })).not.toBeInTheDocument();
    });

    it('turns an edited whole list into the changes it makes, to confirm like the others', async () => {
      renderPage();

      await userEvent.click(await screen.findByRole('button', { name: 'Edit the whole list' }));
      const textarea = screen.getByLabelText('Panel genes') as HTMLTextAreaElement;
      expect(textarea.value).toBe('BRCA1, BRCA2');
      await userEvent.clear(textarea);
      await userEvent.type(textarea, 'BRCA2 PALB2');
      await userEvent.click(screen.getByRole('button', { name: 'Review changes' }));

      expect(within(screen.getByRole('list', { name: 'Genes to remove in version 3' })).getByText('BRCA1')).toBeInTheDocument();
      expect(within(screen.getByRole('list', { name: 'Genes to add in version 3' })).getByText('PALB2')).toBeInTheDocument();
      expect(api.put).not.toHaveBeenCalled();

      await userEvent.click(within(changes()).getByRole('button', { name: 'Confirm and save version 3' }));
      await waitFor(() =>
        expect(api.put).toHaveBeenCalledWith('/panels/1', { genes: ['BRCA2', 'PALB2'], expected_version: 2 }),
      );
    });

    it('says when another version was saved meanwhile, reloads the panel and keeps the changes listed', async () => {
      vi.mocked(api.put).mockRejectedValue({
        response: { status: 409, data: { detail: 'The panel has changed since you opened it: it is now at version 3, not 2.' } },
      });
      renderPage();
      await userEvent.click(await screen.findByRole('button', { name: 'Remove BRCA1 from the next version' }));
      const panelReads = vi.mocked(api.get).mock.calls.filter(([url]) => url === '/panels/1').length;

      await userEvent.click(within(changes()).getByRole('button', { name: 'Confirm and save version 3' }));

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'The panel has changed since you opened it: it is now at version 3, not 2. It has been reloaded: check the changes against it, then confirm again.',
      );
      await waitFor(() =>
        expect(vi.mocked(api.get).mock.calls.filter(([url]) => url === '/panels/1').length).toBeGreaterThan(panelReads),
      );
      expect(within(changes()).getByText('Remove (1)')).toBeInTheDocument();
    });

    it('names the quality handbook’s document, and saves another as the next version', async () => {
      const documented = { ...panelData, external_id: 'P-12', external_version: '2' };
      const versions = {
        ...versionsPayload,
        versions: versionsPayload.versions.map((version, at) => ({ ...version, external_version: String(2 - at) })),
      };
      vi.mocked(api.get).mockImplementation((url: string) =>
        Promise.resolve({ data: url.endsWith('/versions') ? versions : documented }),
      );
      vi.mocked(api.put).mockResolvedValue({ data: {} });
      renderPage();
      expect(await screen.findByText(/^Local · document P-12, version 2/)).toBeInTheDocument();
      expect(await screen.findByRole('columnheader', { name: 'Document version' })).toBeInTheDocument();
      const form = screen.getByRole('form', { name: 'Quality handbook document' });
      const save = within(form).getByRole('button', { name: 'Save the document as version 3' });
      expect(save).toBeDisabled();
      await userEvent.clear(within(form).getByLabelText('Document version (optional)'));
      await userEvent.type(within(form).getByLabelText('Document version (optional)'), '3');
      await userEvent.click(save);
      expect(api.put).toHaveBeenCalledWith('/panels/1', {
        genes: ['BRCA1', 'BRCA2'],
        external_id: 'P-12',
        external_version: '3',
        expected_version: 2,
      });

      vi.mocked(api.put).mockRejectedValue({ response: { status: 409, data: { detail: 'The panel has changed.' } } });
      await userEvent.type(within(form).getByLabelText('Document number (optional)'), 'b');
      await userEvent.click(save);
      expect(await within(form).findByRole('alert')).toHaveTextContent('The panel has changed.');
    });

    it('offers no edits on a generated or imported panel', async () => {
      vi.mocked(api.get).mockImplementation((url: string) =>
        url.endsWith('/versions')
          ? Promise.resolve({ data: versionsPayload })
          : Promise.resolve({ data: { ...panelData, source: 'panelapp' } }),
      );
      renderPage();

      expect(await screen.findByText(/This panel is generated\/imported/)).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Remove .* from the next version/ })).not.toBeInTheDocument();
      expect(screen.queryByLabelText('Genes to add')).not.toBeInTheDocument();
    });
  });

  it('offers a reader no edits', async () => {
    renderPage();

    await screen.findByRole('heading', { name: /PanelA/ });
    expect(screen.queryByRole('button', { name: /Remove .* from the next version/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Edit genes' })).not.toBeInTheDocument();
  });

  it('lists the gene names that got no coordinates, as not imported', async () => {
    vi.mocked(api.get).mockImplementation((url: string) =>
      url.endsWith('/versions')
        ? Promise.resolve({ data: versionsPayload })
        : Promise.resolve({
            data: { ...panelData, genes: ['BRCA1', 'BRCA2', 'NOTAGENE1', 'brca3x'], gene_count: 4 },
          }),
    );
    renderPage();

    const note = await screen.findByRole('note');
    expect(note).toHaveTextContent('2 gene names were not imported.');
    expect(within(screen.getByRole('list', { name: 'Gene names not imported' })).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'NOTAGENE1',
      'brca3x',
    ]);
    expect(screen.getByText(/4 genes \(2 without coordinates\)/)).toBeInTheDocument();
    // A reader sees them, but no bin.
    expect(within(note).queryByRole('button')).not.toBeInTheDocument();
  });

  it('lets an admin remove a name that was not imported from the next version', async () => {
    vi.mocked(hasSuperuserRights).mockReturnValue(true);
    vi.mocked(api.get).mockImplementation((url: string) =>
      url.endsWith('/versions')
        ? Promise.resolve({ data: versionsPayload })
        : Promise.resolve({ data: { ...panelData, genes: ['BRCA1', 'BRCA2', 'NOTAGENE1'], gene_count: 3 } }),
    );
    renderPage();

    const note = await screen.findByRole('note');
    await userEvent.click(within(note).getByRole('button', { name: 'Remove NOTAGENE1 from the next version' }));

    expect(within(note).getByText('removed in v3')).toBeInTheDocument();
    expect(within(screen.getByRole('list', { name: 'Genes to remove in version 3' })).getByText('NOTAGENE1')).toBeInTheDocument();
  });

  // A failed panel request, or a failed version history, is said as such, never as a page
  // still loading or a panel without versions.
  describe('when a request fails', () => {
    const failWith = (matches: (url: string) => boolean) => {
      let failing = true;
      const working = vi.mocked(api.get).getMockImplementation()!;
      vi.mocked(api.get).mockImplementation((url, config) =>
        failing && matches(url)
          ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500, data: { detail: 'Panel store unavailable' } } }))
          : working(url, config),
      );
      return () => {
        failing = false;
      };
    };

    it('says the gene panel could not be loaded, and retries', async () => {
      const recover = failWith((url) => !url.endsWith('/versions'));
      renderPage();

      expect(await screen.findByRole('heading', { name: 'Gene panel could not be loaded' })).toBeInTheDocument();
      expect(screen.getByText('Panel store unavailable')).toBeInTheDocument();
      expect(screen.queryByText(/Loading gene panel/)).not.toBeInTheDocument();

      recover();
      await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
      expect(await screen.findByRole('heading', { name: /PanelA/ })).toBeInTheDocument();
    });

    it('says the version history could not be loaded, instead of hiding it', async () => {
      failWith((url) => url.endsWith('/versions'));
      renderPage();

      expect(
        await screen.findByText(/Could not load the panel's version history — this is not an empty result/),
      ).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: /PanelA/ })).toBeInTheDocument();
    });
  });
});
