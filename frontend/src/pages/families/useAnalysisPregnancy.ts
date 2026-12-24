import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import type { PregnancyOut } from '../../lib/apiSchema.generated';
import { analysisQuery, pregnancyOf } from '../../lib/familyAnalyses';
import { familyQueryKey } from '../../lib/useFamilyRecord';

export const analysisPregnancyKey = (familyId: string | undefined, analysis: string | null) =>
  familyQueryKey(familyId, 'pregnancy', analysis);

/**
 * What is stated of the pregnancy of the NIPT `analysis` (its key), and whether it lies within the
 * population the test is validated for. Not requested for an analysis of no pregnancy.
 */
export const useAnalysisPregnancy = (familyId: string | undefined, analysis: string | null) =>
  useQuery<PregnancyOut>({
    queryKey: analysisPregnancyKey(familyId, analysis),
    enabled: Boolean(familyId) && pregnancyOf(analysis) !== null,
    // Read again each time a page opens: cached facts could predate an import or a colleague's
    // correction, and the sign-out freezes the current ones.
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () =>
      (await api.get<PregnancyOut>(apiPath`/families/${familyId ?? ''}/pregnancy${raw(analysisQuery(analysis))}`)).data,
  });
