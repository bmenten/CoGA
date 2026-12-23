import React, { useState } from 'react';
import type { ApiMitoDNAVariant } from '../../lib/apiTypes';
import GeneDiseaseHeading from '../../components/GeneDiseaseHeading';
import InfoTip from '../../components/InfoTip';
import { READ_ONLY_HINT } from '../../lib/familyAccess';
import { geneInfoHref } from '../../lib/geneInfo';
import { omimGeneHref, omimSearchHref } from '../../lib/omim';
import EarlierClassifications from './EarlierClassifications';
import FamilyGenotypeGrid from './FamilyGenotypeGrid';
import FindingCard, { FindingLinks } from './FindingCard';
import ReviewAnnotations from './ReviewAnnotations';
import {
  buildMitoChromosomeHref,
  buildMitoIgvHref,
  buildMitoMitimpactHref,
  buildMitoVarsomeHref,
  formatMtFrequencies,
  formatPercent,
  getMitoIgvLocus,
  mitoAnnotationNotes,
  mitoGeneSymbol,
  significanceChipTone,
  significanceLabel,
  significanceRail,
  transmissionLabel,
} from './mitoVariantFormat';
import { mitoGenotypeRow, type MitoFamilyLine } from './mitoGenotypes';
import { cardReviewTagKeys, reviewClassChips, sortReviewTagKeys } from './smallVariantResultUtils';
import { COLLABORATION_QUICK_TAGS, type getTagDefinitionMap } from './smallVariantTags';

const QUICK_TAGS = [
  { key: COLLABORATION_QUICK_TAGS.review, label: 'Review' },
  { key: COLLABORATION_QUICK_TAGS.excluded, label: 'Exclude' },
  { key: COLLABORATION_QUICK_TAGS.report, label: 'Report' },
];

/**
 * One mtDNA variant as a variant card: what the annotation says of it at the left, each sample's
 * heteroplasmy with its interval in the genotype grid, the maternal line apart from the father.
 */
const MitoVariantCard: React.FC<{
  variant: ApiMitoDNAVariant;
  line: MitoFamilyLine;
  familyId: string;
  projectId?: string | null;
  tagMap: ReturnType<typeof getTagDefinitionMap>;
  readOnly: boolean;
  /** Whether a review is being saved. */
  pending: boolean;
  /** Whether an excluded variant's card was unfolded. */
  unfolded: boolean;
  onToggleFold: () => void;
  onToggleTag: (tagKey: string) => void;
  onOpenNotes: () => void;
  onOpenAcmg: () => void;
}> = ({
  variant,
  line: { maternalLine, others, nonMaternalLabel, columns },
  familyId,
  projectId,
  tagMap,
  readOnly,
  pending,
  unfolded,
  onToggleFold,
  onToggleTag,
  onOpenNotes,
  onOpenAcmg,
}) => {
  const [copied, setCopied] = useState(false);
  const gene = variant.annotation.gene || variant.annotation.region;
  const mitomapQuery = variant.annotation.mitomap_query || variant.label;
  // MITOMAP takes no allele in its address: the query is copied to paste there.
  const openMitomap = () => {
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard
        .writeText(mitomapQuery)
        .then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 2000);
        })
        .catch(() => undefined);
    }
    window.open(variant.annotation.mitomap_url, '_blank', 'noopener,noreferrer');
  };
  const mitimpactHref = buildMitoMitimpactHref(variant);
  const sortedReviewTags = sortReviewTagKeys(variant.review?.tags || [], tagMap);
  // The review's class once, by the one rule of the family page: its class
  // tag's chip, or a chip of its own; a class tag that is not the class shown is no chip.
  const reviewClass = reviewClassChips(
    variant.review?.classification,
    variant.review?.tags,
    cardReviewTagKeys(sortedReviewTags),
  );
  const visibleReviewTags = reviewClass.tagKeys;
  const isExcluded = sortedReviewTags.includes(COLLABORATION_QUICK_TAGS.excluded);
  return (
    <FindingCard
      aria-label={`${variant.label}${gene ? ` in ${gene}` : ''}`}
      rail={significanceRail(variant.annotation.clinical_significance)}
      className="family-mtdna-card"
      fold={{
        folded: isExcluded && !unfolded,
        toggle: onToggleFold,
        subject: variant.label,
        exclusion: isExcluded
          ? {
              tagMetadata: variant.review?.tag_metadata,
              onUndo: () => onToggleTag(COLLABORATION_QUICK_TAGS.excluded),
              readOnly,
              pending,
            }
          : null,
      }}
      subhead={
        <>
          <ReviewAnnotations
            review={variant.review}
            tagKeys={visibleReviewTags}
            tagMap={tagMap}
            leading={
              reviewClass.chipLabel ? (
                <span className={`variant-card-chip variant-card-chip--${reviewClass.tone}`}>
                  {reviewClass.chipLabel}
                </span>
              ) : null
            }
          />
          <EarlierClassifications earlier={variant.earlier_classifications} />
        </>
      }
      heading={
        <GeneDiseaseHeading
          gene={gene || 'mtDNA'}
          geneHref={geneInfoHref(mitoGeneSymbol(variant), familyId, projectId)}
          diseases={variant.annotation.disorders.map((disorder) => ({
            name: disorder,
            omimUrl: omimSearchHref(disorder),
          }))}
        >
          {(variant.annotation.gene_consequences ?? []).length > 1 ? (
            // Two overlapping genes (MT-ATP8/MT-ATP6, MT-ND4L/MT-ND4): each one's
            // consequence, as the annotation names one per gene.
            (variant.annotation.gene_consequences ?? []).map((entry) => (
              <span key={entry.gene} className="variant-card-chip variant-card-chip--impact">
                {entry.gene}: {entry.consequence || 'no consequence annotated'}
              </span>
            ))
          ) : variant.annotation.consequence ? (
            <span className="variant-card-chip variant-card-chip--impact">
              {variant.annotation.consequence}
            </span>
          ) : null}
        </GeneDiseaseHeading>
      }
      tags={
        <>
          <span
            className={`variant-card-chip variant-card-chip--${significanceChipTone(
              variant.annotation.clinical_significance,
            )} family-mtdna-significance`}
          >
            {significanceLabel(variant.annotation.clinical_significance)}
          </span>
          {variant.review?.acmg?.classification && (
            <span className="variant-card-chip variant-card-chip--strong family-mtdna-acmg-chip">
              ACMG: {variant.review.acmg.classification}
            </span>
          )}
        </>
      }
      columns={[
        {
          key: 'variant',
          title: 'Variant',
          content: (
            <dl className="variant-card-mini-dl">
              <div>
                <dt>Change</dt>
                <dd className="family-mtdna-card-label">{variant.label}</dd>
              </div>
              <div>
                <dt>Position</dt>
                <dd>
                  MT:{variant.position.toLocaleString()} · {variant.type}
                </dd>
              </div>
              {variant.rsid ? (
                <div>
                  <dt>dbSNP</dt>
                  <dd>{variant.rsid}</dd>
                </div>
              ) : null}
              <div>
                <dt>Category</dt>
                <dd>{variant.annotation.category || 'mitochondrial genome'}</dd>
              </div>
              <div>
                <dt>gnomAD</dt>
                <dd>
                  {variant.annotation.gnomad_af != null
                    ? formatPercent(variant.annotation.gnomad_af, 3)
                    : '—'}
                </dd>
              </div>
              {variant.annotation.gnomad_mt_af_hom != null || variant.annotation.gnomad_mt_af_het != null ? (
                <div>
                  <dt>gnomAD-MT</dt>
                  <dd>
                    {formatMtFrequencies(
                      variant.annotation.gnomad_mt_af_hom,
                      variant.annotation.gnomad_mt_af_het,
                      variant.annotation.gnomad_mt_max_hl,
                    )}
                  </dd>
                </div>
              ) : null}
              {variant.annotation.helix_af_hom != null || variant.annotation.helix_af_het != null ? (
                <div>
                  <dt>HelixMTdb</dt>
                  <dd>
                    {formatMtFrequencies(variant.annotation.helix_af_hom, variant.annotation.helix_af_het)}
                  </dd>
                </div>
              ) : null}
              <div>
                <dt>Transmission</dt>
                <dd>
                  <span
                    className={`table-chip family-mtdna-transmission family-mtdna-transmission--${variant.maternal_transmission}`}
                  >
                    {transmissionLabel(variant.maternal_transmission)}
                  </span>
                </dd>
              </div>
              {variant.differs_between_tissues || variant.rises_from_mother ? (
                <div>
                  <dt>Level</dt>
                  <dd>
                    {[
                      variant.differs_between_tissues ? 'differs between tissues' : null,
                      variant.rises_from_mother ? 'rises from mother to child' : null,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </dd>
                </div>
              ) : null}
              {mitoAnnotationNotes(variant.annotation).map(({ label, text, hint }) => (
                <div key={label}>
                  <dt>
                    <InfoTip staticChild label={hint} className="variant-card-term">
                      {label}
                    </InfoTip>
                  </dt>
                  <dd>{text}</dd>
                </div>
              ))}
              {variant.annotation.polymorphism_notes.length > 0 && (
                <div>
                  <dt>Notes</dt>
                  <dd>{variant.annotation.polymorphism_notes.slice(0, 2).join(' · ')}</dd>
                </div>
              )}
            </dl>
          ),
        },
        {
          key: 'genotypes',
          title: 'Genotypes',
          // The maternal line apart from the father: mtDNA comes from the mother.
          content: (
            <FamilyGenotypeGrid
              callLabel="Heteroplasmy"
              columns={columns}
              withStatus
              entries={[
                {
                  group: 'Mother(s) and children',
                  empty: maternalLine.length ? undefined : 'No maternal-line sample',
                },
                ...maternalLine.map((sample) => mitoGenotypeRow(sample, variant.calls[sample.sample_id])),
                { group: nonMaternalLabel, empty: others.length ? undefined : 'No father sample' },
                ...others.map((sample) => mitoGenotypeRow(sample, variant.calls[sample.sample_id])),
              ]}
            />
          ),
        },
      ]}
      actions={
        <>
          {QUICK_TAGS.map((quickTag) => {
            const active = sortedReviewTags.includes(quickTag.key);
            return (
              <button
                key={quickTag.key}
                type="button"
                className={`variant-quick-toggle${active ? ' variant-quick-toggle--active' : ''}`}
                aria-pressed={active}
                disabled={readOnly || pending}
                title={readOnly ? READ_ONLY_HINT : undefined}
                onClick={() => onToggleTag(quickTag.key)}
              >
                {quickTag.label}
              </button>
            );
          })}
          <button type="button" className="variant-review-link" onClick={onOpenNotes}>
            Tags &amp; notes
          </button>
          <button
            type="button"
            className="variant-review-link"
            onClick={onOpenAcmg}
            aria-label={`Classify ${variant.label} with ACMG`}
          >
            {variant.review?.acmg ? 'Edit ACMG' : 'ACMG classify'}
          </button>
          {copied && (
            <span className="family-mtdna-copy-note" aria-live="polite">
              Copied
            </span>
          )}
        </>
      }
      links={
        <FindingLinks
          igv={{
            href: buildMitoIgvHref(familyId, variant, projectId),
            label: `Open IGV at ${getMitoIgvLocus(variant)}`,
          }}
          chromosome={{
            href: buildMitoChromosomeHref(
              familyId,
              variant.position,
              variant.position,
              projectId,
            ),
            label: `Open chromosome view at MT:${variant.position.toLocaleString()}`,
          }}
          omim={mitoGeneSymbol(variant) ? omimGeneHref(mitoGeneSymbol(variant) as string) : null}
        >
          <button
            type="button"
            className="variant-card-resource variant-card-resource--clinical family-mtdna-mitomap"
            onClick={openMitomap}
            aria-label={`Open MITOMAP for ${mitomapQuery}`}
          >
            MITOMAP
          </button>
          {mitimpactHref ? (
            <a
              href={mitimpactHref}
              target="_blank"
              rel="noreferrer"
              className="variant-card-resource variant-card-resource--clinical"
              aria-label={`Open MitImpact for ${mitomapQuery}`}
            >
              MitImpact
            </a>
          ) : null}
          <a
            href={buildMitoVarsomeHref(variant)}
            target="_blank"
            rel="noreferrer"
            className="variant-card-resource variant-card-resource--clinical"
            aria-label={`Open VarSome for ${mitomapQuery}`}
          >
            VarSome
          </a>
        </FindingLinks>
      }
    />
  );
};

export default MitoVariantCard;
