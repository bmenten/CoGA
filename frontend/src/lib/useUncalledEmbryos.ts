import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from './api';
import { apiPath } from './apiPath';
import type { PgtAnalysisOut } from './apiSchema.generated';
import { diseaseHaplotypeWithheldWarning, embryoClassificationsAt, qcGateWarnings } from './embryoSegregation';

/** What an indication's QC gates at its ROI hold back, with the family page's warnings. */
export interface IndicationGates {
  /** Its disease haplotype: a member it is read from fails a gate (null when none does). */
  diseaseHaplotypeWithheld: string | null;
  /** The embryos left uncalled for their own markers, by sample id. */
  uncalled: ReadonlyMap<string, string>;
}

/**
 * What the PGT analysis holds back at each indication because a QC gate at its ROI fails
 * (backend/app/services/pgt_embryo_qc.py): the embryos whose markers there mix both of a parent's
 * homologs, or name another homolog than their block; and the disease haplotype itself, when a
 * member it is read from fails one of them. With the warnings the family page gives, by indication
 * position. The blocks then name a homolog the markers do not bear out, so the haplotype tracks
 * read no risk state from them at that indication either: the tracks and the family page give the
 * same call. Empty while the analysis loads, when it fails, and for a family without an
 * indication. Keyed under the family's PGT analysis, so an edit of the members, the pedigree or
 * the indications that marks that analysis stale has it read again.
 */
export const useUncalledEmbryos = (familyId: string, enabled: boolean): ReadonlyMap<number, IndicationGates> => {
  const { data } = useQuery<PgtAnalysisOut>({
    queryKey: ['pgt-analysis', familyId, 'uncalled'],
    enabled: enabled && !!familyId,
    staleTime: 60_000,
    queryFn: async () => (await api.get(apiPath`/families/${familyId}/pgt-analysis`)).data as PgtAnalysisOut,
  });
  return useMemo(() => {
    const byIndication = new Map<number, IndicationGates>();
    data?.indications.forEach((indication) => {
      const uncalled = new Map<string, string>();
      embryoClassificationsAt(data, indication).forEach((embryo, sample) => {
        const gates = qcGateWarnings(embryo);
        if (gates.length) uncalled.set(sample, gates.join(' '));
      });
      byIndication.set(indication.position, {
        diseaseHaplotypeWithheld: diseaseHaplotypeWithheldWarning(data, indication),
        uncalled,
      });
    });
    return byIndication;
  }, [data]);
};
