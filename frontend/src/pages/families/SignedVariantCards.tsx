import React from 'react';
import type {
  SnapshotStructuralEvidenceSnapshot,
  SnapshotVariantDescriptions,
} from '../../lib/apiSchema.generated';
import { formatCnvPoints } from '../../lib/cnvAcmg/format';
import { CriterionSources } from './CriterionSources';
import {
  ClassificationMotivationSentence,
  ReportClassificationChip,
  ReportCriteriaList,
  ReportedClassifier,
  ReportedCondition,
} from './ReportClassification';
import { formatUtcMinute } from '../../lib/format';
import type { ReportedClass } from './reportNarrative';
import {
  describeCompoundHetPair,
  type SignedSmallVariant,
  type SignedStructuralVariant,
} from './signedReportedVariants';
import type { SignedRecordSection } from './signedReportRecord';
import { describeClinvarCoga, describeFrozenEvidenceValues } from './signedSmallVariantEvidence';
import { svParentsText } from './structuralVariantParents';
import {
  describeGenotype,
  describeSmallVariantDescription,
  describeSmallVariantLocus,
  describeStructuralVariantDescription,
  describeStructuralVariantGenes,
  describeStructuralVariantSupport,
  type SignedGenotype,
} from './signedVariantDescriptions';

const NO_CONDITION = 'The signed record names no condition for this class.';
const NOT_IN_RECORD_PER_VARIANT = 'Not in the signed record: the segregation, and what is known of the gene.';

const GenotypeList: React.FC<{ genotypes: SignedGenotype[] }> = ({ genotypes }) =>
  genotypes.length ? (
    <ul className="report-signed-list">
      {genotypes.map((genotype, index) => (
        <li key={`${genotype.sample}-${index}`}>{describeGenotype(genotype)}</li>
      ))}
    </ul>
  ) : (
    <p className="report-paragraph">No genotypes are recorded for it.</p>
  );

/** A reported variant's description as reviewed, from the record; or why the record has none. */
const VariantDescription: React.FC<{
  variantId: string;
  kind: 'small' | 'structural';
  descriptions: SignedRecordSection<SnapshotVariantDescriptions>;
  version: number;
}> = ({ variantId, kind, descriptions, version }) => {
  // One entry per callset or caller that calls the variant: what it is, a small variant's locus
  // or an SV's genes and what its card showed beside them, and the genotypes the analyst saw.
  const entries =
    descriptions.state !== 'recorded'
      ? []
      : kind === 'small'
        ? descriptions.value.small
            .filter((entry) => entry.variant_id === variantId)
            .map((entry) => ({
              source: entry.source,
              headline: describeSmallVariantDescription(entry),
              detail: describeSmallVariantLocus(entry),
              support: [],
              genotypes: entry.genotypes,
            }))
        : descriptions.value.structural
            .filter((entry) => entry.variant_id === variantId)
            .map((entry) => ({
              source: entry.source,
              headline: describeStructuralVariantDescription(entry),
              detail: describeStructuralVariantGenes(entry),
              support: describeStructuralVariantSupport(entry),
              genotypes: entry.genotypes,
            }));
  return (
    <div className="report-section">
      <h3 className="report-subheading">Variant description as reviewed</h3>
      {descriptions.state === 'unavailable' ? (
        <p className="report-paragraph" role="note">
          The variant descriptions could not be read when version {version} was signed (
          {descriptions.reason}).
        </p>
      ) : !entries.length ? (
        <p className="report-paragraph">
          The record holds no description of this variant: it was not in the family’s data when
          version {version} was signed.
        </p>
      ) : (
        entries.map((entry, index) => (
          <div key={`${entry.source ?? 'entry'}-${index}`} className="report-signed-description">
            <p className="report-paragraph">
              <strong>{entry.headline}</strong>
            </p>
            <p className="report-variant-locus">{entry.detail}</p>
            {entry.support.map((line) => (
              <p key={line} className="report-variant-locus">
                {line}
              </p>
            ))}
            <GenotypeList genotypes={entry.genotypes} />
          </div>
        ))
      )}
    </div>
  );
};

type CardContext = {
  descriptions: SignedRecordSection<SnapshotVariantDescriptions>;
  version: number;
  /** Who signed the version. */
  signedBy: string;
};

// A reported variant's class as its record holds it: the class shown, the score beside
// it when the record holds another, and the scoring's points.
const smallVariantClass = (variant: SignedSmallVariant): ReportedClass => ({
  shown: variant.classification,
  score: variant.score,
  points: variant.pointTotal !== null ? String(variant.pointTotal) : null,
});

const structuralVariantClass = (variant: SignedStructuralVariant): ReportedClass => ({
  shown: variant.classification,
  score: variant.score,
  points: variant.pointTotal !== null ? formatCnvPoints(variant.pointTotal) : null,
});

export const SmallVariantCard: React.FC<{ variant: SignedSmallVariant } & CardContext> = ({
  variant,
  descriptions,
  version,
  signedBy,
}) => (
  <article className="surface-card report-variant">
    <div className="report-variant-head">
      <h2 className="section-title">{variant.variantId}</h2>
      <ReportClassificationChip value={smallVariantClass(variant)} scoring="acmg" />
    </div>
    <ReportedCondition shown={variant.classification} classifiedFor={variant.classifiedFor} missing={NO_CONDITION} />
    <ReportedClassifier by={variant.classifiedBy} at={variant.classifiedAt} signedBy={signedBy} />
    <VariantDescription
      variantId={variant.variantId}
      kind="small"
      descriptions={descriptions}
      version={version}
    />
    <div className="report-section">
      <h3 className="report-subheading">Classification motivation</h3>
      {variant.criteria.length ? (
        <>
          <ClassificationMotivationSentence
            value={smallVariantClass(variant)}
            scoring="acmg"
            codes={variant.criteria.map((criterion) => criterion.code)}
          />
          <ReportCriteriaList criteria={variant.criteria} />
        </>
      ) : (
        <p className="report-paragraph">
          The signed record holds no ACMG/AMP criteria for this variant.
        </p>
      )}
    </div>
    <div className="report-section">
      <h3 className="report-subheading">Evidence when classified</h3>
      {variant.evidence ? (
        <p className="report-paragraph">
          The evidence was frozen when the variant was classified
          {variant.evidence.capturedAt ? ` (${formatUtcMinute(variant.evidence.capturedAt)})` : ''}
          {variant.evidence.annotationVersion
            ? `, with annotation version ${variant.evidence.annotationVersion}`
            : ''}
          .
        </p>
      ) : (
        <p className="report-paragraph">
          No evidence was frozen for this classification: it was not saved through ACMG
          classify.
        </p>
      )}
      {variant.evidence && describeClinvarCoga(variant.evidence.clinvarCoga) ? (
        <p className="report-paragraph">{describeClinvarCoga(variant.evidence.clinvarCoga)}.</p>
      ) : null}
      {variant.evidence && describeFrozenEvidenceValues(variant.evidence) ? (
        <p className="report-paragraph">{describeFrozenEvidenceValues(variant.evidence)}</p>
      ) : null}
    </div>
    {variant.note ? (
      <div className="report-section">
        <h3 className="report-subheading">Analyst note</h3>
        <p className="report-paragraph report-note">{variant.note}</p>
      </div>
    ) : null}
    {variant.compoundHet ? (
      // The pair review whose report tag reports the variant, whatever its own tags.
      <div className="report-section">
        <h3 className="report-subheading">Compound-het pair</h3>
        <p className="report-paragraph">{describeCompoundHetPair(variant.compoundHet)}</p>
        {variant.compoundHet.note ? (
          <p className="report-paragraph report-note">{variant.compoundHet.note}</p>
        ) : null}
      </div>
    ) : null}
    <p className="report-variant-locus">Tags: {variant.tags.join(', ') || 'none'}</p>
    <p className="report-signed-absent-line">{NOT_IN_RECORD_PER_VARIANT}</p>
  </article>
);

const describeStructuralFrozenEvidence = (snapshot: SnapshotStructuralEvidenceSnapshot): string => {
  const ev = snapshot.evidence;
  const parts = [
    `${ev.sv_type} ${ev.chrom}:${ev.start.toLocaleString()}-${ev.end.toLocaleString()}`,
    ev.sv_len !== null ? `${ev.sv_len.toLocaleString()} bp` : null,
    ev.source ? `caller ${ev.source}` : null,
    ev.gene_symbols.length
      ? `${ev.gene_count} ${ev.gene_count === 1 ? 'gene' : 'genes'} (${ev.gene_symbols.slice(0, 10).join(', ')}${ev.gene_symbols.length > 10 ? ', …' : ''})`
      : `${ev.gene_count} ${ev.gene_count === 1 ? 'gene' : 'genes'}`,
    ev.pli !== null ? `pLI ${ev.pli}` : null,
    ev.inheritance ? `inheritance ${ev.inheritance}` : null,
  ].filter((part): part is string => part !== null);
  return parts.join('; ');
};

const describeStructuralEvidenceVersions = (versions: Record<string, string>): string | null => {
  const entries = Object.entries(versions);
  return entries.length ? entries.map(([key, value]) => `${key} ${value}`).join(', ') : null;
};

export const StructuralVariantCard: React.FC<{ variant: SignedStructuralVariant } & CardContext> = ({
  variant,
  descriptions,
  version,
  signedBy,
}) => {
  const evidenceVersions = variant.evidenceSnapshot
    ? describeStructuralEvidenceVersions(variant.evidenceSnapshot.versions)
    : null;
  const parentsText = variant.evidenceSnapshot ? svParentsText(variant.evidenceSnapshot.evidence) : null;
  return (
  <article className="surface-card report-variant">
    <div className="report-variant-head">
      <h2 className="section-title">Structural variant {variant.variantId}</h2>
      <ReportClassificationChip value={structuralVariantClass(variant)} scoring="cnv" />
    </div>
    <ReportedCondition shown={variant.classification} classifiedFor={variant.classifiedFor} missing={NO_CONDITION} />
    <ReportedClassifier by={variant.classifiedBy} at={variant.classifiedAt} signedBy={signedBy} />
    <VariantDescription variantId={variant.variantId} kind="structural" descriptions={descriptions} version={version} />
    <div className="report-section">
      <h3 className="report-subheading">Classification motivation</h3>
      {variant.criteria.length ? (
        <>
          <ClassificationMotivationSentence
            value={structuralVariantClass(variant)}
            scoring="cnv"
            codes={variant.criteria.map((criterion) => criterion.code)}
          />
          <ul className="report-criteria-list">
            {variant.criteria.map((criterion) => (
              <li key={criterion.code} className="report-criterion">
                <span className="report-criterion-code">{criterion.code}</span>
                <span className="report-criterion-strength">
                  {criterion.points !== null ? `${formatCnvPoints(criterion.points)} pts` : 'points not recorded'}
                </span>
                <span className="report-criterion-text">
                  <strong>{criterion.name}.</strong>
                  {criterion.evidence ? ` Evidence: ${criterion.evidence}` : ''}
                  <CriterionSources pmids={criterion.pmids} />
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="report-paragraph">
          The signed record holds no ClinGen CNV criteria for this variant.
        </p>
      )}
    </div>
    <div className="report-section">
      <h3 className="report-subheading">Evidence when classified</h3>
      {variant.evidenceSnapshot ? (
        <>
          <p className="report-paragraph">
            The evidence was frozen when the variant was classified
            {variant.evidenceSnapshot.captured_at
              ? ` (${formatUtcMinute(variant.evidenceSnapshot.captured_at)})`
              : ''}
            {evidenceVersions ? `, with ${evidenceVersions}` : ''}.
          </p>
          <p className="report-paragraph">
            {describeStructuralFrozenEvidence(variant.evidenceSnapshot)}.
          </p>
          {parentsText ? <p className="report-paragraph">{parentsText}</p> : null}
        </>
      ) : (
        <p className="report-paragraph">
          No evidence was frozen for this classification: it was not saved through CNV classify.
        </p>
      )}
    </div>
    {variant.note ? (
      <div className="report-section">
        <h3 className="report-subheading">Analyst note</h3>
        <p className="report-paragraph report-note">{variant.note}</p>
      </div>
    ) : null}
    <p className="report-variant-locus">Tags: {variant.tags.join(', ') || 'none'}</p>
    <p className="report-signed-absent-line">{NOT_IN_RECORD_PER_VARIANT}</p>
  </article>
  );
};
