import { describe, expect, it } from 'vitest';

import { SIGNED_VARIANT_DESCRIPTIONS } from '../../../test/signedAnalysisFixture';
import {
  describeGenotype,
  describeSmallVariantDescription,
  describeSmallVariantLocus,
  describeStructuralVariantDescription,
  describeStructuralVariantGenes,
  describeStructuralVariantSupport,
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
      'Exonic; as the card ranked them: GENE_DEL exons 2–3 of 12, both ends inside the gene, transcript ENST_DEL (MANE Select); ' +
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
    const whole = { ...first, exons: [1, 2, 3, 4], exon_count: 4, whole_transcript: true, ends_inside: 0 };
    expect(
      describeStructuralVariantGenes({ ...sv, copy_change: 'gain', gene_location: { location: 'exonic', genes: [whole] } }),
    ).toBe(
      'Whole gene: GENE_DEL exons 1–4 of 4, whole gene, transcript ENST_DEL (MANE Select)' +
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

  it('words what an SV’s card showed beside its genes: its ISCN code, a segment call’s support, the known regions', () => {
    const [sv] = SIGNED_VARIANT_DESCRIPTIONS.structural;
    expect(describeStructuralVariantSupport(sv)).toEqual([
      'ISCN seq[GRCh38] 2p25.3(1000_50000)x1',
      'Known CNV regions: 2p25.3 region (ClinGen dosage-curated region, HI 3, 83 % of the region)',
    ]);
    // A QDNAseq call: each embryo's segment against its level, the bounds with their profiles; on
    // an assembly without a clinical CNV knowledgebase no region could be matched.
    const segmentCall = {
      ...sv,
      source: 'qdnaseq',
      iscn: 'seq[GRCh38] 2p25.3(1000_50000)x1~2',
      segment_calls: ['EMB1: log2 ratio -0.98 against 0', 'EMB2: log2 ratio 0.10 against 0'],
      segment_call_bounds: 'DUP above +0.35 (provisional); DEL below -0.35 (provisional); at least 10 kb (provisional)',
      known_cnv_regions: null,
      genotypes: [{ sample: 'EMB1', gt: './1', cn: null, read_support: null, qual: null, filter: null, log2_ratio: -0.98 }],
    };
    expect(describeStructuralVariantSupport(segmentCall)).toEqual([
      'ISCN seq[GRCh38] 2p25.3(1000_50000)x1~2',
      'Segments: EMB1: log2 ratio -0.98 against 0; EMB2: log2 ratio 0.10 against 0',
      'Call bounds: DUP above +0.35 (provisional); DEL below -0.35 (provisional); at least 10 kb (provisional)',
      'Known CNV regions: none read, the assembly has no clinical CNV knowledgebase',
    ]);
    expect(segmentCall.genotypes.map(describeGenotype)).toEqual(['EMB1 ./1 (log2 ratio -0.98)']);
    // A loss matching no known region says so; an SV that changes no copy names none.
    expect(describeStructuralVariantSupport({ ...sv, iscn: null, known_cnv_regions: [] })).toEqual([
      'Known CNV regions: it matches none',
    ]);
    expect(describeStructuralVariantSupport({ ...sv, iscn: null, copy_change: null, known_cnv_regions: [] })).toEqual(
      [],
    );
  });
});
