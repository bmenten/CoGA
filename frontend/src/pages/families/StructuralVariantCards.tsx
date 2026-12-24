import { Fragment, useState } from 'react';
import type React from 'react';
import { Link, useLocation } from 'react-router';
import { decipherGeneHref } from '../../lib/decipher';
import { geneInfoHref } from '../../lib/geneInfo';
import { formatGt, genotypeZygosity } from '../../lib/genotypes';
import { omimGeneHref } from '../../lib/omim';
import {
  buildGnomadSvRegionHref,
  cardReviewTagKeys,
  formatFrequency,
  formatScore,
  reviewClassChips,
  sortReviewTagKeys,
} from './smallVariantResultUtils';
import type { RankedBy, SmallVariantTagDefinition } from './smallVariantTypes';
import { COLLABORATION_QUICK_TAGS } from './smallVariantTags';
import {
  structuralVariantRowKey,
  type StructuralVariant,
  type StructuralVariantAnnotationExtra,
  type StructuralVariantFamilyMember,
} from './structuralVariantSearch';
import { buildStructuralVariantNavigation } from './structuralVariantNavigation';
import { svParentsText, svWithParents } from './structuralVariantParents';
import CardCollapseToggle from './CardCollapseToggle';
import EarlierClassifications from './EarlierClassifications';
import FamilyGenotypeGrid, { type GenotypeColumn, type GenotypeTone } from './FamilyGenotypeGrid';
import FindingCard, { FindingLinks, FindingMore, type FindingFold } from './FindingCard';
import ReviewAnnotations from './ReviewAnnotations';
import ReviewQuickTags from './ReviewQuickTags';
import { formatStructuralLength } from './StructuralVariantTable';
import { SvGeneListDialog, SvGeneSummaryLine } from './StructuralVariantGenes';
import { svHeadingGenes, svReportedAsGene } from './svGeneLocation';
import { SV_RECURRENCE_HINT, formatSvRecurrence } from './structuralVariantRecurrence';
import { SvGeneLocationChip, SvGeneOverlapList } from './SvGeneLocationSummary';
import SvKnownCnvRegions from './SvKnownCnvRegions';
import SvSecondHits from './SvSecondHits';
import VariantPriorityBlock, { shownScore } from './VariantPriorityBlock';
import { VariantScoreBadge } from './VariantScoreCell';
import { GeneCurationLine, GeneDiseaseSummaryLine, VariantGeneDiseases } from './VariantGeneDiseases';
import { geneDiseaseStateOf, useVariantCardList, type VariantCardList } from './variantCardList';

interface StructuralVariantCardsProps {
  familyId?: string;
  // Needed to pick the right gnomAD dataset, and to stay silent on assemblies
  // gnomAD does not publish.
  speciesName?: string;
  assemblyName?: string;
  assemblyVersion?: string;
  linkSearch: string;
  // The analysis whose SVs the list holds, which the links to their second hits name.
  listedAnalysis: string | null;
  members: StructuralVariantFamilyMember[];
  projectId?: string;
  variants: StructuralVariant[];
  tags: SmallVariantTagDefinition[];
  reviewIsPending?: boolean;
  onEditReview?: (variant: StructuralVariant) => void;
  onClassifyCnv?: (variant: StructuralVariant) => void;
  onToggleReviewTag?: (variant: StructuralVariant, tagKey: string) => Promise<void>;
  // The score the page is ranked by, which each card's priority leads with.
  rankedBy?: RankedBy;
}

const GENOTYPE_COLUMNS: GenotypeColumn[] = [
  { key: 'qual', label: 'QUAL', numeric: true },
  { key: 'reads', label: 'Reads', hint: 'The reads supporting the SV', numeric: true },
  { key: 'filter', label: 'Filter' },
];

const ZYGOSITY_TONE: Record<ReturnType<typeof genotypeZygosity>, GenotypeTone> = {
  hom: 'alert',
  het: 'warn',
  ref: 'ref',
  na: 'na',
};

// annotation_extra keys the card shows itself, or its Needlr annotation under "More annotations &
// detail"; "Other annotations" there lists the rest (the control support among them), and the
// population frequencies the Frequencies column sums up, each under its own name.
const CARD_SHOWN_EXTRA_KEYS = new Set([
  'inheritance',
  'control_af',
  'population_af',
  'population_frequencies',
  'pli',
  'omim_phenotype',
  'omim_moi',
  'gencc_phenotype',
  'gencc_support',
  'gencc_moi',
  'hpo_terms',
  'region_flags',
  'cytoband',
]);

const annotationLabel = (key: string) => key.replace(/_/g, ' ');

// How many of the caller's genes the Needlr annotation names; all of them are in its tooltip.
const NAMED_CALLER_GENES = 5;

const callerGenes = (genes: string[]): React.ReactNode => {
  const named = genes.slice(0, NAMED_CALLER_GENES);
  return (
    <span title={genes.join(', ')}>
      {named.join(', ')}
      {genes.length > named.length ? ` +${genes.length - named.length}` : ''}
    </span>
  );
};

// The inheritance the server reads from the parents' calls (de_novo, maternal, paternal,
// inherited), comma-joined when the children differ, in words.
const inheritanceWords = (value: string) =>
  value
    .split(',')
    .map((entry) => entry.trim().replace(/_/g, ' '))
    .join(', ');

// An embryo's CNV its mother carries: the inheritance names who carries it, not how it arose.
const EMBRYO_INHERITANCE_NOTE = 'It says which parent carries the same SV, not where an aneuploidy of the embryo arose.';

// A list as one line, a table of counts (genotype counts, read depths) as "name count · …".
const annotationValue = (value: NonNullable<StructuralVariantAnnotationExtra[string]>): string => {
  if (Array.isArray(value)) return value.join('; ');
  if (typeof value === 'object') {
    return Object.entries(value)
      .map(([key, count]) => `${annotationLabel(key)} ${count}`)
      .join(' · ');
  }
  return String(value);
};

const otherAnnotations = (extra: StructuralVariantAnnotationExtra) => [
  ...Object.entries(extra.population_frequencies ?? {}).map(([key, value]) => ({
    label: annotationLabel(key),
    value: formatFrequency(value),
  })),
  ...Object.entries(extra).flatMap(([key, value]) =>
    value === undefined || CARD_SHOWN_EXTRA_KEYS.has(key) ? [] : [{ label: annotationLabel(key), value: annotationValue(value) }],
  ),
];

interface AnnotationRow {
  label: string;
  value: React.ReactNode;
}

/**
 * An SV's ISCN code, its technique and assembly (`seq[GRCh38]`) quieter than the rest. In a
 * narrow column it wraps after its bands or its start, never inside a coordinate.
 */
const IscnCode = ({ iscn }: { iscn: string }) => {
  const [prefix, code] = iscn.split(' ', 2);
  return (
    <span className="sv-iscn">
      <span className="sv-iscn-prefix">{prefix}</span>
      {code.split(/(?<=[(_])/).map((part, index) => (
        <Fragment key={part}>
          {index ? <wbr /> : null}
          {part}
        </Fragment>
      ))}
    </span>
  );
};

const formatLog2 = (value: number) => value.toFixed(2).replace('-', '−');

/**
 * The log2 ratio of each segment call (QDNAseq, WisecondorX), beside the ISCN code it reads the
 * copies from: each value once, every member's in the tooltip; nothing for another caller's SV.
 */
const Log2Ratios = ({ genotypes }: { genotypes: StructuralVariant['genotypes'] }) => {
  const read = genotypes.flatMap((genotype) =>
    genotype.log2_ratio === null ? [] : [{ sample: genotype.sample, value: formatLog2(genotype.log2_ratio) }],
  );
  if (!read.length) return null;
  return (
    <span
      className="variant-card-chip variant-card-chip--soft sv-log2-ratio"
      title={read.map(({ sample, value }) => `${sample}: log2 ratio ${value}`).join('\n')}
    >
      log2 {[...new Set(read.map(({ value }) => value))].join(' / ')}
    </span>
  );
};

const parseHpoTerms = (value?: string) =>
  (value ?? '')
    .split(/[;,|]/)
    .map((term) => term.trim())
    .filter(Boolean);

const buildHpoHref = (terms: string[], familyId?: string, from?: string) => {
  const params = new URLSearchParams();
  terms.forEach((term) => params.append('term', term));
  if (familyId) params.set('family_id', familyId);
  if (from) params.set('from', from);
  return `/hpo?${params.toString()}`;
};

interface StructuralVariantCardProps extends Omit<StructuralVariantCardsProps, 'variants' | 'tags'> {
  variant: StructuralVariant;
  list: VariantCardList;
  // This SV page with its query (project and filters), which the HPO page returns to.
  svPage: string;
  // Opens the list of every gene the SV spans, ranked.
  onShowGenes: (variant: StructuralVariant) => void;
}

/**
 * One structural variant's card, built as a small variant's is (SmallVariantCard). An SV over one
 * or two genes is headed by them, in the ranking's order (sv_gene_ranking), with their exons, and
 * the first gene's diseases, inheritance and ClinGen dosage under the heading; one over more genes,
 * or none, by its region, its ISCN code where it changes the copy number, with how many genes and
 * what they are under it. Then its score, the variant, its genotypes and frequencies, the review
 * actions and links, and the further detail: the gene's disease links, the score's breakdown, the
 * caller's (Needlr) gene annotation and the other annotations, whose long lines would widen the card.
 */
function StructuralVariantCard({
  variant,
  list,
  svPage,
  onShowGenes,
  familyId,
  speciesName,
  assemblyName,
  assemblyVersion,
  linkSearch,
  listedAnalysis,
  members,
  projectId,
  reviewIsPending = false,
  onEditReview,
  onClassifyCnv,
  onToggleReviewTag,
  rankedBy = null,
}: StructuralVariantCardProps) {
  const key = structuralVariantRowKey(variant);
  const extra = variant.annotation_extra;
  // The genes the heading names, one or two, the first of which the disease, inheritance and
  // dosage lines are of; an SV over more genes, or none, is headed by its region, and the gene
  // summary and the ranked list say what its genes are.
  const headingGenes = svHeadingGenes(variant);
  const leadGene = headingGenes[0] ?? null;
  const reportedAs = svReportedAsGene(variant);
  const location = variant.gene_location;
  const { locus, igvLocus, igvHref, viewHref } = buildStructuralVariantNavigation({
    familyId,
    linkSearch,
    projectId,
    variant,
  });
  // The region heading: the ISCN code, else the bands, else the locus. The ISCN code holds the
  // bands, so the locus line names them only where neither heads the card nor has its own line.
  const regionHeading = !headingGenes.length;
  const regionText = extra.cytoband || locus;
  const bandsShown = Boolean(variant.iscn) || regionHeading;
  const gnomadRegionHref = buildGnomadSvRegionHref({ variant, speciesName, assemblyName, assemblyVersion });
  const geneDiseaseState = geneDiseaseStateOf(list, leadGene);
  const detailsOpen = list.openCardIds.has(key);
  const sortedReviewTags = sortReviewTagKeys(variant.review?.tags || [], list.tagMap);
  const isExcluded = sortedReviewTags.includes(COLLABORATION_QUICK_TAGS.excluded);
  // The review's class once, by the one rule of the family page: in the heading, and among the
  // tags only as its own class tag.
  const reviewClass = reviewClassChips(
    variant.review?.classification,
    variant.review?.tags,
    cardReviewTagKeys(sortedReviewTags),
  );
  const fold: FindingFold = {
    ...list.foldOf(key, isExcluded),
    subject: headingGenes.join(', ') || variant.iscn || regionText,
    exclusion: isExcluded
      ? {
          tagMetadata: variant.review?.tag_metadata,
          onUndo: () => {
            void onToggleReviewTag?.(variant, COLLABORATION_QUICK_TAGS.excluded);
          },
          readOnly: list.readOnly || !onToggleReviewTag,
          pending: reviewIsPending,
        }
      : null,
    // The heading names the gene only: the locus and the caller tell two SVs in one gene, or
    // two callers' calls of one SV, apart.
    summary: [locus, variant.source].filter(Boolean).join(' · '),
  };
  const parentsText = svParentsText(svWithParents(variant));
  const inEmbryo = members.some(
    (member) =>
      member.role === 'embryo' &&
      ['het', 'hom'].includes(genotypeZygosity(variant.genotypes.find((call) => call.sample === member.sample_id)?.gt)),
  );
  const regionFlags = extra.region_flags ?? [];
  const hpoTerms = parseHpoTerms(extra.hpo_terms);
  const visibleHpoTerms = hpoTerms.slice(0, 3);
  const moi = extra.omim_moi || extra.gencc_moi;
  // The gene annotation the SV's caller (Needlr) carries, which the Needlr filters read: only
  // what it holds, headed by the genes the caller lists, which it is about (and which the report
  // and the CNV classification name), not by the gene the card is headed by.
  const geneAnnotationCandidates: Array<AnnotationRow | null> = [
    variant.gene_symbols.length ? { label: 'Genes', value: callerGenes(variant.gene_symbols) } : null,
    typeof variant.gene_pli === 'number' ? { label: 'pLI', value: formatScore(variant.gene_pli, 3) } : null,
    moi ? { label: 'MOI', value: moi } : null,
    extra.gencc_support ? { label: 'GenCC support', value: extra.gencc_support } : null,
    extra.omim_phenotype ? { label: 'OMIM', value: extra.omim_phenotype } : null,
    extra.gencc_phenotype ? { label: 'GenCC', value: extra.gencc_phenotype } : null,
    hpoTerms.length
      ? {
          label: 'HPO',
          value: (
            <Link
              to={buildHpoHref(hpoTerms, familyId, svPage)}
              className="variant-card-resource variant-card-resource--clinical"
              title={hpoTerms.join(', ')}
            >
              {visibleHpoTerms.join(', ')}
              {hpoTerms.length > visibleHpoTerms.length ? ` +${hpoTerms.length - visibleHpoTerms.length}` : ''}
            </Link>
          ),
        }
      : null,
  ];
  const geneAnnotationRows = geneAnnotationCandidates.filter((row): row is AnnotationRow => Boolean(row));
  const detailRows = detailsOpen ? otherAnnotations(extra) : [];

  return (
    <FindingCard
      heading={
        <div className="variant-card-headline">
          <CardCollapseToggle collapsed={fold.folded} onToggle={fold.toggle} subject={fold.subject} />
          {headingGenes.map((gene, index) => {
            const href = geneInfoHref(gene, familyId, projectId);
            return (
              <Fragment key={gene}>
                {index ? <span className="sv-heading-gene-separator">·</span> : null}
                {href ? (
                  <Link to={href} className="variant-card-gene">
                    {gene}
                  </Link>
                ) : (
                  <span className="variant-card-gene">{gene}</span>
                )}
              </Fragment>
            );
          })}
          {regionHeading ? (
            <>
              <span className="variant-card-gene">{variant.iscn ? <IscnCode iscn={variant.iscn} /> : regionText}</span>
              <Log2Ratios genotypes={variant.genotypes} />
            </>
          ) : null}
          {/* Where it lies: one gene's exons of its total, or how many genes, in red when exonic. */}
          {location ? <SvGeneLocationChip location={location} chip="variant-card-chip" /> : null}
          {/* What the SV is belongs with the gene, as a small variant's consequence does. */}
          <span className="variant-card-chip variant-card-chip--impact">{variant.type}</span>
          <span className="variant-card-chip variant-card-chip--soft">{formatStructuralLength(variant.length)}</span>
          {extra.inheritance ? (
            <span
              className="variant-card-chip variant-card-chip--strong"
              title={[parentsText ?? "Read from the parents' calls.", ...(inEmbryo ? [EMBRYO_INHERITANCE_NOTE] : [])].join(' ')}
            >
              {inheritanceWords(extra.inheritance)}
            </span>
          ) : null}
        </div>
      }
      tags={
        reviewClass.label ? (
          <span className={`variant-card-chip variant-card-chip--${reviewClass.tone}`}>{reviewClass.label}</span>
        ) : null
      }
      fold={fold}
      subhead={
        <>
          {/* What the analysts wrote, first under the heading, with who wrote it and when. */}
          <ReviewAnnotations review={variant.review} tagKeys={reviewClass.tagKeys} tagMap={list.tagMap} />

          {/* The classes CoGA's other reviews give the SV. */}
          <EarlierClassifications earlier={variant.earlier_classifications} />

          {/* The diseases the first gene the heading names is linked to, then its curated modes of
              inheritance and its ClinGen dosage curation; every link is under "More annotations &
              detail". Then, for an SV over several genes, what they are, and the way to all of
              them ranked. */}
          {leadGene ? (
            <>
              <GeneDiseaseSummaryLine {...geneDiseaseState} onShowAll={() => list.setCardDetailsOpen(key, true)} />
              <GeneCurationLine links={geneDiseaseState.links} />
            </>
          ) : null}
          {location ? (
            <SvGeneSummaryLine variant={variant} location={location} onShowAll={() => onShowGenes(variant)} />
          ) : null}
          <SvSecondHits
            genes={variant.second_hit_genes}
            familyId={familyId}
            projectId={projectId}
            analysis={listedAnalysis}
          />
          {/* The known microdeletion and microduplication regions its loss or gain matches. */}
          <SvKnownCnvRegions
            regions={variant.known_cnv_regions}
            copyChange={variant.copy_change}
            kept={variant.kept_as_known_cnv}
          />

          {/* Without an inheritance, what the parents show: an empty place would read as de novo. */}
          {parentsText && !extra.inheritance ? (
            <div className="variant-card-diseases">
              <span className="variant-card-col-key">Parents</span>
              <span className="variant-card-empty-note">{parentsText}</span>
            </div>
          ) : null}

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
              {regionFlags.length ? (
                <div className="variant-card-chip-row">
                  {regionFlags.map((flag) => (
                    <span key={flag} className="variant-card-chip variant-card-chip--soft">
                      {flag}
                    </span>
                  ))}
                </div>
              ) : null}
              <dl className="variant-card-mini-dl">
                {/* The ISCN code where the heading names genes, with the log2 ratio it reads. */}
                {variant.iscn && !regionHeading ? (
                  <div>
                    <dt>ISCN</dt>
                    <dd>
                      <IscnCode iscn={variant.iscn} />
                      <Log2Ratios genotypes={variant.genotypes} />
                    </dd>
                  </div>
                ) : null}
                <div>
                  <dt>Locus</dt>
                  <dd>
                    {locus}
                    {extra.cytoband && !bandsShown ? <span className="variant-card-cytoband">({extra.cytoband})</span> : null}
                    {bandsShown ? null : <Log2Ratios genotypes={variant.genotypes} />}
                  </dd>
                </div>
                {/* The exons, the intron or "whole gene" of each gene the heading names. */}
                {!regionHeading && location?.genes.length ? (
                  <div>
                    <dt>Gene overlap</dt>
                    <dd>
                      <SvGeneOverlapList location={location} showTranscript />
                    </dd>
                  </div>
                ) : null}
                {/* A translocation's other breakend. */}
                {variant.remote_chr ? (
                  <div>
                    <dt>Remote</dt>
                    <dd>
                      {variant.remote_chr}:{variant.remote_start ?? '—'}
                    </dd>
                  </div>
                ) : null}
                <div>
                  <dt>Caller</dt>
                  <dd>{variant.source || '—'}</dd>
                </div>
                {/* The gene the report and the ACMG (CNV) classification name the SV by, the first
                    its caller lists, where it is not the gene heading the card. */}
                {reportedAs ? (
                  <div>
                    <dt>Reported as</dt>
                    <dd title="The first gene the caller lists, which the report and the ACMG (CNV) classification name">
                      {reportedAs} (caller&rsquo;s gene)
                    </dd>
                  </div>
                ) : null}
              </dl>
            </>
          ),
        },
        ...(members.length
          ? [
              {
                key: 'genotypes',
                title: 'Genotypes',
                content: (
                  <FamilyGenotypeGrid
                    callLabel="GT"
                    columns={GENOTYPE_COLUMNS}
                    entries={members.map((member) => {
                      const genotype = variant.genotypes.find((entry) => entry.sample === member.sample_id);
                      return {
                        member,
                        tone: ZYGOSITY_TONE[genotypeZygosity(genotype?.gt)],
                        call: genotype ? formatGt(genotype.gt) : '—',
                        values: {
                          qual: genotype?.qual ?? '—',
                          reads: genotype?.read_support ?? '—',
                          filter: genotype?.filter || '—',
                        },
                      };
                    })}
                  />
                ),
              },
            ]
          : []),
        {
          key: 'frequencies',
          // gnomAD has no id matching a caller's SV, so this is its region view: the analyst
          // compares this call against gnomAD's SVs over the same span.
          title: gnomadRegionHref ? (
            <a
              href={gnomadRegionHref}
              target="_blank"
              rel="noreferrer"
              className="variant-card-col-title-link"
              title="Open this region in the gnomAD SV browser"
            >
              Frequencies
            </a>
          ) : (
            'Frequencies'
          ),
          content: (
            <>
              <dl className="variant-card-mini-dl">
                <div>
                  <dt>Control</dt>
                  <dd>{formatFrequency(extra.control_af)}</dd>
                </div>
                <div>
                  <dt>Population</dt>
                  <dd>{formatFrequency(extra.population_af)}</dd>
                </div>
              </dl>
              {/* How many other families in CoGA carry the SV, as a small variant's CoGA cohort. */}
              <div className="variant-card-coga" title={SV_RECURRENCE_HINT}>
                <span className="variant-card-col-key">In CoGA</span>
                <span className="variant-card-coga-value">{formatSvRecurrence(variant.sv_recurrence)}</span>
              </div>
            </>
          ),
        },
      ]}
      actions={
        <>
          <ReviewQuickTags
            tagKeys={sortedReviewTags}
            readOnly={list.readOnly}
            pending={reviewIsPending}
            onToggle={onToggleReviewTag ? (tagKey) => void onToggleReviewTag(variant, tagKey) : undefined}
          />
          <button type="button" className="variant-review-link" onClick={() => onEditReview?.(variant)}>
            Tags &amp; notes
          </button>
          <button type="button" className="variant-review-link" onClick={() => onClassifyCnv?.(variant)}>
            ACMG (CNV)
          </button>
        </>
      }
      // The links every finding card has, in the same order (FindingLinks).
      links={
        <FindingLinks
          igv={{ href: igvHref, label: `Open IGV at ${igvLocus}` }}
          chromosome={{ href: viewHref, label: `Open chromosome view around ${locus}` }}
          omim={leadGene ? omimGeneHref(leadGene) : null}
        >
          {leadGene ? (
            <a
              href={decipherGeneHref(leadGene)}
              target="_blank"
              rel="noreferrer"
              className="variant-card-resource variant-card-resource--clinical"
            >
              DECIPHER
            </a>
          ) : null}
        </FindingLinks>
      }
      more={
        <FindingMore open={detailsOpen} onToggle={(open) => list.setCardDetailsOpen(key, open)}>
          {leadGene ? (
            <div className="variant-card-section variant-card-section--wide">
              <p className="variant-card-section-title">Gene&ndash;disease associations</p>
              <VariantGeneDiseases {...geneDiseaseState} />
            </div>
          ) : null}
          {variant.priority ? (
            <div className="variant-card-section variant-card-section--wide">
              <p className="variant-card-section-title">Prioritisation</p>
              <VariantPriorityBlock priority={variant.priority} rankedBy={rankedBy} />
            </div>
          ) : null}
          <div className="variant-card-section variant-card-section--wide">
            <p className="variant-card-section-title">Needlr annotation</p>
            {geneAnnotationRows.length ? (
              <dl className="variant-card-detail-list variant-card-detail-list--wide">
                {geneAnnotationRows.map((row) => (
                  <div key={row.label} className="variant-card-detail-row">
                    <dt>{row.label}</dt>
                    <dd>{row.value}</dd>
                  </div>
                ))}
              </dl>
            ) : (
              <p className="variant-card-empty-note">No Needlr annotation imported.</p>
            )}
          </div>
          <div className="variant-card-section variant-card-section--wide">
            <p className="variant-card-section-title">Other annotations</p>
            {detailRows.length ? (
              <dl className="variant-card-detail-list variant-card-detail-list--wide">
                {detailRows.map((row) => (
                  <div key={row.label} className="variant-card-detail-row">
                    <dt>{row.label}</dt>
                    <dd>{row.value}</dd>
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

export default function StructuralVariantCards({ variants, tags, ...props }: StructuralVariantCardsProps) {
  const list = useVariantCardList(
    variants.map((variant) => svHeadingGenes(variant)[0] ?? null),
    tags,
  );
  const location = useLocation();
  const svPage = `${location.pathname}${location.search}`;
  // The SV whose ranked genes are listed in the dialog.
  const [geneListVariant, setGeneListVariant] = useState<StructuralVariant | null>(null);
  const geneList = geneListVariant?.gene_location ?? null;
  if (!variants.length) {
    return (
      <div className="variant-results-empty">
        <p className="table-empty">No structural variants match the current search.</p>
      </div>
    );
  }
  return (
    <div className="variant-card-list">
      {variants.map((variant) => (
        <StructuralVariantCard
          key={structuralVariantRowKey(variant)}
          variant={variant}
          list={list}
          svPage={svPage}
          onShowGenes={setGeneListVariant}
          {...props}
        />
      ))}
      {geneListVariant && geneList ? (
        <SvGeneListDialog
          variant={geneListVariant}
          location={geneList}
          familyId={props.familyId}
          projectId={props.projectId}
          onClose={() => setGeneListVariant(null)}
        />
      ) : null}
    </div>
  );
}
