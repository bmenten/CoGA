import { useLocation } from 'react-router';

import { structuralVariantAnalysisOf, variantAnalysisOf } from '../../lib/familyAnalyses';
import { useFamilyRecord } from '../../lib/useFamilyRecord';

/** The family's metadata, from the family's record: the query every family page shares. */
const useFamilyMetadata = (familyId: string | undefined): unknown => {
  const { data } = useFamilyRecord(familyId);
  return data?.metadata;
};

/**
 * The analysis a part of a family's page reads the family's small variants for
 * (`variantAnalysisOf`): of a family with two or more analyses with small variants of their own,
 * the one the page's URL names, else the one imported last; null for any other family.
 */
export const useVariantAnalysis = (familyId: string | undefined): string | null => {
  const location = useLocation();
  return variantAnalysisOf(useFamilyMetadata(familyId), location.search);
};

/**
 * The analysis a part of a family's page reads the family's structural variants for
 * (`structuralVariantAnalysisOf`): of a family with two or more analyses with structural variants
 * of their own, the one the page's URL names, else the one imported last; null for any other
 * family.
 */
export const useStructuralVariantAnalysis = (familyId: string | undefined): string | null => {
  const location = useLocation();
  return structuralVariantAnalysisOf(useFamilyMetadata(familyId), location.search);
};
