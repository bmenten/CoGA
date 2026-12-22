import { screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SignedFamilyReport from '../SignedFamilyReport';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { renderFamilyRoute } from '../../../test/familyRoute';
import {
  SIGNED_ANALYSIS,
  SIGNED_NIPT,
  SIGNED_PGT_ANALYSIS,
  SIGNED_REPEAT_EXPANSIONS,
  SIGNED_COVERAGE_METRIC,
  driftEntry,
  structuralDriftEntry,
  structuralEvidence,
} from '../../../test/signedAnalysisFixture';
import type {
  ReportSnapshot,
  SnapshotCnipt,
  SnapshotPackageSourceChange,
} from '../../../lib/apiSchema.generated';

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: { get: apiMock.get } }));
vi.mock('../../../lib/reference', () => ({
  useProjectSummaries: () => ({ data: [] }),
  useFamilyReference: () => ({ isLoading: false }),
  formatResolvedReferenceLabel: () => 'GRCh38',
}));

const CNIPT = {
  analysis: 'conventional_nipt:ZW1',
  fetuses: ['FETUS1'],
  multiple_pregnancy_note: null,
  samples: [
    {
      sample_id: 'CFDNA1',
      qc_file: 'CFDNA1_qc.json',
      status: 'result',
      no_result_reasons: [],
      fetal_fraction: { effective: 0.1, active: 0.08, active_se: 0.005, active_source: 'FUSED', ffy: 0, ffx: 0.09, ffa: null, ff_size: 0.07 },
      fetal_sex: 'F',
      sca: { call: 'XX', is_aneuploid: false, confidence: 0.998 },
      gestation: null,
      limits_of_detection: { lod_ff_35mb: 0.03, lod_ff_3mb: 0.1, segmental_assessed_from_mb: 3, statement: 'Segmental CNVs are assessed from 3 Mb.' },
      read_metrics: { usable_bins: 6 },
      warnings: [],
      targets: [
        { target: '1', verdict: 'low_risk', reasons: [], claimed: false, assessment: null },
        {
          target: '21',
          verdict: 'high_risk',
          reasons: ['|z| 9.0 at or above 3'],
          claimed: true,
          assessment: {
            assessment: 'maternal_or_mosaic',
            note: 'The mother carries the gain.',
            assessed_verdict: 'inconclusive',
            current: false,
            updated_by: 'analyst',
            updated_at: '2026-11-20T13:00:00Z',
          },
        },
      ],
      findings: [
        {
          chrom: '21', start: 0, end: 46000000, size_mb: 46, direction: 'gain', ratio: 0.07, zscore: 9,
          bin_count: 400, ccnv_call: 'gain', expected_ratio: 0.07, implied_ff: 0.1, implied_ff_ratio: 1,
          discordant: false, discordance_reason: null, origin_call: 'FETAL_CONSTITUTIONAL', kind: 'chromosome',
          verdict: 'high_risk', reasons: ['|z| 9.0 at or above 3'],
        },
      ],
      bounds: [
        { key: 'cnipt.fetal_fraction', label: 'cNIPT: fetal fraction', unit: 'fraction', warn_value: null, error_value: 0.04, provisional: true },
      ],
      rule: { threshold_profile: 'nipt_conventional', whole_chromosome_share: 0.5, maternal_or_mosaic_origins: [] },
      inputs: {
        qc_digest: 'a'.repeat(64),
        segments: 2,
        segments_digest: 'b'.repeat(64),
        segment_files: [{ file: 'CFDNA1_segments.bed.gz', rows: 2, loaded_at: '2026-11-19T09:30:00+00:00' }],
      },
    },
  ],
} satisfies SnapshotCnipt;

const PACKAGE_CHANGE: SnapshotPackageSourceChange = {
  analysis_type: 'monogenic_nipt',
  delivery_id: 'd1',
  folder: 'FAM1',
  kind: 'changed',
  imported_fingerprint: 'a'.repeat(64),
  fingerprint: 'b'.repeat(64),
  listed: true,
  added: ['qc/report.html'],
  removed: [],
  changed: ['alignments/PROBAND.cram'],
  added_count: 1,
  removed_count: 0,
  changed_count: 1,
  detected_at: '2026-11-11T10:00:00+00:00',
  found_at_sign_out: false,
  archived: null,
};

const REVIEW = {
  classification: 'pathogenic',
  classification_label: 'Pathogenic',
  tags: ['report'],
  reported: true,
  note: 'Reviewed.',
  reviewed_by: 'analyst',
  reviewed_at: '2026-10-20T09:00:00+00:00',
  drift: { status: 'unchanged' as const, changes: [] },
};

// A synthetic record that holds every section the parser knows (a trio WGS family that also
// carries the PGT, NIPT and conventional NIPT results, which no real record holds at once).
const SNAPSHOT: ReportSnapshot = {
  ...SIGNED_ANALYSIS,
  family_id: 'F1',
  family_purpose: 'patient' as const,
  request_id: null,
  analysis_type: null,
  assembly: 'GRCh38',
  modules: [
    { key: 'assembly', label: 'Reference assembly', version: 'GRCh38', detail: '2013-12-01', layer: 'reference', by_modality: null },
    { key: 'gencode', label: 'GENCODE', version: '49', detail: null, layer: 'pipeline', by_modality: { snv: '49', sv: '45' } },
  ],
  software: { version: '0.1.0', git_sha: 'abc1234def567' },
  drift: {
    checked: 2,
    drifted_count: 1,
    drifted: [driftEntry({ variant_id: '1-100-A-G', status: 'no_snapshot', acmg_class: 'acmg_class_3' })],
  },
  structural_drift: {
    checked: 3,
    drifted_count: 2,
    drifted: [
      structuralDriftEntry({
        variant_id: 'sv-1',
        status: 'drifted',
        classified_by: 'bob',
        changed: ['gene_symbols'],
        evidence_from: structuralEvidence({ gene_symbols: ['TCF4', 'TXNL1'], pli: 0.99 }),
        evidence_to: structuralEvidence({ gene_symbols: ['TCF4'], pli: null }),
      }),
      structuralDriftEntry({ variant_id: 'sv-2', status: 'no_snapshot', cnv_class: 'cnv_class_4' }),
    ],
  },
  sample_qc: {
    overall_status: 'warn',
    application: 'nipt',
    application_label: 'Trio WGS',
    application_summary: 'A proband and both parents.',
    genotype_source: null,
    sex_checks: [
      { sample_id: 'P1', recorded_sex: 'male', inferred_sex: 'male', x_het_rate: 0.01, x_sites: 1000, status: 'pass', message: 'Sex matches.' },
    ],
    relatedness_checks: [],
    mendelian_checks: [
      { child: 'P1', parents: ['F1'], informative_sites: 5000, mendel_errors: 50, mendel_rate: 0.01, status: 'warn', message: 'Elevated Mendelian-error rate.' },
    ],
    paternity_check: null,
    fetal_sex_check: null,
    category_qc_check: null,
    autosomal_sites: 10000,
    notes: ['Genotypes from the trio callset.'],
  },
  sequencing_qc: {
    analyses: {
      long_read_wgs: {
        profiles: [{ key: 'long_read_wgs', label: 'Long-read WGS' }],
        thresholds: {},
        samples: { P1: { verdict: 'warn', metrics: [SIGNED_COVERAGE_METRIC], breached: ['mean_coverage'] } },
      },
    },
    unavailable: null,
  },
  import_incomplete: {
    at: '2026-06-01T09:00:00+00:00',
    failed_datasets: ['sv'],
    imported_datasets: ['snv'],
    job_id: 'job-1',
    failed_jobs: { sv: 'job-1' },
    failed_analysis_types: { sv: ['long_read_wgs'] },
  },
  import_unfinished: {
    'job-2': {
      job_id: 'job-2',
      at: '2026-10-02T09:12:00+00:00',
      analysis_type: 'long_read_wgs',
      datasets: ['haplotypes', 'snv'],
      finished_datasets: ['snv'],
      whole_family: false,
    },
  },
  package_source_changes: [PACKAGE_CHANGE],
  package_intake: {
    deliveries: [
      {
        analysis_type: 'monogenic_nipt',
        id: 'd1',
        run_id: 'RUN1',
        package_file_sha256: 'a'.repeat(64),
        package_fingerprint: 'b'.repeat(64),
        revision: 2,
        package_sha256: 'c'.repeat(64),
        corrections: [
          {
            revision: 1,
            reason: 'From the request form.',
            by: 'superuser',
            at: '2026-11-10T11:00:00+00:00',
            changes: [{ path: 'members.PROBAND.clinical_status', kind: 'laboratory', before: null, after: 'affected' }],
          },
        ],
      },
    ],
  },
  reported_variants: [
    {
      variant_id: '17-43000000-A-G',
      classification: 'Likely pathogenic - class 4',
      class_shown: 'Likely pathogenic - class 4',
      classified_for: { condition: 'Synthetic disorder 1', condition_id: 'MONDO:0000001', inheritance: 'AD' },
      classified_by: null,
      classified_at: null,
      acmg_class: 'acmg_class_4',
      acmg: {
        criteria: [
          {
            code: 'PS3',
            strength: 'strong',
            accepted: true,
            evidence: 'Functional assay.',
            note: 'Reduced current.',
            pmids: ['12345678'],
          },
          { code: 'BP4', strength: 'supporting', accepted: false, evidence: null },
        ],
        point_total: 6,
        classification: 'Likely pathogenic - class 4',
      },
      tags: ['acmg_class_4', 'report'],
      note: 'Signed interpretation.',
      evidence_snapshot: {
        annotation_version: 'v1',
        annotation_set_hash: 'h1',
        clinvar_coga: [],
        transcript_id: null,
        consequence: {},
        frequencies: {},
        in_silico: {},
        gene_constraint: null,
        captured_at: '2026-06-20T08:30:00+00:00',
      },
      compound_het: null,
    },
    {
      variant_id: '2-200-C-T',
      classification: null,
      class_shown: 'VUS - class 3',
      classified_for: null,
      classified_by: null,
      classified_at: null,
      acmg_class: null,
      acmg: null,
      tags: ['acmg_class_3', 'report'],
      note: null,
      evidence_snapshot: null,
      compound_het: null,
    },
  ],
  reported_structural_variants: [
    {
      variant_id: '2-1000-50000-DEL---',
      classification: null,
      class_shown: null,
      classified_for: null,
      classified_by: null,
      classified_at: null,
      cnv_class: 'cnv_class_5',
      cnv_point_total: 1,
      cnv_acmg: {
        kind: 'loss',
        criteria: [
          { code: '2A', points: 1, accepted: true, evidence: 'Covers the HI region.', pmids: ['23456789'] },
          { code: '3A', points: 0, accepted: false },
        ],
        point_total: 1,
        classification: 'Pathogenic - class 5',
      },
      tags: ['report'],
      note: 'CNV note.',
      evidence_snapshot: null,
    },
  ],
  pgt_analysis: SIGNED_PGT_ANALYSIS,
  nipt: SIGNED_NIPT,
  cnipt: CNIPT,
  repeat_expansion_reviews: [
    {
      ...REVIEW,
      key: 'HD_HTT',
      evidence_snapshot: { captured_at: '2026-10-20T09:00:00+00:00', evidence: SIGNED_REPEAT_EXPANSIONS.loci[0] },
    },
  ],
  paraphase_reviews: [
    { ...REVIEW, key: 'SMN1', reported: false, drift: { status: 'changed', changes: ['PROBAND: Total CN 4 → 3'] }, evidence_snapshot: null },
  ],
  finding_review_drift: {
    checked: 2,
    drifted_count: 1,
    drifted: [
      {
        kind: 'paraphase',
        key: 'SMN1',
        classification: 'pathogenic',
        reported: false,
        status: 'changed',
        changes: ['PROBAND: Total CN 4 → 3'],
      },
    ],
  },
  unreviewed_findings: [
    {
      kind: 'repeat',
      key: 'FMR1',
      gene: 'FMR1',
      reasons: ['no_review'],
      status: 'intermediate',
      samples: [{ sample: 'MOTHER', status: 'intermediate', near_boundary: true }],
    },
  ],
  version: 2,
  generated_at: '2026-06-25T10:00:00+00:00',
  signed_out_by: 'lab-signer',
  acknowledged_drift: true,
  drift_acknowledgement_reason: 'Reviewed at the case meeting.',
  acknowledged_qc: true,
  qc_acknowledgement_reason: 'Rate explained by low coverage.',
  acknowledged_import_incomplete: true,
  import_incomplete_acknowledgement_reason: 'SVs not requested.',
  acknowledged_package_source_change: true,
  package_source_change_acknowledgement_reason: 'CRAM re-aligned from the same reads.',
  acknowledged_unreviewed_findings: true,
  unreviewed_findings_acknowledgement_reason: 'Not relevant to the referral.',
  indications_confirmed: false,
};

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
        return Promise.resolve({ data: { ...SIGNED_ENTRY, snapshot: SNAPSHOT, not_captured: [] } });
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
});
