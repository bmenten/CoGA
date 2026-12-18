import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from './api';
import { apiPath } from './apiPath';
import type { PgtAnalysisOut } from './apiSchema.generated';
import { embryoClassificationsAt, mixedHomologsWarning } from './embryoSegregation';

/**
 * The embryos the PGT analysis leaves uncalled at the family's first indication because their
 * markers at its ROI mix both of a parent's homologs (backend/app/services/pgt_embryo_qc.py),
 * with the warning the family page gives, by sample id: the indication whose ROI, model and
 * statuses the haplotype tracks read. Their haplotype blocks show one homolog of that parent
 * where the embryo may carry both (a trisomy), so the haplotype tracks read no risk state from
 * them either: the tracks and the family page give the same call. Empty while the analysis
 * loads, when it fails, and for a family without an indication or an ROI. Keyed under the
 * family's PGT analysis, so an edit of the members, the pedigree or the indications that marks
 * that analysis stale has it read again.
 */
export const useMixedHomologEmbryos = (familyId: string, enabled: boolean): Map<string, string> => {
  const { data } = useQuery<PgtAnalysisOut>({
    queryKey: ['pgt-analysis', familyId, 'mixed-homologs'],
    enabled: enabled && !!familyId,
    staleTime: 60_000,
    queryFn: async () => (await api.get(apiPath`/families/${familyId}/pgt-analysis`)).data as PgtAnalysisOut,
  });
  return useMemo(() => {
    const warnings = new Map<string, string>();
    const first = data?.indications?.[0];
    if (!data || !first) return warnings;
    embryoClassificationsAt(data, first).forEach((embryo, sample) => {
      if (embryo.mixedHomologs.length) {
        warnings.set(sample, mixedHomologsWarning(embryo.mixedHomologs, embryo.maxMarkerDiscordance));
      }
    });
    return warnings;
  }, [data]);
};
