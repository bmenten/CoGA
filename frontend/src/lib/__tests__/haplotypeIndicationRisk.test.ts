// What a haplotype track shows at the family's indications: the PGT analysis's answer at each, and
// nothing where it has none for the blocks drawn.
import { describe, expect, it } from 'vitest';

import { pgtAnalysis, pgtEmbryo, pgtIndication, pgtMember } from '../../test/pgtAnalysis';
import { indicationReading, trackIndication } from '../../test/trackIndication';
import type { PgtDiseaseHaplotypeOut, ServedPgtAnalysisOut } from '../apiSchema.generated';
import {
  RELATIVES_UNREAD_WARNING,
  diseaseHaplotypeWithheldWarning,
  markersOffBlockWarning,
  mixedHomologsWarning,
  noMarkersWarning,
  qcNotCountedReason,
  qcNotCountedWarning,
  type HaplotypeRiskState,
} from '../embryoSegregation';
import {
  describeIndicationRisks,
  indicationRiskKindForLane,
  OTHER_BLOCKS_WARNING,
  readIndicationRisks,
  readingOf,
  unreadIndication,
  worstIndicationState,
  type HaplotypeBlocks,
  type IndicationRisk,
  type TrackIndication,
} from '../haplotypeIndicationRisk';

const BLOCKS: HaplotypeBlocks = { blocks_outdated: false, blocks_version: 'v1' };
const PATERNAL_1: PgtDiseaseHaplotypeOut = { origin: 'paternal', homolog: '1', kind: 'dominant', read_from: [] };
const MATERNAL_0: PgtDiseaseHaplotypeOut = { origin: 'maternal', homolog: '0', kind: 'recessive-maternal', read_from: [] };

const TRI_QC = {
  informative_sites: 200,
  mendel_errors: 0,
  mendel_rate: 0,
  paternal_markers: 120,
  maternal_markers: 80,
  paternal_markers_left: 60,
  paternal_markers_right: 60,
  maternal_markers_left: 40,
  maternal_markers_right: 40,
  paternal_discordance: 0.01,
  maternal_discordance: 0.475,
  paternal_block_markers: 0,
  maternal_block_markers: 0,
  paternal_block_discordance: 0,
  maternal_block_discordance: 0,
};

describe('readingOf', () => {
  const reading = (analysis: ServedPgtAnalysisOut, position = 1) =>
    readingOf(analysis, analysis.indications.find((indication) => indication.position === position)!);

  it("takes the disease haplotypes, an embryo's call and another member's state as the analysis gives them", () => {
    const analysis = pgtAnalysis(
      [pgtEmbryo({ sample: 'E1', call: 'carrier' })],
      {
        disease_haplotypes: [MATERNAL_0],
        members: [
          pgtMember({ sample: 'E1', role: 'embryo', risk_state: null }),
          pgtMember({ sample: 'FATHER', role: 'father', risk_state: 'uninformative' }),
          pgtMember({ sample: 'MOTHER', role: 'mother', risk_state: 'carrier' }),
        ],
      },
      { blocks_version: 'v2' },
    );
    expect(reading(analysis)).toEqual({
      diseaseHaplotypes: [MATERNAL_0],
      states: new Map([
        ['E1', 'carrier'],
        ['FATHER', 'uninformative'],
        ['MOTHER', 'carrier'],
      ]),
      oneSides: new Map(),
      uncalled: new Map(),
      withheld: null,
      blocksVersion: 'v2',
    });
  });

  it('gives the line of each embryo of whom one parent’s side alone tells something', () => {
    const analysis = pgtAnalysis([
      pgtEmbryo({ sample: 'E1', call: 'uninformative', one_side: 'not_affected_carrier_unknown' }),
      pgtEmbryo({ sample: 'E2', call: 'uninformative', one_side: 'carrier_or_affected' }),
      pgtEmbryo({ sample: 'E3', call: 'uninformative' }),
    ]);
    expect(reading(analysis).oneSides).toEqual(
      new Map([
        ['E1', 'Not affected, carrier status unknown'],
        ['E2', 'Carrier or affected'],
      ]),
    );
  });

  it("names each embryo its phasing QC holds back, with the family page's warnings, one for each gate, and no other", () => {
    const offBlockQc = { ...TRI_QC, maternal_block_markers: 88, maternal_block_discordance: 0.955 };
    const mixed = mixedHomologsWarning([{ side: 'maternal', discordance: 0.475, markers: 80 }], 0.1);
    const offBlock = markersOffBlockWarning([{ side: 'maternal', discordance: 0.955, markers: 88 }], 0.1);
    const analysis = pgtAnalysis([
      pgtEmbryo({ sample: 'CALLED', call: 'affected_or_at_risk' }),
      pgtEmbryo({ sample: 'MIXED', call: 'uninformative', qc: TRI_QC, mixed_homologs: ['maternal'] }),
      pgtEmbryo({ sample: 'OFF_BLOCK', call: 'uninformative', qc: offBlockQc, markers_off_block: ['maternal'] }),
      pgtEmbryo({
        sample: 'BOTH',
        call: 'uninformative',
        qc: offBlockQc,
        mixed_homologs: ['maternal'],
        markers_off_block: ['maternal'],
      }),
      pgtEmbryo({
        sample: 'NO_MARKERS',
        call: 'uninformative',
        qc: { ...TRI_QC, maternal_markers: 0, maternal_discordance: 0 },
        sides_without_markers: ['maternal'],
      }),
    ]);
    expect(reading(analysis).uncalled).toEqual(
      new Map([
        ['MIXED', mixed],
        ['OFF_BLOCK', offBlock],
        ['BOTH', `${mixed} ${offBlock}`],
        ['NO_MARKERS', noMarkersWarning(['maternal'])],
      ]),
    );
  });

  it('names an embryo whose QC at the ROI was not counted', () => {
    const notCounted = { status: 'not_counted' as const, sides: ['paternal' as const], findings: [] };
    const analysis = pgtAnalysis([pgtEmbryo({ sample: 'E1', call: 'uninformative', qc_verdict: notCounted })], {
      markers_truncated: true,
    });
    expect(reading(analysis).uncalled).toEqual(new Map([['E1', qcNotCountedWarning(qcNotCountedReason(true))]]));
  });

  it('says why the disease haplotype is withheld where a member it is read from fails a gate', () => {
    const analysis = pgtAnalysis([pgtEmbryo({ sample: 'E1', call: 'uninformative' })], {
      disease_haplotype_resolved: false,
      disease_haplotypes: [],
      gated_members: [
        { sample: 'INDEX', qc: TRI_QC, mixed_homologs: ['maternal'], markers_off_block: [], sides_without_markers: [] },
      ],
    });
    const { withheld, uncalled } = reading(analysis);
    expect(withheld).toBe(diseaseHaplotypeWithheldWarning(analysis, analysis.indications[0]));
    expect(withheld).toContain(
      "INDEX's markers at the ROI mix both of the mother's homologs (47.5% of 80 markers off one homolog",
    );
    // No embryo's own markers hold it back.
    expect(uncalled.size).toBe(0);
  });

  // Once she is read, each state may be another: the tracks, whose blocks may show her already, wait.
  it('gives no answer while a relative of unknown degree is not read yet', () => {
    const analysis = pgtAnalysis([pgtEmbryo({ sample: 'E1' })], {}, { relatives_unread: true });
    expect(reading(analysis).withheld).toBe(RELATIVES_UNREAD_WARNING);
  });

  // Each indication's calls are its own.
  it('names an embryo uncalled at one indication there only', () => {
    const mixed = pgtEmbryo({ sample: 'E1', call: 'uninformative', qc: TRI_QC, mixed_homologs: ['maternal'] });
    const analysis = pgtAnalysis([], {}, {
      indications: [
        pgtIndication([pgtEmbryo({ sample: 'E1', call: 'affected_or_at_risk' })]),
        pgtIndication([mixed], { position: 2 }),
      ],
    });
    expect([1, 2].map((position) => reading(analysis, position).uncalled.has('E1'))).toEqual([false, true]);
    expect([1, 2].map((position) => reading(analysis, position).states.get('E1'))).toEqual([
      'affected_or_at_risk',
      'uninformative',
    ]);
  });
});

/** Indication 1 on chr1: E1 at risk with paternal 1. Indication 2 on chr2: E1 a carrier with maternal 0. */
const INDICATIONS: TrackIndication[] = [
  trackIndication({
    region: { chr: '1', start: 400, end: 600 },
    reading: indicationReading({
      diseaseHaplotypes: [PATERNAL_1],
      states: new Map([['E1', 'affected_or_at_risk']]),
    }),
  }),
  trackIndication({
    position: 2,
    label: 'Disorder B',
    inheritanceModel: 'AR',
    region: { chr: '2', start: 400, end: 600 },
    reading: indicationReading({
      diseaseHaplotypes: [MATERNAL_0],
      states: new Map([['E1', 'carrier']]),
    }),
  }),
];

const risksOf = (
  indications: readonly TrackIndication[] = INDICATIONS,
  { chroms = ['1', '2'], sampleId = 'E1', blocks = [BLOCKS] as readonly HaplotypeBlocks[] } = {},
) => readIndicationRisks({ indications, chroms, sampleId, blocks });

describe('readIndicationRisks', () => {
  it("gives each indication the analysis's state of the member and its disease haplotypes", () => {
    expect(risksOf().map(({ state, diseaseHaplotypes, uncalledWarning }) => [state, diseaseHaplotypes, uncalledWarning])).toEqual([
      ['affected_or_at_risk', [PATERNAL_1], null],
      ['carrier', [MATERNAL_0], null],
    ]);
  });

  it('shows only the indications whose ROI is on a chromosome the track draws', () => {
    expect(risksOf(INDICATIONS, { chroms: ['chr2'] }).map((read) => read.indication.position)).toEqual([2]);
  });

  it('shows an indication nowhere without an ROI and a model the haplotypes trace', () => {
    const [first, second] = INDICATIONS;
    expect(risksOf([{ ...first, region: null }, { ...second, inheritanceModel: 'mitochondrial' }])).toEqual([]);
    expect(risksOf([{ ...first, inheritanceModel: null }])).toEqual([]);
  });

  // An answer the analysis does not give for what is drawn never reads as no risk.
  it.each<[string, readonly HaplotypeBlocks[], string | null]>([
    ['until the blocks are read', [], null],
    ['on other blocks than the analysis read, in one of the responses drawn', [BLOCKS, { ...BLOCKS, blocks_version: 'v0' }], OTHER_BLOCKS_WARNING],
    ['on blocks the pedigree no longer fits, which the track says itself', [{ ...BLOCKS, blocks_outdated: true }], null],
  ])('is uninformative, with no lane marked, %s', (_when, blocks, uncalledWarning) => {
    risksOf(INDICATIONS, { blocks }).forEach((read) =>
      expect(read).toMatchObject({ state: 'uninformative', diseaseHaplotypes: [], uncalledWarning }),
    );
  });

  it('is uninformative, with the reason, where the analysis gives no answer', () => {
    const [first, second] = INDICATIONS;
    const reading = { ...first.reading, withheld: 'withheld' };
    const risks = risksOf([{ ...first, reading }, { ...second, reading: unreadIndication('not read') }]);
    expect(risks.map(({ state, diseaseHaplotypes, uncalledWarning }) => [state, diseaseHaplotypes, uncalledWarning])).toEqual([
      ['uninformative', [], 'withheld'],
      ['uninformative', [], 'not read'],
    ]);
  });

  it('gives the one-sided line of an embryo, and none where no state is shown', () => {
    const [first] = INDICATIONS;
    const reading = { ...first.reading, states: new Map([['E1', 'uninformative' as const]]), oneSides: new Map([['E1', 'Carrier or affected']]) };
    expect(risksOf([{ ...first, reading }])[0]).toMatchObject({ state: 'uninformative', oneSide: 'Carrier or affected' });
    expect(risksOf([{ ...first, reading: { ...reading, withheld: 'withheld' } }])[0].oneSide).toBeNull();
    expect(risksOf([{ ...first, reading }], { blocks: [{ ...BLOCKS, blocks_version: 'v0' }] })[0].oneSide).toBeNull();
  });

  it('is uninformative for a member the analysis does not name or gives no state', () => {
    const [first] = INDICATIONS;
    const reading = { ...first.reading, states: new Map([['E1', null]]) };
    expect(risksOf([{ ...first, reading }])[0].state).toBe('uninformative');
    expect(risksOf([first], { sampleId: 'ADDED' })[0].state).toBe('uninformative');
  });

  it("gives the warning of an embryo's QC, and still marks the disease haplotypes the analysis found", () => {
    const [first] = INDICATIONS;
    const reading = { ...first.reading, states: new Map([['E1', 'uninformative' as const]]), uncalled: new Map([['E1', 'mixed']]) };
    expect(risksOf([{ ...first, reading }])[0]).toMatchObject({
      state: 'uninformative',
      diseaseHaplotypes: [PATERNAL_1],
      uncalledWarning: 'mixed',
    });
  });
});

describe('indicationRiskKindForLane', () => {
  const embryo = { sample_id: 'E1', role: 'embryo', sex: 'female' };
  const segment = { start: 0, end: 1000, hap1: '1', hap2: '0' };

  it("marks the lane with an indication's disease haplotype, on its ROI's chromosome alone", () => {
    const kinds = (chrom: string) =>
      (['hap1', 'hap2'] as const).map((lane) => indicationRiskKindForLane(risksOf(), embryo, segment, lane, chrom));
    expect(kinds('chr1')).toEqual(['dominant', null]);
    expect(kinds('2')).toEqual([null, 'recessive-maternal']);
    expect(kinds('3')).toEqual([null, null]);
  });

  it('marks no lane that holds none of the parents\' homologs, nor the other homolog', () => {
    const grey = { ...segment, hap1_lineage: 'untransmitted', hap2_lineage: 'unknown' };
    expect(indicationRiskKindForLane(risksOf(), embryo, grey, 'hap1', '1')).toBeNull();
    // Its label is the disease haplotype's on chr2, but which parent's homolog it is, is not known.
    expect(indicationRiskKindForLane(risksOf(), embryo, grey, 'hap2', '2')).toBeNull();
    expect(indicationRiskKindForLane(risksOf(), embryo, { ...segment, hap1: '0' }, 'hap1', '1')).toBeNull();
  });
});

const risk = (overrides: Partial<IndicationRisk>): IndicationRisk => ({
  indication: trackIndication(),
  region: { chr: '1', start: 400, end: 600 },
  diseaseHaplotypes: [],
  state: 'uninformative',
  oneSide: null,
  uncalledWarning: null,
  ...overrides,
});

describe('worstIndicationState', () => {
  const states = (...list: HaplotypeRiskState[]) => list.map((state) => risk({ state }));
  const read = trackIndication({ region: { chr: '1', start: 400, end: 600 } });

  it("is the worst of the indications' states, in the backend's order, and none without any", () => {
    expect(worstIndicationState(states('unaffected_non_carrier', 'carrier'), [read])).toBe('carrier');
    expect(worstIndicationState(states('carrier', 'uninformative'), [read])).toBe('uninformative');
    expect(worstIndicationState(states('uninformative', 'affected_or_at_risk'), [read])).toBe('affected_or_at_risk');
    expect(worstIndicationState([], [read])).toBeNull();
  });

  // As combined_call: an indication the family page calls no embryo at (no ROI, or no model the
  // haplotypes trace) counts as uninformative beside those read, never as unaffected; with none
  // read, there is no state.
  it('reads an indication called nowhere as uninformative beside those read', () => {
    const noRoi = trackIndication({ position: 2, region: null });
    const noModel = trackIndication({ position: 3, inheritanceModel: 'mitochondrial' });
    expect(worstIndicationState(states('unaffected_non_carrier'), [read, noRoi])).toBe('uninformative');
    expect(worstIndicationState(states('carrier'), [read, noModel])).toBe('uninformative');
    expect(worstIndicationState(states('affected_or_at_risk'), [read, noRoi])).toBe('affected_or_at_risk');
    expect(worstIndicationState([], [noRoi])).toBeNull();
  });
});

describe('describeIndicationRisks', () => {
  it('names each indication, its ROI and its state, and none assessed without any', () => {
    expect(
      describeIndicationRisks(
        [
          risk({ state: 'carrier' }),
          risk({
            indication: trackIndication({ position: 2, label: 'Disorder B' }),
            region: { chr: 'chrX', start: 1_000, end: 2_000 },
            state: 'affected_or_at_risk',
          }),
        ],
        [
          trackIndication({ region: { chr: '1', start: 400, end: 600 } }),
          trackIndication({ position: 2, label: 'Disorder B', region: { chr: 'chrX', start: 1_000, end: 2_000 } }),
          trackIndication({ position: 3, label: 'Disorder C', region: null }),
        ],
      ),
    ).toBe(
      'risk state at Disorder A (chr1:400–600): carrier; risk state at Disorder B (chrX:1,000–2,000): affected / at risk; ' +
        'Disorder C: not called (no region of interest or inheritance model), read as uninformative',
    );
    expect(describeIndicationRisks([], [trackIndication({ region: null })])).toBe('risk state: not assessed');
    expect(describeIndicationRisks([risk({ oneSide: 'Carrier or affected' })], [])).toBe(
      'risk state at Disorder A (chr1:400–600): uninformative (Carrier or affected)',
    );
  });
});
