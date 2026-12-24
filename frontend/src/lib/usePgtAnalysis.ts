import { useQuery, useQueryClient } from '@tanstack/react-query';
import api from './api';
import { apiPath } from './apiPath';
import type { ServedPgtAnalysisOut } from './apiSchema.generated';
import type { ApiFamilyRecord } from './apiTypes';
import { phaseCorrectionsFromMetadata } from './haplotypePhaseCorrections';
import { pollInterval } from './polling';
import { familyQueryKey } from './useFamilyRecord';

/** What of the family's record its PGT analysis is made from. */
export type PgtFamily = Pick<ApiFamilyRecord, 'family_id' | 'indications' | 'members' | 'relationships' | 'metadata'>;

/** The key of the family's PGT analysis, whatever it was made from: a save clears it by this key. */
export const pgtAnalysisKey = (familyId: string | undefined) => familyQueryKey(familyId, 'pgt-analysis');

/** How often the analysis is asked for again while a relative of the family is not read yet. */
export const RELATIVES_UNREAD_POLL_MS = 15_000;

/**
 * The family's PGT analysis as the backend makes it (`GET /families/{id}/pgt-analysis`,
 * backend/app/services/pgt_analysis.py): at each indication the disease haplotypes at its region of
 * interest, each embryo's call and each other member's state, and the embryos' calls read together:
 * the calls a sign-out of the family freezes into its signed record. DERIVED FROM THE ANALYSIS, not
 * entered by an analyst. The one query of the family page's embryo results and of the haplotype
 * tracks, so the two show the same answer. An answer that a save cleared is not shown again: not while
 * it is asked for anew, nor where that fails. It is asked for again when a page opens, as a colleague may have
 * concluded on an embryo since. One made before a relative of unknown degree was read (`relatives_unread`) is
 * asked for again until it is. `replace` puts the answer to a saved conclusion in its place.
 */
export const usePgtAnalysis = (family: PgtFamily | undefined, enabled = true) => {
  const queryClient = useQueryClient();
  // What the calls are made from on the family's side: the indications with their statuses, the
  // members' roles and sexes, the pedigree, the package imports and the parents' phase corrections. A
  // change to any of them asks for the calls again.
  const queryKey = [
    ...pgtAnalysisKey(family?.family_id),
    family?.indications,
    family?.members.map(({ sample_id, role, sex }) => [sample_id, role, sex]),
    family?.relationships,
    family?.metadata?.package_imports,
    phaseCorrectionsFromMetadata(family?.metadata),
  ];
  const { data, isStale, isFetching, isError, refetch } = useQuery<ServedPgtAnalysisOut>({
    queryKey,
    enabled: enabled && Boolean(family?.family_id),
    // Stale once cleared, and never by its age.
    staleTime: Infinity,
    refetchOnMount: 'always',
    refetchInterval: ({ state }) => pollInterval(state.data?.relatives_unread === true, RELATIVES_UNREAD_POLL_MS, false),
    queryFn: async () =>
      (await api.get<ServedPgtAnalysisOut>(apiPath`/families/${family?.family_id ?? ''}/pgt-analysis`)).data,
  });
  const replace = async (saved: ServedPgtAnalysisOut) => {
    // An answer still on its way was made before the save.
    await queryClient.cancelQueries({ queryKey: pgtAnalysisKey(family?.family_id) });
    // An answer kept from another state of the family lacks the conclusion.
    void queryClient.invalidateQueries({ queryKey: pgtAnalysisKey(family?.family_id), refetchType: 'none' });
    queryClient.setQueryData(queryKey, saved);
  };
  const analysis = isStale ? undefined : data;
  return { analysis, isLoading: isFetching && !analysis, isError, refetch, replace };
};
