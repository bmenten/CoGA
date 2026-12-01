import type { SvGeneLocationOut, SvGeneOverlapOut } from '../../lib/apiSchema.generated';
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

const RANK: Record<SvGeneLocation['location'], number> = { intergenic: 1, intronic: 2, exonic: 3 };

export const svGeneLocationTone = (location: SvGeneLocation) => TONE[location.location];

// What the location's wording reads: the SV list's, and the signed record's frozen copy of it.
type SvGeneLocationExons = Pick<SvGeneLocation, 'location'> & { genes: Pick<SvGeneOverlapOut, 'exons'>[] };

const exonsOverlapped = (location: SvGeneLocationExons) =>
  location.genes.reduce((total, gene) => total + gene.exons.length, 0);

const plural = (count: number, noun: string) => `${count} ${noun}${count === 1 ? '' : 's'}`;

/** "Exonic · 3 exons", with the genes counted when the exons are of several; "Intronic"; "Intergenic". */
export const svGeneLocationLabel = (location: SvGeneLocationExons): string => {
  if (location.location === 'intronic') return 'Intronic';
  if (location.location === 'intergenic') return 'Intergenic';
  const exonicGenes = location.genes.filter((gene) => gene.exons.length).length;
  const exons = plural(exonsOverlapped(location), 'exon');
  return exonicGenes > 1 ? `Exonic · ${exons} in ${exonicGenes} genes` : `Exonic · ${exons}`;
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

/** One gene's overlap: "exons 2–3 of 12", or "intron 4 of 11" where it overlaps no exon. */
export const svGeneOverlapText = (gene: Pick<SvGeneOverlapOut, 'exons' | 'introns' | 'exon_count'>): string =>
  gene.exons.length
    ? `${gene.exons.length === 1 ? 'exon' : 'exons'} ${numberRuns(gene.exons)} of ${gene.exon_count}`
    : `${gene.introns.length === 1 ? 'intron' : 'introns'} ${numberRuns(gene.introns)} of ${gene.exon_count - 1}`;

/**
 * The gene an SV's card is headed by: the first of the genes it overlaps, as the SV list ranks
 * them (`sv_gene_ranking`), none for an intergenic SV; on an assembly without transcripts, the
 * first gene its annotation names. Its own `gene` stays the annotation's, which the table, the
 * export, the CNV classification and the report read; the signed record freezes both.
 */
export const svLeadGene = (variant: Pick<StructuralVariant, 'gene' | 'gene_location'>): string | null =>
  variant.gene_location ? (variant.gene_location.genes[0]?.gene ?? null) : variant.gene;

/**
 * The caller's gene, which the report and the ACMG (CNV) classification name an SV by, where its
 * card is headed by another gene; null where they agree.
 */
export const svReportedAsGene = (variant: Pick<StructuralVariant, 'gene' | 'gene_location'>): string | null =>
  variant.gene && variant.gene !== svLeadGene(variant) ? variant.gene : null;

/** The transcript the gene is read on, and whether it is the MANE Select. */
export const svGeneTranscriptText = (gene: Pick<SvGeneOverlapOut, 'transcript_id' | 'mane_select'>): string =>
  gene.mane_select ? `${gene.transcript_id} (MANE Select)` : gene.transcript_id;

/**
 * The column's sort order, ascending: no location, intergenic, intronic, then exonic by the
 * number of exons it overlaps.
 */
export const compareSvGeneLocations = (a: SvGeneLocation | null, b: SvGeneLocation | null): number => {
  const rankDiff = (a ? RANK[a.location] : 0) - (b ? RANK[b.location] : 0);
  if (rankDiff || !a || !b) return rankDiff;
  return exonsOverlapped(a) - exonsOverlapped(b);
};
