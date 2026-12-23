import { useMemo } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import type { ApiClinicalAudit } from '../../lib/apiTypes';
import { clinicalAuditTrail } from './clinicalAuditTrail';

/**
 * The family's immutable clinical audit trail (who classified, tagged or annotated what, when),
 * read a page at a time, most recent first. The report says when it shows only the most recent
 * events, on screen and in print, and reads the older ones on request.
 */
export const useClinicalAuditTrail = (familyId: string, enabled: boolean) => {
  const query = useInfiniteQuery({
    queryKey: ['family', familyId, 'clinical-audit'],
    enabled,
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }) =>
      (
        await api.get(
          apiPath`/families/${familyId}/clinical-audit${raw(
            pageParam ? `?${new URLSearchParams({ before: pageParam })}` : '',
          )}`,
        )
      ).data as ApiClinicalAudit,
    // The next page holds the events recorded before the last one shown.
    getNextPageParam: (lastPage) => {
      const events = lastPage?.events ?? [];
      return lastPage?.has_more && events.length ? events[events.length - 1].id : undefined;
    },
  });
  const pages = query.data?.pages;
  const trail = useMemo(() => clinicalAuditTrail(pages), [pages]);
  return {
    trail,
    // The trail could not be read. An older page that could not be read leaves the events
    // already shown in place, and says so where they are.
    failed: query.isError && !query.isFetchNextPageError,
    query,
  };
};
