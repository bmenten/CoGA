import { useEffect, useState } from 'react';
import api from './api';
import { describeCsvExport, saveCsvBlob, truncatedExportMessage } from './csvExport';

export interface CsvExportRequest {
  /** The export's API path, with the list's query string. */
  path: string;
  /** The saved file's name before `.csv`, marked when the export was cut. */
  filenameStem: string;
}

export interface CsvExportOptions {
  /** What to download; null while there is nothing to export (the download does nothing). */
  request: CsvExportRequest | null;
  /** What the page says when the export fails. */
  errorMessage: string;
  /** Sentences a page adds to the notice of a successful export, read from the response headers. */
  extraWarnings?: (headers: Record<string, unknown> | undefined) => string[];
}

export interface CsvExport {
  isExporting: boolean;
  error: string | null;
  warning: string | null;
  download: () => Promise<void>;
}

/**
 * Download a list as CSV: one request to the export endpoint, which the server audits, saved
 * under a name that says whether the file was cut, with the page told when it is incomplete.
 */
export function useCsvExport({ request, errorMessage, extraWarnings }: CsvExportOptions): CsvExport {
  const [isExporting, setIsExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [warning, setWarning] = useState<string | null>(null);

  // Clear stale export banners when the underlying filtered query changes.
  useEffect(() => {
    setError(null);
    setWarning(null);
  }, [request?.path]);

  const download = async () => {
    if (!request) return;
    setError(null);
    setWarning(null);
    setIsExporting(true);
    try {
      const res = await api.get(request.path, { responseType: 'blob' });
      const info = describeCsvExport(res, request.filenameStem);
      saveCsvBlob(res.data, info.filename);
      const warnings = [
        ...(info.truncated ? [truncatedExportMessage(info)] : []),
        ...(extraWarnings?.(res.headers) ?? []),
      ];
      if (warnings.length) setWarning(warnings.join(' '));
    } catch {
      setError(errorMessage);
    } finally {
      setIsExporting(false);
    }
  };

  return { isExporting, error, warning, download };
}
