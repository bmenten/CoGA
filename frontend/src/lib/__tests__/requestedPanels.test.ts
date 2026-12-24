import { describe, expect, it } from 'vitest';

import type { FamilyOut } from '../apiSchema.generated';
import { panelsRequestedToRead, panelVersionWords, requestedPanelAnalyses } from '../requestedPanels';
import { requestedFor } from '../../test/requestedPanel';

const members = (...roles: string[]) => roles.map((role, at) => ({ sample_id: `S${at}`, role })) as FamilyOut['members'];

// Which analyses a gene panel is requested for, and which of a family's requested panels a page reads
// (REQ-DIAG-018).
describe('the gene panels requested for an analysis', () => {
  it.each([
    [['long_read_wgs', 'short_read_wgs'], ['proband'], ['long_read_wgs', 'short_read_wgs']],
    [['expanded_carrier_screening', 'pgt'], ['mother', 'embryo'], ['expanded_carrier_screening']],
    [['conventional_nipt:ZW1', 'monogenic_nipt:ZW1'], ['mother'], []],
    [[], ['proband'], [null]],
    [[], ['mother', 'embryo'], []],
  ])('are asked of the analyses %j of %j: %j', (analyses, roles, asked) => {
    expect(requestedPanelAnalyses({ metadata: { analyses }, members: members(...roles) })).toEqual(asked);
  });

  it('are those of the analysis whose variants the page reads, the first set first', () => {
    const family = {
      metadata: {
        analyses: ['long_read_wgs', 'short_read_wgs'],
        package_imports: {
          long_read_wgs: { registered_at: '2026-12-01', sources: { small_variants: ['clair3'], structural_variants: ['needlr'] } },
          short_read_wgs: { registered_at: '2026-12-02', sources: { small_variants: ['deepvariant'], structural_variants: [] } },
        },
      },
      requested_panels: [
        requestedFor('long_read_wgs', { panel_id: 'b' }),
        requestedFor('short_read_wgs', { panel_id: 'c' }),
        requestedFor('long_read_wgs', { panel_id: 'a' }),
      ],
    };
    const read = (search: string) =>
      panelsRequestedToRead(family, 'small_variants', search).map((panel) => panel.panel_id);
    expect(read('?analysis=long_read_wgs')).toEqual(['b', 'a']);
    expect(read('?analysis=short_read_wgs')).toEqual(['c']);
    // The one imported last, as the small-variant list reads; its SVs are of the long-read analysis alone.
    expect(read('')).toEqual(['c']);
    expect(panelsRequestedToRead(family, 'structural_variants', '').map((panel) => panel.panel_id)).toEqual(['b', 'a']);
    expect(panelsRequestedToRead(undefined, 'small_variants', '')).toEqual([]);
  });

  it('are named with their version and gene count', () => {
    expect(panelVersionWords(requestedFor(null))).toBe('Epilepsy (version 3, 412 genes)');
    expect(panelVersionWords(requestedFor(null, { gene_count: 1 }))).toBe('Epilepsy (version 3, 1 gene)');
  });
});
