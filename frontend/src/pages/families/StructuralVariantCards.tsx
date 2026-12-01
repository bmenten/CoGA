import { useState } from 'react';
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
import { COLLABORATION_QUICK_TAGS, type RankedBy, type SmallVariantTagDefinition } from './smallVariantSearch';
import {
  structuralVariantRowKey,
  type StructuralVariant,
  type StructuralVariantAnnotationExtra,
  type StructuralVariantFamilyMember,
} from './structuralVariantSearch';
import { buildStructuralVariantNavigation } from './structuralVariantNavigation';
import CardCollapseToggle from './CardCollapseToggle';
import ExcludedCardBar from './ExcludedCardBar';
import FamilyGenotypeGrid, { type GenotypeColumn, type GenotypeTone } from './FamilyGenotypeGrid';
import { FindingLinks } from './FindingCard';
import ReviewAnnotations from './ReviewAnnotations';
import ReviewQuickTags from './ReviewQuickTags';
import { formatStructuralLength } from './StructuralVariantTable';
import { SvGeneListDialog, SvGeneSummaryLine } from './StructuralVariantGenes';
import { svLeadGene, svReportedAsGene } from './svGeneLocation';
import { SV_RECURRENCE_HINT, formatSvRecurrence } from './structuralVariantRecurrence';
import { SvGeneLocationChip, SvGeneOverlapList } from './SvGeneLocationSummary';
import VariantPriorityBlock from './VariantPriorityBlock';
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

// annotation_extra keys the card shows itself; "More annotations & detail" lists the rest, and
// the population frequencies the Frequencies column sums up, each under its own name.
const CARD_SHOWN_EXTRA_KEYS = new Set([
  'inheritance',
  'control_support',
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

// How many of the caller's genes the Needlr column names; all of them are in its tooltip.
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
 * One structural variant's card, built as a small variant's is (SmallVariantCard): headed by the
 * first of the genes it overlaps as the backend ranks them (sv_gene_ranking) and what it is, that
 * gene's diseases, inheritance and ClinGen dosage under the heading, and for an SV over several
 * genes what they are, then the variant, its genotypes, frequencies and gene annotation, the
 * review actions and links, and the further detail.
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
  // An SV can overlap several genes: the card is headed by the first as the backend ranks them,
  // and its disease, inheritance and dosage lines are that gene's; the gene summary and the
  // ranked list say what the others are. "Intergenic SV" only where it overlaps no gene, which
  // an assembly without transcripts cannot tell.
  const leadGene = svLeadGene(variant);
  const reportedAs = svReportedAsGene(variant);
  const location = variant.gene_location;
  const geneCount = location?.genes.length ?? 0;
  const leadGeneHref = geneInfoHref(leadGene, familyId, projectId);
  const { locus, igvLocus, igvHref, viewHref } = buildStructuralVariantNavigation({
    familyId,
    linkSearch,
    projectId,
    variant,
  });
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
  const cardSubject = leadGene || locus;
  const { folded, toggleFold } = list.foldOf(key, isExcluded);
  const regionFlags = extra.region_flags ?? [];
  const hpoTerms = parseHpoTerms(extra.hpo_terms);
  const visibleHpoTerms = hpoTerms.slice(0, 3);
  const moi = extra.omim_moi || extra.gencc_moi;
  // The gene annotation the SV's caller (Needlr) carries, which the Needlr filters read: only
  // what it holds, as the small-variant card's In silico column, headed by the genes the caller
  // lists, which it is about (and which the report and the CNV classification name), not by the
  // gene the card is headed by.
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
    <article
      className={`variant-card finding-card${isExcluded ? ' variant-card--excluded' : ''}${
        folded ? ' variant-card--collapsed' : ''
      }`}
    >
      <div className="variant-card-head">
        <div className="variant-card-headline">
          <CardCollapseToggle collapsed={folded} onToggle={toggleFold} subject={cardSubject} />
          {leadGeneHref ? (
            <Link to={leadGeneHref} className="variant-card-gene">
              {leadGene}
            </Link>
          ) : (
            <span className="variant-card-gene">
              {leadGene ?? (location?.location === 'intergenic' ? 'Intergenic SV' : 'SV')}
            </span>
          )}
          {geneCount > 1 ? <span className="variant-card-chip variant-card-chip--strong">{geneCount} genes</span> : null}
          {/* What the SV is belongs with the gene, as a small variant's consequence does. */}
          <span className="variant-card-chip variant-card-chip--impact">{variant.type}</span>
          {location ? <SvGeneLocationChip location={location} chip="variant-card-chip" /> : null}
          <span className="variant-card-chip variant-card-chip--soft">{formatStructuralLength(variant.length)}</span>
          {extra.inheritance ? (
            <span className="variant-card-chip variant-card-chip--strong" title="Read from the parents' calls">
              {inheritanceWords(extra.inheritance)}
            </span>
          ) : null}
        </div>
        {reviewClass.label ? (
          <div className="variant-card-headtags">
            <span className={`variant-card-chip variant-card-chip--${reviewClass.tone}`}>{reviewClass.label}</span>
          </div>
        ) : null}
      </div>

      {isExcluded ? (
        <ExcludedCardBar
          subject={cardSubject}
          tagMetadata={variant.review?.tag_metadata}
          expanded={!folded}
          onToggleExpanded={toggleFold}
          onUndoExclude={() => {
            void onToggleReviewTag?.(variant, COLLABORATION_QUICK_TAGS.excluded);
          }}
          readOnly={list.readOnly || !onToggleReviewTag}
          pending={reviewIsPending}
        />
      ) : folded ? (
        // The heading names the gene only: the locus and the caller tell two SVs in one gene, or
        // two callers' calls of one SV, apart.
        <p className="variant-card-collapsed-summary">{[locus, variant.source].filter(Boolean).join(' · ')}</p>
      ) : null}

      {/* A folded card shows its heading, and the bar or the locus above. */}
      {folded ? null : (
        <>
          {/* What the analysts wrote, first under the heading, with who wrote it and when. */}
          <ReviewAnnotations review={variant.review} tagKeys={reviewClass.tagKeys} tagMap={list.tagMap} />

          {/* The diseases the first gene is linked to, then its curated modes of inheritance and
              its ClinGen dosage curation; every link is under "More annotations & detail". Then,
              for an SV over several genes, what they are, and the way to all of them ranked. */}
          <GeneDiseaseSummaryLine {...geneDiseaseState} onShowAll={() => list.setCardDetailsOpen(key, true)} />
          <GeneCurationLine links={geneDiseaseState.links} />
          {location ? (
            <SvGeneSummaryLine variant={variant} location={location} onShowAll={() => onShowGenes(variant)} />
          ) : null}

          {variant.priority ? <VariantPriorityBlock priority={variant.priority} rankedBy={rankedBy} /> : null}

          <div className="variant-card-cols">
            <section className="variant-card-col" aria-label="Variant">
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
                <div>
                  <dt>Locus</dt>
                  <dd>
                    {locus}
                    {extra.cytoband ? <span className="variant-card-cytoband">({extra.cytoband})</span> : null}
                  </dd>
                </div>
                {/* The exons or the intron of each gene it overlaps, in the ranking's order. */}
                <div>
                  <dt>Gene overlap</dt>
                  <dd>
                    {location?.genes.length ? <SvGeneOverlapList location={location} listed={5} showTranscript /> : '—'}
                  </dd>
                </div>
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
                {/* The gene the report, the signed record and the ACMG (CNV) classification name the
                    SV by, the first its caller lists, where it is not the gene heading the card. */}
                {reportedAs ? (
                  <div>
                    <dt>Reported as</dt>
                    <dd title="The first gene the caller lists, which the report, the signed record and the ACMG (CNV) classification name">
                      {reportedAs} (caller&rsquo;s gene)
                    </dd>
                  </div>
                ) : null}
              </dl>
            </section>

            {members.length ? (
              <section className="variant-card-col">
                <p className="variant-card-col-title">Genotypes</p>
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
              </section>
            ) : null}

            <section className="variant-card-col">
              {/* gnomAD has no id matching a caller's SV, so this is its region view: the analyst
                  compares this call against gnomAD's SVs over the same span. */}
              {gnomadRegionHref ? (
                <p className="variant-card-col-title">
                  <a
                    href={gnomadRegionHref}
                    target="_blank"
                    rel="noreferrer"
                    className="variant-card-col-title-link"
                    title="Open this region in the gnomAD SV browser"
                  >
                    Frequencies
                  </a>
                </p>
              ) : (
                <p className="variant-card-col-title">Frequencies</p>
              )}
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
              {extra.control_support ? (
                <div className="variant-card-coga">
                  <span className="variant-card-col-key">Control support</span>
                  <span className="variant-card-coga-value">{extra.control_support}</span>
                </div>
              ) : null}
              {/* How many other families in CoGA carry the SV, as a small variant's CoGA cohort. */}
              <div className="variant-card-coga" title={SV_RECURRENCE_HINT}>
                <span className="variant-card-col-key">In CoGA</span>
                <span className="variant-card-coga-value">{formatSvRecurrence(variant.sv_recurrence)}</span>
              </div>
            </section>

            <section className="variant-card-col">
              <p className="variant-card-col-title">Needlr annotation</p>
              {geneAnnotationRows.length ? (
                <dl className="variant-card-mini-dl">
                  {geneAnnotationRows.map((row) => (
                    <div key={row.label}>
                      <dt>{row.label}</dt>
                      <dd>{row.value}</dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <p className="variant-card-empty-note">No Needlr annotation imported.</p>
              )}
            </section>
          </div>

          <div className="variant-card-footer">
            <div className="variant-card-quick">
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
            </div>
            {/* The links every finding card has, in the same order (FindingLinks). */}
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
          </div>

          <details
            className="variant-card-more"
            open={detailsOpen}
            onToggle={(event) => list.setCardDetailsOpen(key, event.currentTarget.open)}
          >
            <summary>More annotations &amp; detail</summary>
            {detailsOpen && (
              <div className="variant-card-more-grid">
                <div className="variant-card-section variant-card-section--wide">
                  <p className="variant-card-section-title">Gene&ndash;disease associations</p>
                  <VariantGeneDiseases {...geneDiseaseState} />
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
              </div>
            )}
          </details>
        </>
      )}
    </article>
  );
}

export default function StructuralVariantCards({ variants, tags, ...props }: StructuralVariantCardsProps) {
  const list = useVariantCardList(
    variants.map((variant) => svLeadGene(variant)),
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
