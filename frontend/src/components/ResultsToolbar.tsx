import type { ReactNode } from 'react';
import type { CsvExport } from '../lib/useCsvExport';

export type ResultViewMode = 'table' | 'cards';

const VIEW_OPTIONS: { value: ResultViewMode; label: string }[] = [
  { value: 'table', label: 'Table' },
  { value: 'cards', label: 'Cards' },
];

/** The Download CSV button of a variant list. */
export function CsvDownloadButton({ csv, disabled }: { csv: CsvExport; disabled: boolean }) {
  return (
    <button
      type="button"
      className="button-secondary variant-explorer-download"
      onClick={csv.download}
      disabled={csv.isExporting || disabled}
      title="Download all filtered variants with annotation data as CSV"
    >
      {csv.isExporting ? 'Preparing…' : 'Download CSV'}
    </button>
  );
}

/** What a failed or incomplete export says, under the list's header. */
export function CsvExportNotices({ csv }: { csv: CsvExport }) {
  return (
    <>
      {csv.error ? (
        <div className="variant-workspace-feedback variant-workspace-feedback--error">{csv.error}</div>
      ) : null}
      {csv.warning ? (
        <div className="variant-workspace-feedback variant-workspace-feedback--warning" role="alert">
          {csv.warning}
        </div>
      ) : null}
    </>
  );
}

type ResultsToolbarProps = {
  title: ReactNode;
  description: ReactNode;
  csv: CsvExport;
  /** There is nothing to export. */
  csvDisabled: boolean;
  /** Names the table/cards switch for assistive technology. */
  viewModeLabel: string;
  viewMode: ResultViewMode;
  onViewMode: (mode: ResultViewMode) => void;
};

/** The header of a family variant list: its title, Download CSV, the table/cards switch, and the export's notices. */
export default function ResultsToolbar({
  title,
  description,
  csv,
  csvDisabled,
  viewModeLabel,
  viewMode,
  onViewMode,
}: ResultsToolbarProps) {
  return (
    <>
      <div className="variant-results-toolbar">
        <div className="space-y-1">
          <h2 className="section-title">{title}</h2>
          <p className="table-subtle">{description}</p>
        </div>
        <div className="variant-results-toolbar-actions">
          <CsvDownloadButton csv={csv} disabled={csvDisabled} />
          <div className="variant-results-toggle" role="tablist" aria-label={viewModeLabel}>
            {VIEW_OPTIONS.map((option) => (
              <button
                key={option.value}
                type="button"
                role="tab"
                aria-selected={viewMode === option.value}
                className={`pill-toggle ${viewMode === option.value ? 'pill-toggle--active' : ''}`}
                onClick={() => onViewMode(option.value)}
              >
                {option.label}
              </button>
            ))}
          </div>
        </div>
      </div>
      <CsvExportNotices csv={csv} />
    </>
  );
}
