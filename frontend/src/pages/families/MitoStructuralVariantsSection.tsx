import React from 'react';
import type { ApiFamilyMitoDNAAnalysis } from '../../lib/apiTypes';
import GenomeWorkspaceLink from './GenomeWorkspaceLink';
import { buildMitoChromosomeHref, formatPercent } from './mitoVariantFormat';

type MitoStructuralVariant = NonNullable<ApiFamilyMitoDNAAnalysis['structural_variants']>[number];

// The large chrM deletions and duplications of the family, with each member's heteroplasmy.
export const MitoStructuralVariantsSection: React.FC<{
  variants: MitoStructuralVariant[];
  familyId: string;
  projectId?: string | null;
}> = ({ variants, familyId, projectId }) => (
    <section className="surface-card space-y-4">
      <div className="page-header">
        <div className="space-y-1">
          <h2 className="section-title">Mitochondrial structural variants</h2>
          <p className="catalog-card-copy">
            Large deletions and duplications on chrM, with each member&apos;s heteroplasmy (the fraction of reads that
            carry the event).
          </p>
        </div>
      </div>
      <div className="data-table-shell overflow-x-auto">
        <table className="analysis-table family-mtdna-table">
          <thead>
            <tr>
              <th>Structural variant</th>
              <th>Genes</th>
              <th>Heteroplasmy per member</th>
            </tr>
          </thead>
          <tbody>
            {variants.map((sv) => (
              <tr key={sv.variant_id} className="family-mtdna-row">
                <td>
                  <div className="font-semibold">
                    {sv.sv_type} m.{sv.start.toLocaleString()}-{sv.end.toLocaleString()}
                  </div>
                  <div className="table-subtle">
                    {sv.length != null ? `${sv.length.toLocaleString()} bp` : 'length n/a'}
                    {sv.filters.length > 0 && ` · ${sv.filters.join(', ')}`}
                  </div>
                  <div className="finding-actions">
                    <GenomeWorkspaceLink
                      to={buildMitoChromosomeHref(familyId, sv.start, sv.end, projectId)}
                      className="variant-card-resource variant-card-resource--clinical"
                      label={`Open chromosome view at MT:${sv.start.toLocaleString()}-${sv.end.toLocaleString()}`}
                    >
                      Chromosome view
                    </GenomeWorkspaceLink>
                  </div>
                </td>
                <td>{sv.genes.length ? sv.genes.join(', ') : <span className="table-subtle">None</span>}</td>
                <td>
                  <div className="family-mtdna-call-grid">
                    {Object.values(sv.calls).map((call) => (
                      <span key={call.sample} className="table-chip">
                        {call.sample}: {formatPercent(call.heteroplasmy)}
                        {call.read_support != null && ` (${call.read_support} reads)`}
                      </span>
                    ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
);
