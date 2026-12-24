import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest';
import FamilyStructuralVariantsPage from '../FamilyStructuralVariantsPage';
import api from '../../../lib/api';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { findAssemblyScopeBanner, offScopeProject } from '../../../test/familyPageBanners';
import { listedSearch } from '../../../test/markedSearch';
import { requestedFor } from '../../../test/requestedPanel';
import { held, settle } from '../../../test/settle';
import { factText } from '../../../test/factText';

// The user's saved SV searches, as the API lists them for family F1.
const savedPresets = vi.hoisted(() => ({ list: [] as unknown[] }));

vi.mock('../../../lib/api', () => ({
  default: {
    get: vi.fn((url: string) => {
      if (url.startsWith('/families/F1/structural-variants?page=1&page_size=100')) {
        return Promise.resolve({
          data: {
            variants: [
              {
                id: 'v1',
                chr: 'chr1',
                start: 1,
                end: 2,
                length: 1,
                type: 'DEL',
                gene_symbols: [],
                annotation_extra: {
                  cytoband: '1p36.33',
                },
                genotypes: [],
                sv_parents: [],
              },
            ],
            total: 1,
            // The count per type and caller the list sends; the page shows no table of it.
            summary: { DEL: { needlr: 1 } },
          },
        });
      }
      if (url.startsWith('/families/F1/structural-variants?page=1&page_size=1')) {
        return Promise.resolve({ data: { variants: [], total: 5 } });
      }
      if (url === '/families/F1') {
        return Promise.resolve({
          data: {
            pedigree: 'F1\tS1\t0\t0\t1\t2',
            members: [
              {
                sample_id: 'S1',
                role: 'proband',
                affected: true,
                sex: 'male',
              },
            ],
            projects: [],
            requests: [], requested_panels: [],
          },
        });
      }
      if (url === '/panels') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/F1/structural-variant-filter-presets') {
        return Promise.resolve({ data: savedPresets.list });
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
              shared_project_ids: [],
              is_custom: false,
            },
            {
              key: 'excluded',
              label: 'Excluded',
              group: 'collaboration',
              color: '#6b7280',
              sort_order: 20,
              scope: 'system',
              shared_project_ids: [],
              is_custom: false,
            },
          ],
        });
      }
      return Promise.resolve({ data: [] });
    }),
    post: vi.fn((_url: string, body: { name: string; scope: string }) =>
      Promise.resolve({ data: { id: 'new', ...body } }),
    ),
    delete: vi.fn(() => Promise.resolve({ data: null })),
    put: vi.fn(() =>
      Promise.resolve({
        data: {
          variant_id: 'v1',
          classification: null,
          tags: ['review'],
          tag_metadata: {},
          note: null,
        },
      }),
    ),
  },
}));

/** The page of family F1, at `url`. */
const renderPage = (url = '/families/F1/structural-variants') =>
  renderFamilyRoute('/families/:familyId/structural-variants', url, <FamilyStructuralVariantsPage />);

describe('FamilyStructuralVariantsPage', () => {
  it('shows filtered and overall variant counts', async () => {
    renderPage();
    await waitFor(() =>
      expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument()
    );
    expect(screen.getByText(factText(/All variants 5/))).toBeInTheDocument();
    // The counts are in the header; the list has no count per type and caller of its own.
    expect(screen.queryByRole('columnheader', { name: 'Type / source' })).not.toBeInTheDocument();
    expect(screen.getByText(/Pedigree/)).toBeInTheDocument();
    expect(screen.getByText(factText(/Tag library 2/))).toBeInTheDocument();
    // The SV lies in no gene the list names, so its band heads its card.
    expect(screen.getByText('1p36.33')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Gene or region')).toBeInTheDocument();
    expect(screen.getByText(/Preset or saved search/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /apply filters/i })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /review/i }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole('button', { name: /clear all filters/i }).length).toBeGreaterThan(0);
  });

  it('opens with the filter categories collapsed, and opens or closes every one at once', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());

    // As on the small-variant page: the categories sit behind "Advanced filters", which says
    // how many there are while collapsed.
    const toggle = screen.getByRole('button', { name: /Advanced filters/ });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveTextContent(/\(7 categories(, \d+ with filters set)?\)/);
    const panel = document.getElementById(toggle.getAttribute('aria-controls') ?? '') as HTMLElement;
    expect(panel).not.toBeVisible();
    expect(screen.queryByRole('button', { name: 'Expand all' })).not.toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(panel).toBeVisible();
    const rows = Array.from(panel.querySelectorAll('details'));
    expect(rows).toHaveLength(7);
    expect(rows.every((row) => !row.open)).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Expand all' }));
    expect(rows.every((row) => row.open)).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Collapse all' }));
    expect(rows.every((row) => !row.open)).toBe(true);
  });

  it('keeps the filters as they are while the filter panel is hidden', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
    fireEvent.change(screen.getByPlaceholderText('Gene or region'), { target: { value: 'BRCA2' } });

    fireEvent.click(screen.getByRole('button', { name: 'Hide filters' }));
    expect(screen.getByRole('button', { name: 'Show filters' })).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(screen.getByRole('button', { name: 'Show filters' }));
    expect(screen.getByPlaceholderText('Gene or region')).toHaveValue('BRCA2');
  });

  it('opens a short list as cards and toggles only between table and cards', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());

    const toggle = screen.getByRole('tablist', { name: 'SV display mode' });
    expect(within(toggle).getAllByRole('tab').map((tab) => tab.textContent)).toEqual(['Table', 'Cards']);
    expect(within(toggle).getByRole('tab', { name: 'Cards' })).toHaveAttribute('aria-selected', 'true');

    fireEvent.click(within(toggle).getByRole('tab', { name: 'Table' }));
    expect(within(toggle).getByRole('tab', { name: 'Table' })).toHaveAttribute('aria-selected', 'true');
    expect(within(toggle).getByRole('tab', { name: 'Cards' })).toHaveAttribute('aria-selected', 'false');
    expect(await screen.findByRole('columnheader', { name: /^Source/ })).toBeInTheDocument();
  });

  it('shows the Source column by default, since several callers call one SV under one id', async () => {
    // Each caller's call is a row of its own, with its own evidence and drift: the
    // table hid the column that tells them apart.
    renderPage();
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
    fireEvent.click(screen.getByRole('tab', { name: 'Table' }));
    expect(await screen.findByRole('columnheader', { name: /^Source/ })).toBeInTheDocument();
  });

  it('leaves the Phenotype column out by default, as its long lines widen the table, and adds it on request', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
    fireEvent.click(screen.getByRole('tab', { name: 'Table' }));
    expect(await screen.findByRole('columnheader', { name: /^Source/ })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /^Phenotype/ })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('checkbox', { name: 'Phenotype' }));
    expect(screen.getByRole('columnheader', { name: /^Phenotype/ })).toBeInTheDocument();
  });

  it('opens the genome workspaces in a new tab so the filtered list is not re-run on every look', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());

    // Per-variant loci and the whole-genome workspaces in the header both leave the
    // list behind, so both open a tab rather than replacing it.
    for (const name of [
      // IGV is labelled with the window it opens — the chr1:1-2 call padded by
      // SV_IGV_FLANK_BP either side, clamped to 1 — while the chromosome view names
      // the call itself.
      /open igv at chr1:1-1002 \(opens in a new tab\)/i,
      /open chromosome view around chr1:1-2 \(opens in a new tab\)/i,
      /open the genome overview \(opens in a new tab\)/i,
      /open the circos view \(opens in a new tab\)/i,
    ]) {
      const link = screen.getByRole('link', { name });
      expect(link).toHaveAttribute('target', '_blank');
      expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    }
  });

  it('can save a quick review tag without updating count-only cache entries as variant pages', async () => {
    renderPage();

    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
    fireEvent.click(screen.getAllByRole('button', { name: /^review$/i })[0]);

    await waitFor(() => expect(screen.getByText(/Variant review saved/i)).toBeInTheDocument());
    // A tag toggle leaves the CNV (ClinGen) scoring out of the request, so the server keeps
    // the stored one: sent, even as null, it would replace or clear it.
    const [, body] = (api.put as unknown as Mock).mock.calls.at(-1)!;
    expect(JSON.parse(JSON.stringify(body))).not.toHaveProperty('cnv_acmg');
  });

  // The monogenic and the conventional NIPT of each of two pregnancies: the SVs (ccnv) are the
  // conventional NIPTs', so the page reads one of those at a time, never a monogenic NIPT (which
  // holds none) and never both pregnancies at once.
  it('reads a family with the conventional NIPT of two pregnancies one pregnancy at a time', async () => {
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
    const get = api.get as unknown as Mock;
    const workingGet = get.getMockImplementation()!;
    get.mockImplementation((url: string) =>
      url === '/families/F1'
        ? (workingGet(url) as Promise<{ data: Record<string, unknown> }>).then((res) => ({
            data: {
              ...res.data,
              metadata: {
                analyses: [
                  'conventional_nipt:ZW1',
                  'conventional_nipt:ZW2',
                  'monogenic_nipt:ZW1',
                  'monogenic_nipt:ZW2',
                ],
                package_imports: {
                  'monogenic_nipt:ZW1': record(['nipt_p1'], [], '2026-11-01T10:00:00'),
                  'conventional_nipt:ZW1': record([], ['ccnv_p1'], '2026-11-02T10:00:00'),
                  'monogenic_nipt:ZW2': record(['nipt_p2'], [], '2026-11-03T10:00:00'),
                  'conventional_nipt:ZW2': record([], ['ccnv_p2'], '2026-11-04T10:00:00'),
                },
              },
            },
          }))
        : workingGet(url),
    );
    try {
      renderPage();
      const select = await screen.findByRole('combobox', { name: 'Analysis whose data are shown' });
      expect(select).toHaveValue('conventional_nipt:ZW2');
      expect(within(select).getAllByRole('option').map((option) => option.textContent)).toEqual([
        'conventional NIPT of pregnancy ZW1',
        'conventional NIPT of pregnancy ZW2',
      ]);
      await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
      expect(get).toHaveBeenCalledWith(
        expect.stringMatching(/^\/families\/F1\/structural-variants\?page=1&page_size=100.*analysis=conventional_nipt%3AZW2/),
        expect.anything(),
      );
      // A review saved is that pregnancy's conventional NIPT's.
      fireEvent.click(screen.getAllByRole('button', { name: /^review$/i })[0]);
      await waitFor(() => expect(screen.getByText(/Variant review saved/i)).toBeInTheDocument());
      const [path] = (api.put as unknown as Mock).mock.calls.at(-1)!;
      expect(path).toBe('/families/F1/structural-variants/v1/review?analysis=conventional_nipt%3AZW2');

      fireEvent.change(select, { target: { value: 'conventional_nipt:ZW1' } });
      await waitFor(() =>
        expect(get).toHaveBeenCalledWith(expect.stringMatching(/structural-variants\?.*analysis=conventional_nipt%3AZW1/), expect.anything()),
      );
      // No request reads the family's SVs without naming the analysis, nor names a monogenic NIPT.
      const svReads = get.mock.calls
        .map(([url]) => String(url))
        .filter((url) => url.startsWith('/families/F1/structural-variants?'));
      expect(svReads.filter((url) => !url.includes('analysis=conventional_nipt'))).toEqual([]);
    } finally {
      get.mockImplementation(workingGet);
    }
  });

  it('sends a quick tag toggle with the rest of the review: its class, its tags in order, its note', async () => {
    const get = api.get as unknown as Mock;
    const workingGet = get.getMockImplementation()!;
    get.mockImplementation((url: string) =>
      url.startsWith('/families/F1/structural-variants?page=1&page_size=100')
        ? (workingGet(url) as Promise<{ data: { variants: Record<string, unknown>[] } }>).then((res) => ({
            data: {
              ...res.data,
              variants: res.data.variants.map((variant) => ({
                ...variant,
                review: {
                  variant_id: 'v1',
                  // Stored as the bare class word: sent back as stored, as every quick tag
                  // toggle sends the text; it shows as the class label.
                  classification: 'likely pathogenic',
                  tags: ['mosaic'],
                  tag_metadata: {},
                  note: 'Breakpoint in intron 10.',
                  updated_at: '2026-10-01T10:00:00Z',
                },
              })),
            },
          }))
        : workingGet(url),
    );
    try {
      renderPage();
      await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
      fireEvent.click(screen.getAllByRole('button', { name: /^review$/i })[0]);
      await waitFor(() => expect(screen.getByText(/Variant review saved/i)).toBeInTheDocument());

      const [path, body] = (api.put as unknown as Mock).mock.calls.at(-1)!;
      expect(path).toBe('/families/F1/structural-variants/v1/review');
      expect(JSON.parse(JSON.stringify(body))).toEqual({
        classification: 'likely pathogenic',
        tags: ['mosaic', 'review'],
        note: 'Breakpoint in intron 10.',
        expected_updated_at: '2026-10-01T10:00:00Z',
      });
    } finally {
      get.mockImplementation(workingGet);
    }
  });

  it('saves a CNV classification naming the caller of the row it was made on', async () => {
    const get = api.get as unknown as Mock;
    const workingGet = get.getMockImplementation()!;
    // NeedlR and an upload call one deletion under one id: a row each, one review.
    get.mockImplementation((url: string) =>
      url.startsWith('/families/F1/structural-variants?page=1&page_size=100')
        ? (workingGet(url) as Promise<{ data: { variants: Record<string, unknown>[] } }>).then((res) => ({
            data: {
              ...res.data,
              variants: [
                { ...res.data.variants[0], source: 'needlr', gene_pli: 0.99 },
                { ...res.data.variants[0], source: 'sniffles' },
              ],
              total: 2,
            },
          }))
        : workingGet(url),
    );
    try {
      renderPage();
      const uploadCard = (await screen.findByText('sniffles', { selector: 'dd' })).closest('article') as HTMLElement;
      fireEvent.click(within(uploadCard).getByRole('button', { name: 'ACMG (CNV)' }));
      fireEvent.click(await screen.findByRole('button', { name: /save classification/i }));
      await waitFor(() => expect(screen.getByText(/Variant review saved/i)).toBeInTheDocument());

      const [path, body] = (api.put as unknown as Mock).mock.calls.at(-1)!;
      expect(path).toBe('/families/F1/structural-variants/v1/review');
      const sent = JSON.parse(JSON.stringify(body));
      expect(sent).toMatchObject({ source: 'sniffles', cnv_acmg: { kind: 'loss' } });
      // A small variant's ACMG classification and compound-het review: the SV route takes
      // neither.
      expect(sent).not.toHaveProperty('acmg');
      expect(sent).not.toHaveProperty('compound_het');
    } finally {
      get.mockImplementation(workingGet);
    }
  });

  it('marks the search the list was read with, and no other by itself', async () => {
    const [get, post] = [api.get as unknown as Mock, api.post as unknown as Mock];
    post.mockClear();
    renderPage('/families/F1/structural-variants?type=DEL&prioritize=false&sort=length&order=desc');
    const mark = await screen.findByRole('button', { name: 'Mark this search for the analysis' });
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
    expect(post).not.toHaveBeenCalled();

    post.mockResolvedValueOnce({ data: listedSearch({ kind: 'structural_variants', name: 'Deletions', genes: null }) });
    fireEvent.click(mark);
    fireEvent.change(screen.getByRole('textbox', { name: 'Name of the marked search' }), { target: { value: 'Deletions' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mark' }));

    expect(await screen.findByText('Marked “Deletions”: 132 variants.')).toBeInTheDocument();
    const listed = String(get.mock.calls.findLast(([url]) => String(url).includes('type=DEL'))?.[0]);
    expect(post).toHaveBeenCalledWith(
      listed.replace('/structural-variants?', '/structural-variants/marked-searches?'),
      { name: 'Deletions' },
    );
    expect(listed).toContain('sort=length&order=desc');
  });

  it("saves the review dialog without a small variant's ACMG or compound-het fields", async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: /tags & notes/i }));
    fireEvent.change(await screen.findByPlaceholderText('Note or rationale'), {
      target: { value: 'Breakpoints checked.' },
    });
    fireEvent.click(screen.getByRole('button', { name: /save review/i }));
    await waitFor(() => expect(screen.getByText(/Variant review saved/i)).toBeInTheDocument());

    const [path, body] = (api.put as unknown as Mock).mock.calls.at(-1)!;
    expect(path).toBe('/families/F1/structural-variants/v1/review');
    const sent = JSON.parse(JSON.stringify(body));
    expect(sent).toMatchObject({ note: 'Breakpoints checked.', tags: [] });
    expect(sent).not.toHaveProperty('acmg');
    expect(sent).not.toHaveProperty('compound_het');
  });

  it('searches the region flags left ticked, each as its own parameter', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
    fireEvent.click(screen.getByLabelText('Segdup'));
    fireEvent.click(screen.getByLabelText('Repeat'));
    fireEvent.click(screen.getByLabelText('Segdup'));
    expect(screen.getByLabelText('Segdup')).not.toBeChecked();
    expect(screen.getByLabelText('Repeat')).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    const get = api.get as unknown as Mock;
    await waitFor(() =>
      expect(
        get.mock.calls.some(([url]) => String(url).includes('region_flag=Repeat')),
      ).toBe(true),
    );
    const searched = get.mock.calls
      .map(([url]) => String(url))
      .filter((url) => url.includes('region_flag='));
    expect(searched.every((url) => !url.includes('Segdup'))).toBe(true);
  });

  it('searches only the SVs over an exon when that location filter is ticked', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
    fireEvent.click(screen.getByLabelText(/^Over exons only/));
    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    const get = api.get as unknown as Mock;
    await waitFor(() =>
      expect(get.mock.calls.some(([url]) => String(url).includes('exonic_only=true'))).toBe(true),
    );
    expect(screen.getByRole('button', { name: /Over exons only/ })).toBeInTheDocument();
  });

  it('searches the SVs without a call in a parent, and offers de novo as read from NeedlR only', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: /Advanced filters/ }));
    const inheritance = screen.getByRole('combobox', { name: 'Inheritance' });
    expect(within(inheritance).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Any',
      "De novo (NeedlR's SVs only)",
      'Maternal',
      'Paternal',
      'Inherited (both parents)',
      'No call in a parent (de novo or not known)',
    ]);
    fireEvent.change(inheritance, { target: { value: 'no_parent_call' } });
    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    const get = api.get as unknown as Mock;
    await waitFor(() =>
      expect(get.mock.calls.some(([url]) => String(url).includes('inheritance=no_parent_call'))).toBe(true),
    );
    expect(
      screen.getByRole('button', { name: /No call in a parent \(de novo or not known\)/ }),
    ).toBeInTheDocument();
  });

  // A search that read only part of the callset, or could not keep what it should, says so above
  // the table.
  describe('when the search is not complete', () => {
    const get = api.get as unknown as Mock;
    let workingGet: ((url: string) => Promise<unknown>) | undefined;

    beforeEach(() => {
      workingGet = get.getMockImplementation();
    });
    afterEach(() => {
      get.mockImplementation(workingGet!);
    });

    const renderWithSearch = (flags: Record<string, unknown>) => {
      get.mockImplementation((url: string) =>
        url.startsWith('/families/F1/structural-variants?page=1&page_size=100')
          ? (workingGet!(url) as Promise<{ data: Record<string, unknown> }>).then((res) => ({
              data: { ...res.data, ...flags },
            }))
          : workingGet!(url),
      );
      renderPage();
    };

    it('says the search stopped after the candidate cap and marks the total a lower bound', async () => {
      renderWithSearch({ total_is_estimated: true, candidates_capped: true, candidate_limit: 50000 });
      const notice = await screen.findByTestId('candidate-cap-notice');
      expect(notice).toHaveTextContent(
        'Results may be incomplete: the search stopped after the first 50,000 candidate SVs',
      );
      expect(notice).toHaveTextContent('Narrow the filters (a region, a gene panel or a gene)');
      expect(screen.getByText(factText('Showing 1+'))).toBeInTheDocument();
      expect(screen.getByText(/Filtered 1\+ of 5 imported SVs/)).toBeInTheDocument();
    });

    it('says a prioritised ranking covered only its window', async () => {
      renderWithSearch({ total_is_estimated: true, ranking_truncated: true, candidate_limit: 5000 });
      expect(await screen.findByTestId('candidate-cap-notice')).toHaveTextContent(
        'Ranking may be incomplete: the prioritizer ranked only the first 5,000 candidate SVs',
      );
    });

    it('says that no known CNV syndrome could be kept without the assembly\'s known regions', async () => {
      renderWithSearch({ known_cnvs_unavailable: true });
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'The known CNV syndromes could not be kept: CoGA holds no known CNV regions for this assembly.',
      );
    });

    it('says that the second hits could not be read, and never shows it as none', async () => {
      renderWithSearch({ sv_second_hit_unavailable: true });
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'The second hits could not be read: no SV here names one, and the ranking counts none.',
      );
    });

    it('says what a typed gene name was read as', async () => {
      renderWithSearch({
        gene_name_notes: [{ text: 'GBA is a former name of GBA1: the search reads GBA1.', warning: false }],
      });
      expect(await screen.findByRole('note', { name: 'Gene names read' })).toHaveTextContent(
        'GBA is a former name of GBA1: the search reads GBA1.',
      );
    });

    it('shows no notice for a complete search', async () => {
      renderWithSearch({});
      await waitFor(() => expect(screen.getByText(factText('Showing 1'))).toBeInTheDocument());
      expect(screen.queryByTestId('candidate-cap-notice')).not.toBeInTheDocument();
      expect(screen.queryByText(/known CNV syndromes could not be kept/)).not.toBeInTheDocument();
    });
  });

  // A failed request is said as such, never as a family without SVs.
  describe('when a request fails', () => {
    const get = api.get as unknown as Mock;
    let workingGet: ((url: string) => Promise<unknown>) | undefined;
    const serverError = () => Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));

    beforeEach(() => {
      workingGet = get.getMockImplementation();
    });
    afterEach(() => {
      get.mockImplementation(workingGet!);
    });

    /** The working API, with the matching requests failing until `recover` is called. */
    const failing = (matches: (url: string) => boolean) => {
      let failed = true;
      get.mockImplementation((url: string) => (failed && matches(url) ? serverError() : workingGet!(url)));
      return {
        recover: () => {
          failed = false;
        },
      };
    };


    it('says a failed search failed, and runs it again on retry', async () => {
      const search = failing((url) => url.startsWith('/families/F1/structural-variants?page=1&page_size=100'));
      const searches = () =>
        get.mock.calls.filter(([url]) => String(url).startsWith('/families/F1/structural-variants?page=1&page_size=100'))
          .length;
      const earlier = searches();
      renderPage();

      // The page runs a search before its default filters apply, and again after: wait
      // for the default search to have failed too, so the page is settled.
      await waitFor(() => expect(searches() - earlier).toBeGreaterThanOrEqual(2));
      const failure = await screen.findByText(/Could not load the structural variants — this is not an empty result/);
      expect(screen.getByText(factText('Showing —'))).toBeInTheDocument();
      expect(screen.queryByText('1p36.33')).not.toBeInTheDocument();

      search.recover();
      fireEvent.click(within(failure).getByRole('button', { name: 'Retry' }));
      expect(await screen.findByText('1p36.33')).toBeInTheDocument();
      expect(screen.getByText(factText('Showing 1'))).toBeInTheDocument();
    });

    it('does not show the filtered count as the total when the total could not be loaded', async () => {
      failing((url) => url === '/families/F1/structural-variants?page=1&page_size=1');
      renderPage();

      expect(await screen.findByText(/Filtered 1 SVs; the number imported could not be loaded/)).toBeInTheDocument();
      expect(screen.getByText(factText('All variants —'))).toBeInTheDocument();
    });

    // A location that reads as neither a gene nor a region is not searched as a
    // gene name: from the form it is named under its field, from a URL it fails the search.
    it('names an unreadable location under its field instead of searching it', async () => {
      renderPage();
      await waitFor(() => expect(screen.getByText(factText('Showing 1'))).toBeInTheDocument());
      const searchesBefore = get.mock.calls.length;

      fireEvent.change(screen.getByPlaceholderText('Gene or region'), { target: { value: 'chr1:100-' } });
      fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

      expect(await screen.findByText(/Location 'chr1:100-' is not a gene or chr:start-end\. Nothing was searched\./)).toBeInTheDocument();
      expect(get.mock.calls.slice(searchesBefore).some(([url]) => String(url).includes('gene=chr1'))).toBe(false);
    });

    it('fails a search whose URL carries an unreadable location', async () => {
      renderPage('/families/F1/structural-variants?page=1&locus=chr1%3A100-');

      expect(
        await screen.findByText(/Could not load the structural variants — this is not an empty result\. Location 'chr1:100-' is not a gene or chr:start-end/),
      ).toBeInTheDocument();
      expect(get.mock.calls.some(([url]) => String(url).includes('gene=chr1'))).toBe(false);
    });

    // The page opens on the panel requested for the analysis, where one is set (REQ-DIAG-018).
    it('opens on the requested panel, with the Mendeliome one press away', async () => {
      get.mockImplementation(async (url: string) => {
        if (url === '/panels') {
          return { data: [{ id: 'epilepsy-1', name: 'Epilepsy' }, { id: 'MENDEL', name: 'Mendeliome', source: 'mendeliome' }] };
        }
        const answer = (await workingGet!(url)) as { data: object };
        return url === '/families/F1' ? { data: { ...answer.data, requested_panels: [requestedFor(null)] } } : answer;
      });
      const searches = () =>
        get.mock.calls.map(([url]) => String(url)).filter((url) => url.includes('/structural-variants?page=1&page_size=100'));
      renderPage();
      expect(await screen.findByText('Gene panel: Epilepsy')).toBeInTheDocument();
      expect(searches().at(-1)).toContain('panel_id=epilepsy-1');
      fireEvent.click(screen.getByRole('button', { name: 'Mendeliome' }));
      expect(await screen.findByText('Gene panel: Mendeliome')).toBeInTheDocument();
      await waitFor(() => expect(searches().at(-1)).toContain('panel_id=MENDEL'));
    });

    it('keeps an applied panel visible when the panel list could not be loaded', async () => {
      failing((url) => url === '/panels');
      renderPage('/families/F1/structural-variants?page=1&panel_id=P1');

      expect(await screen.findByText(/Could not load the gene panel list — this is not an empty result/)).toHaveTextContent(
        /Panels cannot be chosen, and the default Mendeliome scope is not applied/,
      );
      fireEvent.click(screen.getByRole('button', { name: /Advanced filters/ }));
      const panelSelect = screen.getByRole('combobox', { name: /panel/i });
      expect(panelSelect).toHaveValue('P1');
      expect(within(panelSelect).getByRole('option', { name: 'Panel P1 (not in the panel list)' })).toBeInTheDocument();
    });

    it('names the applied panel on its chip, not the one chosen in the form', async () => {
      get.mockImplementation((url: string) =>
        url === '/panels'
          ? Promise.resolve({ data: [{ id: 'PA', name: 'Panel A' }, { id: 'PB', name: 'Panel B' }] })
          : workingGet!(url),
      );
      renderPage('/families/F1/structural-variants?page=1&panel_id=PA');

      expect(await screen.findByText('Gene panel: Panel A')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: /Advanced filters/ }));
      fireEvent.change(screen.getByRole('combobox', { name: /panel/i }), { target: { value: 'PB' } });

      // The results are filtered by Panel A until the form is applied; the chip said Panel B.
      expect(screen.getByText('Gene panel: Panel A')).toBeInTheDocument();
      expect(screen.queryByText('Gene panel: Panel B')).not.toBeInTheDocument();
    });
  });

  // The family record holds what the header warns of: an import that left the
  // family incomplete, and an assembly outside the validated scope. The SVs are not shown
  // without those warnings, neither while the record loads nor when it could not be loaded.
  describe('without the family record', () => {
    const get = api.get as unknown as Mock;
    let workingGet: ((url: string) => Promise<unknown>) | undefined;

    beforeEach(() => {
      workingGet = get.getMockImplementation();
    });
    afterEach(() => {
      get.mockImplementation(workingGet!);
    });


    it('shows none of the SVs before the family, and then its reference, are in', async () => {
      const family = held();
      const reference = held();
      get.mockImplementation((url: string) => {
        if (url === '/families/F1') {
          // The family on project p1, whose assembly is outside the validated scope.
          return family.answered
            .then(() => workingGet!(url) as Promise<{ data: Record<string, unknown> }>)
            .then(({ data }) => ({ data: { ...data, projects: ['p1'] } }));
        }
        if (url === '/projects/summaries') return reference.answered.then(() => ({ data: [offScopeProject('p1')] }));
        return workingGet!(url);
      });
      renderPage();

      // The SVs are in meanwhile: the page still says it is loading.
      await settle(get);
      expect(screen.getByRole('status', { name: 'Loading structural variants' })).toBeInTheDocument();
      expect(screen.queryByText('1p36.33')).not.toBeInTheDocument();

      // The family alone is not enough: without its reference, the scope warning is unknown.
      family.release();
      await settle(get);
      expect(screen.getByRole('status', { name: 'Loading structural variants' })).toBeInTheDocument();
      expect(screen.queryByText('1p36.33')).not.toBeInTheDocument();

      reference.release();
      expect(await screen.findByText('1p36.33')).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Family F1' })).toBeInTheDocument();
      await findAssemblyScopeBanner();
    });

    it('reads the list and its total in the page’s project, as the export does', async () => {
      // A family of two projects on two assemblies: the project picks the assembly, and a
      // list without one answered 400 where the export, which sent it, worked.
      get.mockImplementation((url: string) => {
        if (url === '/families/F1') {
          return (workingGet!(url) as Promise<{ data: Record<string, unknown> }>).then(({ data }) => ({
            data: { ...data, projects: ['p1', 'p2'] },
          }));
        }
        if (url === '/projects/summaries') {
          return Promise.resolve({
            data: [
              offScopeProject('p1'),
              { ...offScopeProject('p2'), assembly_id: 'assembly-38', assembly_name: 'GRCh38', assembly_validated: true },
            ],
          });
        }
        return workingGet!(url);
      });
      renderPage('/families/F1/structural-variants?project_id=p2');

      expect(await screen.findByText('1p36.33')).toBeInTheDocument();
      const read = get.mock.calls
        .map(([url]) => String(url))
        .filter((url) => url.startsWith('/families/F1/structural-variants?'));
      // The header's check whether the family has SVs reads apart from the page's list.
      const searched = read.filter((url) => !url.includes('count_only=true'));
      expect(searched.length).toBe(2); // the list and its total, each once
      // Each in the page's project: none ran without it first, the header's check neither.
      expect(searched.map((url) => new URLSearchParams(url.split('?')[1]).get('project_id'))).toEqual(['p2', 'p2']);
      await waitFor(() =>
        expect(
          get.mock.calls
            .map(([url]) => String(url))
            .filter((url) => url.startsWith('/families/F1/structural-variants?') && url.includes('count_only=true'))
            .map((url) => new URLSearchParams(url.split('?')[1]).get('project_id')),
        ).toEqual(['p2']),
      );
    });

    it('says the family could not be loaded, shows none of the SVs, and loads them on retry', async () => {
      let familyFails = true;
      get.mockImplementation((url: string) =>
        url === '/families/F1' && familyFails
          ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
          : workingGet!(url),
      );
      renderPage();

      const failure = (await screen.findByRole('heading', { name: 'Family could not be loaded' })).closest(
        '.page-state',
      ) as HTMLElement;
      // The SVs are in meanwhile, and not shown.
      await settle(get);
      expect(failure).toBeInTheDocument();
      expect(failure).toHaveTextContent('This is a failed request, not a missing family.');
      expect(screen.queryByText('1p36.33')).not.toBeInTheDocument();
      expect(screen.queryByText(factText(/^Showing/))).not.toBeInTheDocument();

      familyFails = false;
      fireEvent.click(within(failure).getByRole('button', { name: 'Retry' }));
      expect(await screen.findByText('1p36.33')).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Family F1' })).toBeInTheDocument();
    });
  });

  // A saved SV search is this family's or reusable, and can be deleted on the page.
  describe('saved searches', () => {
    const familyPreset = {
      id: 'p-family',
      name: 'Large deletions',
      description: null,
      scope: 'family',
      family_id: 'fam-uuid',
      owner: 'analyst',
      filters: {},
      sample_filters: {},
      sample_templates: {},
    };
    const reusablePreset = { ...familyPreset, id: 'p-global', name: 'Rare CNVs', scope: 'global', family_id: null };

    beforeEach(() => {
      savedPresets.list = [familyPreset, reusablePreset];
    });
    afterEach(() => {
      savedPresets.list = [];
      vi.restoreAllMocks();
    });

    const openSavePanel = async () => {
      renderPage();
      await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
      fireEvent.click(screen.getByRole('button', { name: /save current/i }));
      fireEvent.change(screen.getByPlaceholderText('Filter name'), { target: { value: ' Rare CNVs ' } });
    };

    const choose = async (presetId: string) => {
      const select = screen.getByRole('combobox', { name: 'Preset or saved search' });
      await waitFor(() => expect(within(select).getByRole('option', { name: /Rare CNVs/ })).toBeInTheDocument());
      fireEvent.change(select, { target: { value: `saved:${presetId}` } });
    };

    it('saves a search for this family unless asked to make it reusable', async () => {
      await openSavePanel();
      expect(screen.getByRole('radio', { name: 'This family' })).toBeChecked();
      fireEvent.click(screen.getByRole('button', { name: /^save$/i }));

      await waitFor(() =>
        expect(api.post).toHaveBeenCalledWith(
          '/families/F1/structural-variant-filter-presets',
          expect.objectContaining({ name: 'Rare CNVs', scope: 'family' }),
        ),
      );
    });

    it('saves a reusable search, for every family the user opens', async () => {
      await openSavePanel();
      fireEvent.click(screen.getByRole('radio', { name: /every family i open/i }));
      fireEvent.click(screen.getByRole('button', { name: /^save$/i }));

      await waitFor(() =>
        expect(api.post).toHaveBeenCalledWith(
          '/families/F1/structural-variant-filter-presets',
          expect.objectContaining({ name: 'Rare CNVs', scope: 'global' }),
        ),
      );
      expect(await screen.findByText('Saved search updated.')).toBeInTheDocument();
      expect(screen.queryByPlaceholderText('Filter name')).not.toBeInTheDocument();
    });

    it('keeps what was typed when a save is refused', async () => {
      (api.post as Mock).mockRejectedValueOnce({ response: { status: 400, data: { detail: 'Preset name cannot be blank' } } });
      await openSavePanel();
      fireEvent.click(screen.getByRole('button', { name: /^save$/i }));

      expect(await screen.findByText(/Preset name cannot be blank|Unable to save this search preset/)).toBeInTheDocument();
      expect(screen.getByPlaceholderText('Filter name')).toHaveValue(' Rare CNVs ');
    });

    it('offers to delete only a saved search, and deletes it once confirmed', async () => {
      const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
      renderPage();
      await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
      // A built-in preset is no saved search: nothing to delete.
      fireEvent.change(screen.getByRole('combobox', { name: 'Preset or saved search' }), {
        target: { value: 'built-in:dominant' },
      });
      expect(screen.queryByRole('button', { name: /delete saved search/i })).not.toBeInTheDocument();

      await choose('p-global');
      fireEvent.click(screen.getByRole('button', { name: /delete saved search/i }));

      // A reusable search goes from every family: the question says so.
      expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/"Rare CNVs".*every family/));
      await waitFor(() =>
        expect(api.delete).toHaveBeenCalledWith('/families/F1/structural-variant-filter-presets/p-global'),
      );
      expect(await screen.findByText('Saved search deleted.')).toBeInTheDocument();
      expect(screen.getByRole('combobox', { name: 'Preset or saved search' })).toHaveValue('');
    });

    it('deletes nothing when the deletion is not confirmed', async () => {
      vi.spyOn(window, 'confirm').mockReturnValue(false);
      renderPage();
      await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
      await choose('p-family');
      fireEvent.click(screen.getByRole('button', { name: /delete saved search/i }));

      expect(api.delete).not.toHaveBeenCalled();
    });

    it('says why a deletion failed and keeps the search selected', async () => {
      vi.spyOn(window, 'confirm').mockReturnValue(true);
      (api.delete as Mock).mockRejectedValueOnce({ response: { status: 404, data: { detail: 'Preset not found' } } });
      renderPage();
      await waitFor(() => expect(screen.getByText(factText(/Showing 1/))).toBeInTheDocument());
      await choose('p-family');
      fireEvent.click(screen.getByRole('button', { name: /delete saved search/i }));

      expect(await screen.findByText(/Preset not found|Unable to delete this saved search/)).toBeInTheDocument();
      expect(screen.getByRole('combobox', { name: 'Preset or saved search' })).toHaveValue('saved:p-family');
    });
  });
});
