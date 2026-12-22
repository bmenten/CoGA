import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from './api';
import { apiPath } from './apiPath';
import type { PgtAnalysisOut } from './apiSchema.generated';
import { diseaseHaplotypeWithheldWarning, embryoClassificationsAt, qcHoldWarnings } from './embryoSegregation';

/** What an indication's QC at its ROI holds back, with the family page's warnings. */
export interface IndicationGates {
  /** Its disease haplotype: a member it is read from fails a gate (null when none does). */
  diseaseHaplotypeWithheld: string | null;
  /** The embryos left uncalled for their own markers, by sample id. */
  uncalled: ReadonlyMap<string, string>;
}

/** What the PGT analysis holds back at each of the family's indications, by position; and, while
 * it is not read, why the tracks read no risk state at all. */
export interface AnalysisGates {
  byIndication: ReadonlyMap<number, IndicationGates>;
  /** Why no risk state is read while the analysis loads or after it failed; null once it is read,
   * and for a family it is not read for. */
  unread: string | null;
}

export const ANALYSIS_LOADING_WARNING =
  'The PGT analysis is being read: no risk state is shown until it is, so that the tracks give no ' +
  'call the family page does not.';
export const ANALYSIS_FAILED_WARNING =
  'The PGT analysis could not be read, so no risk state is shown: the tracks give no call the ' +
  'family page does not. Reload the page.';

const NO_GATES: ReadonlyMap<number, IndicationGates> = new Map();

/**
 * What the PGT analysis holds back at each indication because its phasing QC at the ROI does
 * (backend/app/services/pgt_analysis.py): the embryos whose markers there mix both of a parent's
 * homologs, name another homolog than their block, are missing on a side the call reads, or were not
 * counted (`qcHoldWarnings`); and the
 * disease haplotype itself, when a member it is read from fails one of the gates. With the
 * warnings the family page gives, by indication position. The blocks then name a homolog the
 * markers do not bear out, so the haplotype tracks read no risk state from them at that indication
 * either: the tracks and the family page give the same call. It fails closed: while the analysis
 * loads, and when it fails, `unread` says why the tracks read no risk state. Nothing for a family
 * it is not read for (`enabled` false) or without an indication. Keyed under the family's PGT
 * analysis, so an edit of the members, the pedigree or the indications that marks that analysis
 * stale has it read again.
 */
export const useUncalledEmbryos = (familyId: string, enabled: boolean): AnalysisGates => {
  const read = enabled && !!familyId;
  const { data, isError } = useQuery<PgtAnalysisOut>({
    queryKey: ['pgt-analysis', familyId, 'uncalled'],
    enabled: read,
    staleTime: 60_000,
    queryFn: async () => (await api.get(apiPath`/families/${familyId}/pgt-analysis`)).data as PgtAnalysisOut,
  });
  return useMemo(() => {
    if (!read) return { byIndication: NO_GATES, unread: null };
    if (!data) return { byIndication: NO_GATES, unread: isError ? ANALYSIS_FAILED_WARNING : ANALYSIS_LOADING_WARNING };
    const byIndication = new Map<number, IndicationGates>();
    data.indications.forEach((indication) => {
      const uncalled = new Map<string, string>();
      embryoClassificationsAt(data, indication).forEach((embryo, sample) => {
        const warnings = qcHoldWarnings(embryo);
        if (warnings.length) uncalled.set(sample, warnings.join(' '));
      });
      byIndication.set(indication.position, {
        diseaseHaplotypeWithheld: diseaseHaplotypeWithheldWarning(data, indication),
        uncalled,
      });
    });
    return { byIndication, unread: null };
  }, [read, data, isError]);
};
