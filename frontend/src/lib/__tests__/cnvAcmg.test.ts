import { describe, expect, it } from 'vitest';

import {
  buildInitialCnvSelections,
  classKeyForPoints,
  cnvCriteriaForKind,
  cnvCriterionMap,
  cnvGeneCountMode,
  cnvGeneCountTier,
  cnvGroupRulesBroken,
  cnvKindForType,
  cnvPointsInRange,
  cnvSuggestionOpensTicked,
  CNV_GROUP_RULES,
  computeCnvClassification,
  evaluateCnv,
  formatCnvPoints,
  type CnvKind,
  type CnvOverlappedGene,
  type CnvSelection,
  type CnvVariantInput,
} from '../cnvAcmg';
import type { CnvDosageOut } from '../apiSchema.generated';
import { cnvDosage } from '../../test/variants';

describe('cnvAcmg score', () => {
  it('maps point totals to ClinGen classes', () => {
    expect(classKeyForPoints(0.99)).toBe('cnv_class_5');
    expect(classKeyForPoints(0.9)).toBe('cnv_class_4');
    expect(classKeyForPoints(0)).toBe('cnv_class_3');
    expect(classKeyForPoints(-0.9)).toBe('cnv_class_2');
    expect(classKeyForPoints(-0.99)).toBe('cnv_class_1');
  });

  it('sums only accepted criteria and clamps to range', () => {
    const result = computeCnvClassification('loss', [
      { code: '2A', points: 1.0, accepted: true, pmids: [], autoSuggested: false },
      { code: '2H', points: 5.0, accepted: true, pmids: [], autoSuggested: false }, // clamps to 0.15
      { code: '3B', points: 0.45, accepted: false, pmids: [], autoSuggested: false }, // ignored
    ]);
    expect(result.pointTotal).toBe(1.15);
    expect(result.classKey).toBe('cnv_class_5');
  });

  it('scores a criterion it does not know as nothing, never as NaN, which would read as benign', () => {
    // A selection with a code the criteria do not hold: the rest is scored alone.
    const result = computeCnvClassification('gain', [
      { code: '2A', points: 1.0, accepted: true, pmids: [], autoSuggested: false },
      { code: 'NOT-A-CODE', points: -0.9, accepted: true, pmids: [], autoSuggested: false },
    ]);
    expect(result.pointTotal).toBe(1);
    expect(result.classKey).toBe('cnv_class_5');
  });
});

describe("a CNV criterion's points", () => {
  const def = (kind: CnvKind, code: string) => cnvCriterionMap(kind)[code];

  it('are kept within the range, to two decimals', () => {
    // 2C-1 of a loss takes +0.45 to +1.00.
    expect([0, 0.45, 0.6, 1, 3].map((points) => cnvPointsInRange(def('loss', '2C-1'), points))).toEqual([
      0.45, 0.45, 0.6, 1, 1,
    ]);
    // 5A takes −0.30 to +0.45.
    expect([-5, -0.3, -0.004, 0.123, 0.456].map((points) => cnvPointsInRange(def('loss', '5A'), points))).toEqual([
      -0.3, -0.3, 0, 0.12, 0.45,
    ]);
    // Never −0, and an unreadable number scores nothing.
    expect(Object.is(cnvPointsInRange(def('loss', '5A'), -0.004), 0)).toBe(true);
    expect(cnvPointsInRange(def('loss', '4A'), Number.NaN)).toBe(0);
  });

  it('round as the server rounds them', () => {
    // 0.985 and −0.895 lie a hair below the half in binary: the server reads 0.98 and −0.9
    // (cnv_acmg_points.clamp_points), where Math.round(x * 100) / 100 gives 0.99 and −0.89.
    expect(cnvPointsInRange(def('loss', '2C-1'), 0.985)).toBe(0.98);
    expect(cnvPointsInRange(def('loss', '4I'), -0.895)).toBe(-0.9);
    // An exact half (0.125 and 0.625 are exact in binary) rounds away from zero on both sides.
    expect([0.125, -0.125].map((points) => cnvPointsInRange(def('loss', '5A'), points))).toEqual([0.13, -0.13]);
    expect(cnvPointsInRange(def('loss', '4A'), 0.625)).toBe(0.63);
  });

  it('add up to the total the rows show, whatever was typed', () => {
    const typed: CnvSelection[] = [
      { code: '4A', points: 0.444, accepted: true, pmids: [], autoSuggested: false },
      { code: '5A', points: 0.444, accepted: true, pmids: [], autoSuggested: false },
    ];
    // Two rows of +0.44, not 0.888 read as +0.89.
    expect(computeCnvClassification('loss', typed).pointTotal).toBe(0.88);
    // A shared maximum is read on what the rows show: 0.454 and 0.452 are two rows of +0.45, at
    // the maximum, where their sum as typed (0.906) would read 0.91 and pass it.
    expect(
      cnvGroupRulesBroken('loss', [
        { code: '4A', points: 0.454, accepted: true, pmids: [], autoSuggested: false },
        { code: '4B', points: 0.452, accepted: true, pmids: [], autoSuggested: false },
      ]),
    ).toEqual([]);
  });
});

describe('the rules over several CNV rows', () => {
  const accepted = (...criteria: [string, number][]): CnvSelection[] =>
    criteria.map(([code, points]) => ({ code, points, accepted: true, pmids: [], autoSuggested: false }));
  const unticked = (code: string, points: number): CnvSelection => ({
    code,
    points,
    accepted: false,
    pmids: [],
    autoSuggested: false,
  });
  const broken = (kind: CnvKind, selections: CnvSelection[]) =>
    cnvGroupRulesBroken(kind, selections).map((rule) => `${rule.text}: ${rule.remedy}`);
  const ONE_ANSWER = 'Only one of 1A and 1B applies: leave one ticked';
  const ONE_GENE_TIER = 'Only one of 3A–3C applies: leave one ticked';
  const ONE_SEGREGATION_TIER = 'Only one of 4F–4H applies: leave one ticked';
  const DE_NOVO_MAXIMUM = '4A–4C count at most +0.90 together: lower their points or untick one';

  it('are the rows of which one applies and the de novo maximum, in the tables’ order and in both kinds', () => {
    expect(CNV_GROUP_RULES.map((rule) => rule.text)).toEqual([
      'Only one of 1A and 1B applies',
      'Only one of 3A–3C applies',
      '4A–4C count at most +0.90 together',
      'Only one of 4F–4H applies',
    ]);
    (['loss', 'gain'] as const).forEach((kind) => {
      const criteria = cnvCriterionMap(kind);
      CNV_GROUP_RULES.forEach((rule) => {
        // Every row of a rule is a row of the kind, and the rule's rows are of one section,
        // where the dialog shows it.
        expect(rule.codes.filter((code) => !criteria[code])).toEqual([]);
        expect(new Set(rule.codes.map((code) => criteria[code].section)).size).toBe(1);
      });
    });
  });

  it.each(['loss', 'gain'] as const)('name two accepted rows of which one applies, of a %s', (kind) => {
    // A 3B left ticked beside a 3C scores 1.35, where the tables give 0.90 for the gene count.
    expect(broken(kind, accepted(['3B', 0.45], ['3C', 0.9]))).toEqual([ONE_GENE_TIER]);
    // A tier of no points beside another changes no total, and is still two tiers of one count.
    expect(broken(kind, accepted(['3A', 0], ['3B', 0.45]))).toEqual([ONE_GENE_TIER]);
    expect(broken(kind, accepted(['3A', 0], ['3B', 0.45], ['3C', 0.9]))).toEqual([ONE_GENE_TIER]);
    expect(broken(kind, accepted(['1A', 0], ['1B', -0.6]))).toEqual([ONE_ANSWER]);
    // 4F with 4G scores 0.45, where one segregation count gives at most 0.30.
    expect(broken(kind, accepted(['4F', 0.15], ['4G', 0.3]))).toEqual([ONE_SEGREGATION_TIER]);
    expect(broken(kind, accepted(['4G', 0.3], ['4H', 0.45]))).toEqual([ONE_SEGREGATION_TIER]);
    expect(broken(kind, accepted(['4F', 0.15], ['4H', 0.45]))).toEqual([ONE_SEGREGATION_TIER]);
  });

  it.each(['loss', 'gain'] as const)('allow one accepted row of each group, of a %s', (kind) => {
    expect(broken(kind, accepted(['1A', 0], ['3C', 0.9], ['4H', 0.45], ['2A', 1]))).toEqual([]);
    // An unticked row counts for nothing: the dialog holds every row of the kind.
    expect(
      broken(kind, [
        ...accepted(['1B', -0.6], ['3B', 0.45], ['4G', 0.3]),
        unticked('1A', 0),
        unticked('3A', 0),
        unticked('3C', 0.9),
        unticked('4F', 0.15),
        unticked('4H', 0.45),
      ]),
    ).toEqual([]);
    expect(broken(kind, [])).toEqual([]);
  });

  it('name every rule that is broken, in the tables’ order', () => {
    expect(
      broken('loss', accepted(['4H', 0.45], ['4B', 0.45], ['3C', 0.9], ['1B', -0.6], ['4A', 0.9], ['3A', 0], ['1A', 0], ['4F', 0.15])),
    ).toEqual([ONE_ANSWER, ONE_GENE_TIER, DE_NOVO_MAXIMUM, ONE_SEGREGATION_TIER]);
  });

  it('name the de novo rows whose accepted points pass their maximum', () => {
    expect(broken('loss', accepted(['4A', 0.45], ['4B', 0.45]))).toEqual([]);
    expect(broken('loss', accepted(['4A', 0.45], ['4B', 0.45], ['4C', 0.1]))).toEqual([DE_NOVO_MAXIMUM]);
    expect(broken('gain', accepted(['4A', 0.9], ['4C', 0.15]))).toEqual([DE_NOVO_MAXIMUM]);
    // A row outside the group never counts toward it, and an unticked row counts for nothing.
    expect(broken('loss', accepted(['4A', 0.9], ['4E', 0.3], ['4L', 0.45], ['4H', 0.45]))).toEqual([]);
    expect(broken('loss', [...accepted(['4A', 0.9]), unticked('4B', 0.45)])).toEqual([]);
  });

  it('compare a maximum to two decimals, as a total is', () => {
    // 0.34 + 0.56 is 0.9000000000000001 in binary: the maximum, not past it.
    expect(0.34 + 0.56).toBeGreaterThan(0.9);
    expect(broken('loss', accepted(['4A', 0.34], ['4B', 0.56]))).toEqual([]);
    expect(broken('loss', accepted(['4A', 0.34], ['4B', 0.57]))).toEqual([DE_NOVO_MAXIMUM]);
  });

  it('read each row within its own range first', () => {
    // 4A takes at most 0.90: a larger value sent for it counts as 0.90, the maximum alone.
    expect(broken('loss', accepted(['4A', 5]))).toEqual([]);
    expect(broken('loss', accepted(['4A', 5], ['4C', 0.15]))).toEqual([DE_NOVO_MAXIMUM]);
  });
});

describe('formatCnvPoints', () => {
  it('writes a value signed and to two decimals, so the class thresholds read apart', () => {
    // 0.90 is Likely pathogenic and 0.99 Pathogenic: one decimal ("+0.9") hid the difference.
    expect(classKeyForPoints(0.9)).toBe('cnv_class_4');
    expect(formatCnvPoints(0.9)).toBe('+0.90');
    expect(classKeyForPoints(0.99)).toBe('cnv_class_5');
    expect(formatCnvPoints(0.99)).toBe('+0.99');
    expect(formatCnvPoints(-0.9)).toBe('-0.90');
    expect(formatCnvPoints(-0.99)).toBe('-0.99');
    expect(formatCnvPoints(0.45)).toBe('+0.45');
    expect(formatCnvPoints(-0.6)).toBe('-0.60');
    expect(formatCnvPoints(1.15)).toBe('+1.15');
  });

  it('keeps both decimals on a whole number', () => {
    expect(formatCnvPoints(1)).toBe('+1.00');
    expect(formatCnvPoints(-1)).toBe('-1.00');
  });

  it('writes zero as 0.00 without a sign, also when a sum leaves floating-point noise', () => {
    expect(formatCnvPoints(0)).toBe('0.00');
    expect(formatCnvPoints(-0)).toBe('0.00');
    expect(formatCnvPoints(0.1 + 0.2 - 0.3)).toBe('0.00'); // 5.6e-17
    expect(formatCnvPoints(0.3 - 0.1 - 0.2)).toBe('0.00'); // -2.8e-17, not "-0.00"
  });
});

describe('cnvAcmg evaluate', () => {
  // The genes an SV overlaps on the assembly's transcripts, as the SV page serves them.
  const overExon = (gene: string): CnvOverlappedGene => ({ gene, exons: [2] });
  const inIntron = (gene: string): CnvOverlappedGene => ({ gene, exons: [] });
  // An SV over the exons of `count` genes, named GENE1, GENE2, …
  const overExons = (count: number): CnvOverlappedGene[] =>
    Array.from({ length: count }, (_value, index) => overExon(`GENE${index + 1}`));
  const sv = (input: Partial<CnvVariantInput> & Pick<CnvVariantInput, 'type'>): CnvVariantInput => ({
    geneCount: input.genes ? input.genes.filter(({ exons }) => exons.length > 0).length : 0,
    genes: [],
    dosage: null,
    ...input,
  });
  // A loss that hits a gene with this pLI, and no gene or region ClinGen scores 3.
  const constrained = (gene: string, pli = 0.99): CnvDosageOut => cnvDosage({ constrained_genes: [{ gene, pli }] });
  const codes = (input: CnvVariantInput, kind?: CnvKind) => evaluateCnv(input, kind).map((s) => s.code);
  const suggestion = (input: CnvVariantInput, code: string, kind?: CnvKind) =>
    evaluateCnv(input, kind).find((s) => s.code === code);

  it('infers kind from SV type', () => {
    expect(cnvKindForType('DEL')).toBe('loss');
    expect(cnvKindForType('DUP')).toBe('gain');
  });

  it('reads an SV type without its subtypes, as the server does', () => {
    // A tandem duplication opens on the gain criteria, as any DUP does.
    expect(cnvKindForType('DUP:TANDEM')).toBe('gain');
    expect(cnvKindForType('dup:tandem')).toBe('gain');
    expect(cnvKindForType('INS:ME')).toBe('gain');
    expect(cnvKindForType('DEL:ME')).toBe('loss');
    // A CNV names no direction in its type: by its type alone it reads as a loss. The dialog
    // opens it on the copy change the server reads from its copy numbers.
    expect(cnvKindForType('CNV')).toBe('loss');
    expect(cnvGeneCountMode('DUP:TANDEM')).toBe('all');
    expect(cnvGeneCountMode('DEL:ME')).toBe('all');
    expect(cnvGeneCountMode('CNV')).toBe('all');
    expect(cnvGeneCountMode('INS:ME')).toBe('disrupted');
    // Any other type changes no copy number, as the server reads it: the genes it spans keep theirs.
    expect(cnvGeneCountMode('CPX')).toBe('disrupted');
    expect(cnvGeneCountMode('LOH')).toBe('disrupted');
  });

  it("reads the gene content and the gene count from the assembly's transcripts", () => {
    // A deletion over 15 protein-coding genes, which its caller lists beside 25 non-coding and
    // neighbouring ones: the count is the server's, of the genes an exon of which it hits.
    const deletion = sv({ type: 'DEL', genes: [...overExons(15), inIntron('GENEI')] });
    expect(deletion.geneCount).toBe(15);
    expect(suggestion(deletion, '1A')?.evidence).toBe(
      "Overlaps an exon of GENE1, GENE2, GENE3 and 12 more genes.",
    );
    // 15 genes are 3A, not the 3C (+0.90, Likely pathogenic) a caller's list of 40 would give.
    expect(suggestion(deletion, '3A')?.evidence).toBe(
      "15 protein-coding genes with an exon hit, by the assembly's transcripts.",
    );
    expect(codes(deletion)).toEqual(['1A', '3A']);
  });

  it('suggests no gene content and no gene count where the genes could not be read', () => {
    // An assembly without transcripts: CoGA does not know which protein-coding genes the SV
    // hits, and the caller's list never stands in.
    const unread = { type: 'DEL', geneCount: null, genes: [], dosage: cnvDosage({ genes: null }) } satisfies CnvVariantInput;
    expect(codes(unread)).toEqual([]);
    // A breakend read at one of its ends only: the genes read there are not all it can hit.
    expect(codes({ type: 'BND', geneCount: null, genes: [], dosage: null })).toEqual([]);
    expect(codes({ type: 'BND', geneCount: null, genes: [overExon('GENE1')], dosage: null })).toEqual([]);
  });

  it('suggests 1B only for an SV that overlaps no gene, and says what it does not read', () => {
    const intergenic = sv({ type: 'DEL', genes: [] });
    expect(suggestion(intergenic, '1B')).toEqual({
      code: '1B',
      points: -0.6,
      evidence: "Overlaps no protein-coding gene, by the assembly's transcripts.",
      asks:
        '1B also asks for no other known functionally important element, such as a regulatory ' +
        'region or a non-coding gene: CoGA reads none of those.',
    });
    // The count still applies, and says the same number: 0 genes are 3A.
    expect(codes(intergenic)).toEqual(['1B', '3A']);

    // An SV wholly inside an intron is over no coding element, but within a gene: 1A is marked with
    // that question and not ticked, the -0.60 of 1B is not suggested, and the count is 0.
    const intronic = sv({ type: 'DEL', genes: [inIntron('GENEI')] });
    expect(codes(intronic)).toEqual(['1A', '3A']);
    expect(suggestion(intronic, '1A')).toEqual({
      code: '1A',
      points: 0,
      evidence: 'Lies in an intron of GENEI, over no exon.',
      asks:
        '1A asks for a protein-coding or another known functionally important element: check whether ' +
        'the event affects the gene. If it holds none, 1B applies.',
    });
    expect(evaluateCnv(intronic).filter(cnvSuggestionOpensTicked).map((s) => s.code)).toEqual(['3A']);
    expect(suggestion(intronic, '3A')?.evidence).toBe(
      "0 protein-coding genes with an exon hit, by the assembly's transcripts.",
    );
  });

  it('counts for an event that changes no copy number what its breakpoints disrupt', () => {
    // Their span changes no copy number, so the tier is 3A whatever they span; the note says why.
    // A type of no direction the server reads no copy change of (CPX) counts the same way: the tier
    // the dialog suggests is the one the evidence snapshot freezes.
    ['INV', 'BND', 'INS', 'CPX'].forEach((type) => {
      const spanning = sv({ type, genes: overExons(40) });
      expect(suggestion(spanning, '3A')).toEqual({
        code: '3A',
        points: 0,
        evidence:
          "40 protein-coding genes with an exon hit, by the assembly's transcripts. Only the genes a " +
          'breakpoint disrupts count for an event that changes no copy number.',
        asks: null,
      });
      expect(codes(spanning)).toEqual(['1A', '3A']);
    });
    // A breakend in an intron lies within the gene, as a deletion inside it does.
    expect(codes(sv({ type: 'BND', genes: [inIntron('GENEI')] }))).toEqual(['1A', '3A']);
  });

  it('tiers section-3 gene counts per ClinGen thresholds', () => {
    const tiers = (kind: CnvKind, counts: number[]) => counts.map((count) => cnvGeneCountTier(kind, count));
    expect(tiers('loss', [0, 24, 25, 34, 35, 200])).toEqual(['3A', '3A', '3B', '3B', '3C', '3C']);
    // Gains use the higher thresholds.
    expect(tiers('gain', [0, 34, 35, 49, 50, 200])).toEqual(['3A', '3A', '3B', '3B', '3C', '3C']);
    expect(codes(sv({ type: 'DEL', genes: overExons(30) }))).toEqual(['1A', '3B']);
    expect(codes(sv({ type: 'DUP', genes: overExons(30) }))).toEqual(['1A', '3A']);
    expect(codes(sv({ type: 'DUP', genes: overExons(60) }))).toEqual(['1A', '3C']);
  });

  it("scores every suggestion at the catalogue's points for it", () => {
    const inputs: CnvVariantInput[] = [
      sv({ type: 'DEL', genes: overExons(30), dosage: constrained('GENE1'), inheritance: 'de_novo' }),
      sv({ type: 'DUP', genes: overExons(60) }),
      sv({ type: 'CNV', genes: [] }),
    ];
    (['loss', 'gain'] as const).forEach((kind) => {
      inputs.forEach((input) => {
        evaluateCnv(input, kind).forEach((suggestion) => {
          expect(suggestion.points).toBe(cnvCriterionMap(kind)[suggestion.code].defaultPoints);
        });
      });
    });
    // 1B is the table's -0.60, a 30-gene loss the 3B's +0.45, a 60-gene gain the 3C's +0.90.
    expect(suggestion(inputs[2], '1B', 'loss')?.points).toBe(-0.6);
    expect(suggestion(inputs[0], '3B', 'loss')?.points).toBe(0.45);
    expect(suggestion(inputs[1], '3C', 'gain')?.points).toBe(0.9);
  });

  it('marks 2H for a constrained-gene loss without ticking it: the pLI is one predictor of two', () => {
    const suggestions = evaluateCnv(sv({ type: 'DEL', genes: [overExon('TCF4')], dosage: constrained('TCF4') }));
    // What CoGA read is the note; what 2H asks beyond it is told apart, and is not the note.
    expect(suggestions.find((s) => s.code === '2H')).toEqual({
      code: '2H',
      points: 0.15,
      evidence: 'Hits an exon of TCF4 (pLI 0.990).',
      asks: 'The pLI is one haploinsufficiency predictor: 2H asks for two or more.',
    });
    expect(suggestions.find((s) => s.code === '1A')).toEqual({
      code: '1A',
      points: 0,
      evidence: 'Overlaps an exon of TCF4.',
      asks: null,
    });
    // The server names the constrained genes (`constrained_genes`): without one, nothing is marked.
    expect(codes(sv({ type: 'DEL', genes: [overExon('TCF4')], dosage: cnvDosage() }))).not.toContain('2H');
    // Every one is named, as any of them can be the haploinsufficient one.
    const two = cnvDosage({ constrained_genes: [{ gene: 'A', pli: 0.9 }, { gene: 'B', pli: 1 }] });
    expect(suggestion(sv({ type: 'DEL', dosage: two }), '2H')?.evidence).toBe(
      'Hits an exon of A (pLI 0.900), B (pLI 1.000).',
    );
  });

  it('ticks no row that carries points: a new classification opens at 0.00', () => {
    // The owner's decision: CoGA marks, the analyst scores. 1A and 3A carry no points and ask
    // nothing, so they open ticked; 3B (+0.45), 1B (-0.60), 2H (+0.15) and 5A are marked only.
    const deletion = sv({ type: 'DEL', genes: overExons(30), dosage: constrained('GENE1'), inheritance: 'de_novo' });
    const suggestions = evaluateCnv(deletion);
    // In the catalogue's order, section by section.
    expect(suggestions.map((s) => [s.code, cnvSuggestionOpensTicked(s)])).toEqual([
      ['1A', true],
      ['2H', false],
      ['3B', false],
      ['5A', false],
    ]);
    const opened = buildInitialCnvSelections('loss', suggestions);
    expect(opened.filter((selection) => selection.accepted).map((selection) => selection.code)).toEqual(['1A']);
    expect(computeCnvClassification('loss', opened).pointTotal).toBe(0);

    const intergenic = evaluateCnv(sv({ type: 'DEL', genes: [] }));
    expect(intergenic.map((s) => [s.code, cnvSuggestionOpensTicked(s)])).toEqual([
      ['1B', false],
      ['3A', true],
    ]);
    expect(computeCnvClassification('loss', buildInitialCnvSelections('loss', intergenic)).pointTotal).toBe(0);
  });

  it('suggests for the kind it is asked for, not the kind of the type', () => {
    // A 30-gene deletion in a constrained gene. As a loss, 25–34 genes are 3B and the pLI
    // suggests 2H; as a gain, 30 genes are 3A and 2H is not suggested (a gain's 2H is an HI
    // gene inside the gain). Seeded from the loss's suggestions, the gain would show 3B as an
    // accepted +0.45 and 2H with the constrained-gene note.
    const deletion = sv({ type: 'DEL', genes: overExons(30), dosage: constrained('GENE1') });
    const asLoss = evaluateCnv(deletion, 'loss');
    expect(asLoss.find((s) => s.code.startsWith('3'))).toMatchObject({ code: '3B', points: 0.45 });
    expect(asLoss.map((s) => s.code)).toContain('2H');
    const asGain = evaluateCnv(deletion, 'gain');
    expect(asGain.find((s) => s.code.startsWith('3'))).toMatchObject({ code: '3A', points: 0 });
    expect(asGain.map((s) => s.code)).not.toContain('2H');
    // Asked for no kind, it suggests for the kind of the type.
    expect(evaluateCnv(deletion)).toEqual(asLoss);

    // The other way: a 40-gene duplication is 3B as a gain, and 3C as a loss. Its dosage was read for
    // a gain, so as a loss it suggests nothing in section 2.
    const duplication = sv({ type: 'DUP', genes: overExons(40), dosage: cnvDosage({ change: 'gain' }) });
    expect(evaluateCnv(duplication).find((s) => s.code.startsWith('3'))?.code).toBe('3B');
    const dupAsLoss = evaluateCnv(duplication, 'loss');
    expect(dupAsLoss.find((s) => s.code.startsWith('3'))).toMatchObject({ code: '3C', points: 0.9 });
    expect(dupAsLoss.map((s) => s.code)).toEqual(['1A', '3C']);
  });

  it("suggests only the kind's own criteria, each within its range, so the server keeps them", () => {
    // The server keeps a point value within its criterion's range (cnv_acmg_points.clamp_points):
    // a suggestion outside it would be shown and sent at one value and scored at another.
    const inputs: CnvVariantInput[] = [
      sv({ type: 'DEL', genes: overExons(30), dosage: constrained('GENE1'), inheritance: 'de_novo' }),
      sv({ type: 'DUP:TANDEM', genes: overExons(60), dosage: cnvDosage({ change: 'gain' }), inheritance: 'maternal' }),
      sv({ type: 'CNV', genes: [] }),
      sv({ type: 'INV', genes: overExons(12) }),
      sv({ type: 'INS:ME', genes: overExons(3) }),
      { type: 'DEL', geneCount: null, genes: [], dosage: cnvDosage({ genes: null }) },
    ];
    const kinds: CnvKind[] = ['loss', 'gain'];
    const outside = kinds.flatMap((kind) =>
      inputs.flatMap((input) =>
        evaluateCnv(input, kind)
          .filter((suggestion) => {
            const def = cnvCriterionMap(kind)[suggestion.code];
            return !def || suggestion.points < def.minPoints || suggestion.points > def.maxPoints;
          })
          .map((suggestion) => `${input.type} as ${kind}: ${suggestion.code} ${suggestion.points}`),
      ),
    );
    expect(outside).toEqual([]);
  });

  it("reads section 5 from the inheritance the parents' calls give the SV", () => {
    const section5 = (inheritance: string | null) =>
      evaluateCnv(sv({ type: 'DEL', genes: [overExon('GENEX')], inheritance })).filter((s) => s.code.startsWith('5'));

    // A de novo SV is the table's 5A, scored as the row of 4A to 4D that fits: its points depend
    // on the phenotype and on whether parentage is confirmed, so the row is marked at 0, unticked.
    expect(section5('de_novo')).toEqual([
      {
        code: '5A',
        points: 0,
        evidence: "De novo by the parents' calls.",
        asks: 'Score as the row of 4A to 4D that fits the phenotype, confirmed or assumed.',
      },
    ]);
    // An inherited SV's row (5B, 5C, 5D) depends on the carrier parent's phenotype and the
    // patient's, which the SV does not tell: nothing is suggested, 5F ("unavailable") least of all.
    expect(section5('maternal')).toEqual([]);
    expect(section5('paternal')).toEqual([]);
    expect(section5('inherited_both')).toEqual([]);
    expect(section5(null)).toEqual([]);
  });

  it('builds a full selection list with saved precedence', () => {
    const suggestions = evaluateCnv(sv({ type: 'DEL', genes: [overExon('TCF4')], dosage: constrained('TCF4') }));
    const selections = buildInitialCnvSelections('loss', suggestions, [
      { code: '2A', points: 1.0, accepted: true, pmids: [] },
    ]);
    const twoA = selections.find((s) => s.code === '2A');
    expect(twoA?.accepted).toBe(true);
    expect(twoA?.points).toBe(1.0);
    // 2H came from the evaluator: marked and noted, at its points, but not ticked.
    expect(selections.find((s) => s.code === '2H')).toEqual({
      code: '2H',
      points: 0.15,
      accepted: false,
      evidence: 'Hits an exon of TCF4 (pLI 0.990).',
      pmids: [],
      autoSuggested: true,
    });
    // So it scores nothing until the evaluator ticks it.
    expect(computeCnvClassification('loss', selections).pointTotal).toBe(1);
  });

  it('marks a saved classification by what CoGA suggests now, and ticks nothing of its own', () => {
    // The reference data moved under a saved classification: it is re-saved with the evidence of
    // today, so the row CoGA suggests now is marked and noted, and the row it no longer suggests is
    // not, while what the evaluator decided stays as it was saved.
    const saved = [
      { code: '2H', points: 0.15, accepted: false, evidence: null, pmids: [] },
      { code: '2A', points: 1.0, accepted: true, evidence: 'Covers the whole region R.', pmids: [] },
    ];
    const byCode = Object.fromEntries(
      buildInitialCnvSelections('loss', [{ code: '2H', points: 0.15, evidence: 'Hits an exon of TCF4 (pLI 0.990).', asks: 'Two predictors?' }], saved)
        .map((selection) => [selection.code, selection]),
    );
    expect(byCode['2H']).toEqual({
      code: '2H',
      points: 0.15,
      accepted: false,
      evidence: 'Hits an exon of TCF4 (pLI 0.990).',
      pmids: [],
      autoSuggested: true,
    });
    expect(byCode['2A']).toEqual({
      code: '2A',
      points: 1,
      accepted: true,
      evidence: 'Covers the whole region R.',
      pmids: [],
      autoSuggested: false,
    });
  });

  it('opens a suggestion that carries points marked and unticked, and a criterion without one unticked at its default', () => {
    const selections = buildInitialCnvSelections('loss', [
      { code: '3B', points: 0.45, evidence: '30 genes.', asks: null },
      { code: '3A', points: 0, evidence: '12 genes.', asks: null },
      { code: '5A', points: 0, evidence: 'De novo.', asks: 'Score as the row that fits.' },
    ]);
    const byCode = Object.fromEntries(selections.map((selection) => [selection.code, selection]));
    expect(byCode['3B']).toEqual({ code: '3B', points: 0.45, accepted: false, evidence: '30 genes.', pmids: [], autoSuggested: true });
    expect(byCode['3A']).toEqual({ code: '3A', points: 0, accepted: true, evidence: '12 genes.', pmids: [], autoSuggested: true });
    expect(byCode['5A']).toEqual({ code: '5A', points: 0, accepted: false, evidence: 'De novo.', pmids: [], autoSuggested: true });
    expect(byCode['4I']).toEqual({ code: '4I', points: -0.45, accepted: false, evidence: undefined, pmids: [], autoSuggested: false });
    expect(selections.map((selection) => selection.code)).toEqual(cnvCriteriaForKind('loss').map((def) => def.code));
  });
});
