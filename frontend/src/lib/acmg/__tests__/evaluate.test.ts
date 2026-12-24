import { describe, expect, it } from 'vitest';

import { deNovoPhenotypeTier, deNovoStrength, evaluateAcmg, type AcmgVariantInput } from '../evaluate';
import { buildInitialSelections, criteriaBlocking, fitCappedCriteria, resolveExclusiveCriteria } from '../index';
import type {
  AcmgCriterionCode,
  AcmgFamilyContext,
  AcmgFamilyMemberCall,
  AcmgGeneContext,
  AcmgParentageCheck,
  AcmgParentLink,
  AcmgPhenotypeContext,
  AcmgSuggestion,
} from '../types';

function codes(suggestions: AcmgSuggestion[]): AcmgCriterionCode[] {
  return suggestions.map((s) => s.code);
}

function find(suggestions: AcmgSuggestion[], code: AcmgCriterionCode) {
  return suggestions.find((s) => s.code === code);
}

const HAPLOINSUFFICIENT = {
  dosage: { haploinsufficiency_score: 3, haploinsufficiency: 'Sufficient evidence for dosage pathogenicity' },
};

describe('evaluateAcmg', () => {
  it('suggests PVS1 very strong for a HC LOF variant in a haploinsufficient gene', () => {
    const variant: AcmgVariantInput = { effect: 'stop_gained', lof: 'HC', gnomad_af: 1e-6 };
    const suggestions = evaluateAcmg(variant, HAPLOINSUFFICIENT);
    const pvs1 = find(suggestions, 'PVS1');
    expect([pvs1?.strength, pvs1?.disposition]).toEqual(['very_strong', 'applies']);
    expect(pvs1?.evidence).toContain('ClinGen haploinsufficiency: Sufficient evidence for dosage pathogenicity.');
    // Very rare in gnomAD also yields PM2.
    expect(find(suggestions, 'PM2')?.disposition).toBe('applies');
  });

  it("applies PVS1 by ClinGen's haploinsufficiency score of 3 alone", () => {
    const pvs1 = (haploinsufficiency_score: number | null, haploinsufficiency: string | null = null) =>
      find(
        evaluateAcmg({ effect: 'stop_gained', lof: 'HC' }, { dosage: { haploinsufficiency_score, haploinsufficiency } }),
        'PVS1',
      );
    // A curation that states its score without words names the score.
    expect(pvs1(3)?.disposition).toBe('applies');
    expect(pvs1(3)?.evidence).toContain('ClinGen haploinsufficiency: score 3.');
    // Any other score, or none: the mechanism is not confirmed, whatever the words.
    for (const score of [0, 1, 2, 30, 40, null]) {
      expect([score, pvs1(score)?.disposition]).toEqual([score, 'consider']);
    }
    expect(pvs1(null, 'Insufficient evidence')?.disposition).toBe('consider');
    expect(find(evaluateAcmg({ effect: 'stop_gained' }, { dosage: null }), 'PVS1')?.disposition).toBe('consider');
  });

  it('offers PM2 for review, and leaves BA1 / BS1 open, where gnomAD was not annotated for the callset', () => {
    // Without a gnomAD frequency, and no gnomAD dataset the callset was annotated with, nothing
    // looked the variant up: PM2 is not applied as "Absent from gnomAD." and BA1 / BS1 are not
    // ruled out.
    for (const gnomad_annotated of [undefined, []]) {
      for (const gnomad_af of [undefined, null]) {
        const suggestions = evaluateAcmg({
          chr: '1',
          effect: 'missense_variant',
          gnomad_af: gnomad_af as number | undefined,
          gnomad_annotated,
        });
        expect(find(suggestions, 'PM2')?.disposition).toBe('consider');
        expect(find(suggestions, 'PM2')?.strength).toBe('supporting');
        expect(find(suggestions, 'PM2')?.evidence).toContain("gnomAD was not annotated for this variant's callset");
        expect(find(suggestions, 'BA1')).toBeUndefined();
        expect(find(suggestions, 'BS1')).toBeUndefined();
        expect(buildInitialSelections(suggestions).find((selection) => selection.code === 'PM2')?.accepted).toBe(
          false,
        );
      }
    }
  });

  it('applies PM2, and rules out BA1 / BS1, for a variant absent from the gnomAD genomes its callset was annotated with', () => {
    // The owner's choice of 2026-11-13: a callset annotated with gnomAD's genomes or joint set
    // (VEP's cache counts) looked the variant up, so no frequency is absence from gnomAD.
    for (const gnomad_annotated of [['genomes'], ['exomes', 'genomes'], ['joint'], ['genomes', 'unspecified']]) {
      for (const chr of ['1', 'chr22', 'X', 'Y']) {
        const suggestions = evaluateAcmg({ chr, effect: 'missense_variant', gnomad_af: null, gnomad_annotated });
        expect(find(suggestions, 'PM2')?.disposition).toBe('applies');
        expect(find(suggestions, 'PM2')?.strength).toBe('supporting');
        expect(find(suggestions, 'BA1')?.disposition).toBe('not_applicable');
        expect(find(suggestions, 'BS1')?.disposition).toBe('not_applicable');
        expect(buildInitialSelections(suggestions).find((selection) => selection.code === 'PM2')?.accepted).toBe(
          true,
        );
      }
    }
    const pm2 = find(
      evaluateAcmg({ chr: '7', effect: 'missense_variant', gnomad_annotated: ['exomes', 'genomes'] }),
      'PM2',
    );
    expect(pm2?.evidence).toBe(
      'Absent from gnomAD: the callset was annotated with gnomAD exomes and gnomAD genomes, which hold no allele frequency for this variant.',
    );
  });

  it('offers PM2 for review where the gnomAD its callset was annotated with does not cover the variant', () => {
    const pm2 = (variant: AcmgVariantInput) =>
      find(evaluateAcmg({ effect: 'missense_variant', gnomad_af: null, ...variant }), 'PM2');
    // gnomAD exomes alone cover the exome capture regions only (the owner's choice of 2026-11-13).
    const exomes = pm2({ chr: '1', gnomad_annotated: ['exomes'] });
    expect(exomes?.disposition).toBe('consider');
    expect(exomes?.evidence).toContain('gnomAD exomes only');
    // A combined frequency of a set nothing names as genomes.
    const unspecified = pm2({ chr: '1', gnomad_annotated: ['exomes', 'unspecified'] });
    expect(unspecified?.disposition).toBe('consider');
    expect(unspecified?.evidence).toContain('a gnomAD frequency of a set it does not name, not with gnomAD genomes');
    // chrM is gnomAD-MT's own dataset; an alternate contig is in none of gnomAD's.
    const mito = pm2({ chr: 'MT', gnomad_annotated: ['genomes'] });
    expect(mito?.disposition).toBe('consider');
    expect(mito?.evidence).toContain('check gnomAD-MT');
    const contig = pm2({ chr: 'chrUn_KI270742v1', gnomad_annotated: ['genomes'] });
    expect(contig?.disposition).toBe('consider');
    expect(contig?.evidence).toContain('no variants on chrUn_KI270742v1');
    expect(pm2({ chr: undefined, gnomad_annotated: ['genomes'] })?.disposition).toBe('consider');
    // A dataset name the evaluator does not know is no gnomAD dataset.
    expect(pm2({ chr: '1', gnomad_annotated: ['topmed'] })?.evidence).toContain('gnomAD was not annotated');
    // A gnomAD FAF95 or popmax of the variant says it is in gnomAD.
    for (const frequency of ['gnomad_faf95_af', 'gnomad_popmax_af']) {
      const other = pm2({ chr: '1', gnomad_annotated: ['genomes'], population_frequencies: { [frequency]: 1e-6 } });
      expect(other?.disposition).toBe('consider');
      expect(other?.evidence).toContain('though it holds a gnomAD');
    }
  });

  it('offers PM2 for review where a gnomAD field lists several values, of which none is read', () => {
    // The owner's choice of 2026-12-24: gnomAD holds the position, so the variant is not absent
    // from gnomAD, whatever datasets the callset was annotated with.
    const several = { chr: '1', effect: 'missense_variant', gnomad_annotated: ['exomes', 'genomes'] };
    const unread = ['gnomAD genomes 0.2&0.00001'];
    const none = evaluateAcmg({ ...several, gnomad_af: null, gnomad_af_unread: unread });
    expect(find(none, 'PM2')).toMatchObject({ disposition: 'consider', strength: 'supporting' });
    expect(find(none, 'PM2')?.evidence).toBe(
      "gnomAD holds this position, but the annotation lists several allele frequencies and CoGA reads none of them (gnomAD genomes 0.2&0.00001) — check which one is this variant's before applying.",
    );
    expect(buildInitialSelections(none).find((selection) => selection.code === 'PM2')?.accepted).toBe(false);
    expect(find(none, 'BA1')).toBeUndefined();
    expect(find(none, 'BS1')).toBeUndefined();
    // A rare frequency of the other dataset is not the highest: the unread one may be common.
    const rare = evaluateAcmg({ ...several, gnomad_af: 1e-5, gnomad_af_unread: unread });
    expect(find(rare, 'PM2')?.disposition).toBe('consider');
    expect(find(rare, 'BA1')).toBeUndefined();
    // One that is not rare rules PM2 out, whatever the unread one is; a FAF95 rules out BA1 and BS1.
    expect(
      find(evaluateAcmg({ ...several, gnomad_af: 1e-3, gnomad_af_unread: unread }), 'PM2')?.disposition,
    ).toBe('not_applicable');
    const faf = evaluateAcmg({
      ...several,
      gnomad_af: null,
      gnomad_af_unread: unread,
      population_frequencies: { gnomad_faf95_af: 1e-5 },
    });
    expect(find(faf, 'PM2')?.disposition).toBe('consider');
    expect(find(faf, 'BA1')?.disposition).toBe('not_applicable');
    expect(find(faf, 'BS1')?.disposition).toBe('not_applicable');
  });

  it('downgrades PVS1 to strong when the LOF mechanism is unconfirmed', () => {
    const suggestions = evaluateAcmg({ effect: 'frameshift_variant', lof: 'HC' });
    expect(find(suggestions, 'PVS1')?.strength).toBe('strong');
  });

  it('rules out the other frequency criteria for a common variant', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant', gnomad_af: 0.12 });
    expect(find(suggestions, 'BA1')?.disposition).toBe('applies');
    // PM2/BS1 are ruled out by the observed frequency (not applicable).
    expect(find(suggestions, 'PM2')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'BS1')?.disposition).toBe('not_applicable');
  });

  it('rules out BA1/BS1 for a rare variant and BS2 when no homozygotes', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant', gnomad_af: 1e-5, gnomad_hom_count: 0 });
    expect(find(suggestions, 'PM2')?.disposition).toBe('applies');
    expect(find(suggestions, 'BA1')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'BS1')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'BS2')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'BS2')?.evidence).toBe('No homozygotes observed in gnomAD.');
  });

  it('leaves BS2 unmarked when the annotation has no gnomAD homozygote count', () => {
    // A pipeline that writes gnomAD's frequency but no counts: nothing says how many
    // homozygotes gnomAD has, so BS2 is not ruled out as "No homozygotes observed in gnomAD."
    for (const gnomad_hom_count of [undefined, null]) {
      const suggestions = evaluateAcmg({
        effect: 'missense_variant',
        gnomad_af: 1e-5,
        gnomad_hom_count: gnomad_hom_count as number | undefined,
      });
      expect(find(suggestions, 'BS2')).toBeUndefined();
      expect(find(suggestions, 'PM2')?.disposition).toBe('applies');
    }
  });

  it('contraindicates the opposing in-silico criterion', () => {
    const deleterious = evaluateAcmg({ effect: 'missense_variant', revel: 0.95 });
    expect(find(deleterious, 'PP3')?.disposition).toBe('applies');
    expect(find(deleterious, 'BP4')?.disposition).toBe('contraindicated');

    const benign = evaluateAcmg({ effect: 'missense_variant', revel: 0.05, spliceai_max: 0 });
    expect(find(benign, 'BP4')?.disposition).toBe('applies');
    expect(find(benign, 'PP3')?.disposition).toBe('contraindicated');
  });

  it('scales PP3 strength by REVEL', () => {
    expect(find(evaluateAcmg({ effect: 'missense_variant', revel: 0.95 }), 'PP3')?.strength).toBe(
      'strong',
    );
    expect(find(evaluateAcmg({ effect: 'missense_variant', revel: 0.8 }), 'PP3')?.strength).toBe(
      'moderate',
    );
    expect(find(evaluateAcmg({ effect: 'missense_variant', revel: 0.7 }), 'PP3')?.strength).toBe(
      'supporting',
    );
  });

  it('suggests BP4 for a benign-leaning REVEL with no splice impact', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant', revel: 0.05, spliceai_max: 0.0 });
    expect(codes(suggestions)).toContain('BP4');
  });

  it('suggests BP7 for a synonymous variant without splice impact', () => {
    const suggestions = evaluateAcmg({ effect: 'synonymous_variant', spliceai_max: 0.01 });
    expect(find(suggestions, 'BP7')?.disposition).toBe('applies');
  });

  it('offers BP7 for review for a synonymous variant without a SpliceAI score', () => {
    // No score predicts nothing: a missing score does not read as no splice impact.
    for (const spliceai_max of [undefined, null]) {
      const suggestions = evaluateAcmg({
        effect: 'synonymous_variant',
        spliceai_max: spliceai_max as number | undefined,
      });
      expect(find(suggestions, 'BP7')?.disposition).toBe('consider');
      expect(find(suggestions, 'BP7')?.evidence).toContain('no SpliceAI score');
    }
  });

  it('offers BP4 for review when REVEL is benign-leaning but SpliceAI has no score', () => {
    // A missing SpliceAI score is not read as 0, which would apply BP4 with "SpliceAI 0.00" as
    // evidence.
    const suggestions = evaluateAcmg({ effect: 'missense_variant', revel: 0.05 });
    const bp4 = find(suggestions, 'BP4');
    expect(bp4?.disposition).toBe('consider');
    expect(bp4?.strength).toBe('moderate');
    expect(bp4?.evidence).toBe(
      'REVEL 0.050 supports no functional impact, but no SpliceAI score in the annotation — check the splice effect before applying.',
    );
    expect(bp4?.evidence).not.toContain('SpliceAI 0.00');
    expect(find(suggestions, 'PP3')?.disposition).toBe('contraindicated');
  });

  it('offers BP4 for review for a likely benign AlphaMissense class without a SpliceAI score', () => {
    expect(
      find(evaluateAcmg({ effect: 'missense_variant', alpha_missense_class: 'likely_benign' }), 'BP4')?.disposition,
    ).toBe('consider');
    expect(
      find(
        evaluateAcmg({ effect: 'missense_variant', alpha_missense_class: 'likely_benign', spliceai_max: 0.02 }),
        'BP4',
      )?.disposition,
    ).toBe('applies');
  });

  it('maps ClinVar assertions to PP5 / BP6', () => {
    expect(codes(evaluateAcmg({ clinvar: 'pathogenic' }))).toContain('PP5');
    expect(codes(evaluateAcmg({ clinvar: 'likely_benign' }))).toContain('BP6');

    // Offered for review, never applied: ClinGen's SVI advises against counting another lab's
    // assertion (the owner's choice of 2026-11-06).
    const pathogenic = evaluateAcmg({ clinvar: 'Pathogenic/Likely_pathogenic' });
    expect(find(pathogenic, 'PP5')?.disposition).toBe('consider');
    expect(find(pathogenic, 'BP6')?.disposition).toBe('contraindicated');
    const benign = evaluateAcmg({ clinvar: 'Benign/Likely_benign' });
    expect(find(benign, 'BP6')?.disposition).toBe('consider');
    expect(find(benign, 'PP5')?.disposition).toBe('contraindicated');
  });

  it("names ClinVar's review status, its stars and the conditions in the PP5 evidence", () => {
    const pp5 = find(
      evaluateAcmg({
        clinvar: 'Pathogenic',
        clinvar_review_status: 'criteria provided, multiple submitters, no conflicts',
        clinvar_stars: 2,
        clinvar_conditions: ['Condition A', 'not provided'],
      }),
      'PP5',
    );
    expect(pp5?.evidence).toBe(
      'ClinVar reports Pathogenic (2 stars, criteria provided, multiple submitters, no conflicts) for Condition A; not provided — review before applying.',
    );
  });

  it("reads PP5 / BP6 from the variant's ClinVar, CoGA's release's, named plainly", () => {
    const pathogenic = evaluateAcmg({
      clinvar: 'Pathogenic',
      clinvar_review_status: 'reviewed by expert panel',
      clinvar_stars: 3,
      clinvar_conditions: ['Synthetic disorder 1'],
    });
    expect(find(pathogenic, 'PP5')?.evidence).toBe(
      'ClinVar reports Pathogenic (3 stars, reviewed by expert panel) for Synthetic disorder 1 — review before applying.',
    );
    expect(find(pathogenic, 'BP6')?.evidence).toBe('ClinVar reports Pathogenic, not benign.');
    const benign = evaluateAcmg({ clinvar: 'Benign' });
    expect(find(benign, 'BP6')?.evidence).toBe('ClinVar reports Benign — review before applying.');
    expect(find(benign, 'PP5')?.evidence).toBe('ClinVar reports Benign, not pathogenic.');
    // An allele the release does not hold has no ClinVar: neither criterion.
    expect(codes(evaluateAcmg({ clinvar: null }))).not.toContain('PP5');
    expect(codes(evaluateAcmg({ clinvar: null }))).not.toContain('BP6');
  });

  it('offers PVS1 for review where LOFTEE flags the call or NMD is predicted to be escaped', () => {
    // A null variant in a haploinsufficient gene, HC, would be very strong; a LOFTEE flag or a
    // predicted escape from NMD makes it Consider (the owner's choice of 2026-11-06).
    const gene = HAPLOINSUFFICIENT;
    const plain = find(evaluateAcmg({ effect: 'stop_gained', lof: 'HC', gnomad_af: 1e-6 }, gene), 'PVS1');
    expect([plain?.strength, plain?.disposition]).toEqual(['very_strong', 'applies']);
    const flagged = find(
      evaluateAcmg({ effect: 'stop_gained', lof: 'HC', lof_flags: 'SINGLE_EXON', gnomad_af: 1e-6 }, gene),
      'PVS1',
    );
    expect([flagged?.strength, flagged?.disposition]).toEqual(['strong', 'consider']);
    expect(flagged?.evidence).toContain('LOFTEE flags it (SINGLE_EXON)');
    const escaping = find(
      evaluateAcmg({ effect: 'stop_gained', lof: 'HC', nmd: 'NMD_escaping_variant', gnomad_af: 1e-6 }, gene),
      'PVS1',
    );
    expect(escaping?.disposition).toBe('consider');
    expect(escaping?.evidence).toContain('escape nonsense-mediated decay');
  });

  it('offers PVS1 for review where LOFTEE calls the variant low confidence, and for a lost start codon', () => {
    // The owner's choice of 2026-12-24.
    const pvs1 = (variant: AcmgVariantInput, gene: AcmgGeneContext = HAPLOINSUFFICIENT) =>
      find(evaluateAcmg(variant, gene), 'PVS1');
    const low = pvs1({ effect: 'stop_gained', lof: 'LC' });
    expect([low?.strength, low?.disposition]).toEqual(['strong', 'consider']);
    expect(low?.evidence).toContain('but LOFTEE calls it low confidence; ClinGen haploinsufficiency:');
    // Without a LOFTEE call nothing casts doubt on it.
    expect([pvs1({ effect: 'stop_gained' })?.strength, pvs1({ effect: 'stop_gained' })?.disposition]).toEqual([
      'strong',
      'applies',
    ]);
    // A lost start codon is offered at Moderate, the most it counts, whatever is known of the gene.
    for (const gene of [HAPLOINSUFFICIENT, { dosage: null }, { unavailable: true }]) {
      const start = pvs1({ effect: 'start_lost&splice_region_variant' }, gene);
      expect([start?.strength, start?.disposition]).toEqual(['moderate', 'consider']);
      expect(start?.evidence).toContain('a lost start codon counts at most Moderate');
    }
    // Every doubt is named, with what ClinGen states of the gene.
    const dosage = { haploinsufficiency_score: 1, haploinsufficiency: 'Little evidence' };
    expect(pvs1({ effect: 'stop_gained', lof: 'LC' }, { dosage })?.evidence).toBe(
      'stop_gained predicted null, but LOF disease mechanism is unconfirmed and LOFTEE calls it low confidence; ' +
        'ClinGen haploinsufficiency: Little evidence — review before applying.',
    );
  });

  it("reads gnomAD's FAF95 for BA1 / BS1 where it is annotated, and the AF for PM2", () => {
    // The owner's choice of 2026-11-06: ClinGen's SVI reads BA1 on the filtering allele
    // frequency. A FAF95 below 5% rules out BA1 although the AF is above it.
    const faf = (gnomad_af: number | null, gnomad_faf95_af: number) =>
      evaluateAcmg({ effect: 'missense_variant', gnomad_af, population_frequencies: { gnomad_faf95_af } });
    expect(find(faf(0.06, 0.03), 'BA1')?.disposition).toBe('not_applicable');
    expect(find(faf(0.06, 0.03), 'BS1')?.disposition).toBe('applies');
    expect(find(faf(0.06, 0.03), 'BS1')?.evidence).toContain('gnomAD filtering allele frequency (FAF95)');
    expect(find(faf(0.08, 0.06), 'BA1')?.disposition).toBe('applies');
    // PM2 reads the allele frequency.
    expect(find(faf(1e-5, 0), 'PM2')?.disposition).toBe('applies');
    // No AF but a FAF95: PM2 offered, BA1 and BS1 ruled out by the FAF95.
    const noAf = faf(null, 1e-5);
    expect(find(noAf, 'PM2')?.disposition).toBe('consider');
    expect(find(noAf, 'BA1')?.disposition).toBe('not_applicable');
  });

  // "Conflicting classifications of pathogenicity" contains "pathogenic": read as a
  // substring, it applied PP5 and argued against BP6. A value that lists classifications
  // that disagree is a conflict too.
  it.each([
    'Conflicting_classifications_of_pathogenicity',
    'Conflicting interpretations of pathogenicity',
    'Conflicting_classifications_of_pathogenicity|risk_factor',
    'uncertain_significance&likely_pathogenic',
    'benign&likely_benign&uncertain_significance',
  ])('suggests neither PP5 nor BP6 for a conflicting ClinVar record (%s)', (clinvar) => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant', clinvar });

    expect(find(suggestions, 'PP5')).toBeUndefined();
    expect(find(suggestions, 'BP6')).toBeUndefined();
  });

  it('suggests neither PP5 nor BP6 for an uncertain ClinVar record', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant', clinvar: 'Uncertain_significance' });

    expect(find(suggestions, 'PP5')).toBeUndefined();
    expect(find(suggestions, 'BP6')).toBeUndefined();
  });

  it('suggests PP4 only when proband HPO overlaps the gene phenotype', () => {
    const variant: AcmgVariantInput = { effect: 'missense_variant' };
    const gene = { geneHpoIds: ['HP:0001250'] };
    expect(codes(evaluateAcmg(variant, gene, { probandHpoIds: ['HP:0001250'] }))).toContain('PP4');
    expect(codes(evaluateAcmg(variant, gene, { probandHpoIds: ['HP:0000118'] }))).not.toContain(
      'PP4',
    );
  });

  it('scales PP4 strength by the Monarch phenotype-specificity score', () => {
    const variant: AcmgVariantInput = { effect: 'missense_variant' };
    const gene = { geneHpoIds: ['HP:0001250'] };
    // High specificity → Moderate.
    expect(
      find(evaluateAcmg(variant, gene, { probandHpoIds: [], phenotypeScore: 0.7 }), 'PP4')?.strength,
    ).toBe('moderate');
    // Meaningful but lower specificity → Supporting.
    expect(
      find(evaluateAcmg(variant, gene, { probandHpoIds: [], phenotypeScore: 0.4 }), 'PP4')?.strength,
    ).toBe('supporting');
    // Below threshold and no overlap → not suggested.
    expect(
      codes(evaluateAcmg(variant, gene, { probandHpoIds: [], phenotypeScore: 0.1 })),
    ).not.toContain('PP4');
    // No score → falls back to HPO overlap at Supporting.
    expect(
      find(evaluateAcmg(variant, gene, { probandHpoIds: ['HP:0001250'] }), 'PP4')?.strength,
    ).toBe('supporting');
  });

  it('rules out criteria that cannot apply to the molecular class', () => {
    // Missense: PVS1, PM4, BP7 are not applicable.
    const missense = evaluateAcmg({ effect: 'missense_variant' });
    expect(find(missense, 'PVS1')?.disposition).toBe('not_applicable');
    expect(find(missense, 'PM4')?.disposition).toBe('not_applicable');
    expect(find(missense, 'BP7')?.disposition).toBe('not_applicable');

    // LOF: PP2 (missense) and BP7 (synonymous) are not applicable.
    const lof = evaluateAcmg({ effect: 'stop_gained' });
    expect(find(lof, 'PP2')?.disposition).toBe('not_applicable');
    expect(find(lof, 'BP7')?.disposition).toBe('not_applicable');
  });
});

// The pedigree's parent-child links of a trio: PM6/PS2 read the proband's parents from them.
const trioLinks: AcmgParentLink[] = [
  { childId: 'P', parentId: 'F', role: 'father' },
  { childId: 'P', parentId: 'M', role: 'mother' },
];

// A phenotype highly specific for the gene (gene–phenotype match 0.72): an assumed de novo
// variant scores 1 point, PM6 Moderate, and is applied. Without a score the de novo strength is
// not assessed and PM6 is offered for review.
const SPECIFIC: AcmgPhenotypeContext = { probandHpoIds: ['HP:0001250'], phenotypeScore: 0.72 };

describe('evaluateAcmg — trio / segregation', () => {
  const probandHet = { sampleId: 'P', role: 'proband', affected: true, gt: '0/1' };

  it('flags de novo (PM6) when absent in both sequenced parents', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant' }, undefined, SPECIFIC, {
      members: [
        probandHet,
        { sampleId: 'F', role: 'father', affected: false, gt: '0/0' },
        { sampleId: 'M', role: 'mother', affected: false, gt: '0/0' },
      ],
      parentLinks: trioLinks,
    });
    expect(find(suggestions, 'PM6')?.disposition).toBe('applies');
  });

  it('rules out de novo when inherited from a parent', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant' }, undefined, undefined, {
      members: [
        probandHet,
        { sampleId: 'F', role: 'father', affected: false, gt: '0/1' },
        { sampleId: 'M', role: 'mother', affected: false, gt: '0/0' },
      ],
      parentLinks: trioLinks,
    });
    expect(find(suggestions, 'PM6')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'PM6')?.evidence).toBe('Inherited from a parent — not de novo.');
    expect(find(suggestions, 'PS2')?.disposition).toBe('not_applicable');
  });

  it('rules out de novo / segregation when there is no family data', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant' });
    expect(find(suggestions, 'PS2')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'PM6')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'PP1')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'BS4')?.disposition).toBe('not_applicable');
  });

  it('suggests PP1 cosegregation across multiple affected carriers', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant' }, undefined, undefined, {
      members: [
        probandHet,
        { sampleId: 'S', role: 'sibling', affected: true, gt: '0/1' },
        { sampleId: 'M', role: 'mother', affected: true, gt: '0/1' },
      ],
    });
    expect(find(suggestions, 'PP1')?.disposition).toBe('consider');
  });

  it('counts two samples of one person once in cosegregation', () => {
    const members = [
      probandHet,
      { sampleId: 'P2', role: 'relative', affected: true, gt: '0/1' },
      { sampleId: 'P3', role: 'relative', affected: true, gt: '0/0' },
    ];
    const personOf = { P: 'P', P2: 'P', P3: 'P' };
    const suggestions = evaluateAcmg({ effect: 'missense_variant' }, undefined, undefined, { members, personOf });

    // One affected person: no cosegregation, and the sample without the variant is not another
    // affected member lacking it.
    expect(find(suggestions, 'PP1')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'BS4')?.disposition).toBe('not_applicable');
    // Unlinked, the same calls are three people.
    const unlinked = evaluateAcmg({ effect: 'missense_variant' }, undefined, undefined, { members });
    expect(find(unlinked, 'PP1')?.disposition).toBe('consider');
    expect(find(unlinked, 'BS4')?.disposition).toBe('consider');
  });

  it('suggests BS4 when an affected relative lacks the variant', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant' }, undefined, undefined, {
      members: [probandHet, { sampleId: 'S', role: 'sibling', affected: true, gt: '0/0' }],
    });
    expect(find(suggestions, 'BS4')?.disposition).toBe('consider');
  });

  it('suggests PP1 when an extra affected relative carries the variant', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant' }, undefined, undefined, {
      members: [probandHet, { sampleId: 'M', role: 'mother', affected: true, gt: '0/1' }],
    });
    expect(find(suggestions, 'PP1')?.disposition).toBe('consider');
  });

  it('takes the affected member for the proband when no member has that role', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant' }, undefined, SPECIFIC, {
      members: [
        { sampleId: 'F', role: 'father', affected: false, gt: '0/0' },
        { sampleId: 'P', role: 'child', affected: true, gt: '0/1' },
        { sampleId: 'M', role: 'mother', affected: false, gt: '0/0' },
      ],
      parentLinks: trioLinks,
    });
    expect(find(suggestions, 'PM6')?.disposition).toBe('applies');
  });

  it('reads a genotype it cannot parse as no call, never as a carrier or a reference call', () => {
    // A parent whose call is unreadable is not a reference parent: de novo is not assessed.
    for (const unreadable of ['./.', '0/x', '']) {
      const suggestions = evaluateAcmg({ effect: 'missense_variant' }, undefined, undefined, {
        members: [
          probandHet,
          { sampleId: 'F', role: 'father', affected: false, gt: unreadable },
          { sampleId: 'M', role: 'mother', affected: false, gt: '0/0' },
        ],
        parentLinks: trioLinks,
      });
      expect(find(suggestions, 'PM6')?.disposition, unreadable).toBe('not_applicable');
      expect(find(suggestions, 'PM6')?.evidence, unreadable).not.toBe('Inherited from a parent — not de novo.');
    }
    // Nor is an affected relative with an unreadable call counted for or against segregation.
    const segregation = evaluateAcmg({ effect: 'missense_variant' }, undefined, undefined, {
      members: [probandHet, { sampleId: 'S', role: 'sibling', affected: true, gt: '1/y' }],
    });
    expect(find(segregation, 'PP1')?.disposition).not.toBe('consider');
    expect(find(segregation, 'BS4')?.disposition).not.toBe('consider');
  });
});

// PM6/PS2 compare the proband with the parents the pedigree links to them, as the backend's de
// novo mode does. The member roles cannot say who they are: a PED import stores everyone who has
// a child as 'father' or 'mother', grandparents included.
describe('evaluateAcmg — de novo against the parents the pedigree names', () => {
  const call = (sampleId: string, role: string, gt: string, dp?: number): AcmgFamilyMemberCall => ({
    sampleId,
    role,
    affected: sampleId === 'P',
    gt,
    dp,
  });
  // The paternal grandparents (GF, GM) are the father's parents.
  const threeGenerationLinks: AcmgParentLink[] = [
    ...trioLinks,
    { childId: 'F', parentId: 'GF', role: 'father' },
    { childId: 'F', parentId: 'GM', role: 'mother' },
  ];
  const deNovo = (members: AcmgFamilyMemberCall[], parentLinks?: AcmgParentLink[]) => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant' }, undefined, SPECIFIC, { members, parentLinks });
    return { pm6: find(suggestions, 'PM6'), ps2: find(suggestions, 'PS2') };
  };

  it('does not call a variant de novo from reference grandparents when the father carries it', () => {
    // The grandparents are listed first, so a lookup by role finds them.
    const { pm6, ps2 } = deNovo(
      [
        call('GF', 'father', '0/0'),
        call('GM', 'mother', '0/0'),
        call('P', 'proband', '0/1'),
        call('F', 'father', '0/1'),
        call('M', 'mother', '0/0'),
      ],
      threeGenerationLinks,
    );

    expect(pm6?.disposition).toBe('not_applicable');
    expect(pm6?.evidence).toBe('Inherited from a parent — not de novo.');
    expect(ps2?.disposition).toBe('not_applicable');
  });

  it('applies PM6 when both parents are reference, though a grandparent carries the variant', () => {
    const { pm6 } = deNovo(
      [
        call('GF', 'father', '0/1'),
        call('GM', 'mother', '0/0'),
        call('P', 'proband', '0/1'),
        call('F', 'father', '0/0'),
        call('M', 'mother', '0/0'),
      ],
      threeGenerationLinks,
    );

    expect(pm6?.disposition).toBe('applies');
  });

  it('does not assess de novo when the pedigree does not link the proband to both parents', () => {
    const members = [call('P', 'proband', '0/1'), call('F', 'father', '0/0'), call('M', 'mother', '0/0')];
    const unlinked = {
      disposition: 'not_applicable',
      evidence: 'The pedigree does not name both parents of the proband — de novo cannot be assessed.',
    };

    // Reference parents by role, but no links.
    expect(deNovo(members).pm6).toMatchObject(unlinked);
    expect(deNovo(members).ps2).toMatchObject(unlinked);
    // One parent linked (e.g. a donor conception).
    expect(deNovo(members, [{ childId: 'P', parentId: 'M', role: 'mother' }]).pm6).toMatchObject(unlinked);
  });

  it('cannot assess de novo when a linked parent has no call or is not sequenced', () => {
    const missing = 'No complete parental genotypes — de novo cannot be assessed.';

    expect(deNovo([call('P', 'proband', '0/1'), call('F', 'father', './.'), call('M', 'mother', '0/0')], trioLinks).pm6)
      .toMatchObject({ disposition: 'not_applicable', evidence: missing });
    expect(deNovo([call('P', 'proband', '0/1'), call('M', 'mother', '0/0')], trioLinks).pm6?.evidence).toBe(missing);
  });

  // The backend's de novo mode trusts a parent's reference call from 8 reads
  // (_DE_NOVO_MIN_PARENT_DP): at lower depth the parent may be a missed heterozygote.
  it('offers PM6 for review, not applied, when a reference parent is covered by fewer than 8 reads', () => {
    const { pm6, ps2 } = deNovo(
      [call('P', 'proband', '0/1', 35), call('F', 'father', '0/0', 5), call('M', 'mother', '0/0', 30)],
      trioLinks,
    );

    expect(pm6?.disposition).toBe('consider');
    expect(pm6?.strength).toBe('moderate');
    expect(pm6?.evidence).toBe(
      "Called reference in both sequenced parents (de novo), parentage not confirmed: the Sample QC is not loaded, but the father's reference call has read depth 5, below the 8 the de novo filter requires, so an inherited allele may have been missed. Phenotype highly specific for the gene (gene–phenotype match 0.72): 1 point by ClinGen's de novo points, Moderate — review before applying.",
    );
    expect(ps2).toMatchObject({ disposition: 'not_applicable', evidence: 'Parentage not confirmed (the Sample QC is not loaded): PM6, not PS2.' });
  });

  it('names every parent whose reference call is too shallow', () => {
    const { pm6 } = deNovo([call('P', 'proband', '0/1'), call('F', 'father', '0/0', 5), call('M', 'mother', '0/0', 6)], trioLinks);

    expect(pm6?.disposition).toBe('consider');
    expect(pm6?.evidence).toMatch(/, but the father's and the mother's reference calls have read depth 5 and 6, below the 8/);
  });

  // As in the backend's de novo mode, which wants a heterozygous proband on an autosome, in a
  // PAR and in a daughter: a de novo event changes one copy.
  it('offers PM6 for review, not applied, when the proband is homozygous and both parents are reference', () => {
    const { pm6, ps2 } = deNovo([call('P', 'proband', '1/1'), call('F', 'father', '0/0'), call('M', 'mother', '0/0')], trioLinks);

    expect(pm6?.disposition).toBe('consider');
    expect(pm6?.evidence).toBe(
      "Called reference in both sequenced parents (de novo), parentage not confirmed: the Sample QC is not loaded, but the proband is homozygous, which a de novo event alone does not explain (a deletion of the other allele, uniparental disomy or a genotyping error). Phenotype highly specific for the gene (gene–phenotype match 0.72): 1 point by ClinGen's de novo points, Moderate — review before applying.",
    );
    expect(ps2).toMatchObject({ disposition: 'not_applicable', evidence: 'Parentage not confirmed (the Sample QC is not loaded): PM6, not PS2.' });
  });

  it('names both reasons for a homozygous proband with a shallow parent', () => {
    const { pm6 } = deNovo([call('P', 'proband', '1/1'), call('F', 'father', '0/0', 5), call('M', 'mother', '0/0')], trioLinks);

    expect(pm6?.disposition).toBe('consider');
    expect(pm6?.evidence).toMatch(
      /, but the proband is homozygous, .*genotyping error\), and the father's reference call has read depth 5, below the 8 .*Moderate — review before applying\.$/,
    );
  });

  it('applies PM6 from 8 reads, and when the depth is not reported', () => {
    expect(deNovo([call('P', 'proband', '0/1'), call('F', 'father', '0/0', 8), call('M', 'mother', '0/0', 8)], trioLinks).pm6?.disposition)
      .toBe('applies');
    expect(deNovo([call('P', 'proband', '0/1'), call('F', 'father', '0/0'), call('M', 'mother', '0/0', 40)], trioLinks).pm6?.disposition)
      .toBe('applies');
  });
});

// A son is hemizygous on chrX/chrY outside the PARs: the parent who passes him that
// chromosome decides PM6/PS2, as in the backend's de novo segregation mode.
describe('evaluateAcmg — de novo in a son where he is hemizygous', () => {
  const son = (gt: string): AcmgFamilyMemberCall => ({ sampleId: 'P', role: 'proband', affected: true, gt, sex: 'male' });
  const father = (gt?: string, dp?: number): AcmgFamilyMemberCall => ({
    sampleId: 'F',
    role: 'father',
    affected: false,
    gt,
    dp,
    sex: 'male',
  });
  const mother = (gt?: string, dp?: number): AcmgFamilyMemberCall => ({
    sampleId: 'M',
    role: 'mother',
    affected: false,
    gt,
    dp,
    sex: 'female',
  });
  const onX: AcmgVariantInput = { effect: 'missense_variant', chr: 'chrX', hemizygous_in_males: true };
  const onY: AcmgVariantInput = { effect: 'missense_variant', chr: 'chrY', hemizygous_in_males: true };
  const pm6 = (variant: AcmgVariantInput, members: AcmgFamilyMemberCall[], parentLinks: AcmgParentLink[] = trioLinks) =>
    find(evaluateAcmg(variant, undefined, SPECIFIC, { members, parentLinks }), 'PM6');

  it("follows the son's mother on his X, not a grandmother who shares the role", () => {
    // The maternal grandmother (MGM) is listed first, so a lookup by role finds her.
    const grandmother: AcmgFamilyMemberCall = { sampleId: 'MGM', role: 'mother', affected: false, gt: '0/0', sex: 'female' };
    const suggestion = pm6(onX, [grandmother, son('1'), mother('0/1'), father('0')], [
      ...trioLinks,
      { childId: 'M', parentId: 'MGM', role: 'mother' },
    ]);

    expect(suggestion?.disposition).toBe('not_applicable');
    expect(suggestion?.evidence).toBe('Inherited from the mother, who passes a son his X — not de novo.');
  });

  it('cannot assess de novo when the pedigree does not name the parent who passes the chromosome on', () => {
    const suggestion = pm6(onX, [son('1'), mother('0/0'), father('0')], [{ childId: 'P', parentId: 'F', role: 'father' }]);

    expect(suggestion?.disposition).toBe('not_applicable');
    expect(suggestion?.evidence).toBe(
      "The pedigree does not name the proband's mother, who passes a son his X — de novo cannot be assessed.",
    );
  });

  it('offers PM6 for review when the reference call of the parent who passes the chromosome on is shallow', () => {
    const suggestion = pm6(onX, [son('1'), mother('0/0', 5), father('0', 30)]);

    expect(suggestion?.disposition).toBe('consider');
    expect(suggestion?.evidence).toBe(
      "Called reference in the mother, who passes a son his X (de novo), parentage not confirmed: the Sample QC is not loaded, but the mother's reference call has read depth 5, below the 8 the de novo filter requires, so an inherited allele may have been missed. Phenotype highly specific for the gene (gene–phenotype match 0.72): 1 point by ClinGen's de novo points, Moderate — review before applying.",
    );
    // The other parent does not pass a son his X: only an ALT call there counts against de novo.
    expect(pm6(onX, [son('1'), mother('0/0', 30), father('0', 3)])?.disposition).toBe('applies');
  });

  it('applies PM6 to a Y variant with a reference father, though the mother has no call', () => {
    const suggestion = pm6(onY, [son('1'), father('0'), mother(undefined)]);
    expect(suggestion?.disposition).toBe('applies');
    expect(suggestion?.evidence).toBe(
      "Called reference in the father, who passes a son his Y (de novo), parentage not confirmed: the Sample QC is not loaded. Phenotype highly specific for the gene (gene–phenotype match 0.72): 1 point by ClinGen's de novo points, Moderate.",
    );
  });

  it('applies PM6 to an X variant with a reference mother, though the father has no call', () => {
    expect(pm6(onX, [son('1'), mother('0/0'), father('./.')])?.disposition).toBe('applies');
    expect(pm6(onX, [son('1/1'), mother('0/0')])?.disposition).toBe('applies');
  });

  it('says a son\'s X variant is inherited from the mother, not from "a parent"', () => {
    const suggestion = pm6(onX, [son('1'), mother('0/1'), father('0')]);
    expect(suggestion?.disposition).toBe('not_applicable');
    expect(suggestion?.evidence).toBe('Inherited from the mother, who passes a son his X — not de novo.');
  });

  it('does not call a variant shared with the father de novo on a son\'s X', () => {
    const suggestion = pm6(onX, [son('1'), mother('0/0'), father('1')]);
    expect(suggestion?.disposition).toBe('not_applicable');
    expect(suggestion?.evidence).toMatch(/^Also called in the father, who does not pass a son his X/);
  });

  it('cannot assess de novo without the parent who passes the chromosome on', () => {
    const suggestion = pm6(onY, [son('1'), mother('0/0')]);
    expect(suggestion?.disposition).toBe('not_applicable');
    expect(suggestion?.evidence).toBe("The father's genotype, who passes a son his Y, is missing — de novo cannot be assessed.");
  });

  it('asks a heterozygous call in a PAR and of a daughter, but takes a son\'s hemizygous call of either ploidy', () => {
    const inPar: AcmgVariantInput = { effect: 'missense_variant', chr: 'chrX', hemizygous_in_males: false };
    const daughter: AcmgFamilyMemberCall = { sampleId: 'P', role: 'proband', affected: true, gt: '1/1', sex: 'female' };

    expect(pm6(inPar, [son('1/1'), mother('0/0'), father('0/0')])?.disposition).toBe('consider');
    expect(pm6(onX, [daughter, mother('0/0'), father('0')])?.disposition).toBe('consider');
    expect(pm6(onX, [son('1/1'), mother('0/0')])?.disposition).toBe('applies');
  });

  it('keeps the trio rule in a PAR, for a daughter and without the backend flag', () => {
    const inPar: AcmgVariantInput = { effect: 'missense_variant', chr: 'chrX', hemizygous_in_males: false };
    expect(pm6(inPar, [son('0/1'), mother('0/0'), father('./.')])?.disposition).toBe('not_applicable');
    const daughter: AcmgFamilyMemberCall = { sampleId: 'P', role: 'proband', affected: true, gt: '0/1', sex: 'female' };
    expect(pm6(onX, [daughter, mother('0/0'), father('./.')])?.disposition).toBe('not_applicable');
    expect(pm6(onX, [daughter, mother('0/0'), father('0')])?.disposition).toBe('applies');
  });
});

// PS2 where the Sample QC confirms the parents, PM6 where it does not, at the strength ClinGen's
// de novo points (SVI recommendation) give the observation: confirmed or assumed, by how
// specific the phenotype is for the gene.
describe('evaluateAcmg — de novo strength from the Sample QC and the phenotype', () => {
  const confirmed: AcmgParentageCheck = { status: 'confirmed', message: 'Confirmed parent-child (kinship 0.250, IBS0 0.01%, 9000 sites).' };
  const trio = (
    parentage?: Record<string, AcmgParentageCheck>,
    extra: Partial<AcmgFamilyContext> = {},
    affected: { proband?: boolean; father?: boolean } = {},
  ): AcmgFamilyContext => ({
    members: [
      { sampleId: 'P', role: 'proband', affected: affected.proband ?? true, gt: '0/1' },
      { sampleId: 'F', role: 'father', affected: affected.father ?? false, gt: '0/0' },
      { sampleId: 'M', role: 'mother', affected: false, gt: '0/0' },
    ],
    parentLinks: trioLinks,
    parentage,
    ...extra,
  });
  const scored = (phenotypeScore: number): AcmgPhenotypeContext => ({ probandHpoIds: ['HP:0001250'], phenotypeScore });
  const deNovo = (family: AcmgFamilyContext, phenotype?: AcmgPhenotypeContext, variant: AcmgVariantInput = { effect: 'missense_variant' }) => {
    const suggestions = evaluateAcmg(variant, undefined, phenotype, family);
    return { ps2: find(suggestions, 'PS2'), pm6: find(suggestions, 'PM6') };
  };
  const bothConfirmed = { F: confirmed, M: confirmed };

  it('applies PS2 where the Sample QC confirms both parents, at the strength the phenotype gives', () => {
    const { ps2, pm6 } = deNovo(trio(bothConfirmed), scored(0.72));

    expect(ps2).toEqual({
      code: 'PS2',
      strength: 'strong',
      disposition: 'applies',
      evidence:
        "Called reference in both sequenced parents (de novo), maternity and paternity confirmed by the Sample QC. Phenotype highly specific for the gene (gene–phenotype match 0.72): 2 points by ClinGen's de novo points, Strong.",
    });
    expect(pm6).toMatchObject({
      disposition: 'not_applicable',
      evidence: 'Maternity and paternity confirmed by the Sample QC: PS2, not PM6.',
    });
  });

  it.each([
    [0.72, 'strong', 'moderate'],
    [0.6, 'strong', 'moderate'],
    [0.45, 'moderate', 'supporting'],
    [0.3, 'moderate', 'supporting'],
    [0.12, 'supporting', null],
  ] as const)('scores a phenotype match of %s: PS2 %s, PM6 %s', (score, ps2Strength, pm6Strength) => {
    expect(deNovo(trio(bothConfirmed), scored(score)).ps2).toMatchObject({ strength: ps2Strength, disposition: 'applies' });
    const pm6 = deNovo(trio(), scored(score)).pm6;
    if (pm6Strength) {
      expect(pm6).toMatchObject({ strength: pm6Strength, disposition: 'applies' });
    } else {
      // 0.25 points: below Supporting, offered for review with further cases.
      expect(pm6).toMatchObject({ strength: 'supporting', disposition: 'consider' });
      expect(pm6?.evidence).toMatch(
        /0\.25 points by ClinGen's de novo points, below the 0\.5 of Supporting: apply only with further de novo cases in unrelated patients — review before applying\.$/,
      );
    }
  });

  it('offers a de novo variant for review where the phenotype is not shown consistent with the gene', () => {
    const { ps2 } = deNovo(trio(bothConfirmed), scored(0));
    expect(ps2).toMatchObject({ strength: 'supporting', disposition: 'consider' });
    expect(ps2?.evidence).toMatch(/not shown consistent with the gene .*0 points .* apply only where the phenotype fits the gene/);
  });

  it('leaves the strength to the analyst where the phenotype is not scored, and says why', () => {
    const cases: Array<[AcmgPhenotypeContext | undefined, string]> = [
      [undefined, 'the proband has no HPO terms'],
      [{ probandHpoUnavailable: true }, "the family's HPO terms could not be loaded"],
      [{ probandHpoIds: ['HP:0001250'] }, 'there is no gene–phenotype match score for the gene'],
    ];
    for (const [phenotype, why] of cases) {
      const { ps2 } = deNovo(trio(bothConfirmed), phenotype);
      expect(ps2).toMatchObject({ strength: 'moderate', disposition: 'consider' });
      expect(ps2?.evidence).toContain(`The phenotype's specificity for the gene is not assessed (${why}): set the strength by ClinGen's de novo points`);
      expect(deNovo(trio(), phenotype).pm6).toMatchObject({ strength: 'supporting', disposition: 'consider' });
    }
  });

  it('assumes de novo (PM6) where the Sample QC does not confirm a parent, and says why', () => {
    const warned: AcmgParentageCheck = { status: 'unconfirmed', message: 'Too few shared sites to assess relatedness.' };
    const cases: Array<[AcmgFamilyContext, string]> = [
      [trio(), 'the Sample QC is not loaded'],
      [trio(undefined, { parentageUnavailable: true }), 'the Sample QC could not be loaded'],
      [trio({ F: confirmed }), 'the Sample QC has no parent-child check of the proband and the mother'],
      [trio({ F: confirmed, M: warned }), "the Sample QC's check of the proband and the mother is not a pass (Too few shared sites to assess relatedness.)"],
    ];
    for (const [family, why] of cases) {
      const { ps2, pm6 } = deNovo(family, scored(0.72));
      expect(pm6).toMatchObject({ strength: 'moderate', disposition: 'applies' });
      expect(pm6?.evidence).toContain(`(de novo), parentage not confirmed: ${why}.`);
      expect(ps2).toEqual({
        code: 'PS2',
        strength: 'strong',
        disposition: 'not_applicable',
        evidence: `Parentage not confirmed (${why}): PM6, not PS2.`,
      });
    }
  });

  it('argues against both where the Sample QC finds a parent is not the parent', () => {
    const refuted: AcmgParentageCheck = { status: 'refuted', message: 'Recorded parent-child but genotypes look unrelated.' };
    const { ps2, pm6 } = deNovo(trio({ F: refuted, M: confirmed }), scored(0.72));
    const evidence =
      'Called reference in both sequenced parents, but the Sample QC finds the proband and the father are not parent and child (Recorded parent-child but genotypes look unrelated.) — resolve the Sample QC before assessing de novo.';
    expect(ps2).toMatchObject({ disposition: 'contraindicated', evidence });
    expect(pm6).toMatchObject({ disposition: 'contraindicated', evidence });
  });

  it("needs only the mother's parentage for a son's X variant", () => {
    const son: AcmgFamilyContext = {
      members: [
        { sampleId: 'P', role: 'proband', affected: true, gt: '1', sex: 'male' },
        { sampleId: 'M', role: 'mother', affected: false, gt: '0/0', sex: 'female' },
        { sampleId: 'F', role: 'father', affected: false, gt: '0', sex: 'male' },
      ],
      parentLinks: trioLinks,
      parentage: { M: confirmed },
    };
    const { ps2 } = deNovo(son, scored(0.72), { effect: 'missense_variant', chr: 'chrX', hemizygous_in_males: true });
    expect(ps2).toMatchObject({ strength: 'strong', disposition: 'applies' });
    expect(ps2?.evidence).toMatch(/^Called reference in the mother, who passes a son his X \(de novo\), maternity confirmed by the Sample QC\./);
  });

  it('offers a de novo variant for review in a proband not recorded as affected or with an affected parent', () => {
    const unaffected = deNovo(trio(bothConfirmed, {}, { proband: false }), scored(0.72)).ps2;
    expect(unaffected).toMatchObject({ strength: 'strong', disposition: 'consider' });
    expect(unaffected?.evidence).toContain(', but the proband is not recorded as affected.');

    const familyHistory = deNovo(trio(bothConfirmed, {}, { father: true }), scored(0.72)).ps2;
    expect(familyHistory).toMatchObject({ disposition: 'consider' });
    expect(familyHistory?.evidence).toContain(
      ', but the father is recorded as affected, and the de novo criteria assume no family history.',
    );
  });

  it("reads ClinGen's points as strengths and the match score as the phenotype's tier", () => {
    expect([4, 2, 1.5, 1, 0.5, 0.25, 0].map(deNovoStrength)).toEqual([
      'very_strong',
      'strong',
      'moderate',
      'moderate',
      'supporting',
      null,
      null,
    ]);
    expect([0.6, 0.59, 0.3, 0.29, 0.01, 0].map((score) => deNovoPhenotypeTier({ phenotypeScore: score })?.tier)).toEqual([
      'highly_specific',
      'consistent',
      'consistent',
      'heterogeneous',
      'heterogeneous',
      'not_consistent',
    ]);
    expect(deNovoPhenotypeTier({ phenotypeScore: null })).toBeNull();
    expect(deNovoPhenotypeTier(undefined)).toBeNull();
  });
});

describe('evaluateAcmg — in-silico availability', () => {
  it('rules out PP3/BP4 when no in-silico prediction is available', () => {
    const suggestions = evaluateAcmg({ effect: 'missense_variant' });
    expect(find(suggestions, 'PP3')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'BP4')?.disposition).toBe('not_applicable');
  });

  it('reads the AlphaMissense class the variant is served with when REVEL and SpliceAI do not decide', () => {
    // As the API serves it: the class as a field of its own (the value the classification's
    // evidence snapshot freezes), and again in annotation_extra under the annotation's key.
    // The evaluator read `annotation_extra.alphamissense_class`, which no variant holds, so
    // it never found a class and ruled PP3 and BP4 out.
    const served = {
      effect: 'missense_variant',
      alpha_missense_class: 'likely_pathogenic',
      annotation_extra: { alpha_missense_class: 'likely_pathogenic' },
    };
    expect(find(evaluateAcmg(served), 'PP3')).toEqual({
      code: 'PP3',
      strength: 'supporting',
      evidence: 'AlphaMissense class: likely pathogenic.',
      disposition: 'applies',
    });
    const benign = evaluateAcmg({
      effect: 'missense_variant',
      alpha_missense_class: 'likely_benign',
      spliceai_max: 0.01,
    });
    expect(find(benign, 'BP4')).toMatchObject({ strength: 'supporting', disposition: 'applies' });
    // REVEL still decides first.
    const revel = evaluateAcmg({
      effect: 'missense_variant',
      revel: 0.1,
      spliceai_max: 0.01,
      alpha_missense_class: 'likely_pathogenic',
    });
    expect(find(revel, 'BP4')?.disposition).toBe('applies');
    expect(find(revel, 'PP3')?.disposition).toBe('contraindicated');
  });

  it('leaves PP3 and BP4 open on an ambiguous AlphaMissense class, a prediction that does not decide', () => {
    // As a REVEL score between the thresholds does. An ambiguous class read as no prediction,
    // which ruled PP3 and BP4 out as "No in-silico predictions available.".
    const suggestions = evaluateAcmg({ effect: 'missense_variant', alpha_missense_class: 'ambiguous' });
    expect(find(suggestions, 'PP3')).toBeUndefined();
    expect(find(suggestions, 'BP4')).toBeUndefined();
    const greyRevel = evaluateAcmg({ effect: 'missense_variant', revel: 0.5 });
    expect([find(greyRevel, 'PP3'), find(greyRevel, 'BP4')]).toEqual([undefined, undefined]);
  });

  it('does not override indeterminate REVEL or elevated SpliceAI with AlphaMissense BP4', () => {
    // REVEL in the grey zone must not be overridden by AlphaMissense likely_benign or likely_pathogenic.
    const greyWithAmBenign = evaluateAcmg({
      effect: 'missense_variant',
      revel: 0.5,
      spliceai_max: 0.01,
      alpha_missense_class: 'likely_benign',
    });
    expect(find(greyWithAmBenign, 'BP4')).toBeUndefined();
    expect(find(greyWithAmBenign, 'PP3')).toBeUndefined();

    // AlphaMissense likely_benign must not emit BP4 when SpliceAI is above SPLICEAI_NO_IMPACT (0.10).
    const spliceElevated = evaluateAcmg({
      effect: 'missense_variant',
      spliceai_max: 0.15,
      alpha_missense_class: 'likely_benign',
    });
    expect(find(spliceElevated, 'BP4')).toBeUndefined();
  });

  it('does not emit duplicate not_applicable criteria for compound VEP effects', () => {
    const suggestions = evaluateAcmg({
      effect: 'missense_variant&splice_acceptor_variant',
      gene_missense_z: 4.5,
    });
    const pp2Entries = suggestions.filter((s) => s.code === 'PP2');
    expect(pp2Entries).toHaveLength(1);
    expect(pp2Entries[0].disposition).toBe('consider');

    const inframeMissense = evaluateAcmg({
      effect: 'inframe_deletion&missense_variant',
    });
    const pm4Entries = inframeMissense.filter((s) => s.code === 'PM4');
    expect(pm4Entries).toHaveLength(1);
    expect(pm4Entries[0].disposition).toBe('consider');
  });

  it('reports proband absence cleanly instead of missing parental genotypes when proband is 0/0', () => {
    const suggestions = evaluateAcmg(
      { effect: 'missense_variant' },
      undefined,
      undefined,
      {
        members: [
          { sampleId: 'P', role: 'proband', affected: true, gt: '0/0', dp: 30 },
          { sampleId: 'F', role: 'father', affected: false, gt: '0/0', dp: 30 },
          { sampleId: 'M', role: 'mother', affected: false, gt: '0/0', dp: 30 },
        ],
        parentLinks: [
          { childId: 'P', parentId: 'F', role: 'father' },
          { childId: 'P', parentId: 'M', role: 'mother' },
        ],
      },
    );
    expect(find(suggestions, 'PS2')).toMatchObject({
      disposition: 'not_applicable',
      evidence: 'Proband does not carry the variant — not de novo.',
    });
    expect(find(suggestions, 'PM6')).toMatchObject({
      disposition: 'not_applicable',
      evidence: 'Proband does not carry the variant — not de novo.',
    });
  });

  it('resolves de novo across same-individual samples for proband and parents', () => {
    const personOf = { P1: 'P1', P2: 'P1', F1: 'F1', F2: 'F1', M: 'M' };
    const parentLinks = [
      { childId: 'P1', parentId: 'F1', role: 'father' as const },
      { childId: 'P1', parentId: 'M', role: 'mother' as const },
    ];
    // Father carries ALT in F2 while F1 is 0/0 -> inherited, not de novo.
    const inherited = evaluateAcmg(
      { effect: 'missense_variant' },
      undefined,
      undefined,
      {
        members: [
          { sampleId: 'P1', role: 'proband', affected: true, gt: '0/1', dp: 30 },
          { sampleId: 'F1', role: 'father', affected: false, gt: '0/0', dp: 30 },
          { sampleId: 'F2', role: 'relative', affected: false, gt: '0/1', dp: 30 },
          { sampleId: 'M', role: 'mother', affected: false, gt: '0/0', dp: 30 },
        ],
        parentLinks,
        personOf,
      },
    );
    expect(find(inherited, 'PM6')).toMatchObject({
      disposition: 'not_applicable',
      evidence: 'Inherited from a parent — not de novo.',
    });

    // Proband carries ALT in P2 (P1 missing) and father is 0/0 in F2 (F1 missing) -> de novo!
    const deNovoMultiSample = evaluateAcmg(
      { effect: 'missense_variant' },
      undefined,
      { phenotypeScore: 0.72, probandHpoIds: ['HP:0001250'] },
      {
        members: [
          { sampleId: 'P1', role: 'proband', affected: true, gt: './.' },
          { sampleId: 'P2', role: 'relative', affected: false, gt: '0/1', dp: 30 },
          { sampleId: 'F1', role: 'father', affected: false, gt: './.' },
          { sampleId: 'F2', role: 'relative', affected: false, gt: '0/0', dp: 30 },
          { sampleId: 'M', role: 'mother', affected: false, gt: '0/0', dp: 30 },
        ],
        parentLinks,
        personOf,
      },
    );
    expect(find(deNovoMultiSample, 'PM6')?.disposition).toBe('applies');
  });
});

describe('buildInitialSelections', () => {
  it('auto-accepts an "applies" suggestion', () => {
    const selections = buildInitialSelections([
      { code: 'PVS1', strength: 'very_strong', evidence: 'x', disposition: 'applies' },
    ]);
    expect(selections[0]).toMatchObject({ code: 'PVS1', accepted: true, autoSuggested: true });
  });

  it('surfaces a "consider" suggestion unchecked', () => {
    const selections = buildInitialSelections([
      { code: 'PM4', strength: 'moderate', evidence: 'x', disposition: 'consider' },
    ]);
    expect(selections[0]).toMatchObject({ code: 'PM4', accepted: false, autoSuggested: true });
  });

  it('flags a "contraindicated" suggestion unchecked', () => {
    const selections = buildInitialSelections([
      { code: 'BP4', strength: 'supporting', evidence: 'x', disposition: 'contraindicated' },
    ]);
    expect(selections[0]).toMatchObject({
      code: 'BP4',
      accepted: false,
      autoSuggested: false,
      contraindicated: true,
    });
  });

  // Two criteria never applied together are never both checked.
  it('keeps one criterion of an exclusive pair checked: the first listed, the stronger, or a saved one', () => {
    const accepted = (selections: ReturnType<typeof buildInitialSelections>) =>
      selections.filter((selection) => selection.accepted).map((selection) => selection.code);

    // Both suggested: PVS1 is listed first and scores more than PP3.
    expect(
      accepted(
        buildInitialSelections([
          { code: 'PVS1', strength: 'very_strong', evidence: 'x', disposition: 'applies' },
          { code: 'PP3', strength: 'supporting', evidence: 'x', disposition: 'applies' },
        ]),
      ),
    ).toEqual(['PVS1']);
    // The stronger one, though listed second.
    expect(
      accepted(
        resolveExclusiveCriteria([
          { code: 'PP3', strength: 'supporting', accepted: true, autoSuggested: true },
          { code: 'BP4', strength: 'strong', accepted: true, autoSuggested: true },
        ]),
      ),
    ).toEqual(['BP4']);
    // A saved criterion over a fresh suggestion, whatever it scores.
    const kept = buildInitialSelections(
      [{ code: 'PS2', strength: 'strong', evidence: 'fresh', disposition: 'applies' }],
      [{ code: 'PM6', strength: 'supporting', accepted: true, autoSuggested: false }],
    );
    expect(accepted(kept)).toEqual(['PM6']);
    expect(kept.find((selection) => selection.code === 'PS2')).toMatchObject({ accepted: false, autoSuggested: true });
  });

  // PM1 and PP3 together count at most Strong (4 points); either alone keeps its strength.
  it('keeps PM1 and PP3 within Strong together, lowering or unchecking the one not kept', () => {
    const pp3 = (selections: ReturnType<typeof buildInitialSelections>) => selections.find((selection) => selection.code === 'PP3');
    // PM1 set to Moderate beside a checked PP3 Strong: PP3 lowered to Moderate (2 + 2 = 4).
    const lowered = fitCappedCriteria(
      [
        { code: 'PM1', strength: 'moderate', accepted: true, autoSuggested: false },
        { code: 'PP3', strength: 'strong', accepted: true, autoSuggested: true },
      ],
      'PM1',
    );
    expect(pp3(lowered)).toMatchObject({ accepted: true, strength: 'moderate' });

    // PM1 set to Strong leaves PP3 no room: unchecked, and blocked while PM1 stays Strong.
    const pm1Strong = { code: 'PM1' as const, strength: 'strong' as const, accepted: true, autoSuggested: false };
    const fitted = fitCappedCriteria(
      [pm1Strong, { code: 'PP3', strength: 'supporting', accepted: true, autoSuggested: true }],
      'PM1',
    );
    expect(pp3(fitted)).toMatchObject({ accepted: false });
    expect(criteriaBlocking('PP3', { PM1: pm1Strong })).toEqual(['PM1']);
    expect(criteriaBlocking('PP3', { PM1: { ...pm1Strong, strength: 'moderate' } })).toEqual([]);
    // Alone, PM1 keeps any strength it allows.
    expect(fitCappedCriteria([{ ...pm1Strong, strength: 'very_strong' }], 'PM1')[0]).toMatchObject({
      accepted: true,
      strength: 'very_strong',
    });
  });

  it('preserves a saved selection over a fresh suggestion', () => {
    const selections = buildInitialSelections(
      [{ code: 'PVS1', strength: 'strong', evidence: 'fresh', disposition: 'applies' }],
      [{ code: 'PVS1', strength: 'very_strong', accepted: true, autoSuggested: false }],
    );
    expect(selections).toHaveLength(1);
    expect(selections[0]).toMatchObject({ accepted: true, strength: 'very_strong' });
  });

  // The annotation moved under a saved classification: what the analyst decided stays as it was
  // saved, and each criterion is marked by what CoGA suggests now.
  it('marks a saved classification by what CoGA suggests now, and checks nothing of its own', () => {
    const selections = buildInitialSelections(
      [
        { code: 'PM1', strength: 'moderate', evidence: 'In a domain.', disposition: 'consider' },
        { code: 'BP4', strength: 'supporting', evidence: 'REVEL 0.80.', disposition: 'contraindicated' },
        { code: 'PVS1', strength: 'very_strong', evidence: 'Null variant.', disposition: 'applies' },
      ],
      [
        { code: 'PM2', strength: 'supporting', accepted: true, evidence: 'Rare.', autoSuggested: true },
        { code: 'PM1', strength: 'strong', accepted: true, note: 'Hotspot.', autoSuggested: false },
        { code: 'BP4', strength: 'moderate', accepted: false, evidence: 'REVEL 0.10.', autoSuggested: true },
      ],
    );
    const byCode = Object.fromEntries(selections.map((selection) => [selection.code, selection]));

    // Suggested when it was saved, not any more.
    expect(byCode.PM2).toMatchObject({ accepted: true, strength: 'supporting', evidence: 'Rare.', autoSuggested: false });
    // The analyst's own, which CoGA suggests now: its missing evidence is filled in.
    expect(byCode.PM1).toMatchObject({
      accepted: true,
      strength: 'strong',
      note: 'Hotspot.',
      evidence: 'In a domain.',
      autoSuggested: true,
    });
    // A suggestion the analyst left, which the data argue against now.
    expect(byCode.BP4).toMatchObject({
      accepted: false,
      strength: 'moderate',
      evidence: 'REVEL 0.10.',
      autoSuggested: false,
      contraindicated: true,
    });
    // One the saved classification does not hold: offered, never checked for the analyst.
    expect(byCode.PVS1).toMatchObject({ accepted: false, strength: 'very_strong', autoSuggested: true });
  });
});

// BS2 asks for a healthy adult where full penetrance is expected. Where a homozygote without the
// disorder is expected (the gene is on the current gene penetrance list, or ClinVar classifies the
// variant with low penetrance), it is offered at supporting strength for review, never applied.
describe('evaluateAcmg BS2 with reduced penetrance', () => {
  const RECESSIVE = { modesOfInheritance: ['Autosomal recessive'] };
  const onTheList = {
    gene_symbol: 'PENA',
    hgnc_id: null,
    hpo_diseases: [{ id: 'OMIM:100001', name: 'Disorder one', association: 'MENDELIAN' }],
    panelapp_panels: [{ id: 7, name: 'Panel seven', version: '2.3' }],
  };
  const homozygotes = { effect: 'missense_variant', gnomad_af: 0.001, gnomad_hom_count: 3 };

  it('applies BS2 at strong strength in a recessive gene the list does not name', () => {
    const bs2 = find(evaluateAcmg(homozygotes, RECESSIVE), 'BS2');

    expect([bs2?.strength, bs2?.disposition]).toEqual(['strong', 'applies']);
  });

  it.each<[string, AcmgVariantInput, string]>([
    [
      'a gene on the list',
      { gene_incomplete_penetrance: onTheList },
      'the gene is known for incomplete penetrance (HPO, PanelApp)',
    ],
    [
      'ClinVar low penetrance',
      { clinvar: 'Pathogenic,_low_penetrance' },
      'ClinVar classifies it with low penetrance',
    ],
    [
      'both',
      { gene_incomplete_penetrance: { ...onTheList, panelapp_panels: [] }, clinvar: 'Likely_pathogenic,_low_penetrance' },
      'the gene is known for incomplete penetrance (HPO) and ClinVar classifies it with low penetrance',
    ],
  ])('only offers BS2 for review for %s', (_what, extra, reason) => {
    const bs2 = find(evaluateAcmg({ ...homozygotes, ...extra }, RECESSIVE), 'BS2');

    expect([bs2?.strength, bs2?.disposition]).toEqual(['supporting', 'consider']);
    expect(bs2?.evidence).toBe(
      `3 homozygote(s) in gnomAD, but ${reason}: a homozygote without the disorder is not unexpected.`,
    );
  });

  it('still rules BS2 out when gnomAD counts no homozygote', () => {
    const bs2 = find(
      evaluateAcmg({ ...homozygotes, gnomad_hom_count: 0, gene_incomplete_penetrance: onTheList }, RECESSIVE),
      'BS2',
    );

    expect(bs2?.disposition).toBe('not_applicable');
  });
});

// A lookup that failed is unknown, not a negative finding: the criteria that read it
// say so, and are surfaced for review rather than silently changed.
describe('evaluateAcmg when a lookup failed', () => {
  it('does not call the LOF mechanism unconfirmed when the gene profile could not be loaded', () => {
    const pvs1 = find(evaluateAcmg({ effect: 'stop_gained', lof: 'HC' }, { unavailable: true }), 'PVS1');

    expect(pvs1?.disposition).toBe('consider');
    expect(pvs1?.evidence).toMatch(/the gene profile could not be loaded, so its LOF mechanism .* is not assessed/);
    expect(pvs1?.evidence).not.toMatch(/unconfirmed/);
  });

  it('asks to confirm the inheritance mode for BS2 when the gene profile could not be loaded', () => {
    const bs2 = find(
      evaluateAcmg({ effect: 'missense_variant', gnomad_af: 0.001, gnomad_hom_count: 3 }, { unavailable: true }),
      'BS2',
    );

    expect(bs2?.disposition).toBe('consider');
    expect(bs2?.evidence).toMatch(/the gene profile could not be loaded: confirm inheritance mode/);
  });

  it.each([
    ['the gene profile', { unavailable: true }, { probandHpoIds: ['HP:1'] }, "the gene's HPO associations"],
    ['the HPO terms', { geneHpoIds: ['HP:1'] }, { probandHpoUnavailable: true }, "the family's HPO terms"],
  ])('offers PP4 for review, not as no match, when %s could not be loaded', (_what, gene, phenotype, missing) => {
    const pp4 = find(evaluateAcmg({ effect: 'missense_variant' }, gene, phenotype), 'PP4');

    expect(pp4?.disposition).toBe('consider');
    expect(pp4?.evidence).toBe(`Not assessed: ${missing} could not be loaded. Review the phenotype match by hand.`);
  });

  it('still applies PP4 from a phenotype score, which needs neither lookup', () => {
    const pp4 = find(
      evaluateAcmg({ effect: 'missense_variant' }, { unavailable: true }, { probandHpoUnavailable: true, phenotypeScore: 0.7 }),
      'PP4',
    );

    expect(pp4?.disposition).toBe('applies');
    expect(pp4?.strength).toBe('moderate');
  });
});

// PP2: a missense variant in a gene with few benign missense variants, in which missense variants
// are a common mechanism of disease. gnomAD's missense Z stands in for the first half (3.09 or
// more); the second half is the analyst's judgement, so PP2 is offered for review, never applied.
// The missense Z is the gene profile's, else the VCF's own MISSENSE_Z, and the suggestion says
// which it read (the owner's decision of 2026-10-28).
describe('evaluateAcmg — PP2 from the gene missense Z', () => {
  const REVIEW =
    'Whether missense variants are a common mechanism of disease in this gene is your judgement — review before applying.';
  const pp2 = (variant: AcmgVariantInput) => find(evaluateAcmg(variant), 'PP2');

  it('offers PP2 for review, reading the gene profile', () => {
    const suggestion = pp2({ effect: 'missense_variant', gene_missense_z: 3.521 });
    expect(suggestion).toEqual({
      code: 'PP2',
      strength: 'supporting',
      disposition: 'consider',
      evidence:
        'Missense variant in a gene with gnomAD missense Z 3.52 (from the gene profile), 3.09 or more: ' +
        `few benign missense variants. ${REVIEW}`,
    });
    // Never ticked for the analyst: PP2 counts only once they accept it.
    const [selection] = buildInitialSelections([suggestion!]);
    expect(selection).toMatchObject({ code: 'PP2', accepted: false, autoSuggested: true });
  });

  it("reads the VCF's MISSENSE_Z when the gene profile holds none, and says so", () => {
    for (const gene_missense_z of [null, undefined]) {
      const suggestion = pp2({ effect: 'missense_variant', gene_missense_z, annotation_extra: { gene_missense_z: 4.2 } });
      expect(suggestion?.disposition).toBe('consider');
      expect(suggestion?.evidence).toBe(
        "Missense variant in a gene with gnomAD missense Z 4.20 (from the VCF's MISSENSE_Z: the gene profile " +
          `holds none), 3.09 or more: few benign missense variants. ${REVIEW}`,
      );
    }
  });

  it('reads the gene profile first, whatever the VCF holds', () => {
    // Below the threshold in the gene profile: no PP2, though the VCF's value is above it.
    expect(
      pp2({ effect: 'missense_variant', gene_missense_z: 2.5, annotation_extra: { gene_missense_z: 4.2 } }),
    ).toBeUndefined();
    // Above it in the gene profile: PP2 reads the gene profile's value, not the VCF's.
    expect(
      pp2({ effect: 'missense_variant', gene_missense_z: 3.6, annotation_extra: { gene_missense_z: 1.1 } })?.evidence,
    ).toMatch(/^Missense variant in a gene with gnomAD missense Z 3\.60 \(from the gene profile\), /);
  });

  it('starts at a missense Z of 3.09', () => {
    expect(pp2({ effect: 'missense_variant', gene_missense_z: 3.09 })?.disposition).toBe('consider');
    expect(pp2({ effect: 'missense_variant', gene_missense_z: 3.089 })).toBeUndefined();
    expect(pp2({ effect: 'missense_variant', annotation_extra: { gene_missense_z: 3.09 } })?.disposition).toBe(
      'consider',
    );
    expect(pp2({ effect: 'missense_variant', annotation_extra: { gene_missense_z: 3.089 } })).toBeUndefined();
    // Without a missense Z from either, PP2 is left unmarked.
    expect(pp2({ effect: 'missense_variant' })).toBeUndefined();
  });

  it('reads a missense Z only as a finite number', () => {
    for (const value of [Number.POSITIVE_INFINITY, Number.NaN]) {
      expect(pp2({ effect: 'missense_variant', gene_missense_z: value })).toBeUndefined();
      expect(pp2({ effect: 'missense_variant', annotation_extra: { gene_missense_z: value } })).toBeUndefined();
    }
    // A value of another type in the VCF's field is not read as a number.
    for (const value of ['4.2', true, null, { z: 4.2 }]) {
      expect(pp2({ effect: 'missense_variant', annotation_extra: { gene_missense_z: value } })).toBeUndefined();
    }
    // A gene profile value that is no number falls back to the VCF's, as one that is absent.
    expect(
      pp2({ effect: 'missense_variant', gene_missense_z: Number.NaN, annotation_extra: { gene_missense_z: 4.2 } })
        ?.evidence,
    ).toMatch(/from the VCF's MISSENSE_Z/);
  });

  it('suggests PP2 for a missense variant only', () => {
    for (const effect of ['stop_gained', 'synonymous_variant', 'inframe_deletion', 'splice_region_variant']) {
      // These rule PP2 out: the consequence decides, whatever the gene's missense Z.
      const suggestions = evaluateAcmg({ effect, gene_missense_z: 5, annotation_extra: { gene_missense_z: 5 } });
      expect(suggestions.filter((s) => s.code === 'PP2').map((s) => s.disposition)).toEqual(['not_applicable']);
    }
    for (const effect of ['5_prime_UTR_variant', 'intergenic_variant', undefined]) {
      expect(pp2({ effect, gene_missense_z: 5, annotation_extra: { gene_missense_z: 5 } })).toBeUndefined();
    }
    // A missense term beside another counts, as it does for the evidence snapshot.
    expect(pp2({ effect: 'missense_variant&splice_region_variant', gene_missense_z: 5 })?.disposition).toBe(
      'consider',
    );
  });
});
