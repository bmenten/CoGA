import React from 'react';

import {
  ClassificationMotivationSentence,
  ReportClassificationChip,
  ReportCriteriaList,
  ReportedClassifier,
  ReportedCondition,
} from './ReportClassification';
import {
  buildSegregationSentence,
  buildStructuralSegregationSentence,
  buildStructuralVariantSentence,
  buildVariantSentence,
  collectInSilicoPredictions,
  collectReportCriteria,
  describeClinvar,
  describeGnomadFrequency,
  describeInSilico,
  describeStructuralFrequency,
  reportedSmallVariantClass,
  reportedStructuralVariantClass,
} from './reportNarrative';
import { joinWithAnd } from '../../lib/format';
import { formatLocus } from './smallVariantResultUtils';
import type { FamilyMember, SmallVariant } from './smallVariantTypes';
import { structuralVariantRowKey, type StructuralVariant } from './structuralVariantSearch';
import {
  genccDiseases,
  modesOfInheritance,
  omimDiseaseTitles,
  structuralTypeHeading,
  type GeneProfileResponse,
} from './liveReportGeneContext';

const NAME_THE_CONDITION =
  'This class names no condition: name it in the variant’s classification before the analysis is signed.';

/** What the live report reads of each gene and of the family's phenotype, for its variant cards. */
interface GeneContext {
  geneProfiles: Map<string, GeneProfileResponse>;
  /** The genes whose profile could not be loaded: said as such, not as "no curated description". */
  failedGeneProfiles: Set<string>;
  presentHpoTerms: Map<string, string>;
  hpoFailed: boolean;
}

/** The small variants marked Report, each described with its criteria, gene and phenotype. */
export const ReportedSmallVariants: React.FC<
  GeneContext & { variants: SmallVariant[]; members: FamilyMember[] }
> = ({ variants, members, geneProfiles, failedGeneProfiles, presentHpoTerms, hpoFailed }) => (
  <>
        {variants.map((variant) => {
          const profile = variant.gene ? geneProfiles.get(variant.gene) : undefined;
          const criteria = collectReportCriteria(variant.review?.acmg);
          // The class the review shows, as the family page shows it, and the ACMG score beside
          // it when that is another class.
          const classification = reportedSmallVariantClass(variant);
          const clinvarSentence = describeClinvar(variant);
          const segregation = buildSegregationSentence(variant, members);
          const predictions = collectInSilicoPredictions(variant);

          const geneHpoTerms = profile?.extra?.hpo_terms ?? [];
          const overlappingHpo = geneHpoTerms
            .map((term) => term.hpo_id?.trim())
            .filter((id): id is string => Boolean(id) && presentHpoTerms.has(id as string))
            .map((id) => ({ id, label: presentHpoTerms.get(id) || id }));
          const omim = omimDiseaseTitles(profile);
          const gencc = genccDiseases(profile);
          const moi = modesOfInheritance(profile);
          const diseases = Array.from(new Set([...omim, ...gencc]));

          return (
            <article key={variant.id} className="surface-card report-variant">
              <div className="report-variant-head">
                <h2 className="section-title">
                  {`${variant.gene || variant.gene_id || 'Intergenic variant'}${
                    variant.hgvsc ? ` ${variant.hgvsc}` : ''
                  }`}
                </h2>
                <ReportClassificationChip value={classification} scoring="acmg" />
              </div>
              <ReportedCondition
                shown={classification.shown}
                classifiedFor={variant.review?.classified_for ?? null}
                missing={NAME_THE_CONDITION}
              />
              <ReportedClassifier by={variant.review?.classified_by} at={variant.review?.classified_at} />

              <div className="report-section">
                <h3 className="report-subheading">Variant description</h3>
                <p className="report-paragraph">{buildVariantSentence(variant, members)}</p>
                <p className="report-paragraph">
                  The variant {describeGnomadFrequency(variant)}.{' '}
                  {clinvarSentence ? `${clinvarSentence} ` : ''}
                  {describeInSilico(variant)}
                </p>
                {segregation ? <p className="report-paragraph">{segregation}</p> : null}
              </div>

              <div className="report-section">
                <h3 className="report-subheading">Classification motivation</h3>
                {criteria.length ? (
                  <>
                    <ClassificationMotivationSentence
                      value={classification}
                      scoring="acmg"
                      codes={criteria.map((criterion) => criterion.code)}
                    />
                    <ReportCriteriaList criteria={criteria} />
                    <p className="report-paragraph report-evidence-summary">
                      Supporting evidence: the variant {describeGnomadFrequency(variant)};{' '}
                      {clinvarSentence ? `${clinvarSentence.toLowerCase()} ` : 'no ClinVar assertion is available. '}
                      {predictions.length
                        ? `in silico predictors report ${joinWithAnd(
                            predictions.map((p) => `${p.label} ${p.value}`),
                          )}. `
                        : 'No in silico predictions were available. '}
                      {segregation
                        ? segregation.replace(/^Within the family, the variant is/, 'Segregation shows it is')
                        : ''}
                    </p>
                  </>
                ) : (
                  <p className="report-paragraph">
                    No ACMG/AMP criteria have been recorded for this variant. Open the ACMG
                    classification modal from the small-variant table to document the motivation.
                  </p>
                )}
              </div>

              <div className="report-section">
                <h3 className="report-subheading">Gene</h3>
                {profile?.summary ? (
                  <p className="report-paragraph">
                    <strong>{profile.display_name || variant.gene}</strong> — {profile.summary}
                  </p>
                ) : variant.gene && failedGeneProfiles.has(variant.gene) ? (
                  <p className="report-paragraph">
                    The description of <strong>{variant.gene}</strong> could not be loaded.
                  </p>
                ) : (
                  <p className="report-paragraph">
                    No curated description is available for{' '}
                    <strong>{variant.gene || 'this gene'}</strong>.
                  </p>
                )}
                {diseases.length ? (
                  <p className="report-paragraph">
                    Associated condition{diseases.length === 1 ? '' : 's'}:{' '}
                    {joinWithAnd(diseases)}
                    {moi.length ? ` (${joinWithAnd(moi)})` : ''}.
                  </p>
                ) : null}
                {profile?.panels?.length ? (
                  <p className="report-paragraph report-gene-panels">
                    Gene panels: {profile.panels.map((panel) => panel.name).join(', ')}.
                  </p>
                ) : null}
              </div>

              <div className="report-section">
                <h3 className="report-subheading">Phenotype (HPO)</h3>
                {hpoFailed ? (
                  <p className="report-paragraph">
                    The family&rsquo;s HPO terms could not be loaded, so the phenotype match is not
                    assessed.
                  </p>
                ) : presentHpoTerms.size === 0 ? (
                  <p className="report-paragraph">
                    No HPO phenotype terms have been recorded for this family.
                  </p>
                ) : overlappingHpo.length ? (
                  <p className="report-paragraph">
                    The patient phenotype overlaps the gene&rsquo;s known HPO associations for{' '}
                    {joinWithAnd(overlappingHpo.map((term) => `${term.label} (${term.id})`))},
                    supporting a phenotypic match.
                  </p>
                ) : variant.gene && failedGeneProfiles.has(variant.gene) ? (
                  <p className="report-paragraph">
                    The gene&rsquo;s HPO associations could not be loaded, so their overlap with the
                    recorded phenotype is not assessed.
                  </p>
                ) : (
                  <p className="report-paragraph">
                    The family&rsquo;s recorded phenotype (
                    {joinWithAnd(Array.from(presentHpoTerms.values()))}) does not directly overlap the
                    gene&rsquo;s annotated HPO terms; clinical correlation is advised.
                  </p>
                )}
              </div>

              {variant.review?.note ? (
                <div className="report-section">
                  <h3 className="report-subheading">Analyst note</h3>
                  <p className="report-paragraph report-note">{variant.review.note}</p>
                </div>
              ) : null}

              <p className="report-variant-locus">
                {formatLocus(variant)} · {variant.ref || '—'} → {variant.alt || '—'}
              </p>
            </article>
          );
        })}
  </>
);

/** The structural variants marked Report, described as the small variants are. */
export const ReportedStructuralVariants: React.FC<GeneContext & { variants: StructuralVariant[] }> = ({
  variants,
  geneProfiles,
  failedGeneProfiles,
  presentHpoTerms,
  hpoFailed,
}) => (
  <>
        {variants.map((variant) => {
          const profile = variant.gene ? geneProfiles.get(variant.gene) : undefined;
          // The class the review shows, as the SV page shows it, and the ClinGen CNV scoring
          // beside it as the score, never as the class.
          const classification = reportedStructuralVariantClass(variant);
          const segregation = buildStructuralSegregationSentence(variant);
          const geneHpoTerms = profile?.extra?.hpo_terms ?? [];
          const overlappingHpo = geneHpoTerms
            .map((term) => term.hpo_id?.trim())
            .filter((id): id is string => Boolean(id) && presentHpoTerms.has(id as string))
            .map((id) => ({ id, label: presentHpoTerms.get(id) || id }));
          const omim = omimDiseaseTitles(profile);
          const gencc = genccDiseases(profile);
          const moi = modesOfInheritance(profile);
          const diseases = Array.from(new Set([...omim, ...gencc]));

          return (
            <article key={`sv-${structuralVariantRowKey(variant)}`} className="surface-card report-variant">
              <div className="report-variant-head">
                <h2 className="section-title">
                  {`${structuralTypeHeading(variant)}${variant.gene ? ` — ${variant.gene}` : ''}`}
                </h2>
                <ReportClassificationChip value={classification} scoring="cnv" />
              </div>
              <ReportedCondition
                shown={classification.shown}
                classifiedFor={variant.review?.classified_for ?? null}
                missing={NAME_THE_CONDITION}
              />
              <ReportedClassifier by={variant.review?.classified_by} at={variant.review?.classified_at} />

              <div className="report-section">
                <h3 className="report-subheading">Variant description</h3>
                <p className="report-paragraph">{buildStructuralVariantSentence(variant)}</p>
                {variant.iscn ? <p className="report-paragraph">ISCN {variant.iscn}</p> : null}
                <p className="report-paragraph">The variant {describeStructuralFrequency(variant)}.</p>
                {segregation ? <p className="report-paragraph">{segregation}</p> : null}
              </div>

              <div className="report-section">
                <h3 className="report-subheading">Gene</h3>
                {profile?.summary ? (
                  <p className="report-paragraph">
                    <strong>{profile.display_name || variant.gene}</strong> — {profile.summary}
                  </p>
                ) : variant.gene && failedGeneProfiles.has(variant.gene) ? (
                  <p className="report-paragraph">
                    The description of <strong>{variant.gene}</strong> could not be loaded.
                  </p>
                ) : (
                  <p className="report-paragraph">
                    No curated description is available for{' '}
                    <strong>{variant.gene || 'this region'}</strong>.
                  </p>
                )}
                {diseases.length ? (
                  <p className="report-paragraph">
                    Associated condition{diseases.length === 1 ? '' : 's'}: {joinWithAnd(diseases)}
                    {moi.length ? ` (${joinWithAnd(moi)})` : ''}.
                  </p>
                ) : null}
              </div>

              <div className="report-section">
                <h3 className="report-subheading">Phenotype (HPO)</h3>
                {hpoFailed ? (
                  <p className="report-paragraph">
                    The family&rsquo;s HPO terms could not be loaded, so the phenotype match is not
                    assessed.
                  </p>
                ) : presentHpoTerms.size === 0 ? (
                  <p className="report-paragraph">
                    No HPO phenotype terms have been recorded for this family.
                  </p>
                ) : overlappingHpo.length ? (
                  <p className="report-paragraph">
                    The patient phenotype overlaps the gene&rsquo;s known HPO associations for{' '}
                    {joinWithAnd(overlappingHpo.map((term) => `${term.label} (${term.id})`))},
                    supporting a phenotypic match.
                  </p>
                ) : variant.gene && failedGeneProfiles.has(variant.gene) ? (
                  <p className="report-paragraph">
                    The gene&rsquo;s HPO associations could not be loaded, so their overlap with the
                    recorded phenotype is not assessed.
                  </p>
                ) : (
                  <p className="report-paragraph">
                    The family&rsquo;s recorded phenotype does not directly overlap the
                    gene&rsquo;s annotated HPO terms; clinical correlation is advised.
                  </p>
                )}
              </div>

              {variant.review?.note ? (
                <div className="report-section">
                  <h3 className="report-subheading">Analyst note</h3>
                  <p className="report-paragraph report-note">{variant.review.note}</p>
                </div>
              ) : null}

              <p className="report-variant-locus">
                {variant.chr}:{variant.start.toLocaleString()}-{variant.end.toLocaleString()}
                {/* A breakend's mate, as the sentence above names it. */}
                {variant.remote_chr && variant.remote_start
                  ? ` → ${variant.remote_chr}:${variant.remote_start.toLocaleString()}`
                  : ''}{' '}
                · {variant.type || 'SV'}
              </p>
            </article>
          );
        })}
  </>
);
