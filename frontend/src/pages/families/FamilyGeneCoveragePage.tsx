import React, { useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';
import { useQuery } from '@tanstack/react-query';

import FamilyLoadFailure from '../../components/FamilyLoadFailure';
import InfoIcon from '../../components/InfoIcon';
import PageState from '../../components/PageState';
import QueryFailure from '../../components/QueryFailure';
import SampleLabel from '../../components/SampleLabel';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type {
  FamilyGeneCoverageOut,
  GeneCoverageCellOut,
  GeneCoverageGeneOut,
  GeneCoverageSampleOut,
  GeneMethodOut,
} from '../../lib/apiSchema.generated';
import { ANALYSIS_PARAM } from '../../lib/familyAnalyses';
import { joinWithAnd } from '../../lib/format';
import { geneInfoHref } from '../../lib/geneInfo';
import { usePanels } from '../../lib/panels';
import { panelsRequestedToRead } from '../../lib/requestedPanels';
import { formatResolvedReferenceLabel, useFamilyReference } from '../../lib/reference';
import { familyQueryKey, useFamilyRecord } from '../../lib/useFamilyRecord';
import FamilyCaseHeader from './FamilyCaseHeader';
import { GENE_COVERAGE_LABELS, describeCoverageLimits, geneDepthWords } from './geneCoverage';
import { useVariantAnalysis } from './useVariantAnalysis';

// A whole panel holds thousands of genes: the first are drawn, the rest on request.
const GENE_ROWS_SHOWN = 300;

const STATUS_CHIP: Record<GeneCoverageCellOut['status'], string> = {
  assessed: 'table-chip table-chip--neutral',
  partly: 'table-chip table-chip--warning',
  not_assessed: 'table-chip table-chip--critical',
};

const METHOD_LABELS: Record<GeneMethodOut['method'], { reader: string; result: string }> = {
  paraphase: { reader: 'Paraphase', result: 'Paraphase' },
  repeats: { reader: 'the repeat caller', result: 'repeat' },
};

// In whom the other method gave an answer at the gene, and in whom not: "Also read by Paraphase in
// PROBAND. No Paraphase result for MOTHER." Every member's answer needs no names.
const methodWords = ({ method, read_in: readIn, no_result_in: noResultIn }: GeneMethodOut): string => {
  const { reader, result } = METHOD_LABELS[method];
  if (!noResultIn.length) return `Also read by ${reader}.`;
  return [
    ...(readIn.length ? [`Also read by ${reader} in ${joinWithAnd(readIn)}.`] : []),
    `No ${result} result for ${joinWithAnd(noResultIn)}.`,
  ].join(' ');
};

const CoverageTable: React.FC<{
  genes: GeneCoverageGeneOut[];
  samples: GeneCoverageSampleOut[];
  roleOf: (sampleId: string) => string | null | undefined;
  geneHref: (gene: string) => string | null;
}> = ({ genes, samples, roleOf, geneHref }) => {
  const [showAll, setShowAll] = useState(false);
  const shown = showAll ? genes : genes.slice(0, GENE_ROWS_SHOWN);
  return (
    <>
      <div className="data-table-shell data-table-shell--fit">
        <table className="analysis-table gene-coverage-table" aria-label="Genes and how deep each member was read">
          <thead>
            <tr>
              <th>Gene</th>
              {samples.map((sample) => (
                <th key={sample.sample_id}>
                  <SampleLabel sampleId={sample.sample_id} role={roleOf(sample.sample_id)} />
                </th>
              ))}
              <th>To note</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((gene) => {
              const href = geneHref(gene.gene);
              return (
                <tr key={gene.gene}>
                  <td>{href ? <Link to={href}>{gene.gene}</Link> : gene.gene}</td>
                  {gene.samples.map((cell) => (
                    <td key={cell.sample_id}>
                      <span className={STATUS_CHIP[cell.status]}>{GENE_COVERAGE_LABELS[cell.status]}</span>{' '}
                      <span className="table-subtle">{geneDepthWords(cell)}</span>
                    </td>
                  ))}
                  <td>
                    {gene.pathogenic_in.length ? (
                      <p>
                        <strong>{joinWithAnd(gene.pathogenic_in)}</strong> carr
                        {gene.pathogenic_in.length === 1 ? 'ies' : 'y'} a (likely) pathogenic variant
                      </p>
                    ) : null}
                    {gene.other_methods.map((other) => (
                      <p key={other.method} className="table-subtle">
                        {methodWords(other)}
                      </p>
                    ))}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {genes.length > shown.length ? (
        <button type="button" className="button-secondary" onClick={() => setShowAll(true)}>
          Show all {genes.length.toLocaleString()} genes
        </button>
      ) : null}
    </>
  );
};

/**
 * Which genes of a panel each member was read deep enough in (REQ-QC-008): the genes someone was
 * not fully assessed in, first those in which a member carries a (likely) pathogenic variant.
 * It reads the panels the analysis applied, or the one the page's URL names (`panel_id`).
 */
const FamilyGeneCoveragePage: React.FC = () => {
  const { familyId = '' } = useParams<{ familyId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const panelId = searchParams.get('panel_id') || undefined;
  const analysis = useVariantAnalysis(familyId);
  const [includeAssessed, setIncludeAssessed] = useState(false);
  const [filter, setFilter] = useState('');

  const {
    data: family,
    isLoading: familyLoading,
    isError: familyFailed,
    error: familyError,
    refetch: refetchFamily,
  } = useFamilyRecord(familyId);
  const {
    assemblyName,
    assemblyValidated,
    projectId,
    isLoading: referenceLoading,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(family?.projects, searchParams.get('project_id') || undefined);
  const { data: panels = [], isError: panelsFailed, error: panelsError, refetch: refetchPanels } = usePanels();

  const params: Record<string, string> = {
    ...(projectId ? { project_id: projectId } : {}),
    ...(analysis ? { [ANALYSIS_PARAM]: analysis } : {}),
    ...(panelId ? { panel_id: panelId } : {}),
    ...(includeAssessed ? { include_assessed: 'true' } : {}),
  };
  const {
    data: coverage,
    isLoading: coverageLoading,
    isError: coverageFailed,
    error: coverageError,
    refetch: refetchCoverage,
  } = useQuery<FamilyGeneCoverageOut>({
    queryKey: familyQueryKey(familyId, 'gene-coverage', params),
    enabled: Boolean(family) && !referenceLoading,
    queryFn: async () =>
      (await api.get<FamilyGeneCoverageOut>(apiPath`/families/${familyId}/gene-coverage`, { params })).data,
  });

  if (familyLoading || (family?.projects?.length && referenceLoading)) {
    return <PageState loading kicker="Gene coverage" title="Loading gene coverage" message="Reading the family." />;
  }
  if (familyFailed || !family) {
    return (
      <FamilyLoadFailure
        kicker="Gene coverage"
        what="Family"
        error={familyError}
        notFoundMessage="This family could not be found."
        onRetry={() => void refetchFamily()}
      />
    );
  }

  const roleOf = (sampleId: string) => family.members?.find((member) => member.sample_id === sampleId)?.role;
  const requestedPanels = panelsRequestedToRead(family, 'small_variants', searchParams.toString());
  const isRequested = (id: string) => requestedPanels.some((panel) => panel.panel_id === id);
  const term = filter.trim().toUpperCase();
  const genes = (coverage?.genes ?? []).filter((gene) => gene.gene.toUpperCase().includes(term));
  const choosePanel = (id: string) =>
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      if (id) next.set('panel_id', id);
      else next.delete('panel_id');
      return next;
    });

  return (
    <div className="page-shell space-y-6">
      <FamilyCaseHeader
        kicker="Gene coverage"
        familyId={family.family_id}
        family={family}
        projectId={projectId}
        assemblyLabel={formatResolvedReferenceLabel({ assemblyName, isError: referenceFailed }, 'Not linked')}
        assemblyScope={{
          name: assemblyName,
          validated: assemblyValidated,
          unavailable: referenceFailed,
          onRetry: retryReference,
        }}
        current="gene-coverage"
      />
      <section className="surface-card space-y-4" aria-labelledby="gene-coverage-title">
        <div className="paraphase-section-head">
          <h2 id="gene-coverage-title" className="section-title">
            Genes not fully assessed
          </h2>
          <InfoIcon
            name="How a gene is read"
            text="The mean depth of each region the pipeline measured over the gene's exons, untranslated parts included. A drop within a region does not show, and a man's one X is not corrected for. A gene with no measured region is not assessed."
          />
        </div>
        <div className="analysis-toolbar">
          <label className="analysis-filter-field">
            <span>Genes of</span>
            <select value={panelId ?? ''} onChange={(event) => choosePanel(event.target.value)}>
              {requestedPanels.length ? (
                <optgroup label="Requested panels">
                  {requestedPanels.map((panel) => (
                    <option key={panel.panel_id} value={panel.panel_id}>
                      {panel.name}
                    </option>
                  ))}
                </optgroup>
              ) : null}
              <option value="">Every panel this analysis applied</option>
              {panels.filter((panel) => !isRequested(panel.id)).map((panel) => (
                <option key={panel.id} value={panel.id}>
                  {panel.name}
                </option>
              ))}
            </select>
          </label>
          <label className="analysis-filter-field">
            <span>Find a gene</span>
            <input
              type="search"
              value={filter}
              placeholder="Gene symbol"
              onChange={(event) => setFilter(event.target.value)}
            />
          </label>
          <label className="analysis-filter-toggle">
            <input
              type="checkbox"
              checked={includeAssessed}
              onChange={(event) => setIncludeAssessed(event.target.checked)}
            />
            <span>Fully assessed genes too</span>
          </label>
        </div>
        {panelsFailed ? (
          <QueryFailure what="the gene panel list" error={panelsError} onRetry={() => void refetchPanels()} />
        ) : null}
        {coverageLoading ? (
          <p className="table-subtle" role="status">
            <span className="viz-loading-spinner" aria-hidden="true" /> Reading the depth of each gene…
          </p>
        ) : null}
        {coverageFailed ? (
          <QueryFailure what="the gene coverage" error={coverageError} onRetry={() => void refetchCoverage()} />
        ) : null}
        {coverage ? (
          <>
            <p className="section-copy">
              {coverage.panels.length ? `The genes of ${joinWithAnd(coverage.panels)}. ` : ''}
              {describeCoverageLimits(coverage.limits)}
            </p>
            {coverage.missing_panels.length ? (
              <p className="section-copy" role="note">
                CoGA no longer holds the genes of {joinWithAnd(coverage.missing_panels)}: they are not read here.
              </p>
            ) : null}
            {coverage.without_depth.length ? (
              <p className="section-copy" role="note">
                No depth per gene was delivered for {joinWithAnd(coverage.without_depth)}.
              </p>
            ) : null}
            {!coverage.gene_count ? (
              <p className="table-empty">This analysis applied no gene panel yet: choose one above.</p>
            ) : coverage.samples.length ? (
              <>
                <ul className="report-signed-list">
                  {coverage.samples.map((sample) => (
                    <li key={sample.sample_id}>
                      <strong>{sample.sample_id}</strong>: of {coverage.gene_count.toLocaleString()} genes,{' '}
                      {sample.assessed.toLocaleString()} assessed, {sample.partly.toLocaleString()} partly,{' '}
                      {sample.not_assessed.toLocaleString()} not assessed. Read from {sample.file}, in regions of about{' '}
                      {sample.region_length.toLocaleString()} bases.
                    </li>
                  ))}
                </ul>
                {genes.length ? (
                  <CoverageTable
                    // A new list opens on its first rows.
                    key={`${panelId}:${term}`}
                    genes={genes}
                    samples={coverage.samples}
                    roleOf={roleOf}
                    geneHref={(gene) => geneInfoHref(gene, family.family_id, projectId)}
                  />
                ) : (
                  <p className="table-empty">
                    {coverage.genes.length ? 'No gene matches the search.' : 'Every gene was fully assessed in every member.'}
                  </p>
                )}
              </>
            ) : null}
          </>
        ) : null}
      </section>
    </div>
  );
};

export default FamilyGeneCoveragePage;
