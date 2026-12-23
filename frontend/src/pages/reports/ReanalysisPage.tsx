import React from 'react';
import { useSearchParams } from 'react-router';
import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { ClinvarCogaOut, ClinvarReanalysisOut } from '../../lib/apiSchema.generated';
import { clinvarReleaseLabel, clinvarValueText } from '../../lib/clinvar';
import { useProjectSummaries } from '../../lib/reference';
import QueryFailure from '../../components/QueryFailure';
import NewGeneCandidates from './NewGeneCandidates';
import NewPathogenicVariants from './NewPathogenicVariants';
import { FamilyCell, SignedVersionCell } from './signedAnalysisCells';

/** Each ALT's ClinVar value, with the release it is of: "Likely pathogenic ★☆☆☆ (2026-11-22)". */
const describeValues = (values: ClinvarCogaOut[]): string =>
  values.length
    ? values
        .map(
          (value) =>
            `${values.length > 1 ? `${value.alt}: ` : ''}${clinvarValueText(value)}${value.release ? ` (${value.release})` : ''}`,
        )
        .join('; ')
    : 'none';

/**
 * What has changed for a project's signed analyses since their sign-out: the reported and
 * classified small variants CoGA's current ClinVar release classifies otherwise than the signed
 * version saw (the ClinVar design's phase 3, the owner's decision B10), the variants nobody
 * reviewed that ClinVar classifies pathogenic since (NewPathogenicVariants), and those in genes
 * linked to a disease since (NewGeneCandidates). Read only: a signed version never changes, and a
 * re-analysis is a new one; who follows the lists up, and how, is the laboratory's procedure. No
 * mail goes out.
 */
const ReanalysisPage: React.FC = () => {
  const [search, setSearch] = useSearchParams();
  const projects = useProjectSummaries();
  const choices = projects.data ?? [];
  const projectId = search.get('project') ?? (choices.length === 1 ? choices[0].id : '');

  const list = useQuery<ClinvarReanalysisOut>({
    queryKey: ['clinvar-reanalysis', projectId],
    enabled: Boolean(projectId),
    queryFn: async () => (await api.get(apiPath`/projects/${projectId}/clinvar-reanalysis`)).data as ClinvarReanalysisOut,
  });
  const releases = Object.entries(list.data?.releases ?? {});
  const items = list.data?.items ?? [];

  return (
    <div className="page-shell space-y-5">
      <section className="surface-card page-top-card">
        <div className="page-header">
          <div className="space-y-1">
            <p className="page-kicker">Signed records</p>
            <h2 className="catalog-card-title">Re-analysis signals since sign-out</h2>
            <p className="catalog-card-copy">
              What has changed for the signed analyses of a project: a reported or classified small variant that
              CoGA’s current ClinVar release classifies otherwise, a variant nobody reviewed that became pathogenic in
              ClinVar, and one in a gene linked to a disease since. CoGA changes nothing of a signed analysis; follow
              the lists up as the laboratory’s procedure says.
            </p>
          </div>
        </div>
        <label className="field-label">
          <span>Project</span>
          <select
            value={projectId}
            onChange={(event) => setSearch(event.target.value ? { project: event.target.value } : {})}
          >
            <option value="">Choose a project</option>
            {choices.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </select>
        </label>
        {projects.isError ? <QueryFailure what="your projects" error={projects.error} onRetry={() => void projects.refetch()} /> : null}
      </section>

      {list.isError ? <QueryFailure what="the ClinVar reclassifications" error={list.error} onRetry={() => void list.refetch()} /> : null}
      {list.isLoading && projectId ? (
        <section className="surface-card">
          <p className="report-paragraph">Reading the project’s signed analyses…</p>
        </section>
      ) : null}
      {list.data ? (
        <section className="surface-card space-y-3" aria-label="ClinVar reclassifications">
          <h3 className="report-subheading">ClinVar reclassifications</h3>
          <p className="report-paragraph">
            {releases.length
              ? `Read against ${releases
                  .map(([assembly, release]) => (release ? `${clinvarReleaseLabel(release)} for ${assembly}` : `no ClinVar release for ${assembly}`))
                  .join(', ')}.`
              : 'The project has no signed analysis with a classified small variant.'}{' '}
            A new review status or other stars of the same classification is not listed.
          </p>
          {items.length ? (
            <div className="data-table-shell">
              <table className="analysis-table">
                <thead>
                  <tr>
                    <th>Family</th>
                    <th>Signed version</th>
                    <th>Variant</th>
                    <th>In the record</th>
                    <th>Class</th>
                    <th>ClinVar as signed</th>
                    <th>ClinVar now</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => (
                    <tr key={`${item.family_id}-${item.analysis ?? ''}-${item.variant_id}`}>
                      <FamilyCell item={item} />
                      <SignedVersionCell item={item} />
                      <td>{item.variant_id}</td>
                      <td>{item.reported ? 'Reported' : 'Classified, not reported'}</td>
                      <td>{item.classification ?? 'none'}</td>
                      <td>{describeValues(item.clinvar_coga_frozen)}</td>
                      <td>{describeValues(item.clinvar_coga_now)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : releases.length ? (
            <p className="report-paragraph">
              No signed analysis of this project has a variant that the current release classifies otherwise.
            </p>
          ) : null}
        </section>
      ) : null}
      {projectId ? (
        <>
          <NewPathogenicVariants projectId={projectId} />
          <NewGeneCandidates projectId={projectId} />
        </>
      ) : null}
    </div>
  );
};

export default ReanalysisPage;
