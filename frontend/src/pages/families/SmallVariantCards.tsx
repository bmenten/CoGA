import React, { memo, useMemo, useState } from 'react';
import { Link } from 'react-router';
import type { ApiFamilyRelationship } from '../../lib/apiTypes';
import { hgvsWithoutAccession } from '../../lib/hgvs';
import ClinvarChip, { ClinvarDetails } from './ClinvarChip';
import ClinvarQualifierChips from './ClinvarQualifierChips';
import type {
  FamilyMember,
  RankedBy,
  SmallVariant,
  SmallVariantTagDefinition,
} from './smallVariantTypes';
import {
  COLLABORATION_QUICK_TAGS,
} from './smallVariantTags';
import {
  buildSmallVariantExternalLinks,
  buildSmallVariantGeneInfoHref,
  buildSmallVariantNavigation,
  type SmallVariantListPage,
  buildSvSecondHitHref,
  cardReviewTagKeys,
  formatFrequency,
  formatCompoundHetPhaseStatus,
  formatGenomicChange,
  formatTokenLabel,
  formatVariantChange,
  getClinvarHighlightTone,
  getImpactTone,
  parseVariantIds,
  reviewClassChips,
  sortReviewTagKeys,
} from './smallVariantResultUtils';
import FilterTranscriptNote from './FilterTranscriptNote';
import TranscriptPopup, { getVariantTranscripts } from './SmallVariantTranscripts';
import FindingCard, { FindingLinks, FindingMore, type FindingFold } from './FindingCard';
import EarlierClassifications from './EarlierClassifications';
import ReviewAnnotations from './ReviewAnnotations';
import ReviewQuickTags from './ReviewQuickTags';
import CardCollapseToggle from './CardCollapseToggle';
import OneOfTwoAlleles from './OneOfTwoAlleles';
import SvSecondHitBadge from './SvSecondHitBadge';
import VariantPriorityBlock, { shownScore } from './VariantPriorityBlock';
import { VariantScoreBadge } from './VariantScoreCell';
import SmallVariantGenotypes from './SmallVariantGenotypes';
import NiptClassificationBlock from './NiptClassificationBlock';
import type { NiptTrio } from './niptGenotypes';
import { geneDiseaseStateOf, useVariantCardList } from './variantCardList';
import { GeneCurationLine, GeneDiseaseSummaryLine, VariantGeneDiseases } from './VariantGeneDiseases';
import { PredictionList, variantPredictions } from './smallVariantPredictions';

// annotation_extra keys the disclosure leaves out: those the card surfaces itself, so it does not
// repeat them, and the annotation's ClinVar. These are the names the annotation carries (see
// variant_annotation_parser); the parser maps the VEP spellings (am_class,
// AlphaMissense_pathogenicity) onto them on import.
const CARD_CONSUMED_EXTRA_KEYS = new Set([
  'alpha_missense_class',
  'alpha_missense_pathogenicity',
  // gnomAD's own site filters: a failed one is in the Frequencies column (GNOMAD_FILTER_ROWS).
  // The exomes' is under "Other scores & annotations", with the exomes' frequency.
  'gnomad_filter',
  'gnomad_genomes_filter',
  // The annotation's own ClinVar (VEP's cache's classification, kept apart where a ClinVar file
  // was annotated, and the file's allele ID): a variant's ClinVar is CoGA's release's only, so
  // the annotation's is not shown.
  'clinvar_vep_cache',
  'clinvar_allele_id',
]);

// annotation_extra keys the disclosure names in words rather than by the raw key. The VCF's own
// MISSENSE_Z is stored under the annotation's gene_missense_z: as a raw key it would read like the gene
// profile's Missense Z in the In silico column, which PP2 reads first.
const EXTRA_KEY_LABELS: Record<string, string> = {
  gene_missense_z: 'Missense Z (gnomAD, from the VCF)',
  gnomad_ac: 'gnomAD allele count',
  gnomad_an: 'gnomAD allele number',
  gnomad_exomes_filter: 'gnomAD exomes filter',
};

// The population frequencies the card's Frequencies column shows; any other one the annotation
// holds is listed under "Other scores & annotations".
const FREQUENCY_COLUMN_KEYS = new Set([
  'gnomad_af',
  'gnomad_popmax_af',
  'max_af',
  'gnomad_faf95_af',
  'gnomad_genomes_af',
  'topmed_af',
]);

const POPULATION_FREQUENCY_LABELS: Record<string, string> = {
  gnomad_exomes_af: 'gnomAD exomes',
  gnomad_exomes_popmax_af: 'gnomAD exomes popmax',
  gnomad_genomes_popmax_af: 'gnomAD genomes popmax',
  gnomad_exomes_faf95_af: 'gnomAD exomes FAF95',
  gnomad_genomes_faf95_af: 'gnomAD genomes FAF95',
  gnomad_mt_af_hom: 'gnomAD mtDNA, homoplasmic',
  gnomad_mt_af_het: 'gnomAD mtDNA, heteroplasmic',
};

// gnomAD's own site filter, where a --custom gnomAD file was annotated with it, under the
// frequency it qualifies: a site that fails it (AC0, RF …) has a frequency gnomAD itself does
// not trust. A passing site shows nothing.
const GNOMAD_FILTER_ROWS = {
  gnomad: { key: 'gnomad_filter', label: 'gnomAD filter' },
  genomes: { key: 'gnomad_genomes_filter', label: 'genomes filter' },
} as const;

const failedGnomadFilterRow = (
  variant: SmallVariant,
  { key, label }: (typeof GNOMAD_FILTER_ROWS)[keyof typeof GNOMAD_FILTER_ROWS],
) => {
  const value = variant.annotation_extra?.[key];
  return typeof value === 'string' && value && value !== 'PASS'
    ? [{ label, value: `${value} (fails gnomAD's own QC)`, href: undefined }]
    : [];
};

// A field that listed several different numbers (one per transcript, record or allele) is
// read as none of them; its text is kept under `<field>_values` and shown as such.
const SEVERAL_VALUES_SUFFIX = '_values';

const annotationExtraLabel = (key: string): string => {
  const label = EXTRA_KEY_LABELS[key.toLowerCase()];
  if (label) return label;
  if (key.endsWith(SEVERAL_VALUES_SUFFIX)) {
    const field = key.slice(0, -SEVERAL_VALUES_SUFFIX.length).replace(/_/g, ' ');
    return `${field} (several values, none read)`;
  }
  return key.replace(/_/g, ' ');
};

// A list (several ClinVar conditions) as one line, an object as its JSON, never "[object Object]".
const annotationExtraValue = (value: unknown): string => {
  if (Array.isArray(value)) return value.map((item) => annotationExtraValue(item)).join('; ');
  if (value !== null && typeof value === 'object') return JSON.stringify(value);
  return String(value);
};

// Detail-disclosure annotations, built only when a card's "More annotations"
// section is open (see openCardIds) so collapsed cards skip this per-render work.
const buildVariantDetailData = (variant: SmallVariant, shownExtraKeys: readonly string[]) => {
  const populationFrequencies = Object.entries(variant.population_frequencies || {}).filter(
    ([, value]) => typeof value === 'number' && Number.isFinite(value),
  );
  // Anything the card lifts out of annotation_extra is excluded, so no score is listed twice:
  // also what its predictions show (the VCF's missense Z, where the gene profile holds none).
  const additionalAnnotations = Object.entries(variant.annotation_extra || {}).filter(
    ([key, value]) =>
      value !== null &&
      value !== '' &&
      !CARD_CONSUMED_EXTRA_KEYS.has(key.toLowerCase()) &&
      !shownExtraKeys.includes(key),
  );
  // Only what the card does not already show: the predictions and the gene's constraint are in
  // its In silico column and under "Other predictions" (variantPredictions).
  const scoreItems = [
    variant.lof_filter ? { label: 'LoF filter', value: variant.lof_filter } : null,
    variant.lof_flags ? { label: 'LoF flags', value: variant.lof_flags } : null,
    variant.nmd ? { label: 'NMD', value: formatTokenLabel(variant.nmd) } : null,
    // The frequencies the Frequencies column leaves out, such as gnomAD's per-dataset popmax.
    ...populationFrequencies
      .filter(([key]) => !FREQUENCY_COLUMN_KEYS.has(key))
      .map(([key, value]) => ({
        label: POPULATION_FREQUENCY_LABELS[key] ?? key.replace(/_/g, ' '),
        value: formatFrequency(value),
      })),
  ].filter((item): item is { label: string; value: string } => Boolean(item));
  return { scoreItems, additionalAnnotations };
};

// The transcript's change as VEP's HGVSc writes it: c. on a coding transcript, n. on a non-coding
// one, which has no protein change. Of HGVS.p, HGVS.c and HGVS.n, the first the annotation holds
// is in bold: it names the variant to a reader. On the transcript the card names, so without its
// accession.
const transcriptHgvsRows = (variant: SmallVariant) => {
  const change = hgvsWithoutAccession(variant.hgvsc);
  const protein = hgvsWithoutAccession(variant.hgvsp);
  if (change?.startsWith('n.')) return [{ label: 'HGVS.n', value: change, lead: true }];
  return [
    { label: 'HGVS.c', value: change, lead: !protein && Boolean(change) },
    { label: 'HGVS.p', value: protein, lead: Boolean(protein) },
  ];
};

// The links of a card's footer after IGV, the chromosome view and OMIM, in this order.
const FOOTER_LINK_LABELS = ['DECIPHER', 'PubMed', 'UCSC'] as const;

/** What every card of a list takes: the family, the review actions and the ranking. */
export interface SmallVariantCardListProps {
  members: FamilyMember[];
  // The family's pedigree links: who is whose parent, for the mark on a parent's AF.
  relationships?: ApiFamilyRelationship[];
  familyId?: string;
  projectId?: string;
  locationSearch: string;
  speciesName?: string;
  assemblyName?: string;
  assemblyVersion?: string;
  tags: SmallVariantTagDefinition[];
  reviewIsPending?: boolean;
  onEditReview: (variant: SmallVariant) => void;
  onAcmgClassify: (variant: SmallVariant) => void;
  onToggleReviewTag: (variant: SmallVariant, tagKey: string) => Promise<void>;
  // The score the page is ranked by, which each card's priority leads with.
  rankedBy?: RankedBy;
  // The NIPT list's samples: a NIPT variant's genotypes show the plasma's and the father's
  // reads as the analysis read them, without the fetus (niptGenotypeEntries).
  niptTrio?: NiptTrio | null;
  // The page the list is on, where a card's IGV and chromosome-view links lead back to.
  listPage?: SmallVariantListPage;
}

/**
 * What the cards of one list share (useVariantCardList), and the transcript list open. A card is
 * known by its key: its variant's id, or in a group the group's and the variant's, so a variant
 * in two compound-het pairs folds in each on its own.
 */
export const useSmallVariantCardList = (
  genes: Array<string | null | undefined>,
  tags: SmallVariantTagDefinition[],
) => {
  const list = useVariantCardList(genes, tags);
  const [transcriptPopupVariant, setTranscriptPopupVariant] = useState<SmallVariant | null>(null);
  return useMemo(
    () => ({
      ...list,
      openTranscripts: setTranscriptPopupVariant,
      transcriptPopup: transcriptPopupVariant ? (
        <TranscriptPopup variant={transcriptPopupVariant} onClose={() => setTranscriptPopupVariant(null)} />
      ) : null,
    }),
    [list, transcriptPopupVariant],
  );
};

export type SmallVariantCardList = ReturnType<typeof useSmallVariantCardList>;

/** A card's place in a group (a compound-het pair, a carrier screen's gene). */
export interface GroupedCardPlace {
  // What heads the card, with its change, instead of the gene the group is headed by:
  // "Variant 1 of 2".
  label: string;
  // What the card's fold button names it by for a screen reader.
  subject: string;
}

interface SmallVariantCardProps extends SmallVariantCardListProps {
  variant: SmallVariant;
  list: SmallVariantCardList;
  // The card's key in the list; the variant's id unless it is in a group.
  cardKey?: string;
  // In a group, the gene and its disease lines head the group, once.
  grouped?: GroupedCardPlace;
}

/**
 * One small variant's card: the variant, its genotypes, frequencies and predictions, the
 * review actions and the further detail. On its own in a list it is headed by its gene; in a
 * group, by its place in the group and its change. A card renders again only when its variant,
 * the list's shared state or a prop changed.
 */
export const SmallVariantCard = memo(SmallVariantCardView);

function SmallVariantCardView({
  variant,
  list,
  cardKey,
  grouped,
  members,
  relationships,
  familyId,
  projectId,
  locationSearch,
  speciesName,
  assemblyName,
  assemblyVersion,
  reviewIsPending = false,
  onEditReview,
  onAcmgClassify,
  onToggleReviewTag,
  rankedBy = null,
  niptTrio = null,
  listPage,
}: SmallVariantCardProps) {
  const key = cardKey ?? variant.id;
  const { locus, igvHref, viewHref } = buildSmallVariantNavigation({
    variant,
    familyId,
    locationSearch,
    projectId,
    listPage,
  });
  const geneInfoHref = buildSmallVariantGeneInfoHref(variant, familyId, projectId);
  const externalLinks = buildSmallVariantExternalLinks({
    variant,
    speciesName,
    assemblyName,
    assemblyVersion,
  });
  const transcripts = getVariantTranscripts(variant);
  const transcriptLabel = variant.transcript_id || transcripts[0]?.transcript_id || 'View transcripts';
  const detailsOpen = list.openCardIds.has(key);
  const geneDiseaseState = geneDiseaseStateOf(list, variant.gene);
  const sortedReviewTags = sortReviewTagKeys(variant.review?.tags || [], list.tagMap);
  const isExcluded = sortedReviewTags.includes(COLLABORATION_QUICK_TAGS.excluded);
  // The review's class once, by the one rule: in the heading, and among the tags
  // only as its own class tag; a class tag that is not the class shown is no chip.
  const reviewClass = reviewClassChips(
    variant.review?.classification,
    variant.review?.tags,
    cardReviewTagKeys(sortedReviewTags),
  );
  const visibleReviewTags = reviewClass.tagKeys;

  const consequenceLabel = formatTokenLabel(variant.effect);
  // The change in g. notation from the VCF record: the card's HGVS.g where the annotation
  // has no HGVSg of VEP's, and what an excluded card is named by.
  const genomicChange = formatGenomicChange(variant);
  // The change, which tells two variants in one gene apart: under a folded card's heading,
  // and in a group, as its heading.
  const changeLabel = formatVariantChange(variant);
  const fold: FindingFold = {
    ...list.foldOf(key, isExcluded),
    subject: grouped?.subject || variant.gene || variant.gene_id || genomicChange || variant.id,
    exclusion: isExcluded
      ? {
          tagMetadata: variant.review?.tag_metadata,
          onUndo: () => {
            void onToggleReviewTag(variant, COLLABORATION_QUICK_TAGS.excluded);
          },
          readOnly: list.readOnly,
          pending: reviewIsPending,
        }
      : null,
    // The heading names the gene only: the change tells two variants in one gene apart. In a
    // group the heading is the change.
    summary: grouped ? null : changeLabel,
  };
  const variantIds = parseVariantIds(variant.rsid);
  const popFreq = variant.population_frequencies || {};
  const gnomadLink = externalLinks.find((link) => link.label === 'gnomAD');
  const clinvarLink = externalLinks.find((link) => link.label === 'ClinVar');
  const omimLink = externalLinks.find((link) => link.label === 'OMIM');
  const footerLinks = FOOTER_LINK_LABELS.flatMap((label) => externalLinks.filter((link) => link.label === label));
  const predictions = variantPredictions(variant, {
    spliceAi: externalLinks.find((link) => link.label === 'SpliceAI')?.href,
    gnomadGene: externalLinks.find((link) => link.label === 'gnomAD gene')?.href,
  });
  const { scoreItems = [], additionalAnnotations = [] } = detailsOpen
    ? buildVariantDetailData(variant, predictions.shownExtraKeys)
    : {};
  const freqRows = [
    { label: 'gnomAD', value: formatFrequency(variant.gnomad_af), href: gnomadLink?.href },
    ...failedGnomadFilterRow(variant, GNOMAD_FILTER_ROWS.gnomad),
    { label: 'gnomAD popmax', value: formatFrequency(popFreq.gnomad_popmax_af), href: undefined },
    // VEP's MAX_AF: the highest frequency over the 1000 Genomes and gnomAD populations
    // VEP reads, not gnomAD's popmax.
    { label: 'MAX_AF (VEP)', value: formatFrequency(popFreq.max_af), href: undefined },
    // gnomAD's filtering allele frequency, which BA1 and BS1 read where it is annotated.
    { label: 'gnomAD FAF95', value: formatFrequency(popFreq.gnomad_faf95_af), href: undefined },
    { label: 'genomes', value: formatFrequency(popFreq.gnomad_genomes_af), href: undefined },
    ...failedGnomadFilterRow(variant, GNOMAD_FILTER_ROWS.genomes),
    { label: 'TOPMed', value: formatFrequency(popFreq.topmed_af), href: undefined },
    ...(typeof variant.gnomad_hom_count === 'number'
      ? [{ label: 'gnomAD hom', value: String(variant.gnomad_hom_count), href: undefined }]
      : []),
  ].filter((row) => row.label === 'gnomAD' || row.value !== '—');
  const ic = variant.internal_cohort;

  // ClinVar's classification sets the card's left rail and, on a small variant's card
  // alone, its background: light red for (likely) pathogenic, light orange for a conflict
  // that lists a (likely) pathogenic classification, light green for (likely) benign; every
  // other classification keeps the white card.
  return (
    <FindingCard
      rail={getClinvarHighlightTone(variant.clinvar)}
      className="small-variant-card"
      heading={
        <div className="variant-card-headline">
          <CardCollapseToggle collapsed={fold.folded} onToggle={fold.toggle} subject={fold.subject} />
          {grouped ? (
            // In a group, which heads the card with the gene: the variant's place in it and its
            // change.
            <>
              <span className="variant-card-group-place">{grouped.label}</span>
              <span className="variant-card-gene">{changeLabel}</span>
            </>
          ) : geneInfoHref ? (
            <Link to={geneInfoHref} className="variant-card-gene">
              {variant.gene || variant.gene_id || 'Intergenic variant'}
            </Link>
          ) : (
            <span className="variant-card-gene">
              {variant.gene || variant.gene_id || 'Intergenic variant'}
            </span>
          )}
          {/* The consequence is what the variant is, so it belongs with the gene
              rather than heading the left column. */}
          <span className={`variant-card-chip variant-card-chip--${getImpactTone(variant.impact)}`}>
            {consequenceLabel !== '—' ? consequenceLabel : variant.impact || 'Impact n/a'}
          </span>
          {variant.lof ? (
            <span className="variant-card-chip variant-card-chip--critical">LoF {variant.lof}</span>
          ) : null}
          {variant.sv_second_hit ? (
            <SvSecondHitBadge
              hit={variant.sv_second_hit}
              href={buildSvSecondHitHref(variant.sv_second_hit, familyId, projectId)}
            />
          ) : null}
        </div>
      }
      tags={
        <>
          {/* ClinVar's classification (CoGA's release's) with its review stars; its review,
              a conflict's submissions and the conditions on hover. */}
          {variant.clinvar ? <ClinvarChip variant={variant} href={clinvarLink?.href} /> : null}
          <ClinvarQualifierChips clinvar={variant.clinvar} />
          {/* The class the review shows: a class word as its label, not as typed. */}
          {reviewClass.label ? (
            <span className={`variant-card-chip variant-card-chip--${reviewClass.tone}`}>
              {reviewClass.label}
            </span>
          ) : null}
        </>
      }
      fold={fold}
      subhead={
        <>
          {/* What the analysts wrote, first under the heading, with who wrote it and when. */}
          <ReviewAnnotations
            review={variant.review}
            tagKeys={visibleReviewTags}
            tagMap={list.tagMap}
            leading={
              variant.review?.compound_het ? (
                <span className="variant-card-chip variant-card-chip--impact">Comp-het pair</span>
              ) : null
            }
          />

          {/* The classes CoGA's other reviews give the variant. */}
          <EarlierClassifications earlier={variant.earlier_classifications} />

          {/* Which diseases the gene is linked to, at a glance; every link is under
              "More annotations & detail". Then the gene's curated modes of inheritance
              and its ClinGen dosage curation. A group shows them once, for its gene. */}
          {grouped ? null : (
            <>
              <GeneDiseaseSummaryLine
                {...geneDiseaseState}
                onShowAll={() => list.setCardDetailsOpen(key, true)}
              />
              <GeneCurationLine links={geneDiseaseState.links} penetrance={variant.gene_incomplete_penetrance}>
                {variant.one_of_two_alleles ? (
                  <OneOfTwoAlleles
                    label={variant.one_of_two_alleles}
                    svSecondHit={variant.sv_second_hit}
                    familyId={familyId}
                    projectId={projectId}
                    locationSearch={locationSearch}
                  />
                ) : null}
              </GeneCurationLine>
            </>
          )}

          {variant.nipt ? <NiptClassificationBlock nipt={variant.nipt} /> : null}

          {/* The score alone; its breakdown on hover and under "More annotations & detail". */}
          {variant.priority ? (
            <div className="variant-card-diseases">
              <span className="variant-card-col-key">{shownScore(variant.priority, rankedBy).label}</span>
              <VariantScoreBadge priority={variant.priority} rankedBy={rankedBy} />
            </div>
          ) : null}
        </>
      }
      columns={[
        {
          key: 'variant',
          label: 'Variant',
          content: (
            <>
              {transcripts.length || variant.mane_select || variant.canonical || variant.alt_allele ? (
                // MANE and Canonical describe this transcript, so they ride with the
                // accession rather than sitting up with the consequence.
                <div className="variant-card-transcript-row">
                  {transcripts.length ? (
                    <button
                      type="button"
                      className="variant-transcript-trigger"
                      onClick={() => list.openTranscripts(variant)}
                    >
                      <span className="variant-transcript-trigger-id">{transcriptLabel}</span>
                      <span className="variant-transcript-trigger-count">
                        {transcripts.length} transcript{transcripts.length === 1 ? '' : 's'}
                      </span>
                    </button>
                  ) : null}
                  {variant.alt_allele ? (
                    // A multi-allelic record (ALT G,T): the card's annotation is one
                    // allele's; the transcript list names each allele's.
                    <span
                      className="variant-card-chip variant-card-chip--soft"
                      title="Multi-allelic record: the consequence, HGVS, frequencies and scores shown are those of this ALT allele"
                    >
                      ALT {variant.alt_allele}
                    </span>
                  ) : null}
                  {variant.mane_select ? (
                    <span className="variant-card-chip variant-card-chip--success">MANE</span>
                  ) : null}
                  {variant.canonical ? (
                    <span className="variant-card-chip variant-card-chip--soft">Canonical</span>
                  ) : null}
                </div>
              ) : null}
              {/* The card describes the primary transcript; when the search's annotation
                  filters held on another one, it is named here with what it reads
                  otherwise, e.g. a SIFT the filter kept that the card's
                  transcript does not have. */}
              <FilterTranscriptNote
                variant={variant}
                className="variant-card-filter-transcript"
                idClassName="variant-card-filter-transcript-id"
              />
              <dl className="variant-card-mini-dl">
                <div>
                  {/* VEP's HGVSg where the annotation has it; else derived from the VCF record
                      (smallVariantResultUtils.formatGenomicChange). */}
                  <dt>HGVS.g</dt>
                  <dd>
                    {variant.hgvsg || genomicChange || '—'}
                    {variant.cytoband ? (
                      <span className="variant-card-cytoband">({variant.cytoband})</span>
                    ) : null}
                  </dd>
                </div>
                {transcriptHgvsRows(variant).map((row) => (
                  <div key={row.label}>
                    <dt>{row.label}</dt>
                    <dd className={row.lead ? 'variant-card-hgvs-lead' : undefined}>{row.value || '—'}</dd>
                  </div>
                ))}
              </dl>
            </>
          ),
        },
        // Genotypes take a column of their own, as in seqr: the call per member is read across
        // the same row as the variant, not under it.
        ...(members.length
          ? [
              {
                key: 'genotypes',
                title: 'Genotypes',
                content: (
                  <SmallVariantGenotypes
                    variant={variant}
                    members={members}
                    relationships={relationships}
                    niptTrio={niptTrio}
                  />
                ),
              },
            ]
          : []),
        {
          key: 'frequencies',
          // The heading is the way to the population data behind these numbers.
          title: gnomadLink ? (
            <a
              href={gnomadLink.href}
              target="_blank"
              rel="noreferrer"
              className="variant-card-col-title-link"
              title="Open this variant in gnomAD"
            >
              Frequencies
            </a>
          ) : (
            'Frequencies'
          ),
          content: (
            <>
              <dl className="variant-card-mini-dl">
                {freqRows.map((row) => (
                  <div key={row.label}>
                    <dt>{row.label}</dt>
                    <dd>
                      {row.href ? (
                        <a
                          href={row.href}
                          target="_blank"
                          rel="noreferrer"
                          className="variant-card-resource variant-card-resource--clinical"
                        >
                          {row.value}
                        </a>
                      ) : (
                        row.value
                      )}
                    </dd>
                  </div>
                ))}
              </dl>
              <div className="variant-card-coga">
                <span className="variant-card-col-key">CoGA cohort</span>
                {ic ? (
                  <span className="variant-card-coga-value">
                    {ic.samples} sample{ic.samples === 1 ? '' : 's'} · {ic.het} het / {ic.hom} hom
                    {' · '}
                    {ic.families} famil{ic.families === 1 ? 'y' : 'ies'}
                  </span>
                ) : (
                  <span className="variant-card-empty-note">Not seen in your cohort</span>
                )}
              </div>
            </>
          ),
        },
        {
          key: 'in-silico',
          title: 'In silico',
          content: predictions.column.length ? (
            <PredictionList rows={predictions.column} className="variant-card-mini-dl" />
          ) : (
            <p className="variant-card-empty-note">No predictions imported.</p>
          ),
        },
      ]}
      actions={
        <>
          <ReviewQuickTags
            tagKeys={sortedReviewTags}
            readOnly={list.readOnly}
            pending={reviewIsPending}
            onToggle={(tagKey) => void onToggleReviewTag(variant, tagKey)}
          />
          <button
            type="button"
            className="variant-review-link"
            onClick={() => onEditReview(variant)}
          >
            Tags &amp; notes
          </button>
          <button
            type="button"
            className="variant-review-link"
            onClick={() => onAcmgClassify(variant)}
          >
            ACMG classify
          </button>
        </>
      }
      // The links every finding card has, in the same order (FindingLinks).
      links={
        <FindingLinks
          igv={{ href: igvHref, label: `Open IGV at ${locus}` }}
          chromosome={{ href: viewHref, label: `Open chromosome view around ${locus}` }}
          omim={omimLink?.href}
        >
          {footerLinks.map((link) => (
            <a
              key={link.label}
              href={link.href}
              target="_blank"
              rel="noreferrer"
              className="variant-card-resource variant-card-resource--clinical"
            >
              {link.label}
            </a>
          ))}
        </FindingLinks>
      }
      more={
        <FindingMore open={detailsOpen} onToggle={(open) => list.setCardDetailsOpen(key, open)}>
          {/* The full width of the card, Monarch's and OMIM's lists side by side:
              disease names are long, and a narrow column wraps them to a few
              words a line. */}
          <div className="variant-card-section variant-card-section--wide">
            <p className="variant-card-section-title">Gene&ndash;disease associations</p>
            <VariantGeneDiseases {...geneDiseaseState} />
          </div>
          {variant.priority ? (
            <div className="variant-card-section variant-card-section--wide">
              <p className="variant-card-section-title">Prioritisation</p>
              <VariantPriorityBlock priority={variant.priority} rankedBy={rankedBy} />
            </div>
          ) : null}
          <ClinvarDetails values={variant.clinvar_coga ?? []} />
          <div className="variant-card-section">
            <p className="variant-card-section-title">Identifiers &amp; alleles</p>
            <dl className="variant-card-detail-list">
              {variant.gene_id ? (
                <div className="variant-card-detail-row">
                  <dt>Gene ID</dt>
                  <dd>{variant.gene_id}</dd>
                </div>
              ) : null}
              <div className="variant-card-detail-row">
                <dt>Alleles</dt>
                <dd>
                  {variant.ref || '—'} → {variant.alt || '—'}
                </dd>
              </div>
              {variantIds.length ? (
                <div className="variant-card-detail-row">
                  <dt>dbSNP</dt>
                  <dd className="variant-card-idlist">
                    {variantIds.map((entry) =>
                      entry.href ? (
                        <a
                          key={entry.id}
                          href={entry.href}
                          target="_blank"
                          rel="noreferrer"
                          className="variant-card-id-link"
                          title={entry.source ? `${entry.source} ${entry.id}` : entry.id}
                        >
                          {entry.id}
                        </a>
                      ) : (
                        <span key={entry.id}>{entry.id}</span>
                      ),
                    )}
                  </dd>
                </div>
              ) : null}
            </dl>
          </div>
          {variant.review?.compound_het ? (
            <div className="variant-card-section">
              <p className="variant-card-section-title">Compound-het pair</p>
              <div className="variant-compound-het-summary">
                <div className="variant-compound-het-summary-row">
                  <span className="analysis-pill analysis-pill--muted">Gene</span>
                  <span>
                    {variant.review.compound_het.gene ||
                      variant.review.compound_het.gene_id ||
                      variant.gene ||
                      variant.gene_id ||
                      'Compound het group'}
                  </span>
                </div>
                <div className="variant-compound-het-summary-row">
                  <span className="analysis-pill analysis-pill--muted">Partner</span>
                  <span>{variant.review.compound_het.partner_variant_ids.join(', ')}</span>
                </div>
                <div className="variant-compound-het-summary-row">
                  <span className="analysis-pill analysis-pill--muted">Phase</span>
                  <span>
                    {formatCompoundHetPhaseStatus(variant.review.compound_het.phase_status)}
                  </span>
                </div>
              </div>
            </div>
          ) : null}
          {predictions.more.length ? (
            <div className="variant-card-section">
              <p className="variant-card-section-title">Other predictions</p>
              <PredictionList rows={predictions.more} className="variant-card-detail-list" />
            </div>
          ) : null}
          {/* The full width of the card: its names are long and its values (ClinVar's
              conditions above all) longer, which a column of its own squeezed into a
              few characters a line. */}
          <div className="variant-card-section variant-card-section--wide">
            <p className="variant-card-section-title">Other scores &amp; annotations</p>
            {scoreItems.length || additionalAnnotations.length ? (
              <dl className="variant-card-detail-list variant-card-detail-list--wide">
                {scoreItems.map((item) => (
                  <div key={item.label} className="variant-card-detail-row">
                    <dt>{item.label}</dt>
                    <dd>{item.value}</dd>
                  </div>
                ))}
                {additionalAnnotations.map(([label, value]) => (
                  <div key={label} className="variant-card-detail-row">
                    <dt>{annotationExtraLabel(label)}</dt>
                    <dd>{annotationExtraValue(value)}</dd>
                  </div>
                ))}
              </dl>
            ) : (
              <p className="variant-card-empty-note">No further annotations imported.</p>
            )}
          </div>
        </FindingMore>
      }
    />
  );
}

interface SmallVariantCardsProps extends SmallVariantCardListProps {
  variants: SmallVariant[];
}

export default function SmallVariantCards({ variants, ...props }: SmallVariantCardsProps) {
  const list = useSmallVariantCardList(
    variants.map((variant) => variant.gene),
    props.tags,
  );
  return (
    <div className="variant-card-list">
      {variants.map((variant) => (
        <SmallVariantCard key={variant.id} variant={variant} list={list} {...props} />
      ))}
      {list.transcriptPopup}
    </div>
  );
}
