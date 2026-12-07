/**
 * Have the browser download `url` and save it as `filename`. For a URL the server answers
 * with an attachment (a single-use download link), the browser streams the file to disk:
 * nothing of it passes through the page's memory.
 */
export function saveUrl(url: string, filename: string): void {
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

/** Save `blob` as a file named `filename` through the browser's download. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = window.URL.createObjectURL(blob);
  saveUrl(url, filename);
  window.URL.revokeObjectURL(url);
}
