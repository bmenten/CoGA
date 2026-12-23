// A signed record's coverage tracks (REQ-TRACE-007), worded for the signed view: what each track
// held, whether the depth checks read it as depth, and the files it was loaded from, as
// `signed_record_sections.py` froze them.

import type { SnapshotCoverageTrack } from '../../lib/apiSchema.generated';
import { coverageSourceLabel } from '../../lib/coverageSources';
import { formatCount, formatUtcMinute, joinWithAnd } from '../../lib/format';
import { sourceBase } from '../../lib/pregnancySources';

const COVERAGE_CONTENT_WORDS: Record<SnapshotCoverageTrack['content'], string> = {
  read_depth: 'read depth',
  log2_ratio: 'log2 ratio',
  unknown: 'unknown',
};

/** How the signed record names a caller's coverage track: "coverage BED", "WisecondorX", … */
export const coverageTrackCaller = (source: string): string =>
  sourceBase(source) === 'web' ? 'coverage BED' : coverageSourceLabel(source);

/** Where a track's files came from, each once: "upload", "package", "upload and package". */
const coverageTrackOrigins = (track: SnapshotCoverageTrack): string =>
  joinWithAnd([...new Set(track.files.map((file) => file.loaded_from ?? 'origin not recorded'))]) ||
  'origin not recorded';

/** One coverage track on a line, as the footer lists them: "S1 WisecondorX (package) — log2 ratio". */
export const describeCoverageTrack = (track: SnapshotCoverageTrack): string =>
  `${track.sample} ${coverageTrackCaller(track.source)} (${coverageTrackOrigins(track)}) — ${
    COVERAGE_CONTENT_WORDS[track.content]
  }`;

/** Every coverage track on one line, as the footer lists them; "none" without one. */
export const describeCoverageTracks = (tracks: SnapshotCoverageTrack[]): string =>
  tracks.length ? tracks.map(describeCoverageTrack).join('; ') : 'none';

/** What a track held, and whether the depth checks read it as depth. */
export const describeCoverageContent = (track: SnapshotCoverageTrack): string => {
  if (track.content === 'read_depth') return 'read depth';
  if (track.content === 'log2_ratio') return 'log2 ratio, not read as depth';
  return sourceBase(track.source) === 'web'
    ? 'unknown: it declares neither read depth nor a log2 ratio, so it is not read as depth'
    : 'unknown: what it holds is not recorded, so it is not read as depth';
};

const FILE_ORIGIN_WORDS: Record<string, string> = {
  upload: 'a single-file upload',
  package: 'a package import',
};

/** The files a track was loaded from: "S1.bed, from a package import, 1,200 rows, loaded 2026-10-20 08:00 UTC". */
export const describeCoverageFiles = (track: SnapshotCoverageTrack): string =>
  track.files
    .map((file) =>
      [
        file.file ?? 'file not named',
        file.loaded_from ? `from ${FILE_ORIGIN_WORDS[file.loaded_from] ?? file.loaded_from}` : 'origin not recorded',
        file.rows !== null ? `${formatCount(file.rows)} row${file.rows === 1 ? '' : 's'}` : null,
        file.loaded_at ? `loaded ${formatUtcMinute(file.loaded_at)}` : null,
      ]
        .filter((part): part is string => Boolean(part))
        .join(', '),
    )
    .join('; ') || 'no file recorded';
