import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import { withAnalysisParam } from '../../lib/familyAnalyses';
import { REPORT_LIST_PAGE_SIZE } from './reportedListCompleteness';
import { REPORT_TAG_KEY } from './smallVariantTags';
import type { FamilySmallVariantPage, SmallVariantPage } from './smallVariantTypes';
import type { StructuralVariantPage } from './structuralVariantSearch';

/**
 * The small and the structural variants marked Report, for the live report: those of `analysis`,
 * or of the whole family (null).
 */
export const useReportedVariants = ({
  familyId,
  projectId,
  analysis,
  enabled,
}: {
  familyId: string;
  projectId: string | undefined;
  analysis: string | null;
  enabled: boolean;
}) => {
  const queryString = useMemo(() => {
    const params = new URLSearchParams();
    params.set('review_tag', REPORT_TAG_KEY);
    // Every reported variant, up to the API's page maximum; a list holding more says so
    // (reportedListNotice) instead of ending without a trace at the page size.
    params.set('page_size', String(REPORT_LIST_PAGE_SIZE));
    if (projectId) params.set('project_id', projectId);
    withAnalysisParam(params, analysis);
    return params.toString();
  }, [projectId, analysis]);

  const small = useQuery<SmallVariantPage>({
    queryKey: ['family', familyId, 'report-variants', queryString],
    enabled,
    // Read again each time the report opens: a cached list could predate a review saved on
    // another page, and the sign-out freezes the current one.
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/small-variants?${raw(queryString)}`);
      return res.data as FamilySmallVariantPage;
    },
  });
  const structural = useQuery<StructuralVariantPage>({
    queryKey: ['family', familyId, 'report-structural-variants', queryString],
    enabled,
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/structural-variants?${raw(queryString)}`);
      return res.data as StructuralVariantPage;
    },
  });

  return { small, structural };
};
