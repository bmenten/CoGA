import { useQuery } from '@tanstack/react-query';

import api from './api';
import { apiPath } from './apiPath';
import type { ApiFamilyRecord } from './apiTypes';

/**
 * The key of everything read for one family. A write or a re-import that invalidates
 * `['family', familyId]` clears the record and every query kept under it, the tracks included.
 */
export const familyQueryKey = (familyId: string | undefined, ...rest: readonly unknown[]) =>
  ['family', familyId, ...rest] as const;

/** The key of a family's track query: a re-import of the family clears it with the record. */
export const familyTrackKey = (familyId: string | undefined, track: string, ...rest: readonly unknown[]) =>
  familyQueryKey(familyId, 'track', track, ...rest);

interface UseFamilyRecordOptions {
  /** False reads the cache only (the record is not requested). A missing id never requests. */
  enabled?: boolean;
}

/**
 * The family's record (`GET /families/{id}`): the one query every family page shares, so a page
 * that opens after another finds it cached. A record outside the caller's projects answers 404
 * like an unknown one, and the query fails with it.
 */
export const useFamilyRecord = (familyId: string | undefined, { enabled = true }: UseFamilyRecordOptions = {}) =>
  useQuery<ApiFamilyRecord>({
    queryKey: familyQueryKey(familyId),
    enabled: enabled && Boolean(familyId),
    queryFn: async () => (await api.get<ApiFamilyRecord>(apiPath`/families/${familyId ?? ''}`)).data,
  });
