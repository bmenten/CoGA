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
  CNV_GROUP_RULES,
  computeCnvClassification,
  evaluateCnv,
  formatCnvPoints,
  type CnvKind,
  type CnvSelection,
  type CnvVariantInput,
} from '../cnvAcmg';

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
    expect(cnvGeneCountMode('INS:ME')).toBe('disrupted');
  });

  it('suggests the gain criteria for a tandem duplication in a constrained gene', () => {
    const suggestions = evaluateCnv({ type: 'DUP:TANDEM', gene: 'TCF4', genePli: 0.99, geneCount: 40 });
    // 2H is a loss criterion (haploinsufficiency predictors), and 40 genes is 3B for a gain
    // (35–49), where it is 3C for a loss.
    expect(suggestions.some((s) => s.code === '2H')).toBe(false);
    expect(suggestions.find((s) => s.code.startsWith('3'))?.code).toBe('3B');
  });

  it('suggests 1B only when geneCount is explicitly 0 and abstains when geneCount is null', () => {
    const confirmedIntergenic = evaluateCnv({ type: 'DEL', gene: null, geneCount: 0 });
    expect(confirmedIntergenic.some((s) => s.code === '1B')).toBe(true);

    const unknownGeneCount = evaluateCnv({ type: 'DEL', gene: null, geneCount: null });
    expect(unknownGeneCount.some((s) => s.code === '1B')).toBe(false);
    expect(unknownGeneCount.some((s) => s.code === '1A')).toBe(false);
  });

  it('counts all genes for deletions but only disrupted genes for inv/bnd/ins', () => {
    expect(cnvGeneCountMode('DEL')).toBe('all');
    expect(cnvGeneCountMode('DUP')).toBe('all');
    expect(cnvGeneCountMode('INV')).toBe('disrupted');
    expect(cnvGeneCountMode('BND')).toBe('disrupted');
    expect(cnvGeneCountMode('INS')).toBe('disrupted');
  });

  it('tiers section-3 gene counts per ClinGen thresholds', () => {
    const tiers = (kind: CnvKind, counts: number[]) => counts.map((count) => cnvGeneCountTier(kind, count));
    expect(tiers('loss', [0, 24, 25, 34, 35, 200])).toEqual(['3A', '3A', '3B', '3B', '3C', '3C']);
    // Gains use the higher thresholds.
    expect(tiers('gain', [0, 34, 35, 49, 50, 200])).toEqual(['3A', '3A', '3B', '3B', '3C', '3C']);
  });

  it("scores every suggestion at the catalogue's points for it", () => {
    const inputs: CnvVariantInput[] = [
      { type: 'DEL', gene: 'GENEX', genePli: 0.99, geneCount: 30, inheritance: 'de_novo' },
      { type: 'DUP', gene: 'GENEX', geneCount: 60 },
      { type: 'CNV', gene: null, geneCount: 0 },
    ];
    (['loss', 'gain'] as const).forEach((kind) => {
      inputs.forEach((input) => {
        evaluateCnv(input, kind).forEach((suggestion) => {
          expect(suggestion.points).toBe(cnvCriterionMap(kind)[suggestion.code].defaultPoints);
        });
      });
    });
    // 1B is the table's -0.60, a 30-gene loss the 3B's +0.45, a 60-gene gain the 3C's +0.90.
    expect(evaluateCnv(inputs[2], 'loss')).toEqual([
      { code: '1B', points: -0.6, evidence: 'No protein-coding gene overlap detected.', asks: null },
    ]);
    expect(evaluateCnv(inputs[0], 'loss').find((s) => s.code === '3B')?.points).toBe(0.45);
    expect(evaluateCnv(inputs[1], 'gain').find((s) => s.code === '3C')?.points).toBe(0.9);
  });

  it('auto-scores section 3 from gene content for a multi-gene deletion', () => {
    const suggestions = evaluateCnv({ type: 'DEL', gene: 'GENE1', geneCount: 40 });
    const tier = suggestions.find((s) => s.code.startsWith('3'));
    expect(tier?.code).toBe('3C');
    expect(tier?.points).toBe(0.9);
  });

  it('does not auto-score section 3 above 3A for inversions', () => {
    const suggestions = evaluateCnv({ type: 'INV', gene: 'GENE1', geneCount: 40 });
    const tier = suggestions.find((s) => s.code.startsWith('3'));
    // The note states the rule that makes 3A stand beside 40 overlapped genes. It tells the
    // evaluator nothing to do: it is saved and signed as the criterion's evidence.
    expect(tier).toEqual({
      code: '3A',
      points: 0,
      evidence:
        '40 overlapped protein-coding genes. Only the genes a breakpoint disrupts count for an inversion, translocation or insertion.',
      asks: null,
    });
    ['BND', 'INS'].forEach((type) => {
      const breakpointTier = evaluateCnv({ type, gene: 'GENE1', geneCount: 40 }).find((s) => s.code.startsWith('3'));
      expect(breakpointTier).toMatchObject({ code: '3A', asks: null });
      expect(breakpointTier?.evidence).not.toMatch(/^Count|\. Count/);
    });
  });

  it('marks 2H for a constrained-gene loss without ticking it: the pLI is one predictor of two', () => {
    const suggestions = evaluateCnv({ type: 'DEL', gene: 'TCF4', genePli: 0.99 });
    // What CoGA read is the note; what 2H asks beyond it is told apart, and is not the note.
    expect(suggestions.find((s) => s.code === '2H')).toEqual({
      code: '2H',
      points: 0.15,
      evidence: 'Constrained gene (pLI 0.990).',
      asks: 'The pLI is one haploinsufficiency predictor: 2H asks for two or more.',
    });
    // What CoGA reads is all 1A asks.
    expect(suggestions.find((s) => s.code === '1A')).toEqual({
      code: '1A',
      points: 0,
      evidence: 'Overlaps TCF4.',
      asks: null,
    });
    // Below a pLI of 0.9, and without one, nothing is marked.
    expect(evaluateCnv({ type: 'DEL', gene: 'TCF4', genePli: 0.89 }).some((s) => s.code === '2H')).toBe(false);
    expect(evaluateCnv({ type: 'DEL', gene: 'TCF4' }).some((s) => s.code === '2H')).toBe(false);
  });

  it('ticks only what the gene content and the gene count tell', () => {
    const suggestions = evaluateCnv({ type: 'DEL', gene: 'GENEX', genePli: 0.99, geneCount: 30, inheritance: 'de_novo' });
    // Ticked: the suggestion asks nothing more of the evaluator.
    expect(suggestions.map((s) => [s.code, s.asks === null])).toEqual([
      ['1A', true],
      ['3B', true],
      ['2H', false],
      ['5A', false],
    ]);
    const opened = buildInitialCnvSelections('loss', suggestions);
    expect(opened.filter((selection) => selection.accepted).map((selection) => selection.code)).toEqual(['1A', '3B']);
  });

  it('suggests for the kind it is asked for, not the kind of the type', () => {
    // A 30-gene deletion in a constrained gene. As a loss, 25–34 genes are 3B and the pLI
    // suggests 2H; as a gain, 30 genes are 3A and 2H is not suggested (a gain's 2H is an HI
    // gene inside the gain). Seeded from the loss's suggestions, the gain would show 3B as an
    // accepted +0.45 and 2H with the constrained-gene note.
    const deletion: CnvVariantInput = { type: 'DEL', gene: 'GENEX', genePli: 0.99, geneCount: 30 };
    const asLoss = evaluateCnv(deletion, 'loss');
    expect(asLoss.find((s) => s.code.startsWith('3'))).toMatchObject({ code: '3B', points: 0.45 });
    expect(asLoss.map((s) => s.code)).toContain('2H');
    const asGain = evaluateCnv(deletion, 'gain');
    expect(asGain.find((s) => s.code.startsWith('3'))).toMatchObject({ code: '3A', points: 0 });
    expect(asGain.map((s) => s.code)).not.toContain('2H');
    // Asked for no kind, it suggests for the kind of the type.
    expect(evaluateCnv(deletion)).toEqual(asLoss);

    // The other way: a 40-gene duplication is 3B as a gain, and 3C with 2H as a loss.
    const duplication: CnvVariantInput = { type: 'DUP', gene: 'GENEX', genePli: 0.99, geneCount: 40 };
    expect(evaluateCnv(duplication).find((s) => s.code.startsWith('3'))?.code).toBe('3B');
    const dupAsLoss = evaluateCnv(duplication, 'loss');
    expect(dupAsLoss.find((s) => s.code.startsWith('3'))).toMatchObject({ code: '3C', points: 0.9 });
    expect(dupAsLoss.map((s) => s.code)).toContain('2H');
  });

  it("suggests only the kind's own criteria, each within its range, so the server keeps them", () => {
    // The server keeps a point value within its criterion's range (cnv_acmg_points.clamp_points):
    // a suggestion outside it would be shown and sent at one value and scored at another.
    const inputs: CnvVariantInput[] = [
      { type: 'DEL', gene: 'GENEX', genePli: 0.99, geneCount: 30, inheritance: 'de_novo' },
      { type: 'DUP:TANDEM', gene: 'GENEX', genePli: 0.95, geneCount: 60, inheritance: 'maternal' },
      { type: 'CNV', gene: null, geneCount: 0 },
      { type: 'INV', gene: 'GENEX', genePli: 0.99, geneCount: 12 },
      { type: 'INS:ME', gene: 'GENEX', geneCount: 3 },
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
      evaluateCnv({ type: 'DEL', gene: 'GENEX', inheritance }).filter((s) => s.code.startsWith('5'));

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
    const suggestions = evaluateCnv({ type: 'DEL', gene: 'TCF4', genePli: 0.99 });
    const selections = buildInitialCnvSelections('loss', suggestions, [
      { code: '2A', points: 1.0, accepted: true, pmids: [], auto_suggested: false },
    ]);
    const twoA = selections.find((s) => s.code === '2A');
    expect(twoA?.accepted).toBe(true);
    expect(twoA?.points).toBe(1.0);
    // 2H came from the evaluator: marked and noted, at its points, but not ticked.
    expect(selections.find((s) => s.code === '2H')).toEqual({
      code: '2H',
      points: 0.15,
      accepted: false,
      evidence: 'Constrained gene (pLI 0.990).',
      pmids: [],
      autoSuggested: true,
    });
    // So it scores nothing until the evaluator ticks it.
    expect(computeCnvClassification('loss', selections).pointTotal).toBe(1);
  });

  it('opens a suggestion ticked unless it asks more of the evaluator, and a criterion without one unticked at its default', () => {
    const selections = buildInitialCnvSelections('loss', [
      { code: '3B', points: 0.45, evidence: '30 genes.', asks: null },
      { code: '5A', points: 0, evidence: 'De novo.', asks: 'Score as the row that fits.' },
    ]);
    const byCode = Object.fromEntries(selections.map((selection) => [selection.code, selection]));
    expect(byCode['3B']).toEqual({ code: '3B', points: 0.45, accepted: true, evidence: '30 genes.', pmids: [], autoSuggested: true });
    expect(byCode['5A']).toEqual({ code: '5A', points: 0, accepted: false, evidence: 'De novo.', pmids: [], autoSuggested: true });
    expect(byCode['4I']).toEqual({ code: '4I', points: -0.45, accepted: false, evidence: undefined, pmids: [], autoSuggested: false });
    expect(selections.map((selection) => selection.code)).toEqual(cnvCriteriaForKind('loss').map((def) => def.code));
  });
});
