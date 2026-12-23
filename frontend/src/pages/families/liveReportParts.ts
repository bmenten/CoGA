/**
 * A part of the live report that could not be loaded. Each is said where it belongs, and together
 * they head every printed page, so a printout never reads as complete with those parts as "none".
 */
export interface FailedReportPart {
  /** What is missing, in the words of the notice: "the family’s HPO terms". */
  name: string;
  retry: () => void;
}

/** The part `query` reads, as a list: empty unless it could not be loaded. */
export const failedPart = (
  name: string,
  query: { isError: boolean; refetch: () => unknown },
): FailedReportPart[] => (query.isError ? [{ name, retry: () => void query.refetch() }] : []);
