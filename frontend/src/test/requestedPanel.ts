import type { RequestedPanelOut, SnapshotRequestedPanel, SnapshotRequestedPanels } from '../lib/apiSchema.generated';

/** A local panel of four genes requested for an analysis, which no marked search covers, but for `fields`. */
export const requestedPanel = (fields: Partial<SnapshotRequestedPanel> = {}): SnapshotRequestedPanel => ({
  panel_id: 'panel-2',
  name: 'Epilepsy',
  version: 3,
  source: 'local',
  gene_count: 4,
  external_id: 'P-12',
  external_version: '2',
  external_version_created: null,
  confidence_levels: null,
  source_updated_at: null,
  genes_digest: 'k'.repeat(64),
  set_by: 'analyst',
  set_at: '2026-12-23T09:00:00+00:00',
  genes_without_coordinates: [],
  small_variants: { searches: [], genes_not_read: [] },
  structural_variants: { searches: [], genes_not_read: [] },
  coverage: [],
  ...fields,
});

/** An analysis no panel was requested for. */
export const NO_REQUESTED_PANELS: SnapshotRequestedPanels = { panels: [], searches_not_told: [], without_depth: [] };

/** The Epilepsy panel as the family's record lists it, requested for `analysis`, but for `fields`. */
export const requestedFor = (analysis: string | null, fields: Partial<RequestedPanelOut> = {}): RequestedPanelOut => ({
  analysis,
  panel_id: 'epilepsy-1',
  name: 'Epilepsy',
  version: 3,
  gene_count: 412,
  ...fields,
});
