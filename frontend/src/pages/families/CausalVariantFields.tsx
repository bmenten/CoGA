import { CARRIED_BY_LABELS, type CausalVariantDraft } from '../../lib/causalVariants';

const PLACE_FIELDS = [
  { field: 'chr', label: 'Chromosome', placeholder: '7' },
  { field: 'pos', label: 'Position', placeholder: '117559590' },
  { field: 'ref', label: 'Reference', placeholder: 'ATCT' },
  { field: 'alt', label: 'Alternate', placeholder: 'A' },
  { field: 'name', label: 'Name', placeholder: 'HGVS, or in words' },
] as const;

export const CAUSAL_VARIANTS_NOTE =
  'Position and alleles as in a VCF. Name a variant without a single position, such as a large deletion or a repeat expansion, in words alone. With both rows blank, the indication says that no causal variant is recorded.';

/**
 * An indication's causal variants in its form (`IndicationEditForm`): a row for each it may have, with its place and
 * alleles as in a VCF, its name and the parent who carries it. A blank row is no variant.
 */
export default function CausalVariantFields({
  variants,
  busy,
  onChange,
}: {
  variants: CausalVariantDraft[];
  busy: boolean;
  onChange: (variants: CausalVariantDraft[]) => void;
}) {
  const set = (row: number, change: Partial<CausalVariantDraft>) =>
    onChange(variants.map((variant, index) => (index === row ? { ...variant, ...change } : variant)));
  return (
    <>
      <span className="field-label">Causal variants</span>
      <p className="status-note">{CAUSAL_VARIANTS_NOTE}</p>
      <div className="data-table-shell data-table-shell--fit">
        <table>
          <thead>
            <tr>
              <th>Variant</th>
              {PLACE_FIELDS.map(({ field, label }) => (
                <th key={field}>{label}</th>
              ))}
              <th>Carried by</th>
            </tr>
          </thead>
          <tbody>
            {variants.map((variant, row) => (
              <tr key={row}>
                <td>{row + 1}</td>
                {PLACE_FIELDS.map(({ field, label, placeholder }) => (
                  <td key={field}>
                    <input
                      type="text"
                      value={variant[field]}
                      onChange={(e) => set(row, { [field]: e.target.value })}
                      placeholder={placeholder}
                      disabled={busy}
                      aria-label={`Causal variant ${row + 1} ${label.toLowerCase()}`}
                    />
                  </td>
                ))}
                <td>
                  <select
                    value={variant.carriedBy}
                    onChange={(e) => set(row, { carriedBy: e.target.value as CausalVariantDraft['carriedBy'] })}
                    disabled={busy}
                    aria-label={`Causal variant ${row + 1} carried by`}
                  >
                    <option value="">Not known</option>
                    {Object.entries(CARRIED_BY_LABELS).map(([carrier, label]) => (
                      <option key={carrier} value={carrier}>
                        {label}
                      </option>
                    ))}
                  </select>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
