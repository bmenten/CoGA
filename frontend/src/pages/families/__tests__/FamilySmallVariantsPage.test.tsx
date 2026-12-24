import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import FamilySmallVariantsPage from '../FamilySmallVariantsPage';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { listedSearch } from '../../../test/markedSearch';
import { requestedFor } from '../../../test/requestedPanel';
import { BUILT_IN_SMALL_PRESETS } from '../smallVariantPresets';
import { factText } from '../../../test/factText';

const apiMock = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  delete: vi.fn(),
}));

vi.mock('../../../lib/api', () => ({
  default: apiMock,
}));

/** A proband with both parents. */
const TRIO = [
  { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
  { sample_id: 'MOM', role: 'mother', affected: false, sex: 'female' },
  { sample_id: 'DAD', role: 'father', affected: false, sex: 'male' },
];

/** Family F1 with `members`, the gene panels given, no saved searches or tags, and no variants. */
const serveEmptySearch = (members: unknown[], panels: unknown[] = [], record: object = {}) =>
  apiMock.get.mockImplementation((url: string) => {
    if (url === '/families/F1') {
      return Promise.resolve({ data: { members, projects: [], requests: [], requested_panels: [], ...record } });
    }
    if (url === '/panels') return Promise.resolve({ data: panels });
    if (url === '/families/F1/small-variant-filter-presets' || url === '/families/F1/small-variant-tags') {
      return Promise.resolve({ data: [] });
    }
    if (url.startsWith('/families/F1/small-variants?')) {
      return Promise.resolve({ data: { variants: [], total: 0 } });
    }
    return Promise.resolve({ data: {} });
  });

/** The page of family F1, at `url`. */
const renderPage = (url = '/families/F1/small-variants') =>
  renderFamilyRoute('/families/:familyId/small-variants', url, <FamilySmallVariantsPage />);

describe('FamilySmallVariantsPage', () => {
  beforeEach(() => {
    localStorage.clear();
    apiMock.get.mockReset();
    apiMock.post.mockReset();
    apiMock.put.mockReset();
    apiMock.delete.mockReset();

    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({
          data: {
            members: [],
            projects: [],
            requests: [], requested_panels: [],
          },
        });
      }
      if (url === '/panels') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/F1/small-variant-filter-presets') {
        return Promise.resolve({
          data: [
            {
              id: 'preset-1',
              owner: 'reviewer',
              name: 'Dominant shortlist',
              description: 'Saved family search',
              filters: { impact: 'HIGH' },
              sample_filters: {},
              sample_templates: {},
              created_at: '2026-04-14T10:00:00Z',
              updated_at: '2026-04-14T10:00:00Z',
            },
          ],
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
              key: 'excluded',
              label: 'Excluded',
              group: 'collaboration',
              color: '#64748b',
              sort_order: 20,
              scope: 'system',
              is_custom: false,
            },
            {
              key: 'needs_rna',
              label: 'Needs RNA',
              group: 'custom',
              color: '#c58a18',
              sort_order: 500,
              scope: 'global',
              is_custom: true,
            },
          ],
        });
      }
      if (url.startsWith('/families/F1/small-variants?page=1&page_size=100')) {
        return Promise.resolve({
          data: {
            variants: [
              {
                id: 'v1',
                chr: '2',
                start: 120,
                end: 120,
                type: 'SNV',
                gene: 'BRCA2',
                ref: 'A',
                alt: 'G',
                impact: 'LOW',
                effect: 'synonymous_variant',
                clinvar: 'Pathogenic',
                gnomad_af_unread: [],
                genotypes: [],
                review: {
                  variant_id: 'v1',
                  classification: 'VUS - class 3',
                  tags: ['review', 'acmg_class_3'],
                  tag_metadata: {
                    review: {
                      updated_by: 'reviewer',
                      updated_at: '2026-04-14T10:00:00Z',
                    },
                    acmg_class_3: {
                      updated_by: 'reviewer',
                      updated_at: '2026-04-14T10:00:00Z',
                    },
                  },
                  note: 'Worth follow-up',
                  updated_by: 'reviewer',
                  updated_at: '2026-04-14T10:00:00Z',
                },
              },
              {
                id: 'v2',
                chr: '1',
                start: 10,
                end: 10,
                type: 'SNV',
                gene: 'ALPHA',
                ref: 'C',
                alt: 'T',
                impact: 'MODERATE',
                effect: 'missense_variant',
                clinvar: 'Likely benign',
                gnomad_af_unread: [],
                genotypes: [],
              },
              {
                id: 'v3',
                chr: '1',
                start: 80,
                end: 80,
                type: 'SNV',
                gene: 'TP53',
                ref: 'G',
                alt: 'A',
                impact: 'HIGH',
                effect: 'stop_gained',
                gnomad_af_unread: [],
                genotypes: [],
              },
            ],
            total: 31,
          },
        });
      }
      if (url.startsWith('/families/F1/small-variants?page=1&page_size=1')) {
        return Promise.resolve({ data: { variants: [], total: 31 } });
      }
      return Promise.resolve({ data: {} });
    });

    apiMock.post.mockImplementation((url: string, payload?: unknown) =>
      Promise.resolve({
        data:
          url === '/families/F1/small-variant-filter-presets'
            ? {
                id: 'preset-created',
                owner: 'reviewer',
                name: 'Saved',
                description: null,
                filters: (payload as { filters?: unknown })?.filters || {},
                sample_filters: (payload as { sample_filters?: unknown })?.sample_filters || {},
                sample_templates: (payload as { sample_templates?: unknown })?.sample_templates || {},
                created_at: '2026-04-14T10:00:00Z',
                updated_at: '2026-04-14T10:00:00Z',
              }
            : {},
      }),
    );
    apiMock.put.mockResolvedValue({ data: {} });
    apiMock.delete.mockResolvedValue({ data: {} });
  });

  it('marks the search the list was read with, named by the preset and the panel it is', async () => {
    serveEmptySearch(TRIO, [{ id: 'panel-1', name: 'Kidney', genes: ['PKD1'], gene_count: 1 }]);
    apiMock.post.mockResolvedValue({ data: listedSearch({ name: 'De novo, Kidney', variants: 0 }) });
    renderPage('/families/F1/small-variants?impact=HIGH&panel_id=panel-1&prioritize=false');
    fireEvent.click(await screen.findByRole('button', { name: 'Mark this search for the analysis' }));
    // No preset is this search, so its panel alone names it.
    expect(screen.getByRole('textbox', { name: 'Name of the marked search' })).toHaveValue('Kidney');
    fireEvent.click(screen.getByRole('button', { name: 'Mark' }));

    expect(await screen.findByText('Marked “De novo, Kidney”: no variant.')).toBeInTheDocument();
    const listed = String(apiMock.get.mock.calls.findLast(([url]) => String(url).includes('impact=HIGH'))?.[0]);
    expect(apiMock.post).toHaveBeenCalledTimes(1);
    expect(apiMock.post).toHaveBeenCalledWith(listed.replace('/small-variants?', '/small-variants/marked-searches?'), {
      name: 'Kidney',
    });
  });

  it('names a mark by the built-in search it is', async () => {
    serveEmptySearch(TRIO);
    renderPage();
    fireEvent.change(await screen.findByRole('combobox', { name: /preset or saved search/i }), {
      target: { value: BUILT_IN_SMALL_PRESETS[0].value },
    });
    fireEvent.click(await screen.findByRole('button', { name: /apply filters/i }));
    fireEvent.click(await screen.findByRole('button', { name: 'Mark this search for the analysis' }));
    expect(screen.getByRole('textbox', { name: 'Name of the marked search' })).toHaveValue(BUILT_IN_SMALL_PRESETS[0].label);
  });

  it('renders small-variant search controls and result display toggles', async () => {
    localStorage.setItem('role', 'admin');
    renderPage();

    await waitFor(() => {
      expect(screen.getByRole('combobox', { name: /preset or saved search/i })).toBeInTheDocument();
    });

    expect(screen.getByRole('option', { name: 'Dominant shortlist' })).toBeInTheDocument();
    expect(
      screen.queryByRole('option', { name: /Expanded carrier screening/i }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /save current/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /save current/i }));
    expect(screen.getByPlaceholderText('Preset name')).toBeInTheDocument();
    // The filter categories open collapsed, behind the "Advanced filters" toggle.
    fireEvent.click(screen.getByRole('button', { name: /Advanced filters/ }));
    fireEvent.click(screen.getByText('Locations'));
    expect(screen.getByPlaceholderText(/Gene list:/i)).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/^Intervals:/i)).toBeInTheDocument();
    expect(screen.getByText('Any gene panel')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Annotations'));
    expect(screen.getByPlaceholderText('Transcript')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('HGVS.c')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Inheritance'));
    expect(screen.getByLabelText(/Inheritance model/i)).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /Compound heterozygous/i })).toBeInTheDocument();
    expect(screen.getByText('Any variant type')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Pathogenicity'));
    expect(screen.getByText('ClinVar status')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Frequency'));
    expect(screen.getByText('gnomAD combined')).toBeInTheDocument();
    expect(screen.getAllByRole('slider').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByText('Call quality'));
    expect(screen.getByRole('switch', { name: 'Affected only' })).toBeInTheDocument();
    expect(screen.getByRole('slider', { name: 'Genotype quality minimum' })).toBeInTheDocument();
    expect(screen.getByLabelText(/Canonical only/i)).toBeInTheDocument();
    expect(screen.getByText('Review and curation')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Review and curation'));
    expect(screen.getByText('Classification')).toBeInTheDocument();
    expect(screen.getByText('Standard tags')).toBeInTheDocument();
    expect(screen.getByText('Custom tags')).toBeInTheDocument();
    expect(screen.getByLabelText(/Only show variants with saved notes/i)).toBeInTheDocument();
    // The family search applies every exclusion; only the explorer hides some.
    expect(screen.getByPlaceholderText(/^Excluded genes:/)).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/^Excluded intervals:/)).toBeInTheDocument();
    expect(screen.getByText('Excluded standard tags')).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Excluded tag' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /apply filters/i })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /clear all filters/i }).length).toBeGreaterThan(0);
    expect(screen.getByRole('tab', { name: 'Table' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Cards' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Tags & notes' }).length).toBeGreaterThan(0);
  });

  it('scopes small-variant requests to the linked project when the URL has no project id', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({
          data: {
            members: [],
            projects: ['p1'],
            requests: [], requested_panels: [],
          },
        });
      }
      if (url === '/projects/summaries') {
        return Promise.resolve({
          data: [{ id: 'p1', name: 'Demo project', assembly_id: 'asm1', assembly_name: 'GRCh38' }],
        });
      }
      if (url === '/panels') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/F1/small-variant-filter-presets') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/F1/small-variant-tags') {
        return Promise.resolve({ data: [] });
      }
      if (url.startsWith('/families/F1/small-variants?page=1&page_size=100&project_id=p1')) {
        return Promise.resolve({ data: { variants: [], total: 7 } });
      }
      return Promise.resolve({ data: { variants: [], total: 0 } });
    });
    renderPage();

    await waitFor(() => {
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('/families/F1/small-variants?page=1&page_size=100&project_id=p1'), expect.anything());
    });
    expect(await screen.findByText(factText('Showing 7'))).toBeInTheDocument();
  });

  // Short-read and then long-read WGS of the same DNA, each with a callset of its own: the list
  // reads one analysis at a time, the one imported last first, and the analyst picks the other.
  it('reads a family with two analyses with small variants one analysis at a time', async () => {
    const record = (smallVariants: string[], registeredAt: string) => ({
      sources: { small_variants: smallVariants, structural_variants: [], tracks: [], repeats: [], paraphase: [] },
      registered_at: registeredAt,
    });
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({
          data: {
            members: TRIO,
            projects: [],
            requests: [], requested_panels: [],
            metadata: {
              analyses: ['long_read_wgs', 'short_read_wgs'],
              package_imports: {
                short_read_wgs: record(['haplotypecaller'], '2026-11-01T10:00:00'),
                long_read_wgs: record(['deepvariant'], '2026-11-02T10:00:00'),
              },
            },
          },
        });
      }
      if (url === '/panels') return Promise.resolve({ data: [] });
      if (url === '/families/F1/small-variant-filter-presets' || url === '/families/F1/small-variant-tags') {
        return Promise.resolve({ data: [] });
      }
      return Promise.resolve({ data: { variants: [], total: 0 } });
    });
    renderPage();

    const select = await screen.findByRole('combobox', { name: 'Analysis whose data are shown' });
    expect(select).toHaveValue('long_read_wgs');
    expect(within(select).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'short-read WGS',
      'long-read WGS',
    ]);
    await waitFor(() => {
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringMatching(/small-variants\?.*analysis=long_read_wgs/), expect.anything());
    });
    fireEvent.change(select, { target: { value: 'short_read_wgs' } });
    await waitFor(() => {
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringMatching(/small-variants\?.*analysis=short_read_wgs/), expect.anything());
    });
    // No request reads the family's small variants without naming the analysis.
    const unnamed = apiMock.get.mock.calls
      .map(([url]) => String(url))
      .filter((url) => url.startsWith('/families/F1/small-variants?') && !url.includes('analysis='));
    expect(unnamed).toEqual([]);
  });

  // A card folded in one analysis is that analysis's view: the same variant read in the other
  // analysis (its own row and review) opens unfolded.
  it('opens every card again when another analysis is read', async () => {
    const record = (smallVariants: string[], registeredAt: string) => ({
      sources: { small_variants: smallVariants, structural_variants: [], tracks: [], repeats: [], paraphase: [] },
      registered_at: registeredAt,
    });
    const variant = {
      id: 'v1',
      chr: '2',
      start: 120,
      end: 120,
      type: 'SNV',
      gene: 'BRCA2',
      ref: 'A',
      alt: 'G',
      impact: 'LOW',
      effect: 'synonymous_variant',
      gnomad_af_unread: [],
      genotypes: [],
    };
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({
          data: {
            members: TRIO,
            projects: [],
            requests: [], requested_panels: [],
            metadata: {
              analyses: ['long_read_wgs', 'short_read_wgs'],
              package_imports: {
                short_read_wgs: record(['haplotypecaller'], '2026-11-01T10:00:00'),
                long_read_wgs: record(['deepvariant'], '2026-11-02T10:00:00'),
              },
            },
          },
        });
      }
      if (url === '/panels') return Promise.resolve({ data: [] });
      if (url === '/families/F1/small-variant-filter-presets' || url === '/families/F1/small-variant-tags') {
        return Promise.resolve({ data: [] });
      }
      if (url.startsWith('/families/F1/small-variants?')) {
        return Promise.resolve({ data: { variants: [variant], total: 1 } });
      }
      return Promise.resolve({ data: {} });
    });
    renderPage();

    const fold = await screen.findByRole('button', { name: 'Collapse the card of BRCA2' });
    fireEvent.click(fold);
    expect(screen.getByRole('button', { name: 'Expand the card of BRCA2' })).toHaveAttribute('aria-expanded', 'false');

    fireEvent.change(screen.getByRole('combobox', { name: 'Analysis whose data are shown' }), {
      target: { value: 'short_read_wgs' },
    });
    await waitFor(() => {
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringMatching(/small-variants\?.*analysis=short_read_wgs/), expect.anything());
    });
    expect(await screen.findByRole('button', { name: 'Collapse the card of BRCA2' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  // Long-read WGS of the proband alone, whose package lists the parents: the list says they have
  // no calls in it, and while the de novo / dominant filter is applied, that the filter cannot
  // leave out variants inherited from them (the owner's decision of 2026-11-20).
  it('names the members without calls in the analysis read, and warns while an inheritance filter reads them', async () => {
    const record = (smallVariants: string[], registeredAt: string) => ({
      sources: { small_variants: smallVariants, structural_variants: [], tracks: [], repeats: [], paraphase: [] },
      registered_at: registeredAt,
    });
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({
          data: {
            members: TRIO,
            projects: [],
            requests: [], requested_panels: [],
            metadata: {
              analyses: ['long_read_wgs', 'short_read_wgs'],
              package_imports: {
                short_read_wgs: record(['haplotypecaller'], '2026-11-01T10:00:00'),
                long_read_wgs: record(['deepvariant'], '2026-11-02T10:00:00'),
              },
            },
          },
        });
      }
      if (url === '/panels') return Promise.resolve({ data: [] });
      if (url === '/families/F1/small-variant-filter-presets' || url === '/families/F1/small-variant-tags') {
        return Promise.resolve({ data: [] });
      }
      return Promise.resolve({
        data: {
          variants: [],
          total: 0,
          members_without_calls: [
            { sample_id: 'MOM', role: 'mother', inheritance_reading: 'unaffected' },
            { sample_id: 'DAD', role: 'father', inheritance_reading: 'unaffected' },
          ],
        },
      });
    });
    const warning =
      'The parents (MOM and DAD) have no calls in the long-read WGS analysis: the inheritance filter reads their ' +
      'missing calls as reference, so it cannot leave out variants inherited from them.';

    renderPage('/families/F1/small-variants?analysis=long_read_wgs&inheritance=de_novo_dominant');

    const note = await screen.findByRole('note', { name: 'Members without calls' });
    expect(note).toHaveTextContent(warning);
    expect(note).toHaveClass('status-note--warning');
    // The Inheritance section says what the filter does with them.
    fireEvent.click(screen.getByText('Inheritance'));
    expect(screen.getAllByText(warning)).toHaveLength(2);
  });

  it('mentions the members without calls quietly while no inheritance filter is applied', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') return Promise.resolve({ data: { members: TRIO, projects: [], requests: [], requested_panels: [] } });
      if (url === '/panels') return Promise.resolve({ data: [] });
      if (url === '/families/F1/small-variant-filter-presets' || url === '/families/F1/small-variant-tags') {
        return Promise.resolve({ data: [] });
      }
      return Promise.resolve({
        data: {
          variants: [],
          total: 0,
          members_without_calls: [{ sample_id: 'DAD', role: 'father', inheritance_reading: 'unaffected' }],
        },
      });
    });

    renderPage('/families/F1/small-variants?impact=HIGH');

    const note = await screen.findByRole('note', { name: 'Members without calls' });
    expect(note).toHaveTextContent(
      'DAD (father) has no calls in the callsets this search reads. An inheritance or genotype filter reads a ' +
        'missing call as reference.',
    );
    expect(note).not.toHaveClass('status-note--warning');
  });

  // The empty list of a name no gene has must not read as a gene without variants.
  it('says above an empty list what a typed gene name was read as', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') return Promise.resolve({ data: { members: TRIO, projects: [], requests: [], requested_panels: [] } });
      if (url.startsWith('/families/F1/small-variants?')) {
        return Promise.resolve({
          data: {
            variants: [],
            total: 0,
            gene_name_notes: [
              { text: 'GBA is a former name of GBA1: the search reads GBA1.', warning: false },
              { text: 'FOO1: no gene has this name, so it is searched as typed only.', warning: true },
            ],
          },
        });
      }
      return Promise.resolve({ data: [] });
    });

    renderPage('/families/F1/small-variants?gene=GBA,FOO1');

    const note = await screen.findByRole('note', { name: 'Gene names read' });
    expect(note).toHaveTextContent('GBA is a former name of GBA1: the search reads GBA1.');
    expect(note).toHaveTextContent('FOO1: no gene has this name, so it is searched as typed only.');
  });

  describe('the filter "Also hit by an SV"', () => {
    const openWith = (search: () => Promise<unknown>) => {
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/F1') return Promise.resolve({ data: { members: TRIO, projects: [], requests: [], requested_panels: [] } });
        if (url.startsWith('/families/F1/small-variants?')) return search();
        return Promise.resolve({ data: [] });
      });
      renderPage('/families/F1/small-variants?require_sv_second_hit=true');
    };

    it('says how many SVs it read and left out', async () => {
      openWith(() =>
        Promise.resolve({ data: { variants: [], total: 0, sv_second_hit_filter: { svs: 2, left_out: 1 } } }),
      );
      const note = await screen.findByRole('note', { name: 'SVs the filter read' });
      expect(note).toHaveTextContent('kept the genes that 2 SVs damage in an affected person. 1 more was left out');
    });

    it('says that the SVs could not be read, never that nothing matches', async () => {
      const detail = 'The structural variants of this family could not be read, so "Also hit by an SV" has no answer.';
      openWith(() =>
        Promise.reject(Object.assign(new Error('HTTP 503'), { response: { status: 503, data: { detail } } })),
      );
      expect(await screen.findByText(new RegExp('could not be read, so "Also hit by an SV" has no answer'))).toBeInTheDocument();
      expect(screen.queryByRole('note', { name: 'SVs the filter read' })).not.toBeInTheDocument();
    });
  });

  it('says that the pairs with an SV are missing where the SVs could not be read', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') return Promise.resolve({ data: { members: TRIO, projects: [], requests: [], requested_panels: [] } });
      if (url.startsWith('/families/F1/small-variants?')) {
        return Promise.resolve({ data: { variants: [], total: 0, sv_second_hit_unavailable: true } });
      }
      return Promise.resolve({ data: [] });
    });
    renderPage('/families/F1/small-variants?inheritance=compound_het');
    expect(await screen.findByText(/pairs of a small variant with an SV are missing from this page/)).toHaveAttribute(
      'role',
      'alert',
    );
  });

  it.each([
    [['expanded_carrier_screening'], true],
    [['long_read_wgs'], false],
  ])('says on a couple’s screen that the list reads small variants alone: analyses %j', async (analyses, said) => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { members: TRIO, projects: [], requests: [], requested_panels: [], metadata: { analyses } } });
      }
      if (url.startsWith('/families/F1/small-variants?')) return Promise.resolve({ data: { variants: [], total: 0 } });
      return Promise.resolve({ data: [] });
    });
    renderPage('/families/F1/small-variants?expanded_carrier_screening=true');
    await waitFor(() =>
      expect(apiMock.get.mock.calls.some(([url]) => url.includes('expanded_carrier_screening=true'))).toBe(true),
    );
    if (!said) {
      expect(screen.queryByRole('note', { name: 'What the couple is read on' })).not.toBeInTheDocument();
      return;
    }
    const note = await screen.findByRole('note', { name: 'What the couple is read on' });
    expect(note).toHaveTextContent('This list reads small variants only. See Carrier couple for all data types.');
    expect(within(note).getByRole('link', { name: 'Carrier couple' })).toHaveAttribute(
      'href',
      '/families/F1/carrier-couple',
    );
  });

  // The search runs within the linked project; with the catalogue failed it does not wait
  // for the project for good: it says the reference failed, and retries.
  it('says the reference failed, instead of loading for good, and runs the search on retry', async () => {
    let projectRequests = 0;
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { members: [], projects: ['p1'], requests: [], requested_panels: [] } });
      }
      if (url === '/projects/summaries') {
        projectRequests += 1;
        return projectRequests === 1
          ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
          : Promise.resolve({
              data: [{ id: 'p1', name: 'Demo project', assembly_id: 'asm1', assembly_name: 'GRCh38' }],
            });
      }
      if (url.startsWith('/families/F1/small-variants?')) {
        return Promise.resolve({ data: { variants: [], total: 7 } });
      }
      return Promise.resolve({ data: [] });
    });

    renderPage();

    expect(await screen.findByText('Reference could not be loaded')).toBeInTheDocument();
    expect(screen.queryByText('Loading small variants')).not.toBeInTheDocument();
    expect(apiMock.get.mock.calls.some(([url]) => String(url).startsWith('/families/F1/small-variants?'))).toBe(
      false,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText(factText('Showing 7'))).toBeInTheDocument();
  });

  // The search waits for the family record, which holds what the header warns of; with the
  // record failed it does not wait for good: it says the family failed, and retries.
  it('says the family could not be loaded, instead of loading for good, and runs the search on retry', async () => {
    let familyRequests = 0;
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        familyRequests += 1;
        return familyRequests === 1
          ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
          : Promise.resolve({ data: { members: [], projects: [], requests: [], requested_panels: [] } });
      }
      if (url.startsWith('/families/F1/small-variants?')) {
        return Promise.resolve({ data: { variants: [], total: 7 } });
      }
      return Promise.resolve({ data: [] });
    });

    renderPage();

    const failure = (await screen.findByRole('heading', { name: 'Family could not be loaded' })).closest(
      '.page-state',
    ) as HTMLElement;
    expect(failure).toHaveTextContent('This is a failed request, not a missing family.');
    expect(screen.queryByText('Loading small variants')).not.toBeInTheDocument();
    expect(apiMock.get.mock.calls.some(([url]) => String(url).startsWith('/families/F1/small-variants?'))).toBe(
      false,
    );

    fireEvent.click(within(failure).getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText(factText('Showing 7'))).toBeInTheDocument();
  });

  // A failed panel list leaves the select at the panel from the URL, which is still applied,
  // never at "Any gene panel", and says the default Mendeliome scope is not applied.
  it('keeps an applied panel visible when the panel list could not be loaded', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { members: [], projects: [], requests: [], requested_panels: [] } });
      }
      if (url === '/panels') {
        return Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));
      }
      if (url.startsWith('/families/F1/small-variants?')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      return Promise.resolve({ data: [] });
    });

    renderPage('/families/F1/small-variants?page=1&panel_id=P1');

    expect(await screen.findByText(/Could not load the gene panel list — this is not an empty result/)).toHaveTextContent(
      /Panels cannot be chosen, and the default Mendeliome scope is not applied/,
    );
    fireEvent.click(screen.getByRole('button', { name: /Advanced filters/ }));
    const panelSelect = screen.getByRole('combobox', { name: 'Quick gene panel' });
    expect(panelSelect).toHaveValue('P1');
    expect(within(panelSelect).getByRole('option', { name: 'Panel P1 (not in the panel list)' })).toBeInTheDocument();
  });

  // An interval list entry that cannot be read is named, not skipped: skipped, the search
  // would cover less than the list asked, or read as a family without variants.
  describe('an unreadable interval', () => {
    const serveFamily = () =>
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/F1') {
          return Promise.resolve({ data: { members: [], projects: [], requests: [], requested_panels: [] } });
        }
        if (url.startsWith('/families/F1/small-variants?')) {
          return Promise.resolve({ data: { variants: [], total: 3 } });
        }
        return Promise.resolve({ data: [] });
      });
    const searches = () =>
      apiMock.get.mock.calls.filter(([url]) => String(url).startsWith('/families/F1/small-variants?'));

    it('is named under the field, and the search is not run', async () => {
      serveFamily();
      renderPage('/families/F1/small-variants?page=1&gene=BRCA1');
      expect(await screen.findByText(factText('Showing 3'))).toBeInTheDocument();
      const before = searches().length;

      fireEvent.change(screen.getByPlaceholderText(/^Intervals:/), {
        target: { value: 'chr17\t43044295\t43125482' },
      });
      fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

      expect(
        await screen.findByText(/Interval 'chr17\s43044295\s43125482' is not chr:start-end\. Nothing was searched\./),
      ).toBeInTheDocument();
      expect(searches().length).toBe(before);
    });

    it('fails a search whose URL carries one, keeping filters visible with retry and reset', async () => {
      serveFamily();
      renderPage('/families/F1/small-variants?page=1&intervals=chr1%3A200-100');

      const failure = await screen.findByText(/Could not load the small variants — this is not an empty result/);
      expect(failure).toHaveTextContent("Interval 'chr1:200-100' ends before it starts.");
      expect(within(failure).getByRole('button', { name: 'Retry' })).toBeInTheDocument();
      expect(within(failure).getByRole('button', { name: 'Reset filters' })).toBeInTheDocument();
      // The filter form remains mounted so the analyst can fix or reset the search.
      expect(screen.getByRole('button', { name: /apply filters/i })).toBeInTheDocument();
      // The page may search once before it reads the URL, but never with the interval.
      expect(searches().filter(([url]) => String(url).includes('intervals='))).toHaveLength(0);

      fireEvent.click(within(failure).getByRole('button', { name: 'Reset filters' }));
      await waitFor(() =>
        expect(screen.queryByText(/Could not load the small variants/)).not.toBeInTheDocument(),
      );
    });
  });

  it('formats bounded variant totals as 1000+', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { members: [], projects: [], requests: [], requested_panels: [] } });
      }
      if (url === '/panels') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/F1/small-variant-filter-presets') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/F1/small-variant-tags') {
        return Promise.resolve({ data: [] });
      }
      if (url.startsWith('/families/F1/small-variants?page=1&page_size=100')) {
        return Promise.resolve({
          data: {
            variants: [],
            total: 1001,
            total_is_estimated: true,
            unfiltered_total: 1001,
            unfiltered_total_is_estimated: true,
            small_variant_summary: {
              total_variants: 1001,
              snv_count: 900,
              indel_count: 101,
              sample_counts: [
                {
                  sample_id: 'PROBAND',
                  non_ref_count: 345,
                  het_count: 300,
                  hom_alt_count: 45,
                },
              ],
            },
          },
        });
      }
      return Promise.resolve({ data: {} });
    });
    renderPage();

    // Thousands separated, matching the SNV/indel chips beside them.
    expect(await screen.findByText(factText('Showing 1,000+'))).toBeInTheDocument();
    expect(screen.getByText(factText('All variants 1,000+'))).toBeInTheDocument();
    expect(screen.getByText(factText('SNVs 900'))).toBeInTheDocument();
    expect(screen.getByText(factText('Indels 101'))).toBeInTheDocument();
    // The per-member table of variants, het and hom calls is gone from the header (owner,
    // 2026-10-29).
    expect(screen.queryByText('345')).not.toBeInTheDocument();
  });

  describe('a search that read only part of the callset', () => {
    // The count beside the list's Results heading.
    const resultsCount = () =>
      screen.getByRole('heading', { level: 2, name: /^Results/ }).querySelector('.variant-results-count');

    const renderWithPage = (page: Record<string, unknown>) => {
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/F1') {
          return Promise.resolve({ data: { members: [], projects: [], requests: [], requested_panels: [] } });
        }
        if (
          url === '/panels' ||
          url === '/families/F1/small-variant-filter-presets' ||
          url === '/families/F1/small-variant-tags'
        ) {
          return Promise.resolve({ data: [] });
        }
        if (url.startsWith('/families/F1/small-variants?page=1&page_size=100')) {
          return Promise.resolve({ data: { variants: [], ...page } });
        }
        return Promise.resolve({ data: {} });
      });
      renderPage();
    };

    it('says where a capped candidate read stopped, and counts what it read', async () => {
      renderWithPage({
        total: 12,
        total_is_estimated: true,
        count_limit: 10000,
        candidates_capped: true,
        candidate_limit: 1250,
      });
      const notice = await screen.findByTestId('candidate-cap-notice');
      expect(notice).toHaveTextContent(
        'Results may be incomplete: the search stopped after the first 1,250 candidate variants',
      );
      expect(notice).toHaveTextContent('Narrow the filters (a region, a gene panel or a gene)');
      // The 12 rows read are counted as 12, a lower bound; it read "11+".
      expect(screen.getByText(factText('Showing 12+'))).toBeInTheDocument();
    });

    it('says how many candidates a truncated ranking covered', async () => {
      renderWithPage({
        total: 0,
        total_is_estimated: true,
        count_limit: 10000,
        ranking_truncated: true,
        candidate_limit: 5000,
      });
      expect(await screen.findByTestId('candidate-cap-notice')).toHaveTextContent(
        'Ranking may be incomplete: the prioritizer ranked only the first 5,000 candidate variants',
      );
    });

    it('shows no notice for a complete search', async () => {
      renderWithPage({ total: 3, total_is_estimated: false });
      expect(await screen.findByText(factText('Showing 3'))).toBeInTheDocument();
      expect(screen.queryByTestId('candidate-cap-notice')).not.toBeInTheDocument();
    });

    // A compound-het or carrier gene is one result: the variants and the genes are counted
    // besides.
    it('counts the variants the filters keep and their genes beside the results', async () => {
      renderWithPage({ total: 3, total_is_estimated: false, variant_total: 4, gene_total: 2 });
      expect(await screen.findByText(factText('Showing 3'))).toBeInTheDocument();
      expect(screen.getByText(factText('Variants 4'))).toBeInTheDocument();
      expect(screen.getByText(factText('Genes 2'))).toBeInTheDocument();
      // The heading above the list counts the variants and the genes they are in.
      expect(resultsCount()).toHaveTextContent(/^4 variants in 2 genes$/);
    });

    it('names a single gene in the singular above the list', async () => {
      renderWithPage({ total: 1, total_is_estimated: false, variant_total: 2, gene_total: 1 });
      expect(await screen.findByText(factText('Showing 1'))).toBeInTheDocument();
      expect(resultsCount()).toHaveTextContent(/^2 variants in 1 gene$/);
    });

    it('counts the variants and their genes above a list whose results are its variants', async () => {
      renderWithPage({ total: 151, total_is_estimated: false, variant_total: 151, gene_total: 124 });
      expect(await screen.findByText(factText('Showing 151'))).toBeInTheDocument();
      expect(resultsCount()).toHaveTextContent(/^151 variants in 124 genes$/);
    });

    it('names a single variant in the singular above the list', async () => {
      renderWithPage({ total: 1, total_is_estimated: false, variant_total: 1, gene_total: 1 });
      expect(await screen.findByText(factText('Showing 1'))).toBeInTheDocument();
      expect(resultsCount()).toHaveTextContent(/^1 variant in 1 gene$/);
    });

    it('marks the variant and gene counts of a capped read as lower bounds', async () => {
      renderWithPage({
        total: 40,
        total_is_estimated: true,
        count_limit: 10000,
        candidates_capped: true,
        candidate_limit: 5000,
        variant_total: 120,
        gene_total: 35,
      });
      expect(await screen.findByText(factText('Variants 120+'))).toBeInTheDocument();
      expect(screen.getByText(factText('Genes 35+'))).toBeInTheDocument();
      expect(resultsCount()).toHaveTextContent(/^120\+ variants in 35\+ genes$/);
    });
  });

  it('separates an exact total and makes the family title the only way back', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { members: [], projects: [], requests: [], requested_panels: [] } });
      }
      if (url === '/panels' || url === '/families/F1/small-variant-filter-presets') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/F1/small-variant-tags') {
        return Promise.resolve({ data: [] });
      }
      if (url.startsWith('/families/F1/small-variants?page=1&page_size=100')) {
        return Promise.resolve({
          data: {
            variants: [],
            total: 24680,
            total_is_estimated: false,
            unfiltered_total: 135791,
            unfiltered_total_is_estimated: false,
            small_variant_summary: {
              total_variants: 135791,
              snv_count: 120000,
              indel_count: 15791,
              sample_counts: [],
            },
          },
        });
      }
      return Promise.resolve({ data: {} });
    });

    renderPage();

    expect(await screen.findByText(factText('All variants 135,791'))).toBeInTheDocument();
    expect(screen.getByText(factText('Showing 24,680'))).toBeInTheDocument();

    // The heading itself navigates, so the separate Family button is gone.
    const title = screen.getByRole('link', { name: 'Family F1' });
    expect(title).toHaveAttribute('href', '/families/F1');
    expect(screen.getAllByRole('link', { name: /^Family/ })).toHaveLength(1);
  });

  it('applies CoGA quick filters without opening each section', async () => {
    serveEmptySearch(TRIO, [{ id: 'panel-1', name: 'Cardio panel' }]);

    renderPage();

    await screen.findByRole('combobox', { name: /preset or saved search/i });

    fireEvent.change(screen.getByLabelText(/Quick inheritance/i), {
      target: { value: 'de_novo_dominant' },
    });
    fireEvent.change(screen.getByLabelText(/Quick pathogenicity/i), {
      target: { value: 'not_benign' },
    });
    fireEvent.change(screen.getByLabelText('Maximum AF, all populations'), {
      target: { value: '0.01' },
    });
    fireEvent.change(screen.getByLabelText('Maximum gnomAD homozygotes and hemizygotes'), {
      target: { value: '10' },
    });
    fireEvent.change(screen.getByLabelText(/Quick exclude/i), {
      target: { value: 'excluded_and_benign' },
    });
    fireEvent.change(screen.getByLabelText(/Quick review/i), {
      target: { value: 'pathogenic_vus' },
    });
    fireEvent.change(screen.getByLabelText(/Quick annotations/i), {
      target: { value: 'moderate_to_high' },
    });
    fireEvent.change(screen.getByLabelText(/Quick gene panel/i), {
      target: { value: 'panel-1' },
    });
    fireEvent.change(screen.getByLabelText(/Quick call quality/i), {
      target: { value: 'high_quality' },
    });

    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    await waitFor(() => {
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('inheritance=de_novo_dominant'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('impact=HIGH'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('impact=MODERATE'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('clinvar=Pathogenic'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('clinvar=Likely+pathogenic'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('clinvar=Uncertain+significance'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('clinvar=Conflicting+classifications'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('max_gnomad_exomes_af=0.01'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('max_gnomad_genomes_af=0.01'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('max_gnomad_hom_count=10'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('max_gnomad_hemi_count=10'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('exclude_clinvar=Benign'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('exclude_clinvar=Likely+benign'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('exclude_review_tag=excluded'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('classification=Pathogenic+-+class+5'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('classification=Likely+pathogenic+-+class+4'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('classification=VUS+-+class+3'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('panel_id=panel-1'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('sample_filter=PROBAND'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('%3A20%3A10%3A0.2%3A4'), expect.anything());
      // High quality also keeps only the variants whose calls passed their FILTER, as seqr's.
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('pass_only=true'), expect.anything());
    });
    // Scoped to the request this click produced, not "any call ever made": the page's
    // default preset already bounds popmax, so a toHaveBeenCalledWith here would be
    // satisfied by the initial load and would pass even if the quick filter cleared it.
    const quickFilterUrl = [...apiMock.get.mock.calls]
      .map(([url]) => String(url))
      .filter((url) => url.includes('inheritance=de_novo_dominant'))
      .pop();
    expect(quickFilterUrl).toContain('max_gnomad_exomes_af=0.01');
    // Popmax has to be bounded too: an annotation run can carry VEP's MAX_AF without any
    // gnomAD exome/genome AF, and the query reads a missing AF as 0.
    expect(quickFilterUrl).toContain('max_gnomad_popmax_af=0.01');

    await waitFor(() =>
      expect(screen.queryByText('Loading small variants')).not.toBeInTheDocument(),
    );
    expect(screen.getByText('Gene panel: Cardio panel')).toBeInTheDocument();
    expect(screen.queryByText('Gene panel: panel-1')).not.toBeInTheDocument();
  });

  it('groups the compound-het pairs among all variants by gene when asked', async () => {
    serveEmptySearch(TRIO);

    renderPage();

    await screen.findByRole('combobox', { name: /preset or saved search/i });
    const quickInheritance = screen.getByLabelText(/Quick inheritance/i);
    fireEvent.change(quickInheritance, { target: { value: 'all_compound_het_grouped' } });
    expect(quickInheritance).toHaveValue('all_compound_het_grouped');
    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    expect(
      await screen.findByRole('button', { name: 'Inheritance: All, compound het grouped' }),
    ).toBeInTheDocument();
    expect(apiMock.get).toHaveBeenCalledWith(
      expect.stringContaining('inheritance=all_compound_het_grouped'), expect.anything());
  });

  it('keeps what an unaffected parent carries too with dominant, incomplete penetrance', async () => {
    // The affected member is held to one copy, as de novo / dominant holds her; her unaffected
    // parents are not held to reference, so a variant one of them passed on is kept.
    serveEmptySearch(TRIO);

    renderPage();

    await screen.findByRole('combobox', { name: /preset or saved search/i });
    const quickInheritance = screen.getByLabelText(/Quick inheritance/i);
    const requested = (mode: string) =>
      [...apiMock.get.mock.calls].map(([url]) => String(url)).filter((url) => url.includes(`inheritance=${mode}`)).pop();

    fireEvent.change(quickInheritance, { target: { value: 'de_novo_dominant' } });
    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));
    await waitFor(() => expect(requested('de_novo_dominant')).toBeDefined());
    expect(requested('de_novo_dominant')).toContain('sample_filter=MOM');

    fireEvent.change(quickInheritance, { target: { value: 'dominant_incomplete_penetrance' } });
    expect(quickInheritance).toHaveValue('dominant_incomplete_penetrance');
    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    expect(
      await screen.findByRole('button', { name: 'Inheritance: Dominant, incomplete penetrance' }),
    ).toBeInTheDocument();
    const url = requested('dominant_incomplete_penetrance');
    expect(url).toContain('sample_filter=PROBAND');
    expect(url).not.toContain('sample_filter=MOM');
    expect(url).not.toContain('sample_filter=DAD');
  });

  it('applies the Phenotype priority (Exomiser-style) preset', async () => {
    serveEmptySearch(TRIO);

    renderPage();

    fireEvent.change(await screen.findByRole('combobox', { name: /preset or saved search/i }), {
      target: { value: 'built-in:phenotype_priority' },
    });
    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    await waitFor(() => {
      // Phenotype prioritization scoring enabled.
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('prioritize=true'), expect.anything());
      // Annotations: high or moderate impact.
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('impact=HIGH'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('impact=MODERATE'), expect.anything());
      // Rare frequency + H/H cap.
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('max_gnomad_exomes_af=0.01'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('max_gnomad_genomes_af=0.01'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('max_gnomad_hom_count=10'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('max_gnomad_hemi_count=10'), expect.anything());
      // ClinVar P/LP overrides consequence, in silico and frequency.
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('clinvar_pathogenic_override=true'), expect.anything());
      // Exclude benign / likely benign.
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('exclude_clinvar=Benign'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('exclude_clinvar=Likely+benign'), expect.anything());
      // Affected proband constrained to carry the variant (Hom/Het), not WT.
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('sample_filter=PROBAND'), expect.anything());
    });
  });

  it('shows the ClinVar P/LP override chip by default and clears it on click', async () => {
    renderPage();

    await screen.findByRole('combobox', { name: /preset or saved search/i });
    const chip = await screen.findByRole('button', {
      name: /clinvar p\/lp overrides frequency, consequence and in silico/i,
    });
    expect(chip).toBeInTheDocument();

    fireEvent.click(chip);

    await waitFor(() => {
      expect(
        screen.queryByRole('button', { name: /clinvar p\/lp overrides frequency, consequence and in silico/i }),
      ).not.toBeInTheDocument();
    });
  });

  it('applies the review quick tag filter', async () => {
    renderPage();

    await screen.findByRole('combobox', { name: /preset or saved search/i });

    fireEvent.change(screen.getByLabelText(/Quick review/i), {
      target: { value: 'review_tag' },
    });
    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    await waitFor(() => {
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('review_tag=review'), expect.anything());
    });
  });

  it('sorts the whole list by position on the server, and by no other column', async () => {
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Table' }));
    const chr = await screen.findByRole('columnheader', { name: /Chr/i });
    // The gene and impact are those of the transcript each row shows: not sortable on the server.
    expect(screen.getByRole('columnheader', { name: /Gene/i })).not.toHaveClass('table-sortable');
    expect(screen.getByRole('columnheader', { name: /Impact/i })).not.toHaveClass('table-sortable');

    fireEvent.click(chr);
    await waitFor(() => {
      const searches = apiMock.get.mock.calls
        .map(([url]) => String(url))
        .filter((url) => url.startsWith('/families/F1/small-variants?'));
      expect(searches.at(-1)).toContain('sort=position&order=desc');
    });
  });

  it('opens a short list as cards and toggles only between table and cards', async () => {
    renderPage();

    const toggle = await screen.findByRole('tablist', { name: 'Variant display mode' });
    expect(within(toggle).getAllByRole('tab').map((tab) => tab.textContent)).toEqual(['Table', 'Cards']);
    // 31 variants: within the card threshold, so the cards are shown and marked.
    await screen.findAllByText('BRCA2');
    expect(within(toggle).getByRole('tab', { name: 'Cards' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByRole('columnheader', { name: /Chr/i })).not.toBeInTheDocument();

    fireEvent.click(within(toggle).getByRole('tab', { name: 'Table' }));
    expect(within(toggle).getByRole('tab', { name: 'Table' })).toHaveAttribute('aria-selected', 'true');
    expect(within(toggle).getByRole('tab', { name: 'Cards' })).toHaveAttribute('aria-selected', 'false');
    expect(await screen.findByRole('columnheader', { name: /Chr/i })).toBeInTheDocument();

    fireEvent.click(within(toggle).getByRole('tab', { name: 'Cards' }));
    expect(within(toggle).getByRole('tab', { name: 'Cards' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByRole('columnheader', { name: /Chr/i })).not.toBeInTheDocument();
  });

  it('opens even a long list as cards until the table is picked', async () => {
    const defaultGet = apiMock.get.getMockImplementation()!;
    apiMock.get.mockImplementation((url: string) =>
      url.startsWith('/families/F1/small-variants?page=1&page_size=100')
        ? Promise.resolve({ data: { variants: [], total: 150 } })
        : defaultGet(url),
    );
    renderPage();

    const toggle = await screen.findByRole('tablist', { name: 'Variant display mode' });
    // The page of 150 has come back, which shows as cards all the same.
    await waitFor(() =>
      expect(apiMock.get.mock.calls.some(([url]) => String(url).startsWith('/families/F1/small-variants?page=1'))).toBe(
        true,
      ),
    );
    expect(within(toggle).getByRole('tab', { name: 'Cards' })).toHaveAttribute('aria-selected', 'true');
    expect(within(toggle).getByRole('tab', { name: 'Table' })).toHaveAttribute('aria-selected', 'false');

    fireEvent.click(within(toggle).getByRole('tab', { name: 'Table' }));
    expect(within(toggle).getByRole('tab', { name: 'Table' })).toHaveAttribute('aria-selected', 'true');
  });

  it('does not duplicate quick review tags as extra pills in the result table', async () => {
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Table' }));
    await screen.findByRole('columnheader', { name: /Chr/i });

    const brca2Row = screen
      .getAllByRole('row')
      .find((row) => within(row).queryByText('BRCA2'));

    expect(brca2Row).toBeTruthy();
    expect(within(brca2Row as HTMLElement).getAllByText(/^Review$/)).toHaveLength(1);
  });

  it('highlights ClinVar pathogenic and benign variants in the table', async () => {
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Table' }));
    await screen.findByRole('columnheader', { name: /Chr/i });

    const pathogenicRow = screen
      .getAllByRole('row')
      .find((row) => within(row).queryByText('BRCA2')) as HTMLElement | undefined;
    const benignRow = screen
      .getAllByRole('row')
      .find((row) => within(row).queryByText('ALPHA')) as HTMLElement | undefined;

    expect(pathogenicRow).toBeTruthy();
    expect(benignRow).toBeTruthy();
    expect(pathogenicRow?.className).toContain('variant-table-row--clinvar-pathogenic');
    expect(benignRow?.className).toContain('variant-table-row--clinvar-benign');
    expect(screen.queryByText(/Updated ·/i)).not.toBeInTheDocument();
  });

  it('renders pair-level grouped results for compound-het searches', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({
          data: {
            members: [
              { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
              { sample_id: 'MOM', role: 'mother', affected: false, sex: 'female' },
              { sample_id: 'DAD', role: 'father', affected: false, sex: 'male' },
            ],
            projects: [],
            requests: [], requested_panels: [],
          },
        });
      }
      if (url === '/panels') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/F1/small-variant-filter-presets') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/F1/small-variant-tags') {
        return Promise.resolve({ data: [] });
      }
      if (url.startsWith('/families/F1/small-variants?page=1&page_size=100&inheritance=compound_het')) {
        return Promise.resolve({
          data: {
            total: 1,
            variants: [],
            variant_groups: [
              {
                group_type: 'compound_het',
                group_key: 'compound-het-gene:gene:gene1',
                gene: 'GENE1',
                svs: [],
                inherited_from: {},
                variants: [
                  {
                    id: 'v1',
                    chr: '1',
                    start: 100,
                    end: 100,
                    type: 'SNV',
                    gene: 'GENE1',
                    ref: 'A',
                    alt: 'G',
                    impact: 'HIGH',
                    effect: 'missense_variant',
                    gnomad_af: 0.0001,
                    gnomad_af_unread: [],
                    genotypes: [{ sample: 'PROBAND', gt: '0/1' }],
                  },
                  {
                    id: 'v2',
                    chr: '1',
                    start: 180,
                    end: 180,
                    type: 'SNV',
                    gene: 'GENE1',
                    ref: 'C',
                    alt: 'T',
                    impact: 'MODERATE',
                    effect: 'frameshift_variant',
                    gnomad_af: 0.0002,
                    gnomad_af_unread: [],
                    genotypes: [{ sample: 'PROBAND', gt: '0/1' }],
                  },
                ],
                pairs: [
                  {
                    pair_key: 'v1::v2',
                    variant_ids: ['v1', 'v2'],
                    phase: 'unknown',
                    phase_evidence: null,
                    review: {
                      group_id: 'grp-1',
                      partner_variant_ids: ['v2'],
                      gene: 'GENE1',
                      classification: 'Likely pathogenic - class 4',
                      tags: [],
                      tag_metadata: {},
                      note: 'Strong pair-level fit.',
                      phase_status: 'unknown',
                    },
                  },
                ],
              },
            ],
          },
        });
      }
      if (url.startsWith('/families/F1/small-variants?page=1&page_size=1')) {
        return Promise.resolve({ data: { variants: [], variant_groups: [], total: 1 } });
      }
      return Promise.resolve({ data: {} });
    });

    renderPage('/families/F1/small-variants?inheritance=compound_het');

    await screen.findByText('Compound-het genes');
    expect(screen.getAllByText('GENE1').length).toBeGreaterThan(0);
    // The gene's pair, with the pair review it holds.
    expect(screen.getByText('Variants 1 + 2')).toBeInTheDocument();
    expect(screen.getByText('Strong pair-level fit.')).toBeInTheDocument();
    expect(screen.queryByText(/No variants match the current search/i)).not.toBeInTheDocument();
  });

  it('saves the active applied search rather than unapplied draft edits', async () => {
    renderPage('/families/F1/small-variants?impact=HIGH');

    await waitFor(() => {
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('/families/F1/small-variants?page=1&page_size=100&impact=HIGH'), expect.anything());
    });
    fireEvent.click(await screen.findByRole('tab', { name: 'Table' }));
    await screen.findByRole('columnheader', { name: /Chr/i });
    fireEvent.click(screen.getByText('Annotations'));

    fireEvent.click(screen.getAllByText('Impact')[0]);
    fireEvent.click(screen.getByLabelText('LOW'));
    fireEvent.click(screen.getByRole('button', { name: /save current/i }));
    fireEvent.change(screen.getByPlaceholderText('Preset name'), {
      target: { value: 'Active search preset' },
    });
    fireEvent.click(screen.getByRole('button', { name: /^save$/i }));

    await waitFor(() => {
      expect(apiMock.post).toHaveBeenCalledWith(
        '/families/F1/small-variant-filter-presets',
        expect.objectContaining({
          name: 'Active search preset',
          filters: expect.objectContaining({
            impact: ['HIGH'],
          }),
          sample_filters: {},
          sample_templates: {},
        }),
      );
    });
  });

  // The couple-based carrier preset is offered to a couple: two parents, or two members who are
  // not parent and child (a family without members is offered none: see the first test).
  it.each([
    {
      couple: 'two parents',
      members: [
        { sample_id: 'MOM', role: 'mother', affected: false, sex: 'female' },
        { sample_id: 'DAD', role: 'father', affected: false, sex: 'male' },
      ],
      carriers: /both MOM and DAD carry a variant/i,
    },
    {
      couple: 'two-member non-parental couple',
      members: [
        { sample_id: 'PARTNER1', role: 'proband', affected: false, sex: 'female' },
        { sample_id: 'PARTNER2', role: 'sibling', affected: false, sex: 'male' },
      ],
      carriers: /both PARTNER1 and PARTNER2 carry a variant/i,
    },
  ])('exposes the expanded carrier screening preset to $couple and applies its query flag', async ({ members, carriers }) => {
    // The server says which panel a carrier screen is read on: the page never looks it up by name.
    serveEmptySearch(
      members,
      [
        { id: 'MENDEL', name: 'Mendeliome', source: 'mendeliome' },
        { id: 'BEGECS', name: 'BeGECS v3', source: 'local' },
        { id: 'COUPLE', name: 'Carrier panel', source: 'local' },
      ],
      { carrier_panel: { panel_id: 'COUPLE', name: 'Carrier panel', version: 2, gene_count: 9 } },
    );

    renderPage();

    const presetSelect = await screen.findByRole('combobox', { name: /preset or saved search/i });
    expect(
      within(presetSelect).getByRole('option', { name: /Expanded carrier screening/i }),
    ).toBeInTheDocument();

    fireEvent.change(presetSelect, {
      target: { value: 'built-in:expanded_carrier_screening' },
    });
    fireEvent.click(screen.getByText('Inheritance'));
    expect(
      screen.getByLabelText(/Couple-based expanded carrier screening/i),
    ).toBeInTheDocument();
    expect(screen.getByText(carriers)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    await waitFor(() => {
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('expanded_carrier_screening=true'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('impact=HIGH'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('impact=MODERATE'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('max_gnomad_popmax_af=0.05'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(expect.stringContaining('panel_id=COUPLE'), expect.anything());
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('clinvar_pathogenic_override=true'), expect.anything());
    });
    expect(screen.getByText('Gene panel: Carrier panel')).toBeInTheDocument();
  });

  it('keeps phased heterozygous proband genotypes intact when applying a dominant preset', async () => {
    serveEmptySearch(TRIO);

    renderPage();

    const presetSelect = await screen.findByRole('combobox', { name: /preset or saved search/i });
    fireEvent.change(presetSelect, {
      target: { value: 'built-in:dominant_strict' },
    });
    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    await waitFor(() => {
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining(
          'sample_filter=PROBAND%3A0%2F1%7C1%2F0%7C0%7C1%7C1%7C0%3A20%3A10%3A0.2%3A4',
        ), expect.anything());
    });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'PROBAND: Het' })).toBeInTheDocument();
    });
  });

  it('applies the explicit compound-het inheritance filter flag', async () => {
    renderPage();

    await screen.findByRole('combobox', { name: /preset or saved search/i });
    fireEvent.click(screen.getByText('Inheritance'));
    fireEvent.change(screen.getByLabelText(/Inheritance model/i), {
      target: { value: 'compound_het' },
    });
    fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

    await waitFor(() => {
      expect(apiMock.get).toHaveBeenCalledWith(
        expect.stringContaining('inheritance=compound_het'), expect.anything());
    });
  });

  it('submits variant-level review data from the review dialog without compound-het payload', async () => {
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Table' }));
    await screen.findByRole('columnheader', { name: /Chr/i });

    const brca2Row = screen
      .getAllByRole('row')
      .find((row) => within(row).queryByText('BRCA2'));

    expect(brca2Row).toBeTruthy();

    fireEvent.click(within(brca2Row as HTMLElement).getByRole('button', { name: 'Tags & notes' }));

    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByLabelText(/Needs RNA/i));

    fireEvent.click(within(dialog).getByRole('button', { name: /save review/i }));

    await waitFor(() => {
      expect(apiMock.put).toHaveBeenCalledWith(
        '/families/F1/small-variants/v1/review',
        expect.objectContaining({
          classification: 'VUS - class 3',
          tags: expect.arrayContaining(['needs_rna']),
        }),
      );
    });
    const payload = apiMock.put.mock.calls.at(-1)?.[1] as Record<string, unknown> | undefined;
    expect(payload).toBeTruthy();
    expect(payload?.compound_het).toBeUndefined();
    // The save names the version it was made against.
    expect(payload?.expected_updated_at).toBe('2026-04-14T10:00:00Z');
  });

  // A review saved from a card is shown on it from the server's answer: the list is searched
  // again only when its filters read reviews, and it stays usable meanwhile.
  const searchCalls = () =>
    apiMock.get.mock.calls.filter(([url]) => String(url).startsWith('/families/F1/small-variants?')).length;


  it('saves a quick tag without searching the list again when its filters read no reviews', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('tab', { name: 'Table' }));
    await screen.findByRole('columnheader', { name: /Chr/i });
    const searchesBefore = searchCalls();
    const brca2Row = screen.getAllByRole('row').find((row) => within(row).queryByText('BRCA2')) as HTMLElement;

    fireEvent.click(within(brca2Row).getByRole('button', { name: 'Exclude' }));

    await waitFor(() => expect(apiMock.put).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByText('Variant review saved.')).toBeInTheDocument());
    expect(searchCalls()).toBe(searchesBefore);
    expect(screen.queryByText('Loading variants')).not.toBeInTheDocument();
  });

  it('searches the list again after a review save when its filters read reviews, without covering it', async () => {
    renderPage('/families/F1/small-variants?exclude_review_tag=excluded');
    fireEvent.click(await screen.findByRole('tab', { name: 'Table' }));
    await screen.findByRole('columnheader', { name: /Chr/i });
    const searchesBefore = searchCalls();
    const brca2Row = screen.getAllByRole('row').find((row) => within(row).queryByText('BRCA2')) as HTMLElement;

    fireEvent.click(within(brca2Row).getByRole('button', { name: 'Exclude' }));

    await waitFor(() => expect(searchCalls()).toBe(searchesBefore + 1));
    // The same search run again: the results stay usable, with no loading cover.
    expect(screen.queryByText('Loading variants')).not.toBeInTheDocument();
  });

  it('shows a review conflict and reloads instead of overwriting', async () => {
    apiMock.put.mockRejectedValue({
      response: {
        status: 409,
        data: {
          detail: {
            code: 'review_conflict',
            message:
              'This review was changed by bob after you opened it; your changes were not saved. The current review has been loaded.',
            current: null,
          },
        },
      },
    });
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Table' }));
    await screen.findByRole('columnheader', { name: /Chr/i });
    const brca2Row = screen.getAllByRole('row').find((row) => within(row).queryByText('BRCA2'));
    fireEvent.click(within(brca2Row as HTMLElement).getByRole('button', { name: 'Tags & notes' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByLabelText(/Needs RNA/i));

    const variantFetches = () =>
      apiMock.get.mock.calls.filter(([url]) => String(url).startsWith('/families/F1/small-variants?'))
        .length;
    const fetchesBeforeSave = variantFetches();
    fireEvent.click(within(dialog).getByRole('button', { name: /save review/i }));

    expect((await screen.findAllByText(/changed by bob after you opened it/)).length).toBeGreaterThan(0);
    // The current review is reloaded rather than the stale copy kept on screen.
    await waitFor(() => expect(variantFetches()).toBeGreaterThan(fetchesBeforeSave));
  });

  describe('the ACMG dialog opened from the list', () => {
    // A classified variant's ACMG record as the save stored it, with an analyst's own
    // criterion (PS3) that the evaluator never suggests, and a strength they lowered.
    const SAVED_ACMG = {
      criteria: [
        {
          code: 'PS3',
          strength: 'strong',
          accepted: true,
          evidence: 'RNA assay shows exon skipping',
          note: 'Aberrant transcript in blood.',
          pmids: ['12345678'],
          auto_suggested: false,
        },
        { code: 'PM2', strength: 'supporting', accepted: true, evidence: null, auto_suggested: true },
      ],
      point_total: 5,
      classification: 'VUS - class 3',
      vus_tier: 'hot',
    };

    /** The list's review of v1, with these fields as the backend serves them. */
    const serveListReview = (fields: Record<string, unknown>) => {
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation(async (url: string, config?: unknown) => {
        // The dialog reads the family's HPO terms for PP4: none here.
        if (url === '/families/F1/hpo') return { data: [] };
        const response = await base(url, config);
        if (!url.startsWith('/families/F1/small-variants?page=1&page_size=100')) return response;
        const page = response.data as { variants: Array<Record<string, unknown>> };
        return {
          data: {
            ...page,
            variants: page.variants.map((variant) =>
              variant.id === 'v1'
                ? { ...variant, review: { ...(variant.review as object), ...fields } }
                : variant,
            ),
          },
        };
      });
    };

    const openAcmgFromTheList = async () => {
      renderPage();
      fireEvent.click(await screen.findByRole('tab', { name: 'Table' }));
      await screen.findByRole('columnheader', { name: /Chr/i });
      const brca2Row = screen.getAllByRole('row').find((row) => within(row).queryByText('BRCA2'));
      fireEvent.click(within(brca2Row as HTMLElement).getByRole('button', { name: 'ACMG classify' }));
      return screen.findByRole('dialog');
    };

    const resave = async (dialog: HTMLElement) => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Save classification' }));
      await waitFor(() =>
        expect(apiMock.put).toHaveBeenCalledWith('/families/F1/small-variants/v1/review', expect.anything()),
      );
      const payload = apiMock.put.mock.calls.at(-1)?.[1] as {
        acmg?: { criteria: Array<Record<string, unknown>> };
      };
      return payload.acmg?.criteria ?? [];
    };

    it('shows the saved criteria, and an unchanged re-save keeps them', async () => {
      serveListReview({ acmg: SAVED_ACMG, acmg_unreadable: false });
      const dialog = await openAcmgFromTheList();

      expect(await within(dialog).findByRole('checkbox', { name: /^PS3:/ })).toBeChecked();
      expect(within(dialog).getByRole('combobox', { name: 'PS3 strength' })).toHaveValue('strong');
      expect(within(dialog).getByRole('checkbox', { name: /^PM2:/ })).toBeChecked();
      expect(within(dialog).getByRole('combobox', { name: 'PM2 strength' })).toHaveValue('supporting');

      const criteria = await resave(dialog);
      expect(criteria).toContainEqual({
        code: 'PS3',
        strength: 'strong',
        accepted: true,
        evidence: 'RNA assay shows exon skipping',
        note: 'Aberrant transcript in blood.',
        pmids: ['12345678'],
        auto_suggested: false,
      });
      expect(criteria).toContainEqual(
        expect.objectContaining({ code: 'PM2', strength: 'supporting', accepted: true }),
      );
    });

    it('is seeded from the suggestions alone when the list leaves the ACMG record out', async () => {
      // How the list served a classified variant before it carried the record: acmg null,
      // not marked unreadable. The dialog then showed no saved decision, and an unchanged
      // re-save sent the suggestions, which the server stores in place of the record.
      serveListReview({ acmg: null, acmg_unreadable: false });
      const dialog = await openAcmgFromTheList();

      expect(await within(dialog).findByRole('checkbox', { name: /^PS3:/ })).not.toBeChecked();
      const criteria = await resave(dialog);
      expect(criteria.some((criterion) => criterion.code === 'PS3' && criterion.accepted)).toBe(false);
    });
  });

  it('shows a loading indicator while a filtered/paginated refetch is in flight', async () => {
    localStorage.setItem('role', 'admin');

    let resolvePage2: (value: { data: unknown }) => void = () => {};
    const page2Promise = new Promise<{ data: unknown }>((resolve) => {
      resolvePage2 = resolve;
    });

    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { members: [], projects: [], requests: [], requested_panels: [] } });
      }
      if (url === '/panels') {
        return Promise.resolve({ data: [] });
      }
      if (url.startsWith('/families/F1/small-variant-filter-presets')) {
        return Promise.resolve({ data: [] });
      }
      if (url.startsWith('/families/F1/small-variant-tags')) {
        return Promise.resolve({ data: [] });
      }
      if (url.startsWith('/families/F1/small-variants?page=2')) {
        // Hold the next-page fetch open so the refetch stays in flight.
        return page2Promise;
      }
      if (url.startsWith('/families/F1/small-variants?page=1')) {
        return Promise.resolve({
          data: {
            variants: [
              {
                id: 'v1',
                chr: '1',
                start: 10,
                end: 10,
                type: 'SNV',
                gene: 'TP53',
                ref: 'A',
                alt: 'G',
                impact: 'HIGH',
                effect: 'stop_gained',
                gnomad_af_unread: [],
                genotypes: [],
              },
            ],
            total: 300,
          },
        });
      }
      return Promise.resolve({ data: {} });
    });

    renderPage();

    // First page settles: results shown, no loading indicator.
    const nextButton = await screen.findByRole('button', { name: 'Next' });
    expect(screen.queryByText(/Loading variants/i)).not.toBeInTheDocument();

    // Navigating to the next page keeps the previous results and refetches.
    fireEvent.click(nextButton);

    // The loading indicator appears while the refetch is in flight.
    expect(await screen.findByText(/Loading variants/i)).toBeInTheDocument();

    // Resolve the held request and confirm the indicator clears.
    resolvePage2({ data: { variants: [], total: 300 } });
    await waitFor(() => {
      expect(screen.queryByText(/Loading variants/i)).not.toBeInTheDocument();
    });
  });

  // Saved searches are each user's own, and this page and the NIPT page share them. A search
  // saved on the NIPT page carries the NIPT list's own filters, which this page does not send:
  // a NIPT inheritance view would fail the whole search, the fetal de novo view would be read
  // as de novo / dominant, and no NIPT-only filter is chipped or counted, as the list never
  // applies them.
  describe('a search saved on the NIPT page, or a link with its filters', () => {
    // What the server reads as an inheritance (variant_query_common: its modes, and the
    // spellings it reads as one of them). It refuses any other, and with it the whole search.
    const LIST_INHERITANCE = new Set([
      'de_novo_dominant',
      'dominant_incomplete_penetrance',
      'recessive_homozygous',
      'compound_het',
      'x_linked',
      'recessive',
      'all_compound_het_grouped',
      'compound_heterozygous',
      'recessive_hom',
      'homozygous_recessive',
      'dominant',
      'xlinked',
      'x_linked_recessive',
    ]);
    const NIPT_ONLY = [
      'inheritance',
      'category',
      'min_confidence',
      'include_not_inherited',
      'de_novo_priority',
      'max_unexplained_recurrence',
    ];
    const NIPT_DE_NOVO = {
      id: 'preset-nipt',
      owner: 'reviewer',
      name: 'NIPT de novo, confident',
      description: null,
      filters: {
        inheritance: 'de_novo',
        impact: ['HIGH', 'MODERATE'],
        max_gnomad_af: '0.01',
        clinvar_pathogenic_override: 'true',
        category: ['1'],
        min_confidence: '0.9',
        de_novo_priority: 'medium',
        max_unexplained_recurrence: '2',
      },
      sample_filters: {},
      sample_templates: {},
      created_at: '2026-10-27T10:00:00Z',
      updated_at: '2026-10-27T10:00:00Z',
    };

    const serve = () => {
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/F1') {
          return Promise.resolve({
            data: {
              members: [
                { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
                { sample_id: 'MOM', role: 'mother', affected: false, sex: 'female' },
                { sample_id: 'DAD', role: 'father', affected: false, sex: 'male' },
              ],
              projects: [],
              requests: [], requested_panels: [],
            },
          });
        }
        if (url === '/panels') return Promise.resolve({ data: [] });
        if (url === '/families/F1/small-variant-filter-presets') return Promise.resolve({ data: [NIPT_DE_NOVO] });
        if (url === '/families/F1/small-variant-tags') return Promise.resolve({ data: [] });
        if (url.startsWith('/families/F1/small-variants')) {
          const inheritance = new URLSearchParams(url.split('?')[1] ?? '').get('inheritance');
          if (inheritance && !LIST_INHERITANCE.has(inheritance)) {
            return Promise.reject(
              Object.assign(new Error('HTTP 400'), {
                response: { status: 400, data: { detail: 'Unsupported small-variant inheritance filter' } },
              }),
            );
          }
          return Promise.resolve({
            data: {
              variants: [
                { id: 'v1', chr: '1', start: 10, end: 10, type: 'SNV', gene: 'ALPHA', ref: 'C', alt: 'T', gnomad_af_unread: [], genotypes: [] },
              ],
              total: 1,
            },
          });
        }
        return Promise.resolve({ data: {} });
      });
    };


    const requests = (prefix: string) =>
      apiMock.get.mock.calls
        .map(([url]) => url as string)
        .filter((url) => url.startsWith(prefix))
        .map((url) => new URLSearchParams(url.split('?')[1]));
    // The searches of the list, not the count that says whether the family has small variants.
    const listRequests = () => requests('/families/F1/small-variants?page=');

    it('sends none of a NIPT saved search’s own filters, shows no chip or count for them, and names them once', async () => {
      serve();
      renderPage();

      await screen.findByRole('option', { name: 'NIPT de novo, confident' });
      fireEvent.change(screen.getByLabelText('Preset or saved search'), { target: { value: 'saved:preset-nipt' } });
      fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));

      await waitFor(() => expect(listRequests().at(-1)?.get('max_gnomad_af')).toBe('0.01'));
      const params = listRequests().at(-1) ?? new URLSearchParams();
      NIPT_ONLY.forEach((name) => expect(params.has(name), name).toBe(false));
      expect(params.getAll('impact')).toEqual(['HIGH', 'MODERATE']);
      // The search runs, with every filter the list applies.
      expect(await screen.findByText(factText('Showing 1'))).toBeInTheDocument();
      expect(screen.queryByText('Unable to load small variants')).not.toBeInTheDocument();
      // Only what the list applies is chipped and counted: the impacts and the gnomAD AF.
      expect(screen.getByRole('button', { name: 'Impact: HIGH' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /^Inheritance/ })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /^Category/ })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /^Min confidence/ })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /^De novo priority/ })).not.toBeInTheDocument();
      expect(screen.getByText(factText('Active filters 3'))).toBeInTheDocument();
      // Said once, beside the chips.
      expect(
        screen.getAllByText(
          'The small-variant list does not apply this search’s “De novo in the fetus” inheritance, maternal/fetal category, minimum-confidence, de novo priority and recurrence filters.',
        ),
      ).toHaveLength(1);

      // The CSV export reads the same search as the list.
      fireEvent.click(screen.getByRole('button', { name: 'Download CSV' }));
      await waitFor(() => expect(requests('/families/F1/small-variants/export?')).toHaveLength(1));
      const [exported] = requests('/families/F1/small-variants/export?');
      NIPT_ONLY.forEach((name) => expect(exported.has(name), name).toBe(false));
      expect(exported.getAll('impact')).toEqual(['HIGH', 'MODERATE']);

      // Save current saves the search as it is, the NIPT list's filters too.
      fireEvent.click(screen.getByRole('button', { name: /save current/i }));
      fireEvent.change(screen.getByPlaceholderText('Preset name'), { target: { value: 'Copy' } });
      fireEvent.click(screen.getByRole('button', { name: /^save$/i }));
      await waitFor(() =>
        expect(apiMock.post).toHaveBeenCalledWith(
          '/families/F1/small-variant-filter-presets',
          expect.objectContaining({
            filters: expect.objectContaining({
              inheritance: 'de_novo',
              category: ['1'],
              min_confidence: '0.9',
              de_novo_priority: 'medium',
              max_unexplained_recurrence: '2',
            }),
          }),
        ),
      );
    });

    it('never sends the fetal de novo view a link carries, as itself or as de novo / dominant', async () => {
      serve();
      renderPage('/families/F1/small-variants?inheritance=de_novo&prioritize=false');

      expect(await screen.findByText(factText('Showing 1'))).toBeInTheDocument();
      expect(listRequests().length).toBeGreaterThan(0);
      listRequests().forEach((params) => expect(params.has('inheritance')).toBe(false));
      expect(screen.queryByRole('button', { name: /^Inheritance/ })).not.toBeInTheDocument();
      expect(screen.getByText(factText('Active filters 0'))).toBeInTheDocument();
      expect(
        screen.getByText('The small-variant list does not apply this search’s “De novo in the fetus” inheritance filter.'),
      ).toBeInTheDocument();
    });

    it('fails no search for another NIPT view a link carries, and names it with the not-inherited alleles', async () => {
      serve();
      renderPage('/families/F1/small-variants?inheritance=paternal_dominant&include_not_inherited=true&prioritize=false');

      expect(await screen.findByText(factText('Showing 1'))).toBeInTheDocument();
      expect(screen.queryByText(/Unsupported small-variant inheritance filter/)).not.toBeInTheDocument();
      listRequests().forEach((params) => {
        expect(params.has('inheritance')).toBe(false);
        expect(params.has('include_not_inherited')).toBe(false);
      });
      expect(screen.queryByRole('button', { name: 'Also not inherited' })).not.toBeInTheDocument();
      expect(
        screen.getByText(
          'The small-variant list does not apply this search’s “Paternal, inherited by the fetus” inheritance and not-inherited-alleles filters.',
        ),
      ).toBeInTheDocument();
    });

    it('still sends and chips a mode the list reads, and another spelling of one as that mode', async () => {
      serve();
      renderPage('/families/F1/small-variants?inheritance=dominant&prioritize=false');

      await waitFor(() => expect(listRequests().at(-1)?.get('inheritance')).toBe('de_novo_dominant'));
      expect(await screen.findByRole('button', { name: 'Inheritance: De novo / dominant' })).toBeInTheDocument();
      expect(screen.getByText(factText('Active filters 1'))).toBeInTheDocument();
      expect(screen.queryByText(/The small-variant list does not apply/)).not.toBeInTheDocument();
    });
  });

  // The active preset is named above the filters, marked once the draft departs from it, and
  // the filter categories open collapsed behind a toggle that keeps their values.
  describe('the active filter and the advanced filters', () => {
    const serveTrio = () => {
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/F1') {
          return Promise.resolve({
            data: {
              members: [
                { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'male' },
                { sample_id: 'MOM', role: 'mother', affected: false, sex: 'female' },
                { sample_id: 'DAD', role: 'father', affected: false, sex: 'male' },
              ],
              projects: [],
              requests: [], requested_panels: [],
            },
          });
        }
        if (url === '/panels') {
          return Promise.resolve({
            data: [{ id: 'MENDEL', name: 'Mendeliome', source: 'mendeliome' }],
          });
        }
        if (url === '/families/F1/small-variant-filter-presets') {
          return Promise.resolve({
            data: [
              {
                id: 'preset-1',
                owner: 'reviewer',
                name: 'Dominant shortlist',
                filters: { impact: 'HIGH' },
                sample_filters: {},
                sample_templates: {},
                created_at: '2026-04-14T10:00:00Z',
                updated_at: '2026-04-14T10:00:00Z',
              },
            ],
          });
        }
        if (url.startsWith('/families/F1/small-variants?')) {
          return Promise.resolve({
            data: {
              variants: [
                { id: 'v1', chr: '1', start: 10, end: 10, type: 'SNV', gene: 'ALPHA', ref: 'C', alt: 'T', gnomad_af_unread: [], genotypes: [] },
              ],
              total: 1,
            },
          });
        }
        return Promise.resolve({ data: [] });
      });
    };


    const activeFilter = () => screen.getByText('Active filter:').closest('p') as HTMLElement;
    const advancedToggle = () => screen.getByRole('button', { name: /Advanced filters/ });

    it('names the default filter on a fresh open, with the categories collapsed', async () => {
      serveTrio();
      renderPage();

      await waitFor(() =>
        expect(activeFilter()).toHaveTextContent(
          'Active filter: Phenotype priority (Exomiser-style), Mendeliome panel',
        ),
      );
      expect(within(activeFilter()).getByText('default')).toBeInTheDocument();
      expect(within(activeFilter()).queryByText('modified')).not.toBeInTheDocument();
      expect(screen.getByLabelText('Preset or saved search')).toHaveValue('built-in:phenotype_priority');
      expect(screen.getByLabelText('Preset or saved search')).toHaveClass('variant-preset-select--active');
      // No unfiltered search of the whole family goes out before the preset applies.
      const searches = apiMock.get.mock.calls
        .map(([url]) => String(url))
        .filter((url) => url.startsWith('/families/F1/small-variants?page='));
      expect(searches.length).toBeGreaterThan(0);
      expect(searches.every((url) => url.includes('impact=HIGH') && url.includes('panel_id='))).toBe(true);

      // Collapsed, the toggle still says how many categories there are and how many are set.
      const toggle = advancedToggle();
      expect(toggle).toHaveAttribute('aria-expanded', 'false');
      expect(toggle).toHaveTextContent(/\(11 categories, \d+ with filters set\)/);
      const panel = document.getElementById(toggle.getAttribute('aria-controls') ?? '') as HTMLElement;
      expect(panel).not.toBeVisible();
      expect(screen.queryByRole('combobox', { name: 'Quick gene panel' })).not.toBeInTheDocument();

      fireEvent.click(toggle);
      expect(toggle).toHaveAttribute('aria-expanded', 'true');
      expect(panel).toBeVisible();
      expect(screen.getByRole('combobox', { name: 'Quick gene panel' })).toHaveValue('MENDEL');
    });

    // The page opens on the panel requested for the analysis, where one is set (REQ-DIAG-018).
    describe('with requested panels', () => {
      const requested = {
        metadata: { analyses: ['long_read_wgs'] },
        requested_panels: [
          requestedFor('long_read_wgs'),
          requestedFor('long_read_wgs', { panel_id: 'cardio-1', name: 'Cardiomyopathy' }),
        ],
      };
      const PANELS = [
        { id: 'MENDEL', name: 'Mendeliome', source: 'mendeliome' },
        { id: 'epilepsy-1', name: 'Epilepsy', source: 'local' },
        { id: 'cardio-1', name: 'Cardiomyopathy', source: 'local' },
      ];
      const buttons = () => screen.findByRole('group', { name: 'Requested panels to search' });
      const searches = () =>
        apiMock.get.mock.calls.map(([url]) => String(url)).filter((url) => url.startsWith('/families/F1/small-variants?page='));

      it('opens on the first, with the others and the Mendeliome one press away', async () => {
        serveEmptySearch(TRIO, PANELS, requested);
        renderPage();
        await waitFor(() =>
          expect(activeFilter()).toHaveTextContent('Active filter: Phenotype priority (Exomiser-style), Epilepsy panel'),
        );
        await waitFor(() => expect(searches().length).toBeGreaterThan(0));
        expect(searches().every((url) => url.includes('panel_id=epilepsy-1') && url.includes('impact=HIGH'))).toBe(true);
        const line = await buttons();
        expect(within(line).getAllByRole('button').map((button) => button.textContent)).toEqual([
          'Epilepsy',
          'Cardiomyopathy',
          'Mendeliome',
        ]);
        expect(within(line).getByRole('button', { name: 'Epilepsy' })).toHaveAttribute('aria-pressed', 'true');

        fireEvent.click(within(line).getByRole('button', { name: 'Mendeliome' }));
        await waitFor(() => expect(searches().at(-1)).toContain('panel_id=MENDEL'));
        expect(searches().at(-1)).toContain('impact=HIGH');
        await waitFor(() =>
          expect(within(line).getByRole('button', { name: 'Mendeliome' })).toHaveAttribute('aria-pressed', 'true'),
        );
        expect(within(line).getByRole('button', { name: 'Epilepsy' })).toHaveAttribute('aria-pressed', 'false');
      });

      it.each(['?impact=HIGH', '?panel_id=MENDEL'])('never over the search in the address: %s', async (address) => {
        serveEmptySearch(TRIO, PANELS, requested);
        renderPage(`/families/F1/small-variants${address}`);
        const line = await buttons();
        await waitFor(() => expect(searches().length).toBeGreaterThan(0));
        expect(searches().some((url) => url.includes('panel_id=epilepsy-1'))).toBe(false);
        expect(within(line).getByRole('button', { name: 'Epilepsy' })).toHaveAttribute('aria-pressed', 'false');
      });

      it('shows no such line where none is requested', async () => {
        serveEmptySearch(TRIO, PANELS);
        renderPage();
        await waitFor(() => expect(searches().length).toBeGreaterThan(0));
        expect(searches().every((url) => url.includes('panel_id=MENDEL'))).toBe(true);
        expect(screen.queryByRole('group', { name: 'Requested panels to search' })).not.toBeInTheDocument();
      });
    });

    // A link to one analysis of a family with several carries no search of its own: the page
    // opens on the default preset and names it.
    it('names the default filter when the URL names only the analysis', async () => {
      serveTrio();
      renderPage('/families/F1/small-variants?analysis=long_read_wgs');

      await waitFor(() =>
        expect(activeFilter()).toHaveTextContent(
          'Active filter: Phenotype priority (Exomiser-style), Mendeliome panel',
        ),
      );
      expect(within(activeFilter()).getByText('default')).toBeInTheDocument();
      expect(screen.getByLabelText('Preset or saved search')).toHaveValue('built-in:phenotype_priority');
    });

    it('marks the filter modified, keeps values while collapsed, and resets to the preset', async () => {
      serveTrio();
      renderPage();
      await waitFor(() => expect(within(activeFilter()).getByText('default')).toBeInTheDocument());

      fireEvent.click(advancedToggle());
      fireEvent.change(screen.getByPlaceholderText('Transcript'), { target: { value: 'NM_000059.4' } });
      expect(within(activeFilter()).getByText('modified')).toBeInTheDocument();
      expect(screen.getByLabelText('Preset or saved search')).toHaveClass('variant-preset-select--modified');

      // Collapsing hides the fields without changing them.
      fireEvent.click(advancedToggle());
      expect(advancedToggle()).toHaveAttribute('aria-expanded', 'false');
      expect(screen.getByPlaceholderText('Transcript')).toHaveValue('NM_000059.4');
      fireEvent.click(advancedToggle());
      expect(screen.getByPlaceholderText('Transcript')).toHaveValue('NM_000059.4');
      expect(within(activeFilter()).getByText('modified')).toBeInTheDocument();

      // Hiding the whole filter panel keeps the form, and so the loaded preset, too.
      fireEvent.click(screen.getByRole('button', { name: 'Hide filters' }));
      fireEvent.click(screen.getByRole('button', { name: 'Show filters' }));
      expect(screen.getByPlaceholderText('Transcript')).toHaveValue('NM_000059.4');
      expect(within(activeFilter()).getByText('modified')).toBeInTheDocument();

      fireEvent.click(within(activeFilter()).getByRole('button', { name: 'Reset to preset' }));
      expect(screen.getByPlaceholderText('Transcript')).toHaveValue('');
      expect(screen.getByRole('combobox', { name: 'Quick gene panel' })).toHaveValue('MENDEL');
      expect(within(activeFilter()).queryByText('modified')).not.toBeInTheDocument();
      expect(within(activeFilter()).getByText('default')).toBeInTheDocument();
    });

    it('names a picked saved search, and no preset once the filters are cleared', async () => {
      serveTrio();
      renderPage();
      await screen.findByRole('option', { name: 'Dominant shortlist' });

      fireEvent.change(screen.getByLabelText('Preset or saved search'), {
        target: { value: 'saved:preset-1' },
      });
      expect(activeFilter()).toHaveTextContent('Active filter: Dominant shortlist');
      expect(within(activeFilter()).queryByText('default')).not.toBeInTheDocument();
      expect(within(activeFilter()).queryByText('modified')).not.toBeInTheDocument();

      // Applied, the search goes through the URL and back into the draft: still not modified.
      fireEvent.click(screen.getByRole('button', { name: /apply filters/i }));
      await waitFor(() =>
        expect(
          apiMock.get.mock.calls.some(([url]) => (url as string).includes('impact=HIGH')),
        ).toBe(true),
      );
      expect(activeFilter()).toHaveTextContent('Active filter: Dominant shortlist');
      expect(within(activeFilter()).queryByText('modified')).not.toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: 'Clear all filters' }));
      expect(activeFilter()).toHaveTextContent('Active filter: custom (no preset loaded)');
      expect(screen.getByLabelText('Preset or saved search')).toHaveValue('');
    });

    it('names no preset when the page opens on a search from the URL', async () => {
      serveTrio();
      renderPage('/families/F1/small-variants?impact=HIGH');
      await screen.findByText(factText('Showing 1'));
      expect(activeFilter()).toHaveTextContent('Active filter: custom (no preset loaded)');
    });
  });
});
