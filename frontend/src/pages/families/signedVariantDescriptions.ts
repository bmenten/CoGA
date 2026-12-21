// The reported variants' descriptions in a signed record (REQ-TRACE-007), worded for the signed
// view: each variant as the analyst reviewed it, as `signed_record_variants.py` froze it — a small
// variant's gene, HGVS, consequence and locus; a structural variant's type, locus, where it lies
// against the assembly's transcripts and the genes it overlaps in its card's order, and the genes
// its annotation names; its ISCN code, a segment call's support and the known CNV regions it
// matches; each sample's genotype. `signedReportRecord.ts` reads the section.

import type {
  SnapshotSmallVariantDescription,
  SnapshotStructuralVariantDescription,
  SnapshotSvGeneLocation,
  SnapshotSvGeneOverlap,
} from '../../lib/apiSchema.generated';
import { svGeneExonText, svGeneLocationLabel, svGeneTranscriptText } from './svGeneLocation';
import { knownRegionCoverage } from './SvKnownCnvRegions';

/**
 * A genotype as a variant description records it: a small variant's call with its depths, a
 * structural variant's with its copy number and the reads that support the call, a segment
 * call's with the log2 ratio of its segment.
 */
export interface SignedGenotype {
  sample: string;
  gt: string;
  dp?: number | null;
  gq?: number | null;
  ad?: number[] | null;
  af?: number[] | null;
  cn?: number | null;
  read_support?: number | null;
  qual?: number | null;
  filter?: string | null;
  log2_ratio?: number | null;
}

/** One sample's genotype as reviewed: "PROBAND 0/1 (depth 30, AD 15,15)". */
export const describeGenotype = (genotype: SignedGenotype): string => {
  const details = [
    genotype.dp != null ? `depth ${genotype.dp}` : null,
    genotype.gq != null ? `GQ ${genotype.gq}` : null,
    genotype.ad?.length ? `AD ${genotype.ad.join(',')}` : null,
    genotype.af?.length ? `VAF ${genotype.af.join(',')}` : null,
    genotype.cn != null ? `copy number ${genotype.cn}` : null,
    genotype.read_support != null ? `${genotype.read_support} supporting reads` : null,
    genotype.qual != null ? `QUAL ${genotype.qual}` : null,
    genotype.filter ? `filter ${genotype.filter}` : null,
    genotype.log2_ratio != null ? `log2 ratio ${genotype.log2_ratio.toFixed(2)}` : null,
  ].filter((part): part is string => part !== null);
  return `${genotype.sample} ${genotype.gt}${details.length ? ` (${details.join(', ')})` : ''}`;
};

/** A small variant as reviewed: "GENE c.10C>T p.(Arg4Trp), missense_variant (MODERATE)". */
export const describeSmallVariantDescription = (description: SnapshotSmallVariantDescription): string => {
  const name = [description.gene ?? 'No gene', description.hgvsc, description.hgvsp]
    .filter((part): part is string => Boolean(part))
    .join(' ');
  const consequence = description.consequence
    ? `, ${description.consequence.replace(/_/g, ' ')}${description.impact ? ` (${description.impact})` : ''}`
    : '';
  return `${name}${consequence}`;
};

/** Where it is, with VEP's HGVS.g where the annotation had it, on which transcript, in which callset. */
export const describeSmallVariantLocus = (description: SnapshotSmallVariantDescription): string =>
  [
    `${description.chrom}:${description.start.toLocaleString()} ${description.ref ?? '?'} → ${description.alt ?? '?'}`,
    description.hgvsg,
    description.transcript
      ? `transcript ${description.transcript}${description.mane_select ? ' (MANE Select)' : ''}`
      : null,
    description.source ? `callset ${description.source}` : null,
  ]
    .filter((part): part is string => Boolean(part))
    .join(' · ');

const SV_TYPE_WORDS: Record<string, string> = {
  DEL: 'Deletion',
  DUP: 'Duplication',
  INS: 'Insertion',
  INV: 'Inversion',
  BND: 'Breakend',
  TRA: 'Translocation',
  CNV: 'Copy-number variant',
};

/** A structural variant as reviewed: "Deletion (copy loss), 1:7,000-12,000, 5,000 bp, 13q13.1, caller needlr". */
export const describeStructuralVariantDescription = (
  description: SnapshotStructuralVariantDescription,
): string => {
  const type = SV_TYPE_WORDS[description.sv_type.toUpperCase()] ?? description.sv_type;
  const change = description.copy_change ? ` (copy ${description.copy_change})` : '';
  const mate =
    description.remote_chrom && description.remote_start !== null
      ? `mate ${description.remote_chrom}:${description.remote_start.toLocaleString()}`
      : null;
  return [
    `${type}${change}`,
    `${description.chrom}:${description.start.toLocaleString()}-${description.end.toLocaleString()}`,
    mate,
    description.length !== null ? `${description.length.toLocaleString()} bp` : null,
    description.cytoband,
    description.source ? `caller ${description.source}` : null,
  ]
    .filter((part): part is string => Boolean(part))
    .join(', ');
};

/** One gene the SV overlaps, every exon written out: "GENE exons 1–4 of 4, whole gene, transcript ENST01 (MANE Select)". */
const describeSvGeneOverlap = (gene: SnapshotSvGeneOverlap): string =>
  [`${gene.gene} ${svGeneExonText(gene)}`, gene.whole_transcript ? 'whole gene' : null, `transcript ${svGeneTranscriptText(gene)}`]
    .filter((part): part is string => part !== null)
    .join(', ');

/** Where the SV lies, worded as its card's chip, and the genes it overlaps in the card's order. */
const describeSvGeneLocation = (location: SnapshotSvGeneLocation | null): string => {
  if (location === null) return 'No gene location: the assembly holds no transcripts';
  const label = svGeneLocationLabel(location);
  if (!location.genes.length) return label;
  const genes = location.genes.map(describeSvGeneOverlap).join('; ');
  return location.genes.length === 1 ? `${label}: ${genes}` : `${label}; as the card ranked them: ${genes}`;
};

/**
 * The genes of a structural variant as reviewed: where it lies against the assembly's transcripts
 * and the genes it overlaps, in the order its card ranked them; then the genes its annotation
 * names. "Exonic; as the card ranked them: GENE_A exons 2–3 of 12, transcript ENST01 (MANE
 * Select); GENE_B intron 1 of 4, transcript ENST02 · the annotation names GENE_A, GENE_C".
 */
export const describeStructuralVariantGenes = (description: SnapshotStructuralVariantDescription): string => {
  const named = description.annotated_genes.length
    ? `the annotation names ${description.annotated_genes.join(', ')}`
    : 'the annotation names no gene';
  return `${describeSvGeneLocation(description.gene_location)} · ${named}`;
};

/** The known CNV regions a loss or gain matched, as its card named them; nothing for an SV that
 * changes no copy. */
const describeKnownCnvRegions = (description: SnapshotStructuralVariantDescription): string | null => {
  if (!description.copy_change) return null;
  const regions = description.known_cnv_regions;
  if (regions === null) return 'Known CNV regions: none read, the assembly has no clinical CNV knowledgebase';
  if (!regions.length) return 'Known CNV regions: it matches none';
  const named = regions.map((region) => {
    const scores = [
      region.hi_score !== null ? `HI ${region.hi_score}` : null,
      region.ts_score !== null ? `TS ${region.ts_score}` : null,
    ].filter((score): score is string => score !== null);
    const kind = region.recurrent ? 'ClinGen recurrent CNV region' : 'ClinGen dosage-curated region';
    return `${region.label} (${[kind, ...scores, knownRegionCoverage(region.covered)].join(', ')})`;
  });
  return `Known CNV regions: ${named.join('; ')}`;
};

/**
 * What the SV's card showed beside its genes, each a line: its ISCN code; a segment call's
 * segments, each sample's log2 ratio against the level it was read at, and the bounds that made
 * the call with the profile each came from; the known CNV regions its loss or gain matches.
 */
export const describeStructuralVariantSupport = (description: SnapshotStructuralVariantDescription): string[] =>
  [
    description.iscn ? `ISCN ${description.iscn}` : null,
    description.segment_calls.length ? `Segments: ${description.segment_calls.join('; ')}` : null,
    description.segment_call_bounds ? `Call bounds: ${description.segment_call_bounds}` : null,
    describeKnownCnvRegions(description),
  ].filter((line): line is string => line !== null);
