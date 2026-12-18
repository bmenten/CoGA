import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from './api';
import type { ApiFamilyIndication, ApiFamilyMember } from './apiTypes';
import type { PgtAnalysisOut } from './apiSchema.generated';
import type { HaplotypePhaseCorrection } from './haplotypePhaseCorrections';
import { apiPath } from './apiPath';

/**
 * The family's PGT analysis as the backend makes it (`GET /families/{id}/pgt-analysis`,
 * backend/app/services/pgt_analysis.py): each embryo's call at each indication and its calls
 * read together, the calls a sign-out of the family freezes into its signed record. DERIVED FROM
 * THE ANALYSIS, not entered by an analyst. Asked for only in a family with embryos.
 */
export const useEmbryoSegregation = ({
  familyId,
  indications,
  members,
  phaseCorrections,
}: {
  familyId: string;
  /** The family's indications, with their ROIs, models and statuses: the calls change with them,
   * so the query does too. */
  indications: readonly ApiFamilyIndication[];
  members: ApiFamilyMember[];
  /** The parents' phase corrections the family records; a new import changes them. */
  phaseCorrections?: HaplotypePhaseCorrection[];
}): {
  analysis: PgtAnalysisOut | null;
  isLoading: boolean;
  /** The calls could not be loaded: no call is shown, and the recombination and uninformative
   * warnings are unknown, not absent. */
  isError: boolean;
  retry: () => void;
} => {
  const hasEmbryos = members.some((m) => String(m.role || '').toLowerCase() === 'embryo');
  // What the calls are made from on the family's side: the indications, the members' roles
  // and sexes, and the parents' phase corrections. A change to any of them asks for the calls
  // again.
  const inputs = useMemo(
    () =>
      JSON.stringify([
        indications,
        members.map((m) => [m.sample_id, m.role, m.sex]),
        phaseCorrections ?? [],
      ]),
    [indications, members, phaseCorrections],
  );

  const { data, isLoading, isError, refetch } = useQuery<PgtAnalysisOut>({
    queryKey: ['pgt-analysis', familyId, inputs],
    enabled: !!familyId && hasEmbryos,
    staleTime: Infinity,
    queryFn: async () => (await api.get(apiPath`/families/${familyId}/pgt-analysis`)).data as PgtAnalysisOut,
  });

  return {
    analysis: data ?? null,
    isLoading: isLoading && hasEmbryos,
    isError: isError && hasEmbryos,
    retry: () => {
      void refetch();
    },
  };
};
