import type { CoupleFindingOut } from '../../lib/apiSchema.generated';
import { ANALYSIS_PARAM, holdsAnalysis } from '../../lib/familyAnalyses';
import { raw, routePath } from '../../lib/routePath';

/** The analysis type read as a couple (backend `couple_screen.py`). */
export const CARRIER_SCREENING_ANALYSIS_TYPE = 'expanded_carrier_screening';

/** Whether the family holds an expanded carrier screening, for which it has the *Carrier couple* page. */
export const isCarrierScreening = (metadata: unknown): boolean =>
  holdsAnalysis(metadata, CARRIER_SCREENING_ANALYSIS_TYPE);

/** The symbols of a gene of the couple's screen: a gene in several copies is named by each (`HBA1/HBA2`). */
export const coupleGeneSymbols = (gene: string): string[] => gene.split('/');

/** The page and the search that show a finding of the couple, where it is reviewed: a variant or an SV
 * by its place, as its annotation may name the gene differently from the panel. */
export const coupleFindingPath = (
  { kind, locus }: Pick<CoupleFindingOut, 'kind' | 'locus'>,
  { familyId, projectId, analysis }: { familyId: string; projectId?: string | null; analysis: string | null },
): string => {
  const page = {
    small_variant: 'small-variants',
    structural_variant: 'structural-variants',
    repeat: 'repeat-expansions',
    paraphase: 'paraphase',
  }[kind];
  const params = new URLSearchParams();
  if (locus) params.set('locus', locus);
  if (projectId) params.set('project_id', projectId);
  if (analysis) params.set(ANALYSIS_PARAM, analysis);
  const query = params.toString();
  return routePath`/families/${familyId}/${page}${raw(query ? `?${query}` : '')}`;
};

/** The family's *Carrier couple* page. */
export const carrierCouplePath = (familyId: string, projectId?: string | null): string =>
  routePath`/families/${familyId}/carrier-couple${raw(projectId ? `?${new URLSearchParams({ project_id: projectId }).toString()}` : '')}`;
