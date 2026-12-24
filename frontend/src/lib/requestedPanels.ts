// The gene panels requested for a family's analyses (backend services/requested_panels.py), as the
// family's record lists them.
import type { FamilyOut, PanelVersionOut, RequestedPanelOut } from './apiSchema.generated';
import { analysisRead, analysisTypeOf, familyAnalyses, type VariantKind } from './familyAnalyses';

type Family = Pick<FamilyOut, 'requested_panels' | 'metadata'>;

/** A panel and what it holds: "Epilepsy (version 3, 412 genes)". */
export const panelVersionWords = ({ name, version, gene_count }: Omit<PanelVersionOut, 'panel_id'>): string =>
  `${name} (version ${version}, ${gene_count} gene${gene_count === 1 ? '' : 's'})`;

/** The panels requested for `analysis` (null: a family that holds none), the first set first. */
export const requestedPanelsOf = (
  family: Pick<Family, 'requested_panels'> | undefined,
  analysis: string | null,
): RequestedPanelOut[] => family?.requested_panels.filter((panel) => panel.analysis === analysis) ?? [];

/** The panels requested for the analysis whose variants of `kind` a page reads: it opens on the first. */
export const panelsRequestedToRead = (family: Family | undefined, kind: VariantKind, search: string) =>
  requestedPanelsOf(family, analysisRead(family?.metadata, kind, search));

const WITHOUT_REQUESTED_PANELS = ['pgt', 'monogenic_nipt', 'conventional_nipt'];

/**
 * The analyses of a family panels are requested for (backend `takes_requested_panels`): not a PGT, which
 * is read at its indications, nor a NIPT, whose own page sets what it is read on. `[null]` for a family
 * that holds no analysis, unless its embryos make it a PGT.
 */
export const requestedPanelAnalyses = ({ metadata, members }: Pick<FamilyOut, 'metadata' | 'members'>): (string | null)[] => {
  const analyses = familyAnalyses(metadata);
  if (!analyses.length) return members.some((member) => member.role === 'embryo') ? [] : [null];
  return analyses.filter((key) => !WITHOUT_REQUESTED_PANELS.includes(analysisTypeOf(key)));
};
