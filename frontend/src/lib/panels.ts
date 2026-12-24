import { queryOptions, useQuery } from '@tanstack/react-query';

import api from './api';
import { apiPath } from './apiPath';
import type { GenePanel, GenePanelSummary } from './apiTypes';
import type { GenePanelsByGeneOut, SnapshotGenePanel } from './apiSchema.generated';

/**
 * Every panel as a list serves it: counts, no genes or regions. One key, so the pickers, the
 * catalogue and the family pages share one read. `usePanel` reads the content of the one
 * panel a page uses.
 */
export const panelsQuery = queryOptions({
  queryKey: ['panels'],
  queryFn: async (): Promise<GenePanelSummary[]> => (await api.get<GenePanelSummary[]>('/panels')).data,
});

export function usePanels(enabled = true) {
  return useQuery({ ...panelsQuery, enabled });
}

/** The quality handbook's document that lays a local panel down: "document P-12, version 2"; null for a
 * panel without one, or of another source. */
export const panelDocumentWords = ({
  source,
  external_id: number,
  external_version: version,
}: Pick<SnapshotGenePanel, 'source' | 'external_id' | 'external_version'>): string | null =>
  source === 'local' && number ? `document ${number}${version ? `, version ${version}` : ''}` : null;

/** One panel with its genes and regions. Under `['panel', id]`, where the breadcrumbs look. */
export function usePanel(panelId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ['panel', panelId],
    enabled: enabled && Boolean(panelId),
    queryFn: async (): Promise<GenePanel> => (await api.get<GenePanel>(apiPath`/panels/${panelId}`)).data,
  });
}

/** The names of the panels each of the genes is in, by gene (a gene in no panel is left out). */
export function usePanelsByGene(genes: string[]) {
  const key = [...new Set(genes)].sort();
  return useQuery({
    queryKey: ['panels', 'by-gene', key],
    enabled: key.length > 0,
    queryFn: async (): Promise<Record<string, string[]>> =>
      (await api.post<GenePanelsByGeneOut>('/panels/by-gene', { genes: key })).data.panels_by_gene,
  });
}
