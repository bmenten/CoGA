// Section 2 of the CNV criteria from ClinGen's dosage curation (REQ-CLASS-006, risk H3): which row each
// fact the server read suggests, and what its note and its question say. Synthetic regions and genes.

import { describe, expect, it } from 'vitest';

import { cnvDosage, cnvDosageRegion } from '../../test/variants';
import type { CnvDosageGeneOut, CnvDosageOut } from '../apiSchema.generated';
import { cnvGenesWithoutRow, cnvSuggestionOpensTicked, evaluateCnv, type CnvKind } from '../cnvAcmg';

const CHECK = 'Check the call and its breakpoints before you tick it.';

const suggest = (fields: Partial<CnvDosageOut>, kind: CnvKind = fields.change ?? 'loss') =>
  evaluateCnv({ geneCount: null, genes: [], dosage: cnvDosage(fields) }, kind);
const codes = (fields: Partial<CnvDosageOut>, kind?: CnvKind) => suggest(fields, kind).map(({ code }) => code);

const gene = (
  part: CnvDosageGeneOut['part'],
  established: CnvDosageGeneOut['established'] = ['loss'],
  exons: number[] = part === 'intron' ? [] : [2, 3],
): CnvDosageGeneOut => ({ gene: 'GENEA', established, part, exons, exon_count: 9 });

describe('section 2 from ClinGen’s dosage curation', () => {
  it('suggests 2A for a region covered whole and 2B for one covered in part, each with its share', () => {
    const regions = [
      cnvDosageRegion('WHOLE'),
      cnvDosageRegion('NEARLY', { covered: 0.934 }),
      cnvDosageRegion('PART', { covered: 0.4, complete: false }),
    ];
    expect(suggest({ regions })).toEqual([
      {
        code: '2A',
        points: 1,
        evidence:
          'Covers the whole region WHOLE (chr22:1001-2000, ClinGen HI 3). Covers 93 % of the region NEARLY ' +
          '(chr22:1001-2000, ClinGen HI 3), which CoGA counts as the whole region.',
        asks: CHECK,
      },
      {
        code: '2B',
        points: 0,
        evidence: 'Covers 40 % of the region PART (chr22:1001-2000, ClinGen HI 3).',
        asks: `If the causative gene or critical region is inside, score 2A. ${CHECK}`,
      },
    ]);
    // A gain reads the triplosensitivity score.
    expect(suggest({ change: 'gain', regions: [cnvDosageRegion('WHOLE')] })).toMatchObject([
      { code: '2A', evidence: 'Covers the whole region WHOLE (chr22:1001-2000, ClinGen TS 3).' },
    ]);
  });

  it('asks whether the critical region is inside where 2A rests on a region not covered whole', () => {
    expect(suggest({ regions: [cnvDosageRegion('NEARLY', { covered: 0.934 })] })).toEqual([
      {
        code: '2A',
        points: 1,
        evidence:
          'Covers 93 % of the region NEARLY (chr22:1001-2000, ClinGen HI 3), which CoGA counts as the whole region.',
        asks: `Part of the region is not covered: is the causative gene or critical region inside? ${CHECK}`,
      },
    ]);
    // A whole gene carries the row on its own, so the question is not the evaluator's to answer.
    const alsoWhole = { regions: [cnvDosageRegion('NEARLY', { covered: 0.934 })], genes: [gene('whole')] };
    expect(suggest(alsoWhole)).toMatchObject([{ code: '2A', asks: CHECK }]);
  });

  it('suggests nothing from a region without score 3 for the change', () => {
    const regions = [
      cnvDosageRegion('RECURRENT', { score: null }),
      cnvDosageRegion('DISPUTED', { score: null, disputed: true }),
      cnvDosageRegion('LOW', { score: 2 }),
    ];
    expect(codes({ regions })).toEqual([]);
  });

  it.each([
    ['whole', '2A', 1, CHECK, 'Contains GENEA (ClinGen HI 3, exons 2–3 of 9).'],
    ['five_prime', '2C-1', 0.9, `Only the 5' UTR? Then 2C-2. ${CHECK}`, "Covers the 5' end of GENEA (ClinGen HI 3, exons 2–3 of 9)."],
    [
      'three_prime',
      '2D-4',
      0.9,
      `CoGA does not work out whether nonsense-mediated decay is expected. ${CHECK}`,
      "Covers the 3' end of GENEA (ClinGen HI 3, exons 2–3 of 9).",
    ],
    [
      'last_exon',
      '2D-3',
      0.3,
      `Pathogenic variants reported in this exon? Then 2D-2. Only the 3' UTR? Then 2D-1. ${CHECK}`,
      "Covers the 3' end of GENEA (ClinGen HI 3, exons 2–3 of 9), its last exon alone.",
    ],
    ['inside', '2E', 0, `Set the points by the PVS1 strength. ${CHECK}`, 'Both ends lie inside GENEA (ClinGen HI 3, exons 2–3 of 9).'],
  ] as const)('a loss of %s of an HI 3 gene suggests %s', (part, code, points, asks, evidence) => {
    expect(suggest({ genes: [gene(part)] })).toEqual([{ code, points, evidence, asks }]);
  });

  it.each([
    ['whole', '2H', CHECK],
    ['five_prime', '2J', `Phenotype highly specific for loss of this gene? Then 2K. ${CHECK}`],
    ['three_prime', '2J', `Phenotype highly specific for loss of this gene? Then 2K. ${CHECK}`],
    ['last_exon', '2J', `Phenotype highly specific for loss of this gene? Then 2K. ${CHECK}`],
    ['inside', '2I', `Set the points by the PVS1 strength. ${CHECK}`],
    ['intron', '2I', `Set the points by the PVS1 strength. ${CHECK}`],
  ] as const)('a gain over %s of an HI 3 gene suggests %s, at no points', (part, code, asks) => {
    expect(suggest({ change: 'gain', genes: [gene(part)] })).toMatchObject([{ code, points: 0, asks }]);
  });

  it('suggests 2A of a gain only for a whole gene scored 3 for triplosensitivity', () => {
    expect(codes({ change: 'gain', genes: [gene('whole', ['gain'])] })).toEqual(['2A']);
    // A gene scored for both: contained whole it is 2A by the one score and 2H by the other.
    expect(codes({ change: 'gain', genes: [gene('whole', ['loss', 'gain'])] })).toEqual(['2A', '2H']);
    const cut = cnvDosage({ change: 'gain', genes: [gene('five_prime', ['gain'])] });
    expect(codes(cut)).toEqual([]);
    expect(cnvGenesWithoutRow(cut)).toEqual(["Covers the 5' end of GENEA (ClinGen TS 3, exons 2–3 of 9)"]);
  });

  it('suggests no row for a loss in an intron of an HI 3 gene, and names the gene', () => {
    const intronic = cnvDosage({ genes: [gene('intron')] });
    expect(codes(intronic)).toEqual([]);
    expect(cnvGenesWithoutRow(intronic)).toEqual(['Both ends lie in one intron of GENEA (ClinGen HI 3, no exon)']);
  });

  it('marks a row once where a region and a gene support it, and names both', () => {
    const [both, ...rest] = suggest({ regions: [cnvDosageRegion('WHOLE')], genes: [gene('whole')] });
    expect(rest).toEqual([]);
    expect(both).toMatchObject({
      code: '2A',
      evidence:
        'Covers the whole region WHOLE (chr22:1001-2000, ClinGen HI 3). Contains GENEA (ClinGen HI 3, exons 2–3 of 9).',
    });
  });

  it('suggests a benign row for an SV wholly inside a region ClinGen scores 40, where nothing withholds it', () => {
    const regions = [cnvDosageRegion('QUIET', { score: 40, covered: 0.1, complete: false })];
    const benign = (cutsGene: boolean) => ({ regions, cuts_gene: cutsGene, withheld: [] });
    expect(suggest({ benign: benign(true) })).toEqual([
      {
        code: '2F',
        points: -1,
        evidence:
          'Lies wholly inside QUIET (chr22:1001-2000, ClinGen HI 40): dosage sensitivity unlikely. An end lies in a protein-coding gene.',
        asks: `${CHECK} The loss can still uncover a recessive variant on the other copy.`,
      },
    ]);
    expect(suggest({ change: 'gain', benign: benign(false) })).toMatchObject([{ code: '2D', points: -1, asks: CHECK }]);
    expect(suggest({ change: 'gain', benign: benign(true) })).toMatchObject([{ code: '2E', points: 0, asks: CHECK }]);
    // Any reason of the server withholds it.
    expect(codes({ benign: { ...benign(false), withheld: ['sex_chromosome'] } })).toEqual([]);
  });

  it('ticks no row of section 2, whatever its points', () => {
    const everything = suggest({
      regions: [cnvDosageRegion('WHOLE'), cnvDosageRegion('PART', { complete: false, covered: 0.2 })],
      genes: (['five_prime', 'three_prime', 'last_exon', 'inside'] as const).map((part) => gene(part)),
      benign: { regions: [cnvDosageRegion('QUIET', { score: 40 })], cuts_gene: false, withheld: [] },
    });
    expect(everything.map(({ code }) => code)).toEqual(['2A', '2B', '2C-1', '2D-3', '2D-4', '2E', '2F']);
    expect(everything.filter(cnvSuggestionOpensTicked)).toEqual([]);
  });

  it('suggests section 2 for the SV’s own change alone', () => {
    expect(codes({ change: 'loss', regions: [cnvDosageRegion('WHOLE')] }, 'gain')).toEqual([]);
    expect(evaluateCnv({ geneCount: null, genes: [], dosage: null }, 'loss')).toEqual([]);
  });
});
