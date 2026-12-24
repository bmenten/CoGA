import { describe, expect, it } from 'vitest';

import type {
  CnvDosageOut,
  SnapshotClassificationDrift,
  SnapshotStructuralClassificationDrift,
} from '../../../lib/apiSchema.generated';
import { svParentCall, svParentOf } from '../../../test/svParents';
import { driftEntry, structuralDriftEntry, structuralEvidence } from '../../../test/signedAnalysisFixture';
import { cnvDosage, cnvDosageRegion } from '../../../test/variants';
import {
  describeSignedDrift,
  describeSignedStructuralDrift,
  describeSmallVariantEvidenceChange,
  describeStructuralEvidenceChange,
} from '../signedDriftWording';

// What moved in a reported variant's evidence and why its classification counted as drift, as the
// live report and the signed view word it.
describe('the drift as worded', () => {
  it('says why a classification counted as drift when the version was signed', () => {
    const item = (overrides: Partial<SnapshotClassificationDrift> & Pick<SnapshotClassificationDrift, 'status'>) =>
      driftEntry({ variant_id: 'v', ...overrides });
    expect(describeSignedDrift(item({ status: 'no_snapshot' }))).toBe(
      'no frozen evidence (not saved through ACMG classify)',
    );
    expect(describeSignedDrift(item({ status: 'variant_missing' }))).toBe('no longer present in the data');
    expect(describeSignedDrift(item({ status: 'unknown' }))).toBe('its evidence could not be compared');
    expect(describeSignedDrift(item({ status: 'drifted' }))).toBe('annotation set changed');
    expect(describeSignedDrift(item({ status: 'drifted', changed: ['annotations'] }))).toBe('annotation set changed');
    // What moved in the frozen frequencies and in-silico scores, after the ClinVar classification.
    expect(
      describeSignedDrift(
        item({
          status: 'drifted',
          clinvar_coga_from: [
            { alt: 'G', status: 'in_release', release: '2026-11-15', classification: 'Uncertain_significance', review_status: null, stars: null, conditions: [], conflicting: [], variation_id: null, included_only: false },
          ],
          clinvar_coga_to: [
            { alt: 'G', status: 'in_release', release: '2026-11-22', classification: 'Pathogenic', review_status: null, stars: null, conditions: [], conflicting: [], variation_id: null, included_only: false },
          ],
          changed: ['clinvar_coga', 'gnomad_af', 'revel', 'annotations'],
          evidence_from: { gnomad_af: 3.1e-5, revel: 0.412 },
          evidence_to: { gnomad_af: 0.012, revel: 0.951 },
        }),
      ),
    ).toBe(
      'ClinVar 2026-11-15: Uncertain significance → ClinVar 2026-11-22: Pathogenic; gnomAD AF 3.10e-5 → 0.012; REVEL 0.412 → 0.951',
    );
    // The gnomAD datasets the callset was annotated with, which PM2 reads, by name.
    expect(
      describeSignedDrift(
        item({
          status: 'drifted',
          changed: ['gnomad_annotated', 'annotations'],
          evidence_from: { gnomad_annotated: ['exomes', 'genomes'] },
          evidence_to: { gnomad_annotated: null },
        }),
      ),
    ).toBe('gnomAD datasets exomes and genomes → n/a');
  });

  it('names what moved in a small-variant classification’s frozen values', () => {
    expect(
      describeSmallVariantEvidenceChange(
        ['transcript_id', 'revel', 'sift', 'gnomad_hom_count'],
        { transcript_id: 'ENST00000000001', revel: null, sift: 'tolerated(0.2)', gnomad_hom_count: 0 },
        { transcript_id: 'ENST00000000002', revel: 0.7, sift: 'deleterious(0.01)', gnomad_hom_count: 2 },
      ),
    ).toBe(
      'primary transcript ENST00000000001 → ENST00000000002; gnomAD homozygotes 0 → 2; REVEL n/a → 0.700; ' +
        'SIFT tolerated(0.2) → deleterious(0.01)',
    );
    // Two values that differ past the digits the report writes are written in full.
    expect(describeSmallVariantEvidenceChange(['revel'], { revel: 0.4121 }, { revel: 0.4124 })).toBe(
      'REVEL 0.4121 → 0.4124',
    );
    // Only the annotation set moved: nothing to name.
    expect(describeSmallVariantEvidenceChange(['annotations'], {}, {})).toBeNull();
    expect(describeSmallVariantEvidenceChange(['revel'], null, null)).toBe('REVEL n/a → n/a');
  });

  it('names a moved consequence, LoF call or gene missense Z, in the order a reviewer reads them', () => {
    // A missense variant called a stop gained now: the missense Z is read for no other
    // variant, so it is gone, not moved.
    expect(
      describeSmallVariantEvidenceChange(
        ['effect', 'impact', 'lof', 'revel', 'gene_missense_z', 'annotations'],
        { effect: 'missense_variant', impact: 'MODERATE', lof: null, revel: 0.412, gene_missense_z: 2.95 },
        { effect: 'stop_gained', impact: 'HIGH', lof: 'HC', revel: 0.951 },
      ),
    ).toBe(
      'consequence missense_variant → stop_gained; impact MODERATE → HIGH; LoF n/a → HC; REVEL 0.412 → 0.951; ' +
        'gnomAD missense Z 2.95 → n/a',
    );
    // Two values that differ past the two digits a missense Z is written with are written in full.
    expect(describeSmallVariantEvidenceChange(['gene_missense_z'], { gene_missense_z: 3.091 }, { gene_missense_z: 3.089 })).toBe(
      'gnomAD missense Z 3.091 → 3.089',
    );
  });

  it('names the source of a missense Z read from elsewhere', () => {
    const profile = { gene_missense_z: 3.52, gene_missense_z_source: 'gene_profile' };
    // The same value, read from the VCF now that the gene profile holds none.
    expect(
      describeSmallVariantEvidenceChange(['gene_missense_z_source'], profile, {
        gene_missense_z: 3.52,
        gene_missense_z_source: 'vcf',
      }),
    ).toBe('gnomAD missense Z 3.52 (gene profile) → 3.52 (VCF)');
    // The value and its source.
    expect(
      describeSmallVariantEvidenceChange(
        ['gene_missense_z', 'gene_missense_z_source'],
        { gene_missense_z: 4.2, gene_missense_z_source: 'vcf' },
        profile,
      ),
    ).toBe('gnomAD missense Z 4.20 (VCF) → 3.52 (gene profile)');
    // Gone with the missense consequence: neither is read now.
    expect(
      describeSmallVariantEvidenceChange(['effect', 'gene_missense_z', 'gene_missense_z_source'], profile, {
        effect: 'stop_gained',
      }),
    ).toBe('consequence n/a → stop_gained; gnomAD missense Z 3.52 (gene profile) → n/a');
    // Only the value moved: as before, without the source.
    expect(
      describeSmallVariantEvidenceChange(['gene_missense_z'], profile, { ...profile, gene_missense_z: 2.95 }),
    ).toBe('gnomAD missense Z 3.52 → 2.95');
  });

  it('says why an SV/CNV classification counted as drift when the version was signed', () => {
    const evidence = structuralEvidence({ gene_symbols: ['TCF4', 'TXNL1'], source: 'needlr', inheritance: 'de_novo' });
    const item = (overrides: Partial<SnapshotStructuralClassificationDrift> & Pick<SnapshotStructuralClassificationDrift, 'status'>) =>
      structuralDriftEntry({ variant_id: 'sv', evidence_from: evidence, evidence_to: evidence, ...overrides });
    // A missing SV names the caller whose call is gone: another caller may still call it under
    // the same id.
    expect(describeSignedStructuralDrift(item({ status: 'variant_missing' }))).toBe(
      'its needlr call is no longer present in the data',
    );
    expect(describeSignedStructuralDrift(item({ status: 'variant_missing', evidence_from: null }))).toBe(
      'no longer present in the data',
    );
    expect(describeSignedStructuralDrift(item({ status: 'no_snapshot' }))).toBe('no frozen evidence (no CNV scoring saved)');
    expect(describeSignedStructuralDrift(item({ status: 'unknown' }))).toBe('its evidence could not be compared');
    expect(
      describeSignedStructuralDrift(
        item({
          status: 'drifted',
          changed: ['gene_symbols', 'inheritance'],
          evidence_to: { ...evidence, gene_symbols: ['TCF4'], inheritance: null },
        }),
      ),
    ).toBe('genes TCF4, TXNL1 → TCF4; inheritance de_novo → n/a');
    expect(describeSignedStructuralDrift(item({ status: 'drifted', changed: ['annotations'] }))).toBe('annotation changed');
    expect(describeSignedStructuralDrift(item({ status: 'drifted' }))).toBe('evidence changed');
  });

  it('names what moved in an SV/CNV classification’s evidence, in the words of its inputs', () => {
    // Coordinates under 1,000, so the locus reads the same in every locale.
    const from = { chrom: '18', start: 100, end: 400, sv_type: 'DEL', source: 'needlr', inheritance: 'de_novo', gene_symbols: [] };
    const to = { ...from, start: 200, sv_type: 'DUP', source: 'hificnv', inheritance: null };
    expect(describeStructuralEvidenceChange(['inheritance', 'sv_type', 'locus', 'source', 'gene_symbols'], from, to)).toBe(
      'genes none → none; inheritance de_novo → n/a; type DEL → DUP; locus chr18:100-400 → chr18:200-400; caller needlr → hificnv',
    );
    // What a parent shows of it, after the parent's calls were imported again.
    const before = { ...from, source: 'hificnv', inheritance: 'maternal', parents: [svParentOf('mother', { call: svParentCall() })] };
    const after = { ...before, inheritance: null, parents: [svParentOf('mother')] };
    expect(describeStructuralEvidenceChange(['parents', 'inheritance'], before, after)).toBe(
      'inheritance maternal → n/a; parents: The mother has the same SV in her own HiFiCNV calls: ' +
        'chr18:100-400 (91 % overlap). → No matching call in the mother. This does not show it is de novo.',
    );
    // The gene count is the protein-coding genes the SV hits an exon of, which a new gene
    // reference can move out of its row of section 3; where the assembly holds no transcripts it is
    // not known.
    const counted = (count: number | null, tier: string | null) => ({ ...from, gene_count: count, gene_count_tier: tier });
    expect(describeStructuralEvidenceChange(['gene_count_tier'], counted(24, '3A'), counted(25, '3B'))).toBe(
      'protein-coding genes with an exon hit 24 (3A) → 25 (3B)',
    );
    expect(describeStructuralEvidenceChange(['gene_count_tier'], counted(24, '3A'), counted(null, null))).toBe(
      'protein-coding genes with an exon hit 24 (3A) → not known',
    );
    expect(describeStructuralEvidenceChange(['annotations'], from, to)).toBeNull();
  });

  it('names what moved in ClinGen’s dosage curation of an SV, in the words of the dialog', () => {
    const change = (changed: string[], before: CnvDosageOut | null, after: CnvDosageOut | null) =>
      describeStructuralEvidenceChange(changed, structuralEvidence({ dosage: before }), structuralEvidence({ dosage: after }));
    const gene = { gene: 'TCF4', established: ['loss' as const], exons: [1, 2], exon_count: 20 };

    expect(
      change(
        ['dosage_regions'],
        cnvDosage({ regions: [cnvDosageRegion('REGION_A'), cnvDosageRegion('REGION_B', { covered: 0.92 })] }),
        cnvDosage({ regions: [cnvDosageRegion('REGION_A', { covered: 0.4, complete: false })] }),
      ),
    ).toBe(
      'known regions: Covers the whole region REGION_A (chr22:1001-2000, ClinGen HI 3), Covers 92 % of the region ' +
        'REGION_B (chr22:1001-2000, ClinGen HI 3), which CoGA counts as the whole region → Covers 40 % of the region ' +
        'REGION_A (chr22:1001-2000, ClinGen HI 3)',
    );
    expect(
      change(['dosage_genes'], cnvDosage({ genes: [{ ...gene, part: 'five_prime' }] }), cnvDosage({ genes: [] })),
    ).toBe("genes ClinGen scores 3: Covers the 5' end of TCF4 (ClinGen HI 3, exons 1–2 of 20) → none");
    // Read before and not now, and an SV read as another change, or as none.
    expect(change(['dosage_regions', 'dosage_genes'], cnvDosage(), cnvDosage({ regions: null, genes: null }))).toBe(
      'known regions: none → not read; genes ClinGen scores 3: none → not read',
    );
    expect(change(['copy_change'], cnvDosage(), cnvDosage({ change: 'gain' }))).toBe('copy change: loss → gain');
    expect(change(['copy_change'], cnvDosage(), null)).toBe('copy change: loss → n/a');
    const benign = { regions: [cnvDosageRegion('QUIET', { score: 40 })], cuts_gene: false, withheld: [] };
    expect(change(['benign_regions'], cnvDosage(), cnvDosage({ benign }))).toBe(
      'regions of unlikely dosage sensitivity: none → Lies wholly inside QUIET (chr22:1001-2000, ClinGen HI 40): ' +
        'dosage sensitivity unlikely. No end lies in a protein-coding gene',
    );
  });
});
