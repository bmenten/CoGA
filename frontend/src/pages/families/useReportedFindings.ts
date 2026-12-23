import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { ApiFamilyParaphaseTable, ApiFamilyRepeatExpansionTable } from '../../lib/apiTypes';
import { sortFamilyMembersProbandFirst } from '../../lib/familyMembers';
import { failedPart } from './liveReportParts';
import { reportedParaphaseFinding, reportedRepeatFinding } from './ReportedFindings';
import type { FamilyMember } from './smallVariantTypes';

/**
 * The repeat loci and Paraphase regions marked Report, for the live report, from the tables their
 * pages read (and share the cache of): their reviews come with the calls.
 */
export const useReportedFindings = ({
  familyId,
  projectId,
  members,
  enabled,
}: {
  familyId: string;
  projectId: string | undefined;
  members: FamilyMember[];
  enabled: boolean;
}) => {
  const params = projectId ? { project_id: projectId } : undefined;
  const repeats = useQuery<ApiFamilyRepeatExpansionTable>({
    queryKey: ['family', familyId, 'repeat-expansions', projectId],
    enabled,
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/repeat-expansions`, { params }))
        .data as ApiFamilyRepeatExpansionTable,
  });
  const paraphase = useQuery<ApiFamilyParaphaseTable>({
    queryKey: ['family', familyId, 'paraphase', projectId],
    enabled,
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/paraphase`, { params })).data as ApiFamilyParaphaseTable,
  });
  const repeatTable = repeats.data;
  const paraphaseTable = paraphase.data;
  const findings = useMemo(() => {
    // Proband first, as the cards list the calls.
    const order = sortFamilyMembersProbandFirst(members).map((member) => member.sample_id);
    return [
      ...(repeatTable?.loci ?? []).map((row) => reportedRepeatFinding(row, order)),
      ...(paraphaseTable?.genes ?? []).map((gene) => reportedParaphaseFinding(gene, order)),
    ].filter((finding) => finding !== null);
  }, [members, paraphaseTable, repeatTable]);

  return {
    findings,
    repeatTable,
    paraphaseTable,
    failedParts: [
      ...failedPart('the repeat locus calls', repeats),
      ...failedPart('the Paraphase results', paraphase),
    ],
  };
};
