import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from './api';
import { apiPath } from './apiPath';
import type { PgtAnalysisOut } from './apiSchema.generated';
import { embryoClassificationsAt, qcGateWarnings } from './embryoSegregation';

/**
 * The embryos the PGT analysis leaves uncalled at each indication because a QC gate at its ROI
 * holds them back (backend/app/services/pgt_embryo_qc.py): their markers there mix both of a
 * parent's homologs, or name another homolog than their block. With the warnings the family page
 * gives, by indication position and sample id. Their haplotype blocks then name a homolog the
 * markers do not bear out, so the haplotype tracks read no risk state from them at that
 * indication either: the tracks and the family page give the same call. Empty while the analysis
 * loads, when it fails, and for a family without an indication. Keyed under the family's PGT
 * analysis, so an edit of the members, the pedigree or the indications that marks that analysis
 * stale has it read again.
 */
export const useUncalledEmbryos = (
  familyId: string,
  enabled: boolean,
): ReadonlyMap<number, ReadonlyMap<string, string>> => {
  const { data } = useQuery<PgtAnalysisOut>({
    queryKey: ['pgt-analysis', familyId, 'uncalled'],
    enabled: enabled && !!familyId,
    staleTime: 60_000,
    queryFn: async () => (await api.get(apiPath`/families/${familyId}/pgt-analysis`)).data as PgtAnalysisOut,
  });
  return useMemo(() => {
    const byIndication = new Map<number, ReadonlyMap<string, string>>();
    data?.indications.forEach((indication) => {
      const warnings = new Map<string, string>();
      embryoClassificationsAt(data, indication).forEach((embryo, sample) => {
        const gates = qcGateWarnings(embryo);
        if (gates.length) warnings.set(sample, gates.join(' '));
      });
      byIndication.set(indication.position, warnings);
    });
    return byIndication;
  }, [data]);
};
