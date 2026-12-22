import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import { saveBlob } from '../../lib/saveBlob';
import type {
  ReportSignoutCheckOut,
  ReportSignoutDetail,
  ReportSignoutListOut,
  ReportSignoutSummary,
} from '../../lib/apiSchema.generated';

/** A failed request in words a reviewer reads: the server's detail, else what failed and why. */
export const apiErrorMessage = (error: unknown, fallback: string): string => {
  const response = (error as { response?: { status?: number; data?: { detail?: unknown } } })
    .response;
  const detail = response?.data?.detail;
  // A refusal of the sign-out's gates holds its sentence beside what it lists.
  const sentence =
    detail && typeof detail === 'object' && 'message' in detail ? detail.message : detail;
  if (typeof sentence === 'string' && sentence.trim()) return sentence;
  if (response?.status) return `${fallback} (the server returned ${response.status}).`;
  return `${fallback} (the server could not be reached).`;
};

/** The family's signed versions, newest first. The live and the signed report share it. */
export const useReportSignouts = (familyId: string | undefined) =>
  useQuery<ReportSignoutListOut>({
    queryKey: ['family', familyId, 'report-signouts'],
    enabled: Boolean(familyId),
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/report/sign-outs`)).data as ReportSignoutListOut,
  });

/** One signed version with its frozen record. */
export const useSignedVersion = (familyId: string, version: number) =>
  useQuery<ReportSignoutDetail>({
    queryKey: ['family', familyId, 'report-signout', version],
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/report/sign-outs/${version}`)).data as ReportSignoutDetail,
  });

/**
 * The latest signed version of one analysis (`analysisType`; null for a family that holds none):
 * each analysis of a family is signed out on its own, in the family's one series of versions, and
 * the sign-out check compares that analysis's latest. A page that signs out a family of one
 * analysis names it (`soleAnalysis`), so it never reads another analysis's record as its own.
 * Null for an analysis never signed out. For a signed record (`analysisType` the one it names):
 * the version that supersedes it, or itself.
 */
export const latestSignoutOf = (
  list: ReportSignoutListOut | undefined,
  analysisType: string | null,
): ReportSignoutSummary | null =>
  (list?.latest_per_analysis ?? []).find((entry) => entry.analysis_type === analysisType) ?? null;

/** The query string that names the analysis a request is of; none for the whole family. */
export const analysisTypeQuery = (analysisType: string | null) =>
  raw(analysisType === null ? '' : `?${new URLSearchParams({ analysis_type: analysisType })}`);

/**
 * Whether the report of one analysis (`analysisType`; null for a family of one analysis or
 * none) as it would be signed now still matches that analysis's latest signed version
 * (`version`). Asked again each time a report opens: a cached answer could predate a change.
 */
export const reportSignoutCheckQuery = (
  familyId: string | undefined,
  version: number | null,
  analysisType: string | null = null,
) => ({
  queryKey: ['family', familyId, 'report-signout-check', version, analysisType],
  enabled: Boolean(familyId && version !== null),
  staleTime: 0,
  refetchOnMount: 'always' as const,
  queryFn: async () =>
    (await api.get(apiPath`/families/${familyId}/report/sign-out-check${analysisTypeQuery(analysisType)}`))
      .data as ReportSignoutCheckOut,
});

/** The check of `reportSignoutCheckQuery`, for one analysis. */
export const useReportSignoutCheck = (
  familyId: string | undefined,
  version: number | null,
  analysisType: string | null = null,
) => useQuery<ReportSignoutCheckOut>(reportSignoutCheckQuery(familyId, version, analysisType));

/** Saves a signed version's record, exactly as the server serves it, as a JSON file. */
export const useSignedVersionDownload = (familyId: string) => {
  const [error, setError] = useState<{ version: number; message: string } | null>(null);
  const download = async (version: number) => {
    setError(null);
    try {
      const res = await api.get(apiPath`/families/${familyId}/report/sign-outs/${version}`);
      const blob = new Blob([JSON.stringify(res.data, null, 2)], { type: 'application/json' });
      saveBlob(blob, `${familyId}-signed-report-v${version}.json`);
    } catch (caught) {
      setError({
        version,
        message: apiErrorMessage(caught, 'The signed version could not be downloaded'),
      });
    }
  };
  return { download, error };
};
