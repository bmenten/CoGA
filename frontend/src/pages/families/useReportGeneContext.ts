import { useMemo } from 'react';
import { useQueries, useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { HpoAnnotationOut } from '../../lib/apiSchema.generated';
import { joinWithAnd } from '../../lib/format';
import {
  uniqueGeneSymbols,
  type FamilyHpoAnnotation,
  type GeneProfileResponse,
  type ReportGeneContext,
} from './liveReportGeneContext';
import { failedPart, type FailedReportPart } from './liveReportParts';
import type { SmallVariant } from './smallVariantTypes';
import type { StructuralVariant } from './structuralVariantSearch';

/** What the live report shows around each reported variant: its gene's profile, and the family's
 * HPO terms. */
export const useReportGeneContext = ({
  familyId,
  projectId,
  variants,
  structuralVariants,
}: {
  familyId: string;
  projectId: string | undefined;
  variants: SmallVariant[];
  structuralVariants: StructuralVariant[];
}): { context: ReportGeneContext; failedParts: FailedReportPart[] } => {
  const geneSymbols = useMemo(() => {
    const symbols = new Set(uniqueGeneSymbols(variants));
    structuralVariants.forEach((variant) => {
      if (variant.gene?.trim()) symbols.add(variant.gene.trim());
    });
    return Array.from(symbols);
  }, [variants, structuralVariants]);

  const geneProfileQueries = useQueries({
    queries: geneSymbols.map((symbol) => ({
      queryKey: ['gene-profile', symbol, familyId, projectId || null],
      queryFn: async () => {
        const res = await api.get('/genes/profile', {
          params: { symbol, family_id: familyId, project_id: projectId },
        });
        return res.data as GeneProfileResponse;
      },
      staleTime: 5 * 60 * 1000,
    })),
  });

  const geneProfiles = useMemo(() => {
    const map = new Map<string, GeneProfileResponse>();
    geneProfileQueries.forEach((query, index) => {
      if (!query.data) return;
      const requested = geneSymbols[index];
      if (requested) map.set(requested, query.data);
      map.set(query.data.symbol, query.data);
    });
    return map;
  }, [geneProfileQueries, geneSymbols]);
  const failedGeneProfiles = useMemo(
    () => new Set(geneSymbols.filter((_symbol, index) => geneProfileQueries[index]?.isError)),
    [geneSymbols, geneProfileQueries],
  );

  const hpo = useQuery<FamilyHpoAnnotation[]>({
    queryKey: ['family', familyId, 'hpo'],
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/hpo`);
      return res.data as HpoAnnotationOut[];
    },
  });
  const hpoAnnotations = hpo.data;
  const presentHpoTerms = useMemo(() => {
    const byId = new Map<string, string>();
    (hpoAnnotations ?? [])
      .filter((annotation) => annotation.status === 'present')
      .forEach((annotation) => byId.set(annotation.hpo_id, annotation.label));
    return byId;
  }, [hpoAnnotations]);

  return {
    context: { geneProfiles, failedGeneProfiles, presentHpoTerms, hpoFailed: hpo.isError },
    failedParts: [
      ...(failedGeneProfiles.size
        ? [
            {
              name: `the description${failedGeneProfiles.size === 1 ? '' : 's'} of ${joinWithAnd(Array.from(failedGeneProfiles))}`,
              retry: () =>
                geneProfileQueries.forEach((query) => {
                  if (query.isError) void query.refetch();
                }),
            },
          ]
        : []),
      ...failedPart('the family’s HPO terms', hpo),
    ],
  };
};
