import { compareChromosomes, normalizeChrom } from '../../lib/chromosomes';
import { type ClinvarClass, clinvarClass } from '../../lib/clinvar';
import { decipherGeneHref } from '../../lib/decipher';
import { geneInfoHref } from '../../lib/geneInfo';
import { hgvsWithoutAccession } from '../../lib/hgvs';
import { omimGeneHref } from '../../lib/omim';
import { humanAssemblyOf } from '../../lib/reference';
import type { StructuralVariant } from './structuralVariantSearch';
import {
  COMPOUND_HET_PHASE_STATUS_LABELS,
} from './smallVariantSearch';
import type {
  SmallVariant,
  SmallVariantReview,
  SmallVariantReviewSavePayload,
  SmallVariantReviewTagMetadata,
  SmallVariantTagDefinition,
} from './smallVariantTypes';
import {
  ACMG_CLASSIFICATION_TAG_KEYS,
  COLLABORATION_QUICK_TAGS,
  getReviewClassTagKey,
  normalizeReviewClassification,
  tagDefinitionLabel,
} from './smallVariantTags';
import { raw, routePath } from '../../lib/routePath';
import type { FamilyModuleKey } from './FamilyModuleNav';

/**
 * A variant total as the page shows it. An estimated total is a lower bound, marked `+`.
 * The backend counts one past its count limit to tell "more" from "exactly the limit", so
 * a total above `countLimit` reads as the limit; a total from a capped candidate read is
 * the true count of what was read, so it is shown as it is.
 */
export const formatVariantTotal = (
  total: number | undefined,
  estimated?: boolean,
  countLimit?: number | null,
): string => {
  const safeTotal = Math.max(total ?? 0, 0);
  if (!estimated) return safeTotal.toLocaleString();
  const shown = typeof countLimit === 'number' ? Math.min(safeTotal, countLimit) : Math.max(safeTotal - 1, 0);
  return `${shown.toLocaleString()}+`;
};

export type TableSortKey = 'position' | 'gene' | 'impact' | 'priority';

export const SEGREGATION_MODE_LABELS: Record<string, string> = {
  de_novo: 'de novo',
  homozygous_recessive: 'homozygous recessive',
  compound_het: 'compound heterozygous',
  x_linked_recessive: 'X-linked recessive',
  dominant: 'dominant',
  dominant_incomplete_penetrance: 'dominant, incomplete penetrance',
};

export const formatFrequency = (value?: number | null) => {
  if (typeof value !== 'number' || Number.isNaN(value)) return '—';
  if (value === 0) return '0';
  if (value < 0.001) return value.toExponential(1);
  return value.toFixed(4);
};

export const formatScore = (value?: number | null, digits = 2) => {
  if (typeof value !== 'number' || Number.isNaN(value)) return '—';
  return value.toFixed(digits);
};

export const formatTokenLabel = (value?: string | null) => {
  if (!value) return '—';
  return value.replace(/_/g, ' ');
};

// VEP writes the call and its score joined up — `deleterious_low_confidence(0)` — which
// reads as one word. Space the score off and un-snake the term.
export const formatPredictionScore = (value?: string | null): string => {
  const text = (value || '').trim();
  if (!text || text === '-') return '—';
  const match = /^(.*?)\s*\(([^)]*)\)$/.exec(text);
  if (!match) return text.replace(/_/g, ' ');
  return `${match[1].replace(/_/g, ' ')} (${match[2]})`;
};

export interface FilterTranscriptSummary {
  /** The transcript the filters held on; null for an annotation without a transcript ID. */
  transcriptId: string | null;
  /** Its gene, when it is another than the card's. */
  gene: string | null;
  /** Its values that read otherwise than the card's, as the card writes them. */
  details: string[];
}

/**
 * What a card says of the transcript the search's annotation filters held on, when the
 * primary transcript the card describes does not meet them: the annotation
 * filters must all hold on one transcript, so a variant kept by SIFT *deleterious* on a
 * second transcript can show its primary transcript's *tolerated*.
 *
 * Gives the transcript, its gene when it is another, and each of its values that the card
 * would write otherwise: the consequence, LoF, CADD, REVEL, SpliceAI, SIFT and PolyPhen,
 * formatted as the card formats its own. The card's values stay the primary transcript's.
 * Null when the filters held on the card's own transcript, or no filter asked.
 */
export const describeFilterTranscript = (
  variant: Pick<
    SmallVariant,
    | 'gene'
    | 'effect'
    | 'lof'
    | 'cadd_phred'
    | 'revel'
    | 'spliceai_max'
    | 'sift'
    | 'polyphen'
    | 'filter_transcript'
  > & { alt_allele?: SmallVariant['alt_allele'] },
): FilterTranscriptSummary | null => {
  const matched = variant.filter_transcript;
  if (!matched) return null;
  const details: string[] = [];
  // A value the matched transcript has, written as the card writes it, when the card
  // writes its own value otherwise (or has none).
  const add = (label: string, mine: string, theirs: string) => {
    if (theirs !== '—' && theirs !== mine) details.push(label ? `${label} ${theirs}` : theirs);
  };
  const lof = (value?: string | null) => (value ? `LoF ${value}` : '—');
  // A multi-allelic record: the other allele's transcript.
  const allele = (value?: string | null) => (value ? `ALT ${value}` : '—');
  add('', allele(variant.alt_allele), allele(matched.alt_allele));
  add('', formatTokenLabel(variant.effect), formatTokenLabel(matched.effect ?? undefined));
  add('', lof(variant.lof), lof(matched.lof));
  add('CADD', formatScore(variant.cadd_phred), formatScore(matched.cadd_phred ?? undefined));
  add('REVEL', formatScore(variant.revel), formatScore(matched.revel ?? undefined));
  add('SpliceAI', formatScore(variant.spliceai_max), formatScore(matched.spliceai_max ?? undefined));
  add('SIFT', formatPredictionScore(variant.sift), formatPredictionScore(matched.sift));
  add('PolyPhen', formatPredictionScore(variant.polyphen), formatPredictionScore(matched.polyphen));
  return {
    transcriptId: matched.transcript_id || null,
    gene: matched.gene && matched.gene !== variant.gene ? matched.gene : null,
    details,
  };
};

// A variant's chromosome with its `chr` prefix, the mitochondrion as `chrM`: prefixing the
// stored `MT` would give `chrMT`, a name neither the viewers nor IGV's genomes know. Other names are
// kept as written, so an alt contig (chrUn_…) keeps its spelling.
const prefixedChromosome = (chr: string): string => {
  if (normalizeChrom(chr) === 'MT') return 'chrM';
  return chr.startsWith('chr') ? chr : `chr${chr}`;
};

export const formatLocus = (variant: Pick<SmallVariant, 'chr' | 'start' | 'end'>) => {
  const chr = prefixedChromosome(variant.chr);
  return `${chr}:${variant.start.toLocaleString()}-${Math.max(
    variant.start,
    variant.end,
  ).toLocaleString()}`;
};

// The card's HGVS.g is VEP's own (the annotation's HGVSg) where the pipeline ran VEP with
// --hgvsg. Without it, the card derives the change in g. notation from the VCF-style
// chr/pos/ref/alt the API returns, which is not HGVS-normalised: the reference is named by
// its UCSC-style chromosome rather than a versioned RefSeq accession, a change in a repeat
// is not shifted 3′, and a duplication is written as an insertion, because deciding `dup`
// or shifting needs the flanking reference sequence the client does not have. The assembly
// is stated on the analysis page.

export const formatGenomicChange = (
  variant: Pick<SmallVariant, 'chr' | 'start' | 'ref' | 'alt'>,
): string | null => {
  const ref = (variant.ref || '').toUpperCase();
  const alt = (variant.alt || '').toUpperCase();
  if (!/^[ACGTN]+$/.test(ref) || !/^[ACGTN]+$/.test(alt) || ref === alt) return null;
  if (!Number.isFinite(variant.start)) return null;
  const chr = variant.chr.startsWith('chr') ? variant.chr : `chr${variant.chr}`;

  let refCore = ref;
  let altCore = alt;
  // Trim the shared suffix first, then the shared padding base VCF carries on indels.
  while (
    refCore.length > 1 &&
    altCore.length > 1 &&
    refCore[refCore.length - 1] === altCore[altCore.length - 1]
  ) {
    refCore = refCore.slice(0, -1);
    altCore = altCore.slice(0, -1);
  }
  let offset = 0;
  while (offset < refCore.length && offset < altCore.length && refCore[offset] === altCore[offset]) {
    offset += 1;
  }
  const refRest = refCore.slice(offset);
  const altRest = altCore.slice(offset);
  const first = variant.start + offset;
  const last = first + refRest.length - 1;
  const span = refRest.length === 1 ? `${first}` : `${first}_${last}`;

  if (refRest.length === 1 && altRest.length === 1) return `${chr}:g.${first}${refRest}>${altRest}`;
  if (!altRest) return `${chr}:g.${span}del`;
  // A pure insertion sits between the last unchanged base and the next one.
  if (!refRest) return `${chr}:g.${first - 1}_${first}ins${altRest}`;
  return `${chr}:g.${span}delins${altRest}`;
};

/**
 * The change that tells two variants in one gene apart: HGVS.c and HGVS.p without their
 * accessions; else VEP's HGVS.g, the change written from the VCF record, or the locus. A folded
 * card shows it under its gene, and a card in a group (a compound-het pair, a carrier gene) is
 * headed by it.
 */
export const formatVariantChange = (
  variant: Pick<SmallVariant, 'chr' | 'start' | 'end' | 'ref' | 'alt' | 'hgvsc' | 'hgvsp' | 'hgvsg'>,
): string =>
  [hgvsWithoutAccession(variant.hgvsc), hgvsWithoutAccession(variant.hgvsp)].filter(Boolean).join(' · ') ||
  variant.hgvsg ||
  formatGenomicChange(variant) ||
  formatLocus(variant);

export interface VariantIdLink {
  id: string;
  source: string | null;
  href: string | null;
}

// The VCF ID column is not dbSNP-only: annotation pipelines write COSMIC and HGMD
// accessions into it too, comma-separated (rs201819463,COSV53715949). Each is a
// separate record in a separate database, so each gets its own link. Anything
// unrecognised stays plain text rather than being pointed at the wrong database.
export const parseVariantIds = (rsid?: string | null): VariantIdLink[] => {
  // VEP joins co-located ids with `&`; the VCF ID column uses `,`. Both appear in the
  // stored data in roughly equal numbers, so both have to be split on.
  const ids = (rsid || '')
    .split(/[,;&\s]+/)
    .map((value) => value.trim())
    .filter((value) => value && value !== '.');
  const seen = new Set<string>();
  return ids
    .filter((id) => {
      const key = id.toUpperCase();
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .map((id) => {
      if (/^rs\d+$/i.test(id)) {
        return {
          id,
          source: 'dbSNP',
          href: `https://www.ncbi.nlm.nih.gov/snp/${encodeURIComponent(id)}`,
        };
      }
      if (/^COS[VMN]\d+$/i.test(id)) {
        return {
          id,
          source: 'COSMIC',
          href: `https://cancer.sanger.ac.uk/cosmic/search?q=${encodeURIComponent(id)}`,
        };
      }
      // An HGMD accession is a record-set letter followed by a mutation-class letter:
      // M missense/nonsense, D deletion, I insertion, X indel, S splicing, R regulatory,
      // G/N gross lesion, P complex rearrangement. The live data carries C*, H* and B*.
      if (/^[A-Z][DGIMNPRSX]\d+$/i.test(id)) {
        return {
          id,
          source: 'HGMD',
          href: `https://www.hgmd.cf.ac.uk/ac/mut.php?acc=${encodeURIComponent(id)}`,
        };
      }
      return { id, source: null, href: null };
    });
};

export const getImpactTone = (impact?: string | null) => {
  switch ((impact || '').toUpperCase()) {
    case 'HIGH':
      return 'critical';
    case 'MODERATE':
    case 'MEDIUM':
      return 'strong';
    case 'LOW':
      return 'soft';
    default:
      return 'neutral';
  }
};

export const getImpactRank = (impact?: string | null) => {
  switch ((impact || '').toUpperCase()) {
    case 'HIGH':
      return 0;
    case 'MODERATE':
    case 'MEDIUM':
      return 1;
    case 'LOW':
      return 2;
    case 'MODIFIER':
      return 3;
    default:
      return 4;
  }
};

// The ClinVar chip, the card's rail and background, and the table row colour by the app's one
// reading of ClinVar (clinvarClass): red for (likely) pathogenic alone, orange for a conflict
// that lists a (likely) pathogenic classification, green for (likely) benign alone.
export const getClinvarTone = (clinvar?: string) => {
  const reading = clinvarClass(clinvar);
  if (reading === 'pathogenic') return 'critical';
  if (reading === 'conflicting_pathogenic' || (clinvar || '').toLowerCase().includes('risk')) return 'warning';
  if (reading === 'benign') return 'success';
  return 'neutral';
};

const CLINVAR_HIGHLIGHT = {
  pathogenic: 'pathogenic',
  conflicting_pathogenic: 'warning',
  benign: 'benign',
} as const satisfies Record<ClinvarClass, string>;

export const getClinvarHighlightTone = (clinvar?: string | null) => {
  const reading = clinvarClass(clinvar);
  return reading ? CLINVAR_HIGHLIGHT[reading] : 'neutral';
};

export const getReviewClassificationTone = (classification?: string | null) => {
  const value = (classification || '').toLowerCase();
  if (value.includes('pathogenic')) return 'critical';
  if (value.includes('candidate')) return 'accent';
  if (value.includes('vus')) return 'warning';
  if (value.includes('benign')) return 'success';
  if (value.includes('reject')) return 'neutral';
  return 'strong';
};

const DEFAULT_TAG_COLOR = '#5b6b79';

const hexToRgb = (hex: string) => {
  const value = hex.replace('#', '');
  if (value.length !== 6) return { r: 91, g: 107, b: 121 };
  return {
    r: Number.parseInt(value.slice(0, 2), 16),
    g: Number.parseInt(value.slice(2, 4), 16),
    b: Number.parseInt(value.slice(4, 6), 16),
  };
};

const toRgba = (hex: string, alpha: number) => {
  const { r, g, b } = hexToRgb(hex);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
};

const getReadableTextColor = (hex: string) => {
  const { r, g, b } = hexToRgb(hex);
  const luminance = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
  return luminance > 0.62 ? '#183046' : hex;
};

export const getReviewTagStyle = (
  tagKey: string,
  tagMap?: Record<string, SmallVariantTagDefinition>,
) => {
  const color = tagMap?.[tagKey]?.color || DEFAULT_TAG_COLOR;
  return {
    borderColor: toRgba(color, 0.28),
    // A deleted tag the review still holds: dashed, beside its "(deleted)" label.
    ...(isDeletedReviewTag(tagKey, tagMap) ? { borderStyle: 'dashed' } : {}),
    background: toRgba(color, 0.14),
    color: getReadableTextColor(color),
  };
};

/** Is this a deleted tag, one the review still holds but no save can add any more? */
export const isDeletedReviewTag = (
  tagKey: string,
  tagMap?: Record<string, SmallVariantTagDefinition>,
) => tagMap?.[tagKey]?.is_active === false;

/** A review tag as its chip reads: its label (a deleted tag marked), or the bare key. */
export const formatReviewTagLabel = (
  tagKey: string,
  tagMap?: Record<string, SmallVariantTagDefinition>,
) => {
  const tag = tagMap?.[tagKey];
  return tag ? tagDefinitionLabel(tag) : tagKey;
};

export const sortReviewTagKeys = (
  tagKeys: Iterable<string>,
  tagMap?: Record<string, SmallVariantTagDefinition>,
) =>
  [...tagKeys].sort((left, right) => {
    const leftTag = tagMap?.[left];
    const rightTag = tagMap?.[right];
    const groupOrder = ['collaboration', 'classification', 'custom'];
    const leftGroup = groupOrder.indexOf(leftTag?.group || 'custom');
    const rightGroup = groupOrder.indexOf(rightTag?.group || 'custom');
    if (leftGroup !== rightGroup) return leftGroup - rightGroup;
    const leftOrder = leftTag?.sort_order ?? 500;
    const rightOrder = rightTag?.sort_order ?? 500;
    if (leftOrder !== rightOrder) return leftOrder - rightOrder;
    return (leftTag?.label || left).localeCompare(rightTag?.label || right, undefined, {
      sensitivity: 'base',
    });
  });

/**
 * The review tags a small-variant or SV table row shows as chips, in the order given: all but
 * the review, excluded and report quick tags, which have their own toggle buttons.
 */
export const visibleReviewTagKeys = (tagKeys: string[]): string[] =>
  tagKeys.filter(
    (tagKey) =>
      tagKey !== COLLABORATION_QUICK_TAGS.review &&
      tagKey !== COLLABORATION_QUICK_TAGS.excluded &&
      tagKey !== COLLABORATION_QUICK_TAGS.report,
  );

/**
 * The review tags a variant card shows under its heading, each with who set it and when
 * (ReviewAnnotations), in the order given: all but Excluded, which the card's excluded bar names
 * with who set it. Review and Report show there beside their pressed buttons.
 */
export const cardReviewTagKeys = (tagKeys: string[]): string[] =>
  tagKeys.filter((tagKey) => tagKey !== COLLABORATION_QUICK_TAGS.excluded);

/**
 * How a small-variant review, a compound-het pair review or an SV review shows its class beside
 * its tag chips: once, by the one rule (normalizeReviewClassification: a bare class word in the
 * text, else the most severe class tag, else the text as stored). Every table and card of the
 * family page that shows a review's class reads it here: the small-variant, compound-het pair,
 * mtDNA and SV ones.
 *
 * - `label`: the class it shows, '' for none; `tone`: that class's chip tone.
 * - `tagKeys`: `chipTagKeys` without the ACMG class tags that are not the class shown, so a
 *   review never shows a second class (text "VUS" beside the tag *Likely pathogenic - class 4*
 *   shows *VUS - class 3* alone). The class shown keeps its tag chip when the review holds it.
 *   The VUS tiers and *Secondary finding* are tags, never the class, and stay chips.
 * - `chipLabel`: the class as a chip of its own, for a list that shows the class among the tag
 *   chips: the label when the class shown has no tag chip there (a class word, or text with no
 *   class tag), else ''.
 */
export const reviewClassChips = (
  classification: string | null | undefined,
  tags: Iterable<string> | null | undefined,
  chipTagKeys: string[],
): { label: string; tone: string; tagKeys: string[]; chipLabel: string } => {
  const held = Array.from(tags ?? []);
  const label = normalizeReviewClassification(classification, held);
  const classTagKey = getReviewClassTagKey(classification, held);
  const classTagKeys: readonly string[] = ACMG_CLASSIFICATION_TAG_KEYS;
  const tagKeys = chipTagKeys.filter((tagKey) => !classTagKeys.includes(tagKey) || tagKey === classTagKey);
  return {
    label,
    tone: getReviewClassificationTone(label),
    tagKeys,
    chipLabel: label && !(classTagKey && tagKeys.includes(classTagKey)) ? label : '',
  };
};

export const buildReviewTagTooltip = ({
  tagKey,
  tagMap,
  tagMetadata,
}: {
  tagKey: string;
  tagMap?: Record<string, SmallVariantTagDefinition>;
  tagMetadata?: Record<string, SmallVariantReviewTagMetadata>;
}) => {
  const tagLabel = formatReviewTagLabel(tagKey, tagMap);
  const metadata = tagMetadata?.[tagKey];
  if (!metadata?.updated_by && !metadata?.updated_at) {
    return tagLabel;
  }
  const timestamp = formatReviewTimestamp(metadata.updated_at || null);
  return `${tagLabel} · ${metadata.updated_by || 'Unknown'}${
    timestamp ? ` · ${timestamp}` : ''
  }`;
};

type NoteAuthorship = Pick<SmallVariantReview, 'note_updated_by' | 'note_updated_at'>;

/**
 * Who wrote a review's note and when while a save of `note` is on its way, as the server will
 * answer: the note the review held keeps its author; a new or changed note has none until the
 * saved review names it. A repeat or Paraphase review (FindingReview) reads the same.
 */
export const pendingNoteAuthorship = (
  review: (NoteAuthorship & Pick<SmallVariantReview, 'note'>) | null | undefined,
  note: string | null,
): NoteAuthorship =>
  review && review.note === note
    ? { note_updated_by: review.note_updated_by, note_updated_at: review.note_updated_at }
    : { note_updated_by: null, note_updated_at: null };

type Classifier = Pick<SmallVariantReview, 'classified_by' | 'classified_at'>;

/**
 * Who classified the variant while a review save is on its way: a save that leaves the class and
 * its condition keeps them, any other names nobody until the saved review does.
 */
export const pendingClassifier = (
  review: SmallVariantReview | null | undefined,
  payload: Pick<SmallVariantReviewSavePayload, 'classification' | 'classified_for'>,
): Classifier =>
  review && (review.classification ?? null) === (payload.classification ?? null) && payload.classified_for === undefined
    ? { classified_by: review.classified_by, classified_at: review.classified_at }
    : { classified_by: null, classified_at: null };

export const formatReviewTimestamp = (value?: string | null) => {
  if (!value) return null;
  const timestamp = new Date(value);
  if (Number.isNaN(timestamp.getTime())) return null;
  return timestamp.toLocaleString();
};

export const formatCompoundHetPhaseStatus = (value?: string | null) => {
  if (!value) return 'Phase unknown';
  return COMPOUND_HET_PHASE_STATUS_LABELS[value] || value.replace(/_/g, ' ');
};

export const getUcscDb = (
  speciesName?: string,
  assemblyName?: string,
  assemblyVersion?: string,
) => {
  const species = `${speciesName || ''}`.toLowerCase();
  const assembly = `${assemblyName || ''} ${assemblyVersion || ''}`.toLowerCase();

  if (species.includes('mouse') || species.includes('mus musculus')) {
    if (assembly.includes('grcm39') || assembly.includes('mm39')) return 'mm39';
    if (assembly.includes('grcm38') || assembly.includes('mm10')) return 'mm10';
  }

  if (species.includes('human') || species.includes('homo sapiens') || !species) {
    // By the name, else the version, each read whole as the backend reads it: a part of either
    // ("hg38" in a version) is not read as GRCh38.
    const human = humanAssemblyOf(assemblyName, assemblyVersion);
    if (human === 'GRCh38') return 'hg38';
    if (human === 'GRCh37') return 'hg19';
    if (human === 'T2T-CHM13') return 'hs1';
  }

  return null;
};

export const getGnomadDataset = (
  speciesName?: string,
  assemblyName?: string,
  assemblyVersion?: string,
) => {
  const species = `${speciesName || ''}`.toLowerCase();
  if (!(species.includes('human') || species.includes('homo sapiens') || !species)) return null;
  const human = humanAssemblyOf(assemblyName, assemblyVersion);
  if (human === 'GRCh38') return 'gnomad_r4';
  if (human === 'GRCh37') return 'gnomad_r2_1';
  return null;
};

/**
 * gnomAD's structural-variant browser for the region a call spans.
 *
 * gnomAD has no identifier that maps onto a caller's SV, so this is a region view rather
 * than a variant page — the analyst compares the call against gnomAD's SVs over the same
 * interval. Returns null when there is nothing to compare against: a non-human species,
 * or an assembly gnomAD does not publish (T2T among them), where the coordinates would
 * not correspond.
 */
export const buildGnomadSvRegionHref = ({
  variant,
  speciesName,
  assemblyName,
  assemblyVersion,
}: {
  variant: Pick<StructuralVariant, 'chr' | 'start' | 'end'>;
  speciesName?: string;
  assemblyName?: string;
  assemblyVersion?: string;
}): string | null => {
  const dataset = getGnomadDataset(speciesName, assemblyName, assemblyVersion);
  if (!dataset) return null;
  const svDataset = dataset === 'gnomad_r4' ? 'gnomad_sv_r4' : 'gnomad_sv_r2_1';
  const chr = variant.chr.replace(/^chr/i, '');
  if (!chr || !Number.isFinite(variant.start)) return null;
  const start = Math.max(1, Math.trunc(variant.start));
  const end = Math.max(start, Math.trunc(variant.end ?? variant.start));
  return `https://gnomad.broadinstitute.org/region/${encodeURIComponent(
    `${chr}-${start}-${end}`,
  )}?dataset=${svDataset}`;
};

/**
 * The family pages a list of small variants is on: the family small-variant page, or the
 * monogenic NIPT page, whose cards are the same. IGV and the chromosome view lead back to it,
 * named by its route (`origin` on the chromosome view's link).
 */
export const SMALL_VARIANT_LIST_PAGES = ['small-variants', 'nipt'] as const satisfies readonly FamilyModuleKey[];
export type SmallVariantListPage = (typeof SMALL_VARIANT_LIST_PAGES)[number];
export const isSmallVariantListPage = (value: string | null): value is SmallVariantListPage =>
  (SMALL_VARIANT_LIST_PAGES as readonly string[]).includes(value ?? '');

export const buildSmallVariantNavigation = ({
  variant,
  familyId,
  locationSearch,
  projectId,
  listPage = 'small-variants',
}: {
  variant: SmallVariant;
  familyId?: string;
  locationSearch: string;
  projectId?: string;
  listPage?: SmallVariantListPage;
}) => {
  const chr = prefixedChromosome(variant.chr);
  const locus = `${chr}:${Math.max(1, variant.start)}-${Math.max(variant.start, variant.end)}`;
  const backSearch = locationSearch.startsWith('?') ? locationSearch.slice(1) : locationSearch;
  const igvBackPath = routePath`/families/${familyId}/${listPage}${raw(backSearch ? `?${backSearch}` : '')}`;
  const igvHref = routePath`/families/${familyId}/igv?locus=${locus}${raw(
    projectId ? `&project_id=${encodeURIComponent(projectId)}` : '',
  )}${raw(backSearch ? `&back=${encodeURIComponent(backSearch)}` : '')}&back_path=${igvBackPath}`;
  const viewHref = (() => {
    const chrom = variant.chr.replace(/^chr/, '');
    const start = Math.max(0, variant.start - 1_000_000);
    const end = variant.end + 1_000_000;
    const params = new URLSearchParams(locationSearch);
    params.set('start', String(start));
    params.set('end', String(end));
    params.set('origin', listPage);
    if (projectId) params.set('project_id', projectId);
    return routePath`/families/${familyId}/chromosome/${chrom}${raw(`?${params.toString()}`)}`;
  })();

  return { igvHref, locus, viewHref };
};

export const buildSmallVariantGeneInfoHref = (
  variant: SmallVariant,
  familyId?: string,
  projectId?: string,
) => geneInfoHref(variant.gene || variant.gene_id, familyId, projectId);

/**
 * Where a second-hit badge goes: the family's SV list, filtered to this gene.
 *
 * A gene can be hit by several SVs, each with its own phase (the badge's tooltip lists
 * them), so there is no single SV to jump to. The SV list over their span shows all of
 * them with the type, size, frequency and review state needed to judge whether one
 * completes a recessive genotype, and links on to IGV per SV from there.
 */
export const buildSvSecondHitHref = (
  variant: Pick<SmallVariant, 'gene' | 'gene_id' | 'sv_second_hit'>,
  familyId?: string,
  projectId?: string,
) => {
  if (!familyId) return null;
  const hit = variant.sv_second_hit;
  const params = new URLSearchParams();
  // Prefer the SVs' own span. Filtering by gene sends the analyst to an empty page
  // whenever the SV is annotated to a gene it does not positionally overlap — the SV
  // annotation includes flanking genes, the SV search demands a real overlap.
  if (hit?.chr && typeof hit.start === 'number' && typeof hit.end === 'number') {
    params.set('locus', `${hit.chr}:${hit.start}-${hit.end}`);
  } else {
    // No span (no SV the second hit names has a position): fall back to the gene the SV
    // hit, then the variant's own symbol.
    const geneLabel = (hit?.gene || variant.gene || variant.gene_id || '').trim();
    if (!geneLabel) return null;
    params.set('gene', geneLabel);
  }
  if (projectId) params.set('project_id', projectId);
  return routePath`/families/${familyId}/structural-variants${raw(`?${params.toString()}`)}`;
};

/**
 * SpliceAI's highest delta score with the change it describes and where SpliceAI places it:
 * "0.82 · donor gain +14" (bases from the variant). The score alone where the annotation has
 * no position.
 */
export const formatSpliceAi = (
  variant: Pick<
    SmallVariant,
    | 'spliceai_max'
    | 'spliceai_ds_ag'
    | 'spliceai_ds_al'
    | 'spliceai_ds_dg'
    | 'spliceai_ds_dl'
    | 'spliceai_dp_ag'
    | 'spliceai_dp_al'
    | 'spliceai_dp_dg'
    | 'spliceai_dp_dl'
  >,
): string | null => {
  if (typeof variant.spliceai_max !== 'number') return null;
  const changes: [number | null, number | null, string][] = [
    [variant.spliceai_ds_ag, variant.spliceai_dp_ag, 'acceptor gain'],
    [variant.spliceai_ds_al, variant.spliceai_dp_al, 'acceptor loss'],
    [variant.spliceai_ds_dg, variant.spliceai_dp_dg, 'donor gain'],
    [variant.spliceai_ds_dl, variant.spliceai_dp_dl, 'donor loss'],
  ];
  const top = changes.find(([score]) => score === variant.spliceai_max);
  const score = variant.spliceai_max.toFixed(2);
  if (!top || top[1] == null) return score;
  return `${score} · ${top[2]} ${top[1] > 0 ? '+' : ''}${top[1]}`;
};

// The rsIDs in a variant's rsID field, each once: VEP's Existing_variation joins them with other
// identifiers (`rs80357914&CM940165&COSV58787000`).
const rsidsOf = (value?: string | null): string[] =>
  Array.from(new Set((value || '').match(/\brs\d+\b/gi) ?? [])).map((id) => id.toLowerCase());

/**
 * A variant's change as a literature search names it: the protein change, else the cDNA change,
 * without the accession VEP writes it on (PubMed knows no `ENSP00000350283.3`). None where the
 * annotation has neither.
 */
export const variantChangeForSearch = (
  variant: Pick<SmallVariant, 'hgvsp' | 'hgvsc'>,
): string | null => hgvsWithoutAccession(variant.hgvsp) || hgvsWithoutAccession(variant.hgvsc);

// ClinVar's search field for a position on each assembly it places variants on.
const CLINVAR_POSITION_FIELDS: Partial<Record<string, string>> = {
  GRCh38: 'chrpos38',
  GRCh37: 'chrpos37',
};

/**
 * What the card's ClinVar link searches for, where the annotation matched no ClinVar record
 * (that link opens the record by its VariationID).
 *
 * ClinVar knows no Ensembl accession: `ENST00000357654.9:c.68_69del` finds nothing. In order:
 * - the rsIDs (`rs80357914`): each record of any allele at the site. ClinVar may name an indel in
 *   a repeat otherwise than VEP's HGVSc, which then finds nothing;
 * - the primary transcript's HGVSc where it is on a RefSeq transcript (`NM_007294.4:c.68_69del`),
 *   else its c. change on the RefSeq transcript VEP's MANE fields pair with it. MANE pairs
 *   identical transcripts, so the change reads the same on either. ClinVar opens the variant's
 *   record where it has one;
 * - the position on GRCh38 or GRCh37 (`17[chr] AND 43124027:43124029[chrpos38]`), REF's span:
 *   each record there, of any allele;
 * - the gene; else the locus.
 * A transcript in no MANE pair gives no search by its c. change, with the gene or on a RefSeq
 * accession matched to it: its numbering need not be that of ClinVar's transcript, and the
 * search could open the record of another variant.
 */
export const clinvarSearchTerm = ({
  variant,
  assemblyName,
  assemblyVersion,
}: {
  variant: Pick<SmallVariant, 'chr' | 'start' | 'end' | 'rsid' | 'gene' | 'gene_id' | 'hgvsc'> & {
    mane_refseq_id?: string | null;
  };
  assemblyName?: string;
  assemblyVersion?: string;
}): string => {
  const rsids = rsidsOf(variant.rsid);
  if (rsids.length) return rsids.join(' OR ');
  const hgvsc = (variant.hgvsc || '').trim();
  const change = hgvsWithoutAccession(hgvsc);
  if (change && /^[cn]\./.test(change)) {
    if (/^N[MR]_\d+\.\d+:/.test(hgvsc)) return hgvsc;
    if (variant.mane_refseq_id) return `${variant.mane_refseq_id}:${change}`;
  }
  const human = humanAssemblyOf(assemblyName, assemblyVersion);
  const positionField = human ? CLINVAR_POSITION_FIELDS[human] : undefined;
  if (positionField && Number.isFinite(variant.start)) {
    const end = Math.max(variant.start, variant.end);
    const span = end > variant.start ? `${variant.start}:${end}` : `${variant.start}`;
    return `${normalizeChrom(variant.chr)}[chr] AND ${span}[${positionField}]`;
  }
  const gene = variant.gene || variant.gene_id;
  return gene ? `${gene}[gene]` : formatLocus(variant);
};

// SpliceAI Lookup (the Broad's) scores the variant itself, on GRCh37 or GRCh38, one ALT at a time.
const SPLICEAI_LOOKUP_BUILDS: Partial<Record<string, string>> = {
  GRCh38: '38',
  GRCh37: '37',
};

export const buildSmallVariantExternalLinks = ({
  variant,
  speciesName,
  assemblyName,
  assemblyVersion,
}: {
  variant: Pick<
    SmallVariant,
    'chr' | 'start' | 'end' | 'ref' | 'alt' | 'rsid' | 'gene' | 'gene_id' | 'hgvsc' | 'hgvsp'
  > & { clinvar_variation_id?: string | null; mane_refseq_id?: string | null };
  speciesName?: string;
  assemblyName?: string;
  assemblyVersion?: string;
}) => {
  const locusLabel = formatLocus(variant);
  const geneLabel = variant.gene || variant.gene_id;
  // PubMed: the gene and the change (variantChangeForSearch), else the gene and the rsID.
  const changeLabel = variantChangeForSearch(variant) || rsidsOf(variant.rsid)[0] || null;
  const querySeed = [geneLabel, changeLabel].filter(Boolean).join(' ');
  const variantId =
    variant.ref && variant.alt
      ? `${variant.chr.replace(/^chr/, '')}-${variant.start}-${variant.ref}-${variant.alt}`
      : null;
  const gnomadDataset = getGnomadDataset(speciesName, assemblyName, assemblyVersion);
  const gnomadHref = variantId
    ? `https://gnomad.broadinstitute.org/variant/${encodeURIComponent(variantId)}${
        gnomadDataset ? `?dataset=${gnomadDataset}` : ''
      }`
    : null;
  // The gene's page in gnomAD, with its constraint (pLI, missense Z): by its Ensembl gene ID
  // without the version, else by its symbol, which gnomAD resolves; only on an assembly gnomAD
  // publishes.
  const gnomadGene = /^ENSG\d+/.test(variant.gene_id || '') ? variant.gene_id?.split('.')[0] : variant.gene;
  const gnomadGeneHref =
    gnomadDataset && gnomadGene
      ? `https://gnomad.broadinstitute.org/gene/${encodeURIComponent(gnomadGene)}?dataset=${gnomadDataset}`
      : null;
  const human = humanAssemblyOf(assemblyName, assemblyVersion);
  const spliceAiBuild = human ? SPLICEAI_LOOKUP_BUILDS[human] : undefined;
  const spliceAiHref =
    spliceAiBuild && variantId && !variantId.includes(',')
      ? `https://spliceailookup.broadinstitute.org/#variant=${encodeURIComponent(variantId)}&hg=${spliceAiBuild}`
      : null;
  const clinvarTerm = clinvarSearchTerm({ variant, assemblyName, assemblyVersion });
  const pubmedTerm = querySeed || locusLabel;
  const ucscDb = getUcscDb(speciesName, assemblyName, assemblyVersion);
  const ucscPosition = encodeURIComponent(
    `${variant.chr.startsWith('chr') ? variant.chr : `chr${variant.chr}`}:${variant.start}-${Math.max(
      variant.start,
      variant.end,
    )}`,
  );

  return [
    gnomadHref ? { label: 'gnomAD', href: gnomadHref } : null,
    gnomadGeneHref ? { label: 'gnomAD gene', href: gnomadGeneHref } : null,
    spliceAiHref ? { label: 'SpliceAI', href: spliceAiHref } : null,
    {
      label: 'ClinVar',
      // The record the annotation matched, by its VariationID where VEP --custom gave it;
      // else a search (clinvarSearchTerm).
      href: variant.clinvar_variation_id
        ? `https://www.ncbi.nlm.nih.gov/clinvar/variation/${encodeURIComponent(variant.clinvar_variation_id)}/`
        : `https://www.ncbi.nlm.nih.gov/clinvar/?term=${encodeURIComponent(clinvarTerm)}`,
    },
    {
      label: 'PubMed',
      href: `https://pubmed.ncbi.nlm.nih.gov/?term=${encodeURIComponent(pubmedTerm)}`,
    },
    geneLabel
      ? {
          label: 'OMIM',
          href: omimGeneHref(geneLabel),
        }
      : null,
    variant.gene
      ? {
          label: 'DECIPHER',
          href: decipherGeneHref(variant.gene),
        }
      : null,
    ucscDb
      ? {
          label: 'UCSC',
          href: `https://genome.ucsc.edu/cgi-bin/hgTracks?db=${encodeURIComponent(
            ucscDb,
          )}&position=${ucscPosition}`,
        }
      : null,
  ].filter((link): link is { label: string; href: string } => Boolean(link));
};

// "Smart" PubMed search combining the gene/variant with the patient's HPO terms,
// to find literature linking this gene/variant to the observed phenotype.
export const buildLiteraturePubmedHref = ({
  gene,
  proteinChange,
  hpoLabels = [],
}: {
  gene?: string | null;
  proteinChange?: string | null;
  hpoLabels?: string[];
}): string | null => {
  const geneTerm = (gene || '').trim();
  if (!geneTerm) return null;

  // Anchor on the gene (optionally OR'd with the protein change), then AND the
  // phenotype terms together as an OR group of quoted phrases.
  const anchorParts = [geneTerm, (proteinChange || '').trim()].filter(Boolean);
  const anchor = anchorParts.length > 1 ? `(${anchorParts.join(' OR ')})` : anchorParts[0];

  const phenotypes = Array.from(
    new Set(hpoLabels.map((label) => label.trim()).filter(Boolean)),
  ).map((label) => `"${label}"`);
  const phenotypeGroup = phenotypes.length ? ` AND (${phenotypes.join(' OR ')})` : '';

  return `https://pubmed.ncbi.nlm.nih.gov/?term=${encodeURIComponent(`${anchor}${phenotypeGroup}`)}`;
};

/**
 * The ranking's own order of two prioritised variants: by the rank the server gave each, in the
 * order the search was ranked by (the combined or the variant score), the better rank first,
 * and a variant without a rank after every ranked one. Negative when `left` comes first.
 */
export const compareByRank = (
  left: { priority?: { rank?: number | null } | null },
  right: { priority?: { rank?: number | null } | null },
): number => {
  const leftRank = left.priority?.rank ?? null;
  const rightRank = right.priority?.rank ?? null;
  if (leftRank === null && rightRank === null) return 0;
  if (leftRank === null) return 1;
  if (rightRank === null) return -1;
  return leftRank - rightRank;
};

/** Header hint on every sortable column of a server-paged table: the sort runs in the browser. */
export const PAGE_SORT_NOTE =
  'Sorts the rows shown on this page only; other pages keep the server order.';

export const sortSmallVariants = (
  variants: SmallVariant[],
  tableSortKey: TableSortKey,
  tableSortAsc: boolean,
) => {
  const sorted = [...variants];
  sorted.sort((left, right) => {
    let diff = 0;

    if (tableSortKey === 'priority') {
      // The ranking's order, by whichever score it was ranked by; unranked variants last.
      diff = compareByRank(left, right);
      if (diff === 0) diff = compareChromosomes(left.chr, right.chr);
      if (diff === 0) diff = left.start - right.start;
      // Priority is intrinsically descending; the asc/desc toggle still flips it below.
      return tableSortAsc ? -diff : diff;
    }
    if (tableSortKey === 'position') {
      diff = compareChromosomes(left.chr, right.chr);
      if (diff === 0) diff = left.start - right.start;
      if (diff === 0) diff = left.end - right.end;
      if (diff === 0) {
        diff = (left.gene || '').localeCompare(right.gene || '', undefined, {
          sensitivity: 'base',
          numeric: true,
        });
      }
    } else if (tableSortKey === 'gene') {
      diff = (left.gene || '').localeCompare(right.gene || '', undefined, {
        sensitivity: 'base',
        numeric: true,
      });
      if (diff === 0) diff = compareChromosomes(left.chr, right.chr);
      if (diff === 0) diff = left.start - right.start;
    } else if (tableSortKey === 'impact') {
      diff = getImpactRank(left.impact) - getImpactRank(right.impact);
      if (diff === 0) {
        diff = (left.gene || '').localeCompare(right.gene || '', undefined, {
          sensitivity: 'base',
          numeric: true,
        });
      }
      if (diff === 0) diff = compareChromosomes(left.chr, right.chr);
      if (diff === 0) diff = left.start - right.start;
    }

    return tableSortAsc ? diff : -diff;
  });

  return sorted;
};
