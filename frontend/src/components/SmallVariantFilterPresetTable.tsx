import { formatDate } from '../lib/format';
import type { SmallVariantFilterPreset } from '../pages/families/smallVariantTypes';
import { countPresetRules } from '../pages/families/smallVariantPresets';

type SmallVariantFilterPresetTableProps = {
  presets: SmallVariantFilterPreset[];
  emptyMessage: string;
  showOwner?: boolean;
  deletingPresetId?: string | null;
  onDeletePreset?: (preset: SmallVariantFilterPreset) => Promise<void> | void;
};

export default function SmallVariantFilterPresetTable({
  presets,
  emptyMessage,
  showOwner = false,
  deletingPresetId = null,
  onDeletePreset,
}: SmallVariantFilterPresetTableProps) {
  if (!presets.length) {
    return (
      <div className="preset-catalog-empty">
        <p className="table-empty">{emptyMessage}</p>
      </div>
    );
  }

  return (
    <div className="analysis-results-card overflow-x-auto">
      <table className="analysis-table preset-catalog-table">
        <thead>
          <tr>
            <th>Name</th>
            <th>Rules</th>
            {showOwner ? <th>Created by</th> : null}
            <th>Created</th>
            {onDeletePreset ? <th>Actions</th> : null}
          </tr>
        </thead>
        <tbody>
          {presets.map((preset) => (
            <tr key={preset.id}>
              <td className="preset-catalog-name-cell">
                <div className="preset-catalog-name">
                  <span>{preset.name}</span>
                  {preset.description?.trim() ? (
                    <p className="preset-catalog-description">{preset.description}</p>
                  ) : null}
                </div>
              </td>
              <td>{countPresetRules(preset)} rules</td>
              {showOwner ? <td>{preset.owner}</td> : null}
              <td>{formatDate(preset.created_at, '—')}</td>
              {onDeletePreset ? (
                <td>
                  <button
                    type="button"
                    className="button-secondary"
                    disabled={deletingPresetId === preset.id}
                    onClick={() => {
                      void onDeletePreset(preset);
                    }}
                  >
                    {deletingPresetId === preset.id ? 'Removing…' : 'Delete'}
                  </button>
                </td>
              ) : null}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
