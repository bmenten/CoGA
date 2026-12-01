import type { GenePenetranceGeneOut } from './apiSchema.generated';

/**
 * The sources that name a gene on the current list of genes known for incomplete penetrance:
 * "HPO", "PanelApp" or "HPO, PanelApp".
 */
export const penetranceSources = (entry: GenePenetranceGeneOut): string =>
  [entry.hpo_diseases.length ? 'HPO' : null, entry.panelapp_panels.length ? 'PanelApp' : null]
    .filter(Boolean)
    .join(', ');
