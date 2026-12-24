import type {
  PgtConclusionChoicesOut,
  PgtCopyNumberChangeOut,
  PgtEmbryoConclusionOut,
  PgtEmbryoCopyNumberOut,
  PgtEmbryoOut,
  PgtIndicationOut,
  PgtMemberOut,
  PgtSegmentCallerOut,
  ServedPgtAnalysisOut,
} from '../lib/apiSchema.generated';

/**
 * A PGT analysis as `GET /families/{id}/pgt-analysis` serves it, built from synthetic values.
 * The backend makes the embryo calls (backend/app/services/pgt_embryo_calls.py) and reads them
 * together (pgt_analysis.py); the frontend reads them as served.
 */

/** One embryo's call: unaffected, female, nothing to warn about, unless overridden. */
export const pgtEmbryo = (overrides: Partial<PgtEmbryoOut>): PgtEmbryoOut => ({
  sample: 'E1',
  sex: 'female',
  call: 'unaffected_non_carrier',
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
  ...overrides,
});

/** One member of the family: a person of its own with nothing recorded and no state, unless overridden. */
export const pgtMember = (overrides: Partial<PgtMemberOut> & Pick<PgtMemberOut, 'sample'>): PgtMemberOut => ({
  person_id: overrides.sample,
  role: null,
  parent_side: null,
  parents: [],
  open_sides: [],
  parents_related: null,
  sex: null,
  affected: false,
  clinical_status: null,
  carrier_status: null,
  carrier_type: null,
  carrier_test: null,
  risk_state: null,
  ...overrides,
});

/** Indication 1: dominant, at a chr7 ROI whose disease haplotype is resolved (paternal 1). */
export const pgtIndication = (embryos: PgtEmbryoOut[], overrides: Partial<PgtIndicationOut> = {}): PgtIndicationOut => ({
  position: 1,
  label: 'GENE1',
  region_of_interest: { query: 'GENE1', label: 'GENE1', source: 'gene', chrom: '7', start: 30_500_000, end: 30_600_000 },
  window: { chrom: '7', start: 29_500_000, end: 31_600_000 },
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
  embryos,
  blocks_read: 0,
  blocks_digest: null,
  markers_truncated: false,
  ...overrides,
});

/** What QDNAseq's segments were called with (`segment_calls.py`), every chromosome read, unless overridden. */
export const pgtSegmentCaller = (overrides: Partial<PgtSegmentCallerOut> = {}): PgtSegmentCallerOut => ({
  source: 'qdnaseq',
  gain_log2: 0.35,
  loss_log2: -0.35,
  min_length_kb: 10,
  bound_profiles: {
    'segment_calls.gain_log2': 'provisional',
    'segment_calls.loss_log2': 'provisional',
    'segment_calls.min_length_kb': 'provisional',
  },
  gain_mosaic_percent: 55,
  loss_mosaic_percent: 43,
  karyotype: 'XX',
  unread_chromosomes: [],
  ...overrides,
});

/** A trisomy 21 both callers call. */
export const TRISOMY_21: PgtCopyNumberChangeOut = {
  chr: '21',
  change: 'gain',
  calls: [
    { source: 'qdnaseq', start: 5_010_000, end: 46_710_000, log2_ratio: 0.58, expected_log2: 0, iscn: 'seq[GRCh38] (21)x3' },
    { source: 'wisecondorx', start: 5_020_000, end: 46_700_000, log2_ratio: 0.45, expected_log2: 0, iscn: 'seq[GRCh38] (21)x2~3' },
  ],
};

/** One embryo's gains and losses: read by QDNAseq, none called, unless overridden. */
export const pgtEmbryoCopyNumber = (overrides: Partial<PgtEmbryoCopyNumberOut> = {}): PgtEmbryoCopyNumberOut => ({
  sample: 'E1',
  callers: [pgtSegmentCaller()],
  changes: [],
  shorter_calls: 0,
  ...overrides,
});

/** An embryo concluded as CoGA calls it, with nothing seen of its chromosomes, unless overridden. */
export const pgtConclusion = (overrides: Partial<PgtEmbryoConclusionOut> = {}): PgtEmbryoConclusionOut => ({
  results: [
    { position: 1, label: 'GENE1', call: 'unaffected_non_carrier', one_side: null, result: 'unaffected_non_carrier' },
  ],
  chromosomes: 'no_abnormality_seen',
  note: null,
  current: true,
  updated_by: 'lab-analyst',
  updated_at: '2026-10-02T09:30:00+00:00',
  ...overrides,
});

/** What the backend offers of an embryo it calls unaffected, with no gain or loss listed, unless overridden. */
export const pgtConclusionChoices = (overrides: Partial<PgtConclusionChoicesOut> = {}): PgtConclusionChoicesOut => ({
  sample: 'E1',
  reading: 'reading-1',
  indications: [
    {
      position: 1,
      results: [
        { result: 'unaffected_non_carrier', needs_note: false },
        { result: 'inconclusive', needs_note: true },
      ],
    },
  ],
  chromosomes: [
    { chromosomes: 'no_abnormality_seen', needs_note: false },
    { chromosomes: 'abnormal', needs_note: true },
    { chromosomes: 'not_requested', needs_note: false },
  ],
  ...overrides,
});

/**
 * An analysis of the one indication `pgtIndication(embryos, indication)`: each embryo's combined
 * call is its call there, and no large gain or loss was called. Read from the blocks of version `v1`,
 * every relative read.
 */
export const pgtAnalysis = (
  embryos: PgtEmbryoOut[],
  indication: Partial<PgtIndicationOut> = {},
  overrides: Partial<ServedPgtAnalysisOut> = {},
): ServedPgtAnalysisOut => ({
  indications: [pgtIndication(embryos, indication)],
  combined: embryos.map((embryo) => ({
    sample: embryo.sample,
    sex: embryo.sex ?? null,
    call: embryo.call ?? null,
    indications: embryo.call ? [1] : [],
    conclusion: null,
  })),
  copy_number: {
    longer_than: 10_000_000,
    embryos: embryos.map(({ sample }) => pgtEmbryoCopyNumber({ sample })),
  },
  pipeline_reading: null,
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
  blocks_version: 'v1',
  relatives_unread: false,
  conclusion_choices: embryos.map(({ sample }) => pgtConclusionChoices({ sample })),
  ...overrides,
});
