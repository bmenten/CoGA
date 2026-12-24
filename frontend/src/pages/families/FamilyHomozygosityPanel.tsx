import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { useLocation } from 'react-router';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { FamilyHomozygosityOut } from '../../lib/apiSchema.generated';
import { callsetLabel } from '../../lib/callsets';
import { getErrorMessage } from '../../lib/errorMessage';
import { ANALYSIS_PARAM, wholeGenomeAnalyses, wholeGenomeAnalysisOf } from '../../lib/familyAnalyses';
import { raw, routePath } from '../../lib/routePath';
import AnalysisSelect, { useAnalysisNavigation } from './AnalysisSelect';
import HomozygosityReading from './HomozygosityReading';

/**
 * The long homozygous stretches of a family's members and the regions where a child shows one
 * parent's alleles alone: a section of its Sample QC that points to related parents and to
 * uniparental disomy, and concludes neither. No check of the QC reads it; a possible uniparental
 * disomy asks a reason at sign-out. Of a family that holds several analyses it is one whole-genome
 * analysis's, as its sign-out freezes it; without one, that of the analysis whose QC is shown.
 */
const FamilyHomozygosityPanel: React.FC<{
  familyId: string;
  projectId?: string;
  metadata: unknown;
  qcAnalysis: string | null;
}> = ({ familyId, projectId, metadata, qcAnalysis }) => {
  const { search } = useLocation();
  const selectAnalysis = useAnalysisNavigation();
  const analysis = wholeGenomeAnalysisOf(metadata, search) ?? qcAnalysis;
  const { data, isError, error, refetch } = useQuery({
    queryKey: ['family', familyId, 'homozygosity', analysis],
    queryFn: async () =>
      (
        await api.get<FamilyHomozygosityOut>(apiPath`/families/${familyId}/qc/homozygosity`, {
          params: analysis ? { [ANALYSIS_PARAM]: analysis } : undefined,
        })
      ).data,
  });
  const project = projectId ? `&project_id=${encodeURIComponent(projectId)}` : '';
  return (
    <section id="homozygosity" className="surface-card space-y-3">
      <h2 className="section-title">Homozygous stretches and parental origin</h2>
      <AnalysisSelect analyses={wholeGenomeAnalyses(metadata)} analysis={analysis} onChange={selectAnalysis} />
      {isError ? (
        <div role="alert" className="status-note status-note--error">
          {getErrorMessage(error, 'Could not read the homozygous stretches and the parental origin.')}{' '}
          <button type="button" className="button-secondary" onClick={() => void refetch()}>
            Retry
          </button>
        </div>
      ) : !data ? (
        <p className="table-subtle">Reading the genotypes of the whole genome…</p>
      ) : (
        <>
          {data.callset ? (
            <p className="table-subtle">
              Read from the {callsetLabel(data.callset)} SNVs of chromosomes 1 to 22. It points to related parents and
              to uniparental disomy, and proves neither: no check above judges it.
            </p>
          ) : null}
          <HomozygosityReading
            reading={data}
            regionPath={({ chromosome, start, end }) =>
              routePath`/families/${familyId}/chromosome/${chromosome}?start=${start}&end=${end}${raw(project)}`
            }
          />
        </>
      )}
    </section>
  );
};

export default FamilyHomozygosityPanel;
