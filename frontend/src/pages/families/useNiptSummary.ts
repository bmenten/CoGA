import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { ApiNiptSummary } from '../../lib/apiTypes';

/**
 * The summary of a pregnancy's monogenic NIPT (`GET /nipt/summary`), which runs its analysis.
 * The NIPT page, its report and its coverage page read it under one key, so a page opened from
 * another reads the summary that one loaded.
 *
 * `analysis` is the pregnancy's NIPT the page reads (`pregnancyAnalysisOf`); `analysisParams`
 * names it in the request of a family that holds several.
 */
export const useNiptSummary = (
  familyId: string | undefined,
  analysis: string | null,
  analysisParams: Record<string, string>,
  enabled: boolean,
) =>
  useQuery<ApiNiptSummary>({
    queryKey: ['family', familyId, 'nipt', 'summary', analysis],
    enabled,
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/nipt/summary`, { params: analysisParams });
      return res.data as ApiNiptSummary;
    },
  });
