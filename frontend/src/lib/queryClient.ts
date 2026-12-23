import { QueryClient } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { hasUnsavedWork } from './unsavedWork';

export const APP_QUERY_STALE_TIME_MS = 30_000;
export const APP_QUERY_GC_TIME_MS = 10 * 60 * 1000;

/**
 * The one retry rule of the app. A 4xx answer is the server's final word on the request, and
 * so is a long ClickHouse timeout repeated three times over: only a request that got no answer
 * (a network error) or a 5xx is sent once more. A query that sets `retry` itself keeps its own.
 */
export const shouldRetryQuery = (failureCount: number, error: unknown): boolean => {
  if (failureCount >= 1) return false;
  // An error the page threw itself (a location that cannot be read) is no transport failure.
  if (!isAxiosError(error)) return false;
  const status = error.response?.status;
  return status === undefined || status >= 500;
};

export const createAppQueryClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: APP_QUERY_STALE_TIME_MS,
        gcTime: APP_QUERY_GC_TIME_MS,
        refetchOnWindowFocus: false,
        // A laptop that wakes is online before its network answers: a failed read would replace
        // the page, and the dialog open on it.
        refetchOnReconnect: () => !hasUnsavedWork(),
        retry: shouldRetryQuery,
      },
      mutations: {
        gcTime: APP_QUERY_GC_TIME_MS,
      },
    },
  });
