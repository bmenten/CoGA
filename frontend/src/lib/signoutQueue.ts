import { useQuery } from '@tanstack/react-query';

import api from './api';
import { apiPath } from './apiPath';
import type { SignoutQueueOut } from './apiSchema.generated';

export const SIGNOUT_QUEUE_KEY = ['sign-out-queue'];

/** The analyses handed over for sign-out in the user's projects, the longest waiting first. */
export const useSignoutQueue = () =>
  useQuery<SignoutQueueOut>({
    queryKey: SIGNOUT_QUEUE_KEY,
    // Read again each time a page shows it: a colleague submits and signs out too.
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () => (await api.get(apiPath`/sign-out-queue`)).data as SignoutQueueOut,
  });
