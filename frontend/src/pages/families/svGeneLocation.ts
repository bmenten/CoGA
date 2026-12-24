import { plural } from '../../lib/countOf';
import type { SvGeneLocationOut, SvGeneOverlapOut } from '../../lib/apiSchema.generated';
import { structuralTypeLabel } from './reportNarrative';
import type { StructuralVariant } from './structuralVariantSearch';

// Where an SV lies against the genes, as the SV list serves it (`gene_location`): over exons
// (exonic), only in introns (intronic), or outside every gene (intergenic). Null where the
// assembly holds no transcripts, which says nothing about the genes.
export type SvGeneLocation = SvGeneLocationOut;

// An SV over exons is the one to look at, in red; one in an intron or between genes is quieter.
const TONE: Record<SvGeneLocation['location'], 'critical' | 'strong' | 'neutral'> = {
  exonic: 'critical',
  intronic: 'strong',
  intergenic: 'neutral',
};

export const svGeneLocationTone = (location: SvGeneLocation) => TONE[location.location];

// The most genes an SV's card and the SV table name: an SV over more is named by its region
// (its ISCN code) and its genes counted, as its exons say little across several genes.
export const SV_NAMED_GENES = 2;

// One gene's overlap as the wording reads it: the SV list's, and the signed record's frozen copy.
type SvGeneOverlapExons = Pick<SvGeneOverlapOut, 'exons' | 'introns' | 'exon_count' | 'whole_transcript'>;
type SvGeneLocationExons = Pick<SvGeneLocation, 'location'> & { genes: SvGeneOverlapExons[] };

/**
 * Where the SV lies, as its chip says it: for one gene "Exonic · 3 of 12 exons", "Whole gene" or
 * "Intronic"; for two, "Exonic", "Whole genes" or "Intronic", their exons in the gene overlap;
 * for more than two, how many genes; "Intergenic" for none.
 */
export const svGeneLocationLabel = (location: SvGeneLocationExons): string => {
  const { genes } = location;
  if (location.location === 'intergenic') return 'Intergenic';
  if (genes.length > SV_NAMED_GENES) return plural(genes.length, 'gene');
  if (location.location === 'intronic') return 'Intronic';
  if (genes.every((gene) => gene.whole_transcript)) return genes.length === 1 ? 'Whole gene' : 'Whole genes';
  const [gene] = genes;
  return genes.length === 1 ? `Exonic · ${gene.exons.length} of ${plural(gene.exon_count, 'exon')}` : 'Exonic';
};

/** Ascending numbers with each run of consecutive ones written as its ends: "1–3, 5". */
const numberRuns = (numbers: number[]) =>
  numbers
    .reduce<number[][]>((runs, number) => {
      const last = runs[runs.length - 1];
      if (last && number === last[last.length - 1] + 1) last.push(number);
      else runs.push([number]);
      return runs;
    }, [])
    .map((run) => (run.length === 1 ? `${run[0]}` : `${run[0]}–${run[run.length - 1]}`))
    .join(', ');

/** One gene's exons the SV overlaps, "exons 2–3 of 12", or "intron 4 of 11" where it overlaps none. */
export const svGeneExonText = (gene: Pick<SvGeneOverlapOut, 'exons' | 'introns' | 'exon_count'>): string =>
  gene.exons.length
    ? `${gene.exons.length === 1 ? 'exon' : 'exons'} ${numberRuns(gene.exons)} of ${gene.exon_count}`
    : `${gene.introns.length === 1 ? 'intron' : 'introns'} ${numberRuns(gene.introns)} of ${gene.exon_count - 1}`;

/** One gene's overlap as the card and the table name it: "whole gene" where the SV spans it whole. */
export const svGeneOverlapText = (gene: SvGeneOverlapExons): string =>
  gene.whole_transcript ? 'whole gene' : svGeneExonText(gene);

/** What an SV does to one gene: "deletion of exons 3–5 of 27", "inversion in intron 4 of 26", "deletion of the whole gene". */
export const svInGeneText = ({
  sv_type: type,
  copy_change: copyChange,
  overlap,
}: {
  sv_type: string;
  copy_change: string | null;
  overlap: SvGeneOverlapExons;
}): string =>
  `${structuralTypeLabel(type)} ${copyChange ? 'of' : 'in'} ${overlap.whole_transcript ? 'the whole gene' : svGeneExonText(overlap)}`;

/**
 * The genes an SV's card is headed by, in the order the SV list ranks them (`sv_gene_ranking`):
 * those it overlaps, up to `SV_NAMED_GENES`; on an assembly without transcripts, the first its
 * annotation names. None for an SV over more genes or none, which its region heads. Its own `gene`
 * stays the annotation's, which the table, the export, the CNV classification and the report read;
 * the signed record freezes both.
 */
export const svHeadingGenes = (variant: Pick<StructuralVariant, 'gene' | 'gene_location'>): string[] => {
  if (!variant.gene_location) return variant.gene ? [variant.gene] : [];
  const { genes } = variant.gene_location;
  return genes.length <= SV_NAMED_GENES ? genes.map((gene) => gene.gene) : [];
};

/**
 * The caller's gene, which the report and the ACMG (CNV) classification name an SV by, where its
 * card's heading does not name it (`svHeadingGenes`); null where it does.
 */
export const svReportedAsGene = (variant: Pick<StructuralVariant, 'gene' | 'gene_location'>): string | null =>
  variant.gene && !svHeadingGenes(variant).includes(variant.gene) ? variant.gene : null;

/** The transcript the gene is read on, and whether it is the MANE Select. */
export const svGeneTranscriptText = (gene: Pick<SvGeneOverlapOut, 'transcript_id' | 'mane_select'>): string =>
  gene.mane_select ? `${gene.transcript_id} (MANE Select)` : gene.transcript_id;
