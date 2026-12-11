import { describe, expect, it } from 'vitest';

import { evaluateMitoAcmg } from '../evaluateMito';
import type { AcmgVariantInput } from '../evaluate';
import type { AcmgCriterionCode, AcmgMitoContext, AcmgSuggestion } from '../types';

function find(suggestions: AcmgSuggestion[], code: AcmgCriterionCode) {
  return suggestions.find((s) => s.code === code);
}
function codes(suggestions: AcmgSuggestion[]): AcmgCriterionCode[] {
  return suggestions.map((s) => s.code);
}

const baseVariant: AcmgVariantInput = { effect: 'missense_variant', gene: 'MT-ND1' };

describe('evaluateMitoAcmg', () => {
  it('applies PVS1 for a LOF variant in a protein-coding mt gene', () => {
    const variant: AcmgVariantInput = { effect: 'stop_gained', gene: 'MT-ND5' };
    const mito: AcmgMitoContext = { category: 'protein coding' };
    expect(find(evaluateMitoAcmg(variant, mito), 'PVS1')?.disposition).toBe('applies');
  });

  it('rules out PVS1 for a tRNA/rRNA/control locus', () => {
    const variant: AcmgVariantInput = { effect: 'stop_gained', gene: 'MT-TL1' };
    expect(find(evaluateMitoAcmg(variant, { category: 'tRNA' }), 'PVS1')?.disposition).toBe(
      'not_applicable',
    );
    expect(find(evaluateMitoAcmg(variant, { category: 'rRNA' }), 'PVS1')?.disposition).toBe(
      'not_applicable',
    );
  });

  it('uses mt-specific frequency bands (BA1 at 0.5%)', () => {
    expect(
      find(evaluateMitoAcmg({ ...baseVariant, gnomad_af: 0.01 }, { category: 'protein coding' }), 'BA1')
        ?.disposition,
    ).toBe('applies');
    // 0.05% sits in the BS1 band (≥ 2e-4, < 5e-3).
    expect(
      find(evaluateMitoAcmg({ ...baseVariant, gnomad_af: 5e-4 }, { category: 'protein coding' }), 'BS1')
        ?.disposition,
    ).toBe('applies');
    // Very rare → PM2 supporting.
    expect(
      find(evaluateMitoAcmg({ ...baseVariant, gnomad_af: 1e-5 }, { category: 'protein coding' }), 'PM2')
        ?.disposition,
    ).toBe('applies');
  });

  it('offers PM2 for review, and leaves BA1 / BS1 open, without a frequency in the annotation', () => {
    // Absent from gnomAD, or gnomAD not annotated: the annotation does not say which, so PM2 is
    // not applied as "Absent from gnomAD-MT.".
    for (const gnomad_af of [undefined, null]) {
      const suggestions = evaluateMitoAcmg(
        { ...baseVariant, gnomad_af: gnomad_af as number | undefined },
        { category: 'protein coding' },
      );
      expect(find(suggestions, 'PM2')?.disposition).toBe('consider');
      expect(find(suggestions, 'PM2')?.evidence).toContain('or gnomAD not annotated');
      expect(find(suggestions, 'BA1')).toBeUndefined();
      expect(find(suggestions, 'BS1')).toBeUndefined();
    }
  });

  it('treats a MITOMAP polymorphism as BS1 (haplogroup marker / common)', () => {
    const mito: AcmgMitoContext = { category: 'protein coding', clinicalSignificance: 'polymorphism' };
    const suggestions = evaluateMitoAcmg(baseVariant, mito);
    expect(find(suggestions, 'BS1')?.disposition).toBe('applies');
    // Offered for review, never applied (the owner's choice of 2026-11-06).
    expect(find(suggestions, 'BP6')?.disposition).toBe('consider');
  });

  it('offers PP5 / BP6 from the MITOMAP/ClinVar status for review, never applied', () => {
    // ClinGen's SVI advises against counting another source's assertion (the owner's choice of
    // 2026-11-06).
    expect(
      find(evaluateMitoAcmg(baseVariant, { clinicalSignificance: 'pathogenic' }), 'PP5')?.disposition,
    ).toBe('consider');
    expect(
      find(evaluateMitoAcmg(baseVariant, { clinicalSignificance: 'benign' }), 'BP6')?.disposition,
    ).toBe('consider');
    // The backend's likely classes (MitoDNAVariantAnnotationOut.clinical_significance).
    expect(
      find(evaluateMitoAcmg(baseVariant, { clinicalSignificance: 'likely_pathogenic' }), 'PP5')?.disposition,
    ).toBe('consider');
    expect(
      find(evaluateMitoAcmg(baseVariant, { clinicalSignificance: 'likely_benign' }), 'BP6')?.disposition,
    ).toBe('consider');
  });

  it('names the status as MITOMAP/ClinVar in the PP5 and BP6 evidence', () => {
    const pathogenic = evaluateMitoAcmg(baseVariant, { clinicalSignificance: 'pathogenic' });
    expect(find(pathogenic, 'PP5')?.evidence).toBe('MITOMAP/ClinVar reports pathogenic. Review before applying.');
    expect(find(pathogenic, 'BP6')?.evidence).toBe('MITOMAP/ClinVar reports pathogenic, not benign.');
  });

  it('reads the homoplasmic mtDNA frequency for BA1 / BS1, and both for PM2', () => {
    // gnomAD-MT or HelixMTdb annotated: BA1 and BS1 read the highest homoplasmic frequency, PM2
    // applies only when the heteroplasmic one is as rare (the owner's choice of 2026-11-06).
    const context = (homoplasmicAf: number, heteroplasmicAf: number | null): AcmgMitoContext => ({
      category: 'protein coding',
      homoplasmicAf,
      homoplasmicSource: 'gnomAD-MT',
      heteroplasmicAf,
      heteroplasmicSource: 'gnomAD-MT',
    });
    // The generic gnomAD AF (rare) is not what decides when gnomAD-MT is there.
    const common = evaluateMitoAcmg({ ...baseVariant, gnomad_af: 1e-6 }, context(0.012, 0.001));
    expect(find(common, 'BA1')?.disposition).toBe('applies');
    expect(find(common, 'BA1')?.evidence).toContain('gnomAD-MT homoplasmic frequency');
    expect(find(evaluateMitoAcmg(baseVariant, context(5e-4, 0)), 'BS1')?.disposition).toBe('applies');
    expect(find(evaluateMitoAcmg(baseVariant, context(0, 0)), 'PM2')?.disposition).toBe('applies');
    const heteroplasmic = find(evaluateMitoAcmg(baseVariant, context(0, 0.001)), 'PM2');
    expect(heteroplasmic?.disposition).toBe('consider');
    expect(heteroplasmic?.evidence).toContain('heteroplasmic frequency');
    expect(find(evaluateMitoAcmg(baseVariant, context(0, null)), 'PM2')?.disposition).toBe('consider');
  });

  // "Conflicting classifications of pathogenicity" contains "pathogenic": read as a substring,
  // it applied PP5 and argued against BP6. The backend reads it as 'uncertain'.
  it.each(['Conflicting_classifications_of_pathogenicity', 'uncertain'])(
    'suggests neither PP5 nor BP6 for a conflicting or uncertain status (%s)',
    (clinicalSignificance) => {
      const suggestions = evaluateMitoAcmg(baseVariant, { category: 'protein coding', clinicalSignificance });

      expect(find(suggestions, 'PP5')).toBeUndefined();
      expect(find(suggestions, 'BP6')).toBeUndefined();
    },
  );

  it('marks PP3/BP4 not applicable (no mt in-silico predictor)', () => {
    const suggestions = evaluateMitoAcmg(baseVariant, { category: 'protein coding' });
    expect(find(suggestions, 'PP3')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'BP4')?.disposition).toBe('not_applicable');
  });

  it('rules out de novo (maternal inheritance) and nuclear-only criteria', () => {
    const suggestions = evaluateMitoAcmg(baseVariant, { category: 'protein coding' });
    expect(find(suggestions, 'PS2')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'PM6')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'PP2')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'PM3')?.disposition).toBe('not_applicable');
  });

  it('suggests PM1 (consider) for a tRNA locus', () => {
    expect(find(evaluateMitoAcmg(baseVariant, { category: 'tRNA' }), 'PM1')?.disposition).toBe(
      'consider',
    );
  });

  it('derives PP1 from maternal segregation across affected carriers', () => {
    const mito: AcmgMitoContext = {
      category: 'protein coding',
      maternalTransmission: 'maternal_shared',
      calls: [
        { sampleId: 'P', role: 'proband', affected: true, zygosity: 'heteroplasmic', alleleFraction: 0.6 },
        { sampleId: 'M', role: 'mother', affected: true, zygosity: 'heteroplasmic', alleleFraction: 0.3 },
      ],
    };
    expect(find(evaluateMitoAcmg(baseVariant, mito), 'PP1')?.disposition).toBe('consider');
  });

  // Only 'maternal_shared' says the mother passed the variant on. 'maternal_not_observed' (the
  // mother does not carry it) and 'maternal_only' contain "maternal" too, and offered PP1.
  it.each(['maternal_not_observed', 'maternal_only', 'family_private'])(
    'does not offer PP1 when the transmission is %s',
    (maternalTransmission) => {
      const mito: AcmgMitoContext = {
        category: 'protein coding',
        maternalTransmission,
        calls: [
          { sampleId: 'P', role: 'proband', affected: true, zygosity: 'heteroplasmic', alleleFraction: 0.6 },
          { sampleId: 'S', role: 'sibling', affected: true, zygosity: 'heteroplasmic', alleleFraction: 0.4 },
        ],
      };

      expect(find(evaluateMitoAcmg(baseVariant, mito), 'PP1')?.disposition).toBe('not_applicable');
    },
  );

  it('derives BS4 when an affected maternal relative lacks the variant', () => {
    const mito: AcmgMitoContext = {
      category: 'protein coding',
      maternalTransmission: 'maternal_shared',
      calls: [
        { sampleId: 'P', personId: 'P', maternalLine: true, role: 'proband', affected: true, zygosity: 'heteroplasmic' },
        { sampleId: 'S', personId: 'S', maternalLine: true, role: 'sibling', affected: true, zygosity: 'reference' },
      ],
    };
    expect(find(evaluateMitoAcmg(baseVariant, mito), 'BS4')?.disposition).toBe('consider');
  });

  it('aggregates multi-tissue samples per person so one proband never triggers PP1 or BS4', () => {
    // Two affected tissues of the same proband (blood + muscle) are one person, not two.
    const dualCarrier: AcmgMitoContext = {
      category: 'protein coding',
      maternalTransmission: 'maternal_shared',
      calls: [
        { sampleId: 'P_BLOOD', personId: 'P', maternalLine: true, role: 'proband', affected: true, zygosity: 'heteroplasmic', alleleFraction: 0.2 },
        { sampleId: 'P_MUSCLE', personId: 'P', maternalLine: true, role: 'relative', affected: true, zygosity: 'heteroplasmic', alleleFraction: 0.8 },
        { sampleId: 'MOM', personId: 'MOM', maternalLine: true, role: 'mother', affected: false, zygosity: 'heteroplasmic', alleleFraction: 0.1 },
      ],
    };
    expect(find(evaluateMitoAcmg(baseVariant, dualCarrier), 'PP1')?.disposition).toBe('not_applicable');

    // Proband reference in blood but heteroplasmic in muscle must not trigger BS4.
    const tissueDiscordant: AcmgMitoContext = {
      category: 'protein coding',
      maternalTransmission: 'maternal_shared',
      calls: [
        { sampleId: 'P_BLOOD', personId: 'P', maternalLine: true, role: 'proband', affected: true, zygosity: 'reference', alleleFraction: 0 },
        { sampleId: 'P_MUSCLE', personId: 'P', maternalLine: true, role: 'relative', affected: true, zygosity: 'heteroplasmic', alleleFraction: 0.75 },
      ],
    };
    expect(find(evaluateMitoAcmg(baseVariant, tissueDiscordant), 'BS4')?.disposition).toBe('not_applicable');
    const pp4 = find(
      evaluateMitoAcmg(baseVariant, tissueDiscordant, { geneHpoIds: ['HP:0001250'] }, { probandHpoIds: ['HP:0001250'] }),
      'PP4',
    );
    expect(pp4?.evidence).toContain('75%');
  });

  it('excludes fathers and paternal relatives from maternal-line PP1 and BS4', () => {
    // Affected father lacking the variant and affected paternal grandmother carrying it are outside the maternal line.
    const mito: AcmgMitoContext = {
      category: 'protein coding',
      maternalTransmission: 'maternal_shared',
      calls: [
        { sampleId: 'P', personId: 'P', maternalLine: true, role: 'proband', affected: true, zygosity: 'heteroplasmic', alleleFraction: 0.6 },
        { sampleId: 'DAD', personId: 'DAD', maternalLine: false, role: 'father', affected: true, zygosity: 'reference', alleleFraction: 0 },
        { sampleId: 'PGM', personId: 'PGM', maternalLine: false, role: 'mother', affected: true, zygosity: 'heteroplasmic', alleleFraction: 0.5 },
      ],
    };
    const suggestions = evaluateMitoAcmg(baseVariant, mito);
    expect(find(suggestions, 'PP1')?.disposition).toBe('not_applicable');
    expect(find(suggestions, 'BS4')?.disposition).toBe('not_applicable');
  });

  it('applies PP4 on HPO overlap, noting proband heteroplasmy', () => {
    const mito: AcmgMitoContext = {
      category: 'protein coding',
      calls: [{ sampleId: 'P', role: 'proband', affected: true, zygosity: 'homoplasmic', alleleFraction: 0.98 }],
    };
    const suggestions = evaluateMitoAcmg(
      baseVariant,
      mito,
      { geneHpoIds: ['HP:0001250'] },
      { probandHpoIds: ['HP:0001250'] },
    );
    const pp4 = find(suggestions, 'PP4');
    expect(pp4?.disposition).toBe('applies');
    expect(pp4?.evidence).toContain('heteroplasmy');
    expect(codes(suggestions)).toContain('PP4');
  });

  // Without the gene profile or the HPO terms the overlap is unknown, not absent.
  it('offers PP4 for review when a lookup it needs failed', () => {
    const mito: AcmgMitoContext = { category: 'protein coding', calls: [] };
    const pp4 = find(
      evaluateMitoAcmg(baseVariant, mito, { geneHpoIds: ['HP:0001250'] }, { probandHpoUnavailable: true }),
      'PP4',
    );

    expect(pp4?.disposition).toBe('consider');
    expect(pp4?.evidence).toBe(
      "Not assessed: the family's HPO terms could not be loaded. Review the phenotype match by hand.",
    );
  });
});
