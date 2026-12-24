import type { ApiFamilyRecord } from '../../lib/apiTypes';
import { holdsAnalysis } from '../../lib/familyAnalyses';
import { usePgtAnalysis } from '../../lib/usePgtAnalysis';
import { failedPart, type FailedReportPart } from './liveReportParts';

/**
 * Whether the live report shows the embryo results, by the rule that puts them in the signed record
 * (backend `signed_record_sections.build_record_sections`): where the family has an embryo and what the
 * page signs out holds them (`useReportPageAnalysis`), and in a family with a monogenic NIPT only when
 * an embryo has haplotype blocks of its own. A report that could not load them, or whose embryos' gains and
 * losses the server could not read, is incomplete.
 */
export const useReportEmbryoResults = (
  family: ApiFamilyRecord | undefined,
  holdsEmbryoResults: boolean,
): { shown: boolean; failedParts: FailedReportPart[] } => {
  const embryos = (family?.members ?? []).filter(({ role }) => role === 'embryo').map(({ sample_id }) => sample_id);
  const read = holdsEmbryoResults && embryos.length > 0;
  const query = usePgtAnalysis(family, read);
  const embryoHasBlocks = query.analysis?.inputs.haplotype_sources.some(({ sample }) => embryos.includes(sample));
  const shown = read && (!holdsAnalysis(family?.metadata, 'monogenic_nipt') || embryoHasBlocks === true);
  const copyNumber = query.analysis?.copy_number;
  const copyNumberUnread = shown && copyNumber !== undefined && 'unavailable' in copyNumber;
  return {
    shown,
    failedParts: read
      ? [
          ...failedPart('the embryo results', query),
          ...failedPart('the embryos’ copy number', { isError: copyNumberUnread, refetch: query.refetch }),
        ]
      : [],
  };
};
