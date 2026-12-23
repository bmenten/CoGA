// The report page's views, as its URL names them: a signed version, or the live report.

/** A `?version=` value that names a signed version (a positive whole number), else null. */
export const parseSignedVersionParam = (value: string | null): number | null =>
  value !== null && /^[1-9][0-9]*$/.test(value.trim()) ? Number(value.trim()) : null;

/**
 * The report page's search string for a view, keeping the other parameters (the project):
 * a signed version (`?version=N`) or the live report (`?view=live`).
 */
export const reportViewSearch = (search: string, view: { version: number } | 'live'): string => {
  const params = new URLSearchParams(search);
  params.delete('version');
  params.delete('view');
  if (view === 'live') params.set('view', 'live');
  else params.set('version', String(view.version));
  return `?${params.toString()}`;
};
