import { describe, expect, it } from 'vitest';

import { SIGNED_VARIANT_DESCRIPTIONS } from '../../../test/signedAnalysisFixture';
import {
  describeGenotype,
  describeSmallVariantDescription,
  describeSmallVariantLocus,
  describeStructuralVariantDescription,
  describeStructuralVariantGenes,
} from '../signedVariantDescriptions';

// The reported variants as the signed record describes them (signed_record_variants.py).
describe('the reported variants as described', () => {
  it('words a small variant and an SV as reviewed, with each sample’s genotype', () => {
    const [small] = SIGNED_VARIANT_DESCRIPTIONS.small;
    expect(describeSmallVariantDescription(small)).toBe('GENE_PATH c.10A>G p.(Lys4Arg), missense variant (MODERATE)');
    expect(describeSmallVariantLocus(small)).toBe(
      '17:43,000,000 A → G · NC_000017.11:g.43000000A>G · transcript ENST01 (MANE Select) · callset clair3',
    );
    // Without VEP's HGVSg the locus is the record's own position, alleles and transcript.
    expect(describeSmallVariantLocus({ ...small, hgvsg: null })).toBe(
      '17:43,000,000 A → G · transcript ENST01 (MANE Select) · callset clair3',
    );
    expect(small.genotypes.map(describeGenotype)).toEqual([
      'MOTHER 0/0 (depth 28, GQ 60)',
      'PROBAND 0/1 (depth 30, AD 15,15, VAF 0.5)',
    ]);
    const [sv] = SIGNED_VARIANT_DESCRIPTIONS.structural;
    expect(describeStructuralVariantDescription(sv)).toBe(
      'Deletion (copy loss), 2:1,000-50,000, 49,000 bp, 2p25.3, caller needlr',
    );
    // The genes it overlaps in the order its card ranked them, then those its annotation names.
    expect(describeStructuralVariantGenes(sv)).toBe(
      'Exonic · 2 exons; as the card ranked them: GENE_DEL exons 2–3 of 12, transcript ENST_DEL (MANE Select); ' +
        'GENE_IN intron 1 of 4, transcript ENST_IN · the annotation names GENE_DEL, GENE_BESIDE',
    );
    expect(describeGenotype(sv.genotypes[0])).toBe('PROBAND 0/1 (copy number 1, 18 supporting reads, QUAL 60)');
    expect(describeGenotype({ ...sv.genotypes[0], filter: 'PASS' })).toBe(
      'PROBAND 0/1 (copy number 1, 18 supporting reads, QUAL 60, filter PASS)',
    );
  });

  it('words an SV that spans a gene whole, lies between genes, or was read without transcripts', () => {
    const [sv] = SIGNED_VARIANT_DESCRIPTIONS.structural;
    const [first, intronic] = sv.gene_location!.genes;
    const whole = { ...first, exons: [1, 2, 3, 4], exon_count: 4, whole_transcript: true };
    expect(
      describeStructuralVariantGenes({ ...sv, copy_change: 'gain', gene_location: { location: 'exonic', genes: [whole] } }),
    ).toBe(
      'Exonic · 4 exons: GENE_DEL exons 1–4 of 4, whole gene, transcript ENST_DEL (MANE Select)' +
        ' · the annotation names GENE_DEL, GENE_BESIDE',
    );
    expect(describeStructuralVariantGenes({ ...sv, gene_location: { location: 'intronic', genes: [intronic] } })).toBe(
      'Intronic: GENE_IN intron 1 of 4, transcript ENST_IN · the annotation names GENE_DEL, GENE_BESIDE',
    );
    // Between genes it overlaps none, whatever genes its annotation names beside it.
    expect(describeStructuralVariantGenes({ ...sv, gene_location: { location: 'intergenic', genes: [] } })).toBe(
      'Intergenic · the annotation names GENE_DEL, GENE_BESIDE',
    );
    // An assembly without transcripts gives no location, which says nothing of the genes.
    expect(describeStructuralVariantGenes({ ...sv, gene_location: null, annotated_genes: [] })).toBe(
      'No gene location: the assembly holds no transcripts · the annotation names no gene',
    );
  });
});
