import React from 'react';
import { useParams, useSearchParams } from 'react-router';
import { useQuery } from '@tanstack/react-query';

import FamilyLoadFailure from '../../components/FamilyLoadFailure';
import PageState from '../../components/PageState';
import QueryFailure from '../../components/QueryFailure';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { CoupleScreenOut } from '../../lib/apiSchema.generated';
import { ANALYSIS_PARAM } from '../../lib/familyAnalyses';
import { formatResolvedReferenceLabel, useFamilyReference } from '../../lib/reference';
import { familyQueryKey, useFamilyRecord } from '../../lib/useFamilyRecord';
import CoupleScreen from './CoupleScreen';
import FamilyCaseHeader from './FamilyCaseHeader';
import { CARRIER_SCREENING_ANALYSIS_TYPE, isCarrierScreening } from './carrierCouple';

/**
 * The couple's carrier screen over the small variants, SVs, Paraphase results and repeats together
 * (REQ-CARR-005): a fixed screen without filters. The server reads and judges it; each finding opens
 * the page it is reviewed on.
 */
const FamilyCouplePage: React.FC = () => {
  const { familyId = '' } = useParams<{ familyId: string }>();
  const [searchParams] = useSearchParams();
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

  // The carrier screening's own data, whatever analysis the family's other pages read.
  const analysis = isCarrierScreening(family?.metadata) ? CARRIER_SCREENING_ANALYSIS_TYPE : null;
  const params = {
    ...(projectId ? { project_id: projectId } : {}),
    ...(analysis ? { [ANALYSIS_PARAM]: analysis } : {}),
  };
  const {
    data: screen,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery<CoupleScreenOut>({
    queryKey: familyQueryKey(familyId, 'couple-screen', params),
    enabled: Boolean(family) && !referenceLoading,
    // Read again at every visit: a review made on a finding's own page changes what is at risk here.
    gcTime: 0,
    queryFn: async () => (await api.get<CoupleScreenOut>(apiPath`/families/${familyId}/couple-screen`, { params })).data,
  });

  if (familyLoading || (family?.projects?.length && referenceLoading)) {
    return <PageState loading kicker="Carrier couple" title="Loading the couple" message="Reading the family." />;
  }
  if (familyFailed || !family) {
    return (
      <FamilyLoadFailure
        kicker="Carrier couple"
        what="Family"
        error={familyError}
        notFoundMessage="This family could not be found."
        onRetry={() => void refetchFamily()}
      />
    );
  }

  return (
    <div className="page-shell space-y-6">
      <FamilyCaseHeader
        kicker="Carrier couple"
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
        current="carrier-couple"
      />
      <section className="surface-card space-y-4" aria-labelledby="carrier-couple-title">
        <h2 id="carrier-couple-title" className="section-title">
          What the partners carry together
        </h2>
        {isLoading ? (
          <p className="table-subtle" role="status">
            <span className="viz-loading-spinner" aria-hidden="true" /> Reading every data type of both partners…
          </p>
        ) : null}
        {isError ? <QueryFailure what="the carrier couple" error={error} onRetry={() => void refetch()} /> : null}
        {screen ? (
          <CoupleScreen screen={screen} links={{ familyId: family.family_id, projectId, analysis }} />
        ) : null}
      </section>
    </div>
  );
};

export default FamilyCouplePage;
