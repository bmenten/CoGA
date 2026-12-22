import React from 'react';
import { Link } from 'react-router';
import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { ClinvarNewPathogenicItemOut, ClinvarNewPathogenicOut } from '../../lib/apiSchema.generated';
import { clinvarValueText } from '../../lib/clinvar';
import { analysisName, withAnalysisParam } from '../../lib/familyAnalyses';
import { formatUtcMinute } from '../../lib/format';
import { raw, routePath } from '../../lib/routePath';
import QueryFailure from '../../components/QueryFailure';

type SignedVersion = { family_id: string; analysis: string | null; version: number };

const FamilyCell: React.FC<{ item: SignedVersion }> = ({ item }) => (
  <td>
    {item.family_id}
    {item.analysis ? ` (${analysisName(item.analysis)})` : ''}
  </td>
);

const VersionLink: React.FC<{ item: SignedVersion }> = ({ item }) => (
  <Link to={routePath`/families/${item.family_id}/report?version=${item.version}`}>Version {item.version}</Link>
);

/** The family's small variants in `gene`, in the signed analysis, where the variant can be classified. */
const geneVariantsPath = (item: SignedVersion, gene: string, projectId: string): string =>
  routePath`/families/${item.family_id}/small-variants?${raw(
    withAnalysisParam(new URLSearchParams({ gene, project_id: projectId }), item.analysis).toString(),
  )}`;

const VariantTable: React.FC<{ title: string; projectId: string; items: ClinvarNewPathogenicItemOut[] }> = ({
  title,
  projectId,
  items,
}) => (
  <div className="data-table-shell">
    <table className="analysis-table" aria-label={title}>
      <thead>
        <tr>
          <th>Family</th>
          <th>Signed version</th>
          <th>Variant</th>
          <th>Gene</th>
          <th>Carried by</th>
          <th>ClinVar now</th>
          <th>(Likely) pathogenic since</th>
        </tr>
      </thead>
      <tbody>
        {items.map((item) => (
          <tr key={`${item.family_id}-${item.analysis ?? ''}-${item.variant_id}-${item.clinvar_coga.alt}`}>
            <FamilyCell item={item} />
            <td>
              <VersionLink item={item} />, {formatUtcMinute(item.signed_out_at)} · {item.report_code}
            </td>
            <td>
              {item.variant_id}
              {item.failed_filters.length ? <div>⚠ Filter: {item.failed_filters.join(', ')}</div> : null}
            </td>
            <td>
              {item.genes.map((gene) => (
                <div key={gene}>
                  <Link to={geneVariantsPath(item, gene, projectId)}>{gene}</Link>
                </div>
              ))}
            </td>
            <td>
              {item.carriers.map((carrier) => (
                <div key={carrier.sample_id}>
                  {carrier.sample_id} {carrier.genotype}
                </div>
              ))}
            </td>
            <td>{clinvarValueText(item.clinvar_coga)}</td>
            <td>
              {item.pathogenic_since} (signed with {item.clinvar_release_signed ?? 'no ClinVar release'})
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

/**
 * The variants of a project's signed analyses that ClinVar classifies (likely) pathogenic only
 * since their sign-out and nobody reviewed (the owner's decision of 2026-12-22). Those outside
 * the gene panels an analysis was signed with are only counted. Read only, as the page.
 */
const NewPathogenicVariants: React.FC<{ projectId: string }> = ({ projectId }) => {
  const list = useQuery<ClinvarNewPathogenicOut>({
    queryKey: ['clinvar-new-pathogenic', projectId],
    queryFn: async () =>
      (await api.get(apiPath`/projects/${projectId}/clinvar-new-pathogenic`)).data as ClinvarNewPathogenicOut,
  });
  if (list.isError) {
    return <QueryFailure what="the newly pathogenic variants" error={list.error} onRetry={() => void list.refetch()} />;
  }
  const carriers = list.data?.items.filter((item) => item.recessive_carrier) ?? [];
  const others = list.data?.items.filter((item) => !item.recessive_carrier) ?? [];
  return (
    <section className="surface-card space-y-3" aria-label="Newly pathogenic, not reviewed">
      <h3 className="report-subheading">Newly pathogenic, not reviewed</h3>
      <p className="report-paragraph">
        Variants an affected member carries (any member, where none is affected) that ClinVar classifies as
        pathogenic or likely pathogenic, with two stars or more, only since the analysis was signed, and that nobody
        reported or classified. Classifying a variant takes it off this list.
      </p>
      {!list.data ? (
        <p className="report-paragraph">Searching the project’s signed analyses…</p>
      ) : (
        <>
          {others.length ? (
            <VariantTable title="Newly pathogenic variants" projectId={projectId} items={others} />
          ) : (
            <p className="report-paragraph">
              {carriers.length
                ? 'None but the recessive carriers below.'
                : 'None in the signed analyses of this project, within the gene panels they were signed with.'}
            </p>
          )}
          {carriers.length ? (
            <>
              <h4 className="report-subheading">Carriers of one recessive variant ({carriers.length})</h4>
              <p className="report-paragraph">
                One heterozygous variant in a gene known for recessive disease only, without another variant of the gene
                on this list or reviewed in the analysis. A second variant nobody reviewed is not looked for.
              </p>
              <VariantTable title="Carriers of one recessive variant" projectId={projectId} items={carriers} />
            </>
          ) : null}
          {list.data.off_panel.length ? (
            <>
              <h4 className="report-subheading">Outside the signed gene panels</h4>
              <p className="report-paragraph">
                Such variants in genes outside the panels an analysis was signed with are only counted.
              </p>
              <div className="data-table-shell">
                <table className="analysis-table" aria-label="Outside the signed gene panels">
                  <thead>
                    <tr>
                      <th>Family</th>
                      <th>Signed version</th>
                      <th>Variants</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.data.off_panel.map((item) => (
                      <tr key={`${item.family_id}-${item.analysis ?? ''}`}>
                        <FamilyCell item={item} />
                        <td>
                          <VersionLink item={item} />
                        </td>
                        <td>{item.alleles}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : null}
        </>
      )}
    </section>
  );
};

export default NewPathogenicVariants;
