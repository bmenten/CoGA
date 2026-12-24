import { cleanup, fireEvent, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SignedFamilyReport from '../SignedFamilyReport';
import type { ReportSnapshot, SnapshotKnownPathogenic } from '../../../lib/apiSchema.generated';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { markedSearch } from '../../../test/markedSearch';
import { NOT_STATED, aPregnancy } from '../../../test/pregnancy';
import { NO_REQUESTED_PANELS, requestedPanel } from '../../../test/requestedPanel';
import { COMPLETE_SNAPSHOT, COUPLE } from './fixtures/completeSnapshot';
import { SIGNED_GENE_PANELS } from '../../../test/signedAnalysisFixture';

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: { get: apiMock.get } }));
vi.mock('../../../lib/reference', () => ({
  useProjectSummaries: () => ({ data: [] }),
  useFamilyReference: () => ({ isLoading: false }),
  formatResolvedReferenceLabel: () => 'GRCh38',
}));

const SIGNED_ENTRY = {
  version: 2,
  analysis_type: null as string | null,
  signed_out_by: 'lab-signer',
  signed_out_at: '2026-06-25T10:00:00Z',
  content_hash: 'abc123def456',
  report_code: '7KQM2X-2-4PHT',
  software_version: '0.1.0',
  git_sha: 'abc1234def567',
  qc_status: 'warn',
  qc_acknowledged: true,
  qc_acknowledgement_reason: 'Rate explained by low coverage.',
  drift_acknowledged: true,
  drift_acknowledgement_reason: 'Reviewed at the case meeting.',
  import_incomplete_failed_datasets: ['sv'],
  import_incomplete_job_id: 'job-1',
  import_incomplete_acknowledged: true,
  import_incomplete_acknowledgement_reason: 'SVs not requested.',
  verified: true,
};

/** The section titled `title` of version 2, signed with `sections` in place of the complete record's. */
const signedSection = async (sections: Partial<ReportSnapshot>, title: string) => {
  const base = apiMock.get.getMockImplementation()!;
  apiMock.get.mockImplementation((url: string) =>
    url === '/families/F1/report/sign-outs/2'
      ? Promise.resolve({
          data: { ...SIGNED_ENTRY, snapshot: { ...COMPLETE_SNAPSHOT, ...sections }, not_captured: [] },
        })
      : base(url),
  );
  renderFamilyRoute(
    '/families/:familyId/report',
    '/families/F1/report',
    <SignedFamilyReport familyId="F1" version={2} />,
    createTestQueryClient(),
  );
  return (await screen.findByRole('heading', { name: title })).parentElement;
};

describe('SignedFamilyReport', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/version') return Promise.resolve({ data: { version: '0.2.0', git_sha: '0123456789abcdef' } });
      if (url === '/families/F1/report/sign-outs') {
        return Promise.resolve({
          data: { family_id: 'F1', latest: SIGNED_ENTRY, submissions: [], latest_per_analysis: [SIGNED_ENTRY], signouts: [SIGNED_ENTRY] },
        });
      }
      if (url === '/families/F1/report/sign-out-check') {
        return Promise.resolve({ data: { version: 2, matches: true, changed_sections: [], checked_at: '2026-09-28T10:00:00Z' } });
      }
      if (url === '/families/F1/report/sign-outs/2') {
        return Promise.resolve({ data: { ...SIGNED_ENTRY, snapshot: COMPLETE_SNAPSHOT, not_captured: [] } });
      }
      return Promise.reject(new Error(`unexpected GET ${url}`));
    });
  });

  // The frozen record rendered whole: every section the parser reads is shown, in this order,
  // with this text. The snapshot pins it, so a section dropped from the view fails here.
  it('renders every section of a full record, in order', async () => {
    const { container } = renderFamilyRoute(
      '/families/:familyId/report',
      '/families/F1/report',
      <SignedFamilyReport familyId="F1" version={2} />,
      createTestQueryClient(),
    );
    expect(await screen.findByText(/The family’s current data still matches this signed version/)).toBeInTheDocument();
    expect(await screen.findByText(/Rendered by/)).toBeInTheDocument();
    expect(container).toMatchSnapshot();
  });

  it('opens the signed version with the outcome, what did not fit it and the reason', async () => {
    renderFamilyRoute(
      '/families/:familyId/report',
      '/families/F1/report',
      <SignedFamilyReport familyId="F1" version={2} />,
      createTestQueryClient(),
    );
    const record = await screen.findByRole('region', { name: 'Signed version 2' });
    const [outcome, contradiction, reason] = [...record.children].map((line) => line.textContent);
    expect(outcome).toBe('Analytical outcome Only uncertain findings');
    expect(contradiction).toBe(
      'Signed although: Classified but not on the report: GENE2 c.20C>T (Pathogenic - class 5).',
    );
    expect(reason).toBe('Reason for this outcome GENE2 does not explain the phenotype.');
  });

  it('says on top whether the pregnancy of a signed NIPT lay within the validated population', async () => {
    // Before the block of the signed version, where the signer and the reader begin.
    const line = async (pregnancy: ReportSnapshot['pregnancy']) => {
      const heading = await signedSection({ pregnancy }, 'Conventional NIPT results');
      expect(heading).toBeInTheDocument();
      const record = screen.getByRole('region', { name: 'Signed version 2' });
      return record.previousElementSibling as HTMLElement;
    };
    const unknown = await line(aPregnancy('conventional_nipt:ZW1', NOT_STATED));
    expect(unknown).toHaveTextContent(`Pregnancy ZW1. ${NOT_STATED.statement}`);
    expect(unknown).toHaveClass('status-note--warning');
    expect(unknown.closest('.no-print')).toBeNull();
    // The record is not corrected.
    expect(screen.queryByRole('button', { name: 'Correct the facts' })).not.toBeInTheDocument();
    cleanup();

    expect(await line(aPregnancy('conventional_nipt:ZW1'))).not.toHaveClass('status-note--warning');
    cleanup();

    const reason = 'What is stated of the pregnancy could not be read.';
    const unread = await line({ unavailable: reason });
    expect(unread).toHaveTextContent(reason);
    expect(unread).toHaveClass('status-note--warning');
    cleanup();

    await line(null);
    expect(screen.queryByTestId('pregnancy-statement')).not.toBeInTheDocument();
  });

  it('lists the panels this analysis applied, and says which came from a search of no one analysis', async () => {
    const [panel] = SIGNED_GENE_PANELS.applied;
    const applied = [
      { ...panel, name: 'Own', analysis: 'short_read_wgs' },
      { ...panel, panel_id: 'shared', name: 'Shared', analysis: null },
    ];
    const base = apiMock.get.getMockImplementation()!;
    apiMock.get.mockImplementation((url: string) =>
      url === '/families/F1/report/sign-outs/2'
        ? Promise.resolve({
            data: {
              ...SIGNED_ENTRY,
              snapshot: { ...COMPLETE_SNAPSHOT, analysis_type: 'short_read_wgs', gene_panels: { applied } },
              not_captured: [],
            },
          })
        : base(url),
    );
    renderFamilyRoute(
      '/families/:familyId/report',
      '/families/F1/report',
      <SignedFamilyReport familyId="F1" version={2} />,
      createTestQueryClient(),
    );
    const heading = await screen.findByRole('heading', { name: 'Gene panels applied' });
    const lines = within(heading.parentElement!).getAllByRole('listitem').map((line) => line.textContent);
    expect(lines).toEqual([
      expect.stringMatching(/^Own, version 2.*by analyst$/),
      expect.stringMatching(/^Shared, version 2.*by analyst \(in a search not tied to one analysis\)$/),
    ]);
  });

  it.each([
    [
      { variants: [], one_partner_only: 1 },
      'without the Report tag when this version was signed: none listed.Not listed: 1 variant that only one partner carries, not X-linked.',
    ],
    [{ variants: [], one_partner_only: 0 }, 'without the Report tag when this version was signed: none.'],
    [
      { variants: [{ kind: 'small_variant' as const, variant_id: '2-50-C-T', name: 'GENE2 c.20C>T', class_shown: 'Pathogenic - class 5' }], one_partner_only: 0 },
      'GENE2 c.20C>T — Pathogenic - class 5',
    ],
    [{ unavailable: 'ClickHouse did not answer' }, 'could not be read when version 2 was signed (ClickHouse did not answer).'],
  ])('says which class 4 and 5 variants were not on the report', async (unreported_pathogenic, words) => {
    expect(await signedSection({ unreported_pathogenic }, 'Class 4 and 5 variants not on the report')).toHaveTextContent(words);
  });

  it.each([
    [{ searches: [] }, 'Marked searchesNo search was marked for this analysis.'],
    [{ unavailable: 'Postgres did not answer' }, 'could not be read when version 2 was signed (Postgres did not answer).'],
    [
      {
        searches: [
          markedSearch({
            kind: 'structural_variants',
            name: 'Deletions',
            filters: [{ name: 'type', values: ['DEL'] }],
            variants: 12,
            genes: null,
            variants_changed: true,
          }),
        ],
      },
      'Deletions (structural variants)SV type: DELReturned 12 variants; CoGA does not know which were looked at. ' +
        'The family’s variants changed after this search was marked.Marked by analyst, 2026-12-23 10:15 UTC · GRCh38',
    ],
  ])('says which searches were marked for the analysis, and when none was', async (marked_searches, words) => {
    expect(await signedSection({ marked_searches }, 'Marked searches')).toHaveTextContent(words);
  });

  it.each([
    [NO_REQUESTED_PANELS, 'Requested gene panelsNo gene panel was requested for this analysis in CoGA.'],
    [{ unavailable: 'ClickHouse did not answer' }, 'could not be read when version 2 was signed (ClickHouse did not answer).'],
    [
      { ...NO_REQUESTED_PANELS, panels: [requestedPanel()] },
      'Epilepsy, version 3, 4 genes; document P-12, version 2 Requested by analyst, 2026-12-23 09:00 UTC' +
        'No marked small-variant search covers this panel.No marked structural-variant search covers this panel.',
    ],
    [
      {
        panels: [
          requestedPanel({
            genes_without_coordinates: ['SYNG4'],
            small_variants: { searches: ['Rare', 'High impact'], genes_not_read: ['SYNG3'] },
            coverage: [
              { sample: 'PROBAND', partly: ['SYNG2'], not_assessed: [] },
              { sample: 'MOTHER', partly: [], not_assessed: [] },
            ],
          }),
        ],
        searches_not_told: ['Earlier panel'],
        without_depth: ['FATHER'],
      },
      'Small variants: searched by Rare and High impact.Genes no marked small-variant search reads (1)SYNG3' +
        'No marked structural-variant search covers this panel.Partly assessed in PROBAND (1)SYNG2' +
        'Every gene was assessed in MOTHER.' +
        'Without coordinates in this assembly, so a panel search can miss their variants (1)SYNG4' +
        'What Earlier panel read is not known: CoGA no longer holds the genes of the panel version searched.' +
        'No depth per gene was delivered for FATHER.',
    ],
  ])('says which gene panels were requested and what was read of each', async (requested_panels, words) => {
    expect(await signedSection({ requested_panels }, 'Requested gene panels')).toHaveTextContent(words);
  });

  it('says nothing of requested panels in the record of a NIPT or a PGT', async () => {
    await signedSection({ requested_panels: null }, 'Marked searches');
    expect(screen.queryByRole('heading', { name: 'Requested gene panels' })).not.toBeInTheDocument();
  });

  it.each([
    [COUPLE, 'GENE1Both partners carry a disease-causing findingDisease-causing DEL 1:2100-2900'],
    [
      { unavailable: 'The gene panel BeGECS v3 is not in CoGA, so the couple was not read.' },
      'Not captured: what the partners carry together could not be read when version 2 was signed (The gene panel BeGECS v3 is not in CoGA, so the couple was not read.).',
    ],
  ])('shows a carrier couple as frozen, without a link', async (carrier_couple, words) => {
    const section = await signedSection({ carrier_couple }, 'Carrier couple');
    expect(section).toHaveTextContent(words);
    expect(within(section!).queryByRole('link')).toBeNull();
  });

  it('shows no carrier couple in another application’s record', async () => {
    await signedSection({ carrier_couple: null }, 'Class 4 and 5 variants not on the report');
    expect(screen.queryByRole('heading', { name: 'Carrier couple' })).toBeNull();
  });

  it.each([
    [
      COMPLETE_SNAPSHOT.known_pathogenic,
      'ClinVar 2026-06-20, from 2 stars, in the genes of the marked searches and on the mtDNA.' +
        'SYNG1 c.100A>G p.(Lys34Glu) (1-100-A-G) — PROBAND 0/1 (48.0% of 31 reads); ClinVar Pathogenic, 2 stars; not reviewed' +
        'MT-TL1 m.3243A>G (M-3243-A-G) — PROBAND 0/1 (7.0% of 812 reads, failed strand_bias); ClinVar Pathogenic, 2 stars; reviewed' +
        'Not reviewed and not named: 2 with one copy in a recessive gene and no possible second hit, 1 with fewer than 2 stars, 3 outside the marked searches. ' +
        'Not checked, without a small-variant call: SIBLING.' +
        'Not known whether on the ACMG SF list: MT-TL1.',
    ],
    [
      { ...(COMPLETE_SNAPSHOT.known_pathogenic as SnapshotKnownPathogenic), variants: [] },
      'in the genes of the marked searches and on the mtDNA. None named.Not reviewed and not named: 2 with one copy',
    ],
    [
      { ...(COMPLETE_SNAPSHOT.known_pathogenic as SnapshotKnownPathogenic), status: 'no_clinvar_release' as const },
      'Not checked: CoGA held no ClinVar release for this assembly.',
    ],
    [
      { ...(COMPLETE_SNAPSHOT.known_pathogenic as SnapshotKnownPathogenic), status: 'no_small_variants' as const },
      'Not checked: the analysis held no small-variant call of an affected member',
    ],
    [{ unavailable: 'ClickHouse did not answer' }, 'could not be read when version 2 was signed (ClickHouse did not answer).'],
  ])('says what the check for ClinVar pathogenic variants found', async (known_pathogenic, words) => {
    expect(await signedSection({ known_pathogenic }, 'ClinVar pathogenic variants')).toHaveTextContent(words);
  });

  it('says nothing of that check in the record of another application', async () => {
    await signedSection({ known_pathogenic: null }, 'Marked searches');
    expect(screen.queryByRole('heading', { name: 'ClinVar pathogenic variants' })).not.toBeInTheDocument();
  });

  it.each([
    [{ ...COMPLETE_SNAPSHOT.second_hits, pairs: [] }, 'that lie on different copies of it, or may: none.'],
    [
      { cut_offs: null, pairs: [] },
      'Not looked for: the report holds no SV beside another variant, or the family has no affected member.',
    ],
    [{ unavailable: 'ClickHouse did not answer' }, 'could not be read when version 2 was signed (ClickHouse did not answer).'],
  ])('shows the second hits of the reported variants', async (second_hits, words) => {
    expect(await signedSection({ second_hits }, 'Second hits')).toHaveTextContent(words);
  });

  describe('a version that amends an earlier one', () => {
    const [LIKELY, UNCERTAIN] = COMPLETE_SNAPSHOT.reported_variants;
    const AMENDMENT = {
      version: 2,
      report_code: '7KQM2X-2-4PHT',
      category: 'reclassification' as const,
      reason: 'A later report of the variant.',
    };
    const entry = (version: number, analysisType: string | null = null) => ({
      ...SIGNED_ENTRY,
      version,
      analysis_type: analysisType,
    });
    const RECORDS: Record<number, Record<string, unknown>> = {
      1: { ...entry(1), snapshot: { ...COMPLETE_SNAPSHOT, version: 1, reported_variants: [UNCERTAIN] } },
      2: { ...entry(2), snapshot: COMPLETE_SNAPSHOT },
      4: {
        ...entry(4),
        amendment: AMENDMENT,
        snapshot: {
          ...COMPLETE_SNAPSHOT,
          version: 4,
          amendment: AMENDMENT,
          request_id: 'REQ-1',
          outcome: { code: 'finding' as const, label: 'Reportable finding', contradicted_by: [], reason: null },
          reported_variants: [{ ...LIKELY, class_shown: 'Pathogenic - class 5' }, UNCERTAIN],
        },
      },
    };

    const renderVersion = (records: typeof RECORDS, version = 4) => {
      // Version 3 is another analysis's of the family: never compared.
      const signouts = [entry(4), entry(3, 'conventional_nipt'), entry(2), entry(1)];
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/F1/report/sign-outs') {
          return Promise.resolve({
            data: { family_id: 'F1', latest: signouts[0], submissions: [], latest_per_analysis: signouts.slice(0, 2), signouts },
          });
        }
        const record = records[Number(url.split('/').at(-1))];
        return record
          ? Promise.resolve({ data: { ...record, not_captured: [] } })
          : Promise.reject(new Error(`unexpected GET ${url}`));
      });
      renderFamilyRoute(
        '/families/:familyId/report',
        '/families/F1/report',
        <SignedFamilyReport familyId="F1" version={version} />,
        createTestQueryClient(),
      );
    };
    const comparison = () => screen.findByRole('region', { name: 'Changes since an earlier version' });

    it('says what it amends and why, and what changed since the version before it', async () => {
      renderVersion(RECORDS);
      const changes = await comparison();
      expect(screen.getByText(/signed version 2 \(report code/)).toHaveTextContent(
        'Amends signed version 2 (report code 7KQM2X-2-4PHT) — Reclassification: A later report of the variant.',
      );
      expect(await within(changes).findByText('Class: Likely pathogenic - class 4 → Pathogenic - class 5')).toBeInTheDocument();
      expect(changes).toHaveTextContent('What changed since signed version 2');
      expect(changes).toHaveTextContent('Also different: request number.');
      expect(changes).toHaveTextContent(
        'Outcome: Only uncertain findings — GENE2 does not explain the phenotype. → Reportable finding',
      );
      // The comparison is no part of the record, so the printed record leaves it out.
      expect(changes).toHaveClass('no-print');
    });

    it('compares with any earlier version of the same analysis', async () => {
      renderVersion(RECORDS);
      const changes = await comparison();
      const choice = within(changes).getByRole('combobox', { name: /Compare version 4 with/ });
      expect(within(choice).getAllByRole('option').map((option) => option.textContent)).toEqual(['version 2', 'version 1']);
      fireEvent.change(choice, { target: { value: '1' } });
      expect(await within(changes).findByText(/— Pathogenic - class 5/)).toHaveTextContent(/^Added:/);
    });

    it('warns when the earlier record does not match its content hash', async () => {
      renderVersion({ ...RECORDS, 2: { ...RECORDS[2], verified: false } });
      const changes = await comparison();
      expect(await within(changes).findByRole('alert')).toHaveTextContent(
        'The stored record of version 2 does not match its content hash.',
      );
    });

    it('says when the earlier version cannot be read', async () => {
      renderVersion({ 4: RECORDS[4] });
      const changes = await comparison();
      expect(await within(changes).findByRole('alert')).toHaveTextContent('Signed version 2 could not be read');
    });

    it('compares the analysis’s first version with nothing', async () => {
      renderVersion(RECORDS, 1);
      expect(await screen.findByRole('region', { name: 'Signed version 1' })).toBeInTheDocument();
      expect(screen.queryByText(/What changed since/)).not.toBeInTheDocument();
    });
  });
});
