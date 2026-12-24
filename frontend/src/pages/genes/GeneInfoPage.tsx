import React, { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { useQuery } from '@tanstack/react-query';
import GeneNameNotes from '../../components/GeneNameNotes';
import PageState from '../../components/PageState';
import { getErrorMessage } from '../../lib/errorMessage';
import api from '../../lib/api';
import { useFamilyReference } from '../../lib/reference';
import { formatDateTime } from '../../lib/format';
import { genesNamed, suggestedGeneLabel, useGeneSuggestions } from '../../lib/geneNames';
import { raw, routePath } from '../../lib/routePath';
import { useFamilyRecord } from '../../lib/useFamilyRecord';
import PubmedLinks from '../../components/PubmedLinks';
import {
  CompactStringGroup,
  DetailList,
  curationDay,
  isClingenFileDosage,
  labelled,
  webUrl,
} from './GeneInfoParts';
import {
  classifyTranscript,
  compactStrings,
  formatMetricNumber,
  formatMonarchPredicate,
  formatReadableKey,
  transcriptBadgesFor,
} from './geneInfoFormat';
import { GeneProfile, SOURCE_LABELS } from './geneInfoTypes';
import { useGeneProfileView } from './useGeneProfileView';

// The publications a curation's line links to; its source lists them all.
const SHOWN_PMIDS = 4;

const GeneInfoPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();

  const familyId = searchParams.get('family_id') || undefined;
  const projectIdParam = searchParams.get('project_id') || undefined;
  const geneParam = searchParams.get('gene') || '';
  const assemblyParam = searchParams.get('assembly_id') || '';

  const [draftGene, setDraftGene] = useState(geneParam);
  const [transcriptsExpanded, setTranscriptsExpanded] = useState(false);
  const [diseaseEvidenceExpanded, setDiseaseEvidenceExpanded] = useState(false);
  const [advancedConstraintExpanded, setAdvancedConstraintExpanded] = useState(false);
  const [functionContextExpanded, setFunctionContextExpanded] = useState(false);

  useEffect(() => {
    setDraftGene(geneParam);
  }, [geneParam]);

  useEffect(() => {
    setTranscriptsExpanded(false);
    setDiseaseEvidenceExpanded(false);
    setAdvancedConstraintExpanded(false);
    setFunctionContextExpanded(false);
  }, [geneParam]);

  const { data: family } = useFamilyRecord(familyId);

  const familyReference = useFamilyReference(
    family?.projects as string[] | undefined,
    projectIdParam,
  );
  const resolvedProjectId = familyId
    ? familyReference.projectId || undefined
    : projectIdParam || undefined;

  const suggestions = useGeneSuggestions(draftGene);

  const {
    data: profile,
    isLoading,
    isError: profileFailed,
    error: profileError,
    refetch: refetchProfile,
  } = useQuery<GeneProfile>({
    queryKey: ['gene-profile', geneParam, assemblyParam, familyId, resolvedProjectId],
    enabled: geneParam.trim().length > 0,
    queryFn: async () => {
      const response = await api.get('/genes/profile', {
        params: {
          symbol: geneParam.trim(),
          assembly_id: assemblyParam || undefined,
          family_id: familyId,
          project_id: resolvedProjectId,
        },
      });
      return response.data as GeneProfile;
    },
  });

  // A name of several genes opens none of them: the page lists them instead.
  const genesOfFailedName = genesNamed(geneParam, useGeneSuggestions(geneParam, profileFailed));

  const openGene = (gene: string) => {
    const next = new URLSearchParams(searchParams);
    if (gene) {
      next.set('gene', gene);
    } else {
      next.delete('gene');
    }
    next.delete('assembly_id');
    setSearchParams(next);
  };

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    openGene(draftGene.trim());
  };

  const activeSuggestion = suggestions.find(
    ({ symbol }) => symbol.toLowerCase() === draftGene.trim().toLowerCase(),
  );

  const familyLinks = useMemo(() => {
    if (!profile || !familyId) return null;
    const familyAssemblyLocation =
      profile.assembly_locations.find((location) => location.is_family_context) || profile;
    const projectQuery = resolvedProjectId
      ? `&project_id=${encodeURIComponent(resolvedProjectId)}`
      : '';
    return {
      smallVariants: routePath`/families/${familyId}/small-variants?gene=${profile.symbol}${raw(projectQuery)}`,
      structuralVariants: routePath`/families/${familyId}/structural-variants?gene=${profile.symbol}${raw(projectQuery)}`,
      chromosomeView: routePath`/families/${familyId}/chromosome/${familyAssemblyLocation.chr}?start=${familyAssemblyLocation.start}&end=${familyAssemblyLocation.end}${raw(projectQuery)}`,
    };
  }, [familyId, profile, resolvedProjectId]);

  const {
    clingenFacts,
    aliasSymbols,
    previousSymbols,
    hg38Location,
    t2tLocation,
    omimDiseases,
    dbnsfpAssociations,
    monarchAssociations,
    compactLinks,
    sourceEntries,
    hpoTerms,
    orphanetAssertions,
    genccAssertions,
    clingenDosageAssertions,
    traitAssociations,
    advancedConstraintRows,
    ontologyGroups,
    pathwayGroups,
    tissueExpression,
    highlightedTissues,
    topTissueExpression,
    modelOrganismRows,
    diseaseEvidenceCanExpand,
    functionContextCanExpand,
    maxTissueTpm,
    overviewRows,
    clingenAndAcmgRows,
    constraintRows,
    transcriptBadgeContext,
    orderedTranscripts,
  } = useGeneProfileView(profile);

  if (isLoading) {
    return (
      <PageState
        loading
        kicker="Reference"
        title="Loading gene explorer"
        message="Resolving cached gene annotations, curated evidence, and assembly-aware context."
      />
    );
  }

  return (
    <div className="page-shell gene-compact-page">
      <section className="surface-card page-top-card gene-compact-header">
        <div className="page-header">
          <div className="space-y-2">
            <p className="page-kicker">Genes</p>
            <h1 className="catalog-card-title">Gene explorer</h1>
            <p className="page-copy">
              Search a human gene and open a compact reference summary with local panels, disease
              evidence, transcripts, and direct resource links.
            </p>
          </div>
        </div>

        <form className="gene-compact-search" onSubmit={handleSubmit}>
          <label className="field-label">
            <input
              aria-label="Gene symbol"
              value={draftGene}
              onChange={(event) => setDraftGene(event.target.value)}
              placeholder="BRCA1"
              list="gene-suggestion-list"
            />
            <datalist id="gene-suggestion-list">
              {suggestions.map((suggestion) => (
                <option
                  key={`${suggestion.symbol}-${suggestion.gene_id}`}
                  value={suggestion.symbol}
                >
                  {`${suggestedGeneLabel(suggestion)} • ${suggestion.assembly_count} assemblies`}
                </option>
              ))}
            </datalist>
          </label>
          <button type="submit" className="form-button">
            Open gene
          </button>
        </form>

        {(activeSuggestion || familyId) && (
          <div className="gene-compact-header-meta">
            {activeSuggestion ? (
              <p className="dashboard-link-note">
                {activeSuggestion.symbol} is available in {activeSuggestion.assembly_count} imported
                human assemblies.
              </p>
            ) : null}
            {familyId ? (
              <p className="dashboard-link-note">
                Family context is active for <strong>{familyId}</strong>.
              </p>
            ) : null}
          </div>
        )}
      </section>

      {profileFailed ? (
        // A failed profile is said as such, not as "Select a human gene", as if none had been
        // chosen.
        <PageState
          kicker="Gene"
          title={`${geneParam.trim()} could not be loaded`}
          message={getErrorMessage(profileError, 'The gene profile could not be retrieved.')}
          action={
            <>
              {genesOfFailedName.map((gene) => (
                <button
                  key={gene.symbol}
                  type="button"
                  className="button-link"
                  onClick={() => openGene(gene.symbol)}
                >
                  {suggestedGeneLabel(gene)}
                </button>
              ))}
              <button type="button" className="button-secondary" onClick={() => void refetchProfile()}>
                Retry
              </button>
            </>
          }
        />
      ) : !profile ? (
        <PageState
          kicker="Gene"
          title="Select a human gene"
          message="Open a symbol to inspect cached overview data, OMIM and GenCC context, transcript models, and curated link-outs."
        />
      ) : (
        <>
          <GeneNameNotes notes={profile.name_note ? [profile.name_note] : undefined} />
          <section className="gene-compact-section gene-compact-section--overview">
            <div className="gene-compact-title-row">
              <div className="gene-compact-title-block">
                <h2 className="gene-compact-gene-title">{profile.symbol}</h2>
                <p className="gene-compact-gene-subtitle">
                  {profile.display_name || clingenFacts?.hgnc_name || 'No descriptive name cached.'}
                </p>
                <p className="gene-compact-locus-line">
                  hg38 {hg38Location} · T2T {t2tLocation} · {profile.location || 'No cytoband cached'}
                </p>
              </div>

              <div className="gene-compact-title-meta">
                <span className="gene-compact-meta-chip">
                  {profile.gene_type || profile.biotype || 'Gene'}
                </span>
                <span className="gene-compact-meta-chip">
                  {profile.transcript_count} transcript{profile.transcript_count === 1 ? '' : 's'}
                </span>
                <span className="gene-compact-meta-chip">
                  {profile.panels.length} panel{profile.panels.length === 1 ? '' : 's'}
                </span>
              </div>
            </div>

            {aliasSymbols.length ? (
              <p className="gene-compact-alias-line">
                <span>Aliases</span>
                {aliasSymbols.join(', ')}
                {previousSymbols.length ? ` · Previous: ${previousSymbols.join(', ')}` : ''}
              </p>
            ) : null}

            <p className="gene-compact-summary">
              {profile.summary ||
                clingenFacts?.function ||
                profile.extra.ensembl_description ||
                'No cached summary is available for this gene yet.'}
            </p>

            <div className="gene-compact-columns">
              <div className="gene-compact-block">
                <h3>Overview</h3>
                <DetailList rows={overviewRows} />
              </div>

              <div className="gene-compact-block">
                <h3>Context</h3>
                <dl className="gene-compact-detail-list">
                  <div className="gene-compact-detail-row">
                    <dt>GenCC classifications</dt>
                    <dd>
                      {Object.entries(clingenFacts?.gencc_classifications || {}).length ? (
                        <span className="gene-compact-inline-links">
                          {Object.entries(clingenFacts?.gencc_classifications || {}).map(
                            ([label, count]) => (
                              <span key={label} className="gene-compact-token">
                                {label} {count}
                              </span>
                            ),
                          )}
                        </span>
                      ) : (
                        '—'
                      )}
                    </dd>
                  </div>
                  <div className="gene-compact-detail-row">
                    <dt>RefSeq accessions</dt>
                    <dd>
                      {profile.extra.refseq_accessions?.length
                        ? profile.extra.refseq_accessions.join(', ')
                        : '—'}
                    </dd>
                  </div>
                  <div className="gene-compact-detail-row">
                    <dt>Family links</dt>
                    <dd>
                      {familyLinks ? (
                        <span className="gene-compact-inline-links">
                          <Link to={familyLinks.smallVariants} className="gene-compact-link">
                            Small variants
                          </Link>
                          <Link to={familyLinks.structuralVariants} className="gene-compact-link">
                            Structural variants
                          </Link>
                          <Link to={familyLinks.chromosomeView} className="gene-compact-link">
                            Chromosome view
                          </Link>
                        </span>
                      ) : (
                        '—'
                      )}
                    </dd>
                  </div>
                </dl>
              </div>
            </div>
          </section>

          <section className="gene-compact-section">
            <div className="gene-compact-columns">
              <div className="gene-compact-block">
                <h3>Disease associations</h3>

                <div className="gene-compact-subsection">
                  <p className="gene-compact-subtitle-label">OMIM disorders</p>
                  {omimDiseases.length ? (
                    <ul className="gene-compact-list">
                      {omimDiseases.map((disease) => (
                        <li key={`${disease.label}-${disease.href || 'omim'}`}>
                          {disease.href ? (
                            <a
                              href={disease.href}
                              target="_blank"
                              rel="noreferrer"
                              className="gene-compact-link"
                            >
                              {disease.label}
                            </a>
                          ) : (
                            disease.label
                          )}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="gene-compact-empty">No OMIM disorders cached for this gene.</p>
                  )}
                </div>

                <div className="gene-compact-subsection">
                  <p className="gene-compact-subtitle-label">dbNSFP disease associations</p>
                  {dbnsfpAssociations.length ? (
                    <ul className="gene-compact-list">
                      {dbnsfpAssociations.map((entry) => (
                        <li key={`${entry.label}-${entry.meta || 'dbnsfp'}`}>
                          <span>{entry.label}</span>
                          {entry.meta ? (
                            <span className="gene-compact-list-meta">{entry.meta}</span>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="gene-compact-empty">
                      No dbNSFP disease association summary is cached for this gene.
                    </p>
                  )}
                </div>

                <div className="gene-compact-subsection">
                  <p className="gene-compact-subtitle-label">Monarch gene–disease associations</p>
                  {monarchAssociations.length ? (
                    <ul className="gene-compact-list">
                      {monarchAssociations
                        .slice(0, diseaseEvidenceExpanded ? monarchAssociations.length : 6)
                        .map((entry) => {
                          const matched = entry.matched_phenotypes || [];
                          const meta = [
                            formatMonarchPredicate(entry.predicate),
                            entry.sources?.length ? entry.sources.join(', ') : null,
                            entry.phenotype_count
                              ? `${entry.phenotype_count} phenotypes`
                              : null,
                            matched.length ? `${matched.length} observed in family` : null,
                          ]
                            .filter(Boolean)
                            .join(' · ');
                          return (
                            <li key={`${entry.mondo_id}`}>
                              {entry.monarch_url ? (
                                <a
                                  href={entry.monarch_url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="gene-compact-link"
                                >
                                  {entry.disease_label || entry.mondo_id}
                                </a>
                              ) : (
                                <span>{entry.disease_label || entry.mondo_id}</span>
                              )}
                              {meta ? <span className="gene-compact-list-meta">{meta}</span> : null}
                              {matched.length ? (
                                <div className="gene-compact-chip-grid">
                                  {matched.map((match) => (
                                    <span
                                      key={match.hpo_id}
                                      className="gene-compact-term-chip"
                                      title={`${match.label || match.hpo_id} observed in this family`}
                                    >
                                      {match.label || match.hpo_id}
                                    </span>
                                  ))}
                                </div>
                              ) : null}
                            </li>
                          );
                        })}
                    </ul>
                  ) : (
                    <p className="gene-compact-empty">
                      No Monarch gene–disease associations cached for this gene.
                    </p>
                  )}
                </div>

                {hpoTerms.length ? (
                  <div className="gene-compact-subsection">
                    <p className="gene-compact-subtitle-label">HPO phenotypes</p>
                    <div className="gene-compact-chip-grid">
                      {hpoTerms
                        .slice(0, diseaseEvidenceExpanded ? hpoTerms.length : 8)
                        .map((term) => (
                          <span
                            key={`${term.hpo_id || 'hpo'}-${term.label || 'term'}`}
                            className="gene-compact-term-chip"
                          >
                            {term.label || term.hpo_id}
                            {term.label && term.hpo_id ? <span>{term.hpo_id}</span> : null}
                          </span>
                        ))}
                    </div>
                  </div>
                ) : null}

                {orphanetAssertions.length ? (
                  <div className="gene-compact-subsection">
                    <p className="gene-compact-subtitle-label">Orphanet assertions</p>
                    <ul className="gene-compact-list">
                      {orphanetAssertions
                        .slice(0, diseaseEvidenceExpanded ? orphanetAssertions.length : 3)
                        .map((entry, index) => {
                          const meta = [
                            entry.association_type,
                            entry.orphanet_id ? `Orphanet ${entry.orphanet_id}` : null,
                          ]
                            .filter(Boolean)
                            .join(' · ');
                          return (
                            <li
                              key={`${entry.orphanet_id || index}-${entry.disease_title || 'orphanet'}`}
                            >
                              <span>{entry.disease_title || entry.orphanet_id}</span>
                              {meta ? <span className="gene-compact-list-meta">{meta}</span> : null}
                            </li>
                          );
                        })}
                    </ul>
                  </div>
                ) : null}

                {diseaseEvidenceExpanded ? (
                  <div id="gene-disease-expanded" className="gene-compact-advanced-block">
                    {genccAssertions.length ? (
                      <div className="gene-compact-subsection">
                        <p className="gene-compact-subtitle-label">GenCC assertions</p>
                        <ul className="gene-compact-list">
                          {genccAssertions.map((entry, index) => {
                            const meta = [
                              entry.classification_title,
                              entry.moi_title,
                              entry.gencc_id ? `GenCC ${entry.gencc_id}` : null,
                            ]
                              .filter(Boolean)
                              .join(' · ');
                            return (
                              <li
                                key={`${entry.gencc_id || index}-${entry.disease_title || 'gencc'}`}
                              >
                                <span>{entry.disease_title || entry.classification_title}</span>
                                {meta ? (
                                  <span className="gene-compact-list-meta">{meta}</span>
                                ) : null}
                                <PubmedLinks pmids={compactStrings(entry.pmids, SHOWN_PMIDS)} />
                              </li>
                            );
                          })}
                        </ul>
                      </div>
                    ) : null}

                    {traitAssociations.length ? (
                      <div className="gene-compact-subsection">
                        <p className="gene-compact-subtitle-label">GWAS traits</p>
                        <div className="gene-compact-chip-grid">
                          {traitAssociations.map((trait) => (
                            <span key={trait} className="gene-compact-term-chip">
                              {trait}
                            </span>
                          ))}
                        </div>
                      </div>
                    ) : null}
                  </div>
                ) : null}

                {diseaseEvidenceCanExpand ? (
                  <button
                    type="button"
                    className="button-secondary gene-compact-collapse-button"
                    aria-expanded={diseaseEvidenceExpanded}
                    aria-controls="gene-disease-expanded"
                    onClick={() => setDiseaseEvidenceExpanded((expanded) => !expanded)}
                  >
                    {diseaseEvidenceExpanded ? 'Show less' : 'Show more'} disease evidence
                  </button>
                ) : null}

                {/* What the rows hold: ClinGen's curation counts and the ACMG SF list, not GenCC's
                    classifications, which are listed above. */}
                <div className="gene-compact-subsection">
                  <p className="gene-compact-subtitle-label">ClinGen curations and ACMG SF</p>
                  <DetailList rows={clingenAndAcmgRows} />
                </div>
              </div>

              <div className="gene-compact-block">
                <h3>Constraint and dosage</h3>
                <DetailList rows={constraintRows} />

                {clingenDosageAssertions.length ? (
                  <div className="gene-compact-subsection">
                    <p className="gene-compact-subtitle-label">ClinGen dosage assertions</p>
                    <ul className="gene-compact-list">
                      {clingenDosageAssertions.map((entry, index) => {
                        if (isClingenFileDosage(entry)) {
                          const reportUrl = webUrl(entry.online_report);
                          const day = curationDay(entry.date);
                          const fileMeta = [
                            labelled('Haploinsufficiency', entry.haploinsufficiency),
                            labelled('Triplosensitivity', entry.triplosensitivity),
                            day ? `curated ${day}` : null,
                          ]
                            .filter(Boolean)
                            .join(' · ');
                          return (
                            <li key={`clingen-dosage-${reportUrl || index}`}>
                              <span>ClinGen dosage curation</span>
                              {fileMeta ? (
                                <span className="gene-compact-list-meta">{fileMeta}</span>
                              ) : null}
                              {reportUrl ? (
                                <span className="gene-compact-inline-links">
                                  <a
                                    href={reportUrl}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="gene-compact-link"
                                  >
                                    ClinGen report
                                  </a>
                                </span>
                              ) : null}
                            </li>
                          );
                        }
                        const meta = [
                          entry.haploinsufficiency
                            ? `HI score ${entry.haploinsufficiency}`
                            : null,
                          entry.description,
                          'via dbNSFP',
                        ]
                          .filter(Boolean)
                          .join(' · ');
                        return (
                          <li key={`${entry.disease || index}-${entry.haploinsufficiency || 'hi'}`}>
                            <span>{entry.disease || 'ClinGen haploinsufficiency'}</span>
                            {meta ? <span className="gene-compact-list-meta">{meta}</span> : null}
                            <PubmedLinks pmids={compactStrings(entry.pmids, SHOWN_PMIDS)} />
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                ) : null}

                {advancedConstraintRows.length ? (
                  <div className="gene-compact-subsection">
                    <button
                      type="button"
                      className="button-secondary gene-compact-collapse-button"
                      aria-expanded={advancedConstraintExpanded}
                      aria-controls="gene-advanced-constraint-metrics"
                      onClick={() => setAdvancedConstraintExpanded((expanded) => !expanded)}
                    >
                      {advancedConstraintExpanded ? 'Hide' : 'Show'} advanced constraint metrics
                    </button>
                    {advancedConstraintExpanded ? (
                      <div
                        id="gene-advanced-constraint-metrics"
                        className="gene-compact-advanced-block"
                      >
                        <DetailList rows={advancedConstraintRows} />
                      </div>
                    ) : null}
                  </div>
                ) : null}

              </div>
            </div>
          </section>

          {pathwayGroups.length ||
          ontologyGroups.length ||
          tissueExpression?.tissue_specificity ||
          highlightedTissues.length ||
          topTissueExpression.length ||
          modelOrganismRows.length ? (
            <section className="gene-compact-section">
              <div className="gene-compact-section-header">
                <div>
                  <p className="page-kicker">dbNSFP context</p>
                  <h3 className="gene-compact-section-title">Function and expression</h3>
                </div>
                {functionContextCanExpand ? (
                  <button
                    type="button"
                    className="button-secondary gene-compact-collapse-button"
                    aria-expanded={functionContextExpanded}
                    aria-controls="gene-function-context"
                    onClick={() => setFunctionContextExpanded((expanded) => !expanded)}
                  >
                    {functionContextExpanded ? 'Show less' : 'Show more'} function context
                  </button>
                ) : null}
              </div>

              <div id="gene-function-context" className="gene-compact-columns">
                <div className="gene-compact-block">
                  <h3>Pathways and ontology</h3>
                  {pathwayGroups.length || ontologyGroups.length ? (
                    <div className="gene-compact-group-stack">
                      {pathwayGroups.map((group) => (
                        <CompactStringGroup
                          key={group.label}
                          group={group}
                          expanded={functionContextExpanded}
                        />
                      ))}
                      {ontologyGroups.map((group) => (
                        <CompactStringGroup
                          key={group.label}
                          group={group}
                          expanded={functionContextExpanded}
                        />
                      ))}
                    </div>
                  ) : (
                    <p className="gene-compact-empty">
                      No pathway or ontology annotations are cached for this gene.
                    </p>
                  )}
                </div>

                <div className="gene-compact-block">
                  <h3>Tissue and model systems</h3>

                  {tissueExpression?.tissue_specificity ? (
                    <div className="gene-compact-subsection">
                      <p className="gene-compact-subtitle-label">Tissue specificity</p>
                      <p className="gene-compact-paragraph">
                        {tissueExpression.tissue_specificity}
                      </p>
                    </div>
                  ) : null}

                  {highlightedTissues.length ? (
                    <div className="gene-compact-subsection">
                      <p className="gene-compact-subtitle-label">Highly expressed tissues</p>
                      <div className="gene-compact-chip-grid">
                        {highlightedTissues
                          .slice(0, functionContextExpanded ? highlightedTissues.length : 6)
                          .map((tissue) => (
                            <span key={tissue} className="gene-compact-term-chip">
                              {formatReadableKey(tissue)}
                            </span>
                          ))}
                      </div>
                    </div>
                  ) : null}

                  {topTissueExpression.length ? (
                    <div className="gene-compact-subsection">
                      <p className="gene-compact-subtitle-label">Top HPA consensus TPM</p>
                      <div className="gene-compact-expression-list">
                        {topTissueExpression.map(([tissue, value]) => (
                          <div key={tissue} className="gene-compact-expression-row">
                            <div className="gene-compact-expression-labels">
                              <span>{formatReadableKey(tissue)}</span>
                              <span>{formatMetricNumber(value, 1)} TPM</span>
                            </div>
                            <div className="gene-compact-mini-bar" aria-hidden="true">
                              <span
                                className="gene-compact-mini-bar-fill"
                                style={{
                                  width: `${
                                    maxTissueTpm > 0
                                      ? Math.max(4, (value / maxTissueTpm) * 100)
                                      : 0
                                  }%`,
                                }}
                              />
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : null}

                  {modelOrganismRows.length ? (
                    <div className="gene-compact-subsection">
                      <p className="gene-compact-subtitle-label">Model organisms</p>
                      <ul className="gene-compact-list">
                        {modelOrganismRows.map((row) => (
                          <li key={row.label}>
                            <span>
                              {row.label}
                              {row.symbol ? `: ${row.symbol}` : ''}
                            </span>
                            {row.details.length ? (
                              <span className="gene-compact-list-meta">
                                {row.details
                                  .slice(0, functionContextExpanded ? row.details.length : 4)
                                  .join(' · ')}
                              </span>
                            ) : null}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </div>
              </div>
            </section>
          ) : null}

          <section className="gene-compact-section">
            <div className="gene-compact-section-header">
              <div>
                <p className="page-kicker">Transcripts</p>
                <h3 className="gene-compact-section-title">Canonical and MANE first</h3>
              </div>
              <div className="gene-compact-section-actions">
                <span className="gene-compact-section-note">
                  Imported transcripts are ordered with canonical and MANE models first.
                </span>
                <button
                  type="button"
                  className="button-secondary gene-compact-collapse-button"
                  aria-expanded={transcriptsExpanded}
                  aria-controls="gene-transcript-table"
                  onClick={() => setTranscriptsExpanded((expanded) => !expanded)}
                >
                  {transcriptsExpanded ? 'Hide' : 'Show'} {orderedTranscripts.length} transcript
                  {orderedTranscripts.length === 1 ? '' : 's'}
                </button>
              </div>
            </div>

            {transcriptsExpanded ? (
              <div id="gene-transcript-table" className="data-table-shell overflow-x-auto">
                <table className="analysis-table table-sticky gene-transcript-table">
                  <thead>
                    <tr>
                      <th>Transcript</th>
                      <th>RefSeq</th>
                      <th>Type</th>
                      <th>Source</th>
                      <th>Start</th>
                      <th>End</th>
                      <th>Exons</th>
                      <th>Flags</th>
                    </tr>
                  </thead>
                  <tbody>
                    {orderedTranscripts.length ? (
                      orderedTranscripts.map((transcript) => {
                        const badges = transcriptBadgesFor(transcript, transcriptBadgeContext);

                        return (
                          <tr key={transcript.transcript_id}>
                            <td>{transcript.transcript_id}</td>
                            <td>
                              {transcript.refseq_accessions?.length ? (
                                <span className="gene-compact-inline-links">
                                  {transcript.refseq_accessions.map((accession) => (
                                    <a
                                      key={accession}
                                      className="gene-compact-link"
                                      href={`https://www.ncbi.nlm.nih.gov/nuccore/${encodeURIComponent(accession)}`}
                                      target="_blank"
                                      rel="noreferrer"
                                    >
                                      {accession}
                                    </a>
                                  ))}
                                </span>
                              ) : (
                                <span className="table-empty">—</span>
                              )}
                            </td>
                            <td>{classifyTranscript(transcript.transcript_id)}</td>
                            <td>{transcript.source || '—'}</td>
                            <td>{transcript.start.toLocaleString()}</td>
                            <td>{transcript.end.toLocaleString()}</td>
                            <td>{transcript.exon_count}</td>
                            <td>
                              {badges.length ? (
                                <div className="variant-transcript-badges">
                                  {badges.map((badge) => (
                                    <span
                                      key={`${transcript.transcript_id}-${badge.label}`}
                                      className={`variant-card-chip variant-card-chip--${badge.tone}`}
                                    >
                                      {badge.label}
                                    </span>
                                  ))}
                                </div>
                              ) : (
                                <span className="table-empty">—</span>
                              )}
                            </td>
                          </tr>
                        );
                      })
                    ) : (
                      <tr>
                        <td colSpan={8} className="table-empty">
                          No transcripts are cached for this gene.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            ) : null}
          </section>

          <section className="gene-compact-section">
            <div className="gene-compact-section-header">
              <div>
                <p className="page-kicker">Links</p>
                <h3 className="gene-compact-section-title">External resources</h3>
              </div>
            </div>

            <div className="gene-compact-link-grid">
              {compactLinks.map((link) => (
                <a
                  key={link.label}
                  href={link.href}
                  target="_blank"
                  rel="noreferrer"
                  className="gene-compact-resource-link"
                >
                  {link.label}
                </a>
              ))}
            </div>
          </section>

          <footer className="gene-compact-footer">
            <span>Latest refresh: {formatDateTime(profile.updated_at, 'Not yet refreshed')}</span>
            {/* Which release of each source produced what is on this page. A source that
                answered without stating a release shows its status instead, rather than
                an invented version. */}
            <span className="gene-compact-inline-links">
              <span
                className="gene-compact-source gene-compact-source--success"
                title={
                  profile.gene_annotation_imported_at
                    ? `Gene loci and transcripts imported ${formatDateTime(profile.gene_annotation_imported_at, 'Not yet refreshed')}`
                    : undefined
                }
              >
                Annotation {profile.gene_annotation_source || 'unknown'}
              </span>
              {sourceEntries.map(([name, source]) => (
                <span
                  key={name}
                  className={`gene-compact-source gene-compact-source--${source.status}`}
                  title={[
                    source.message,
                    source.release_detail?.checksum
                      ? `sha256 ${source.release_detail.checksum.slice(0, 12)}…`
                      : null,
                    `fetched ${formatDateTime(source.fetched_at, 'Not yet refreshed')}`,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                >
                  {SOURCE_LABELS[name] || name.toUpperCase()} {source.release || source.status}
                </span>
              ))}
            </span>
          </footer>
        </>
      )}
    </div>
  );
};

export default GeneInfoPage;
