import type { ApiFamilyIndication, ApiFamilyRegionOfInterest } from '../../lib/apiTypes';
import { normalizeChrom } from '../../lib/chromosomes';

// What the embryo calls and their phasing QC read on each side of the ROI
// (`pgt_embryo_calls.ROI_WINDOW_FLANK`). The review opens on that window, so the Mendelian error
// rate it shows is the one the QC verdict was made on, and a point ROI (the variant itself) shows
// the markers its call rests on.
const ROI_WINDOW_FLANK = 1_000_000;

/** The window an indication's calls and their QC read: its ROI and 1 Mb on each side. */
export const roiWindow = (roi: ApiFamilyRegionOfInterest): { start: number; end: number } => ({
  start: Math.max(0, roi.start - ROI_WINDOW_FLANK),
  end: roi.end + ROI_WINDOW_FLANK,
});

/** The family's other indications whose window overlaps this one's: their QC counts read some of
 * the same markers (the owner's decision B6 allows it, with a note). */
export const overlappingIndications = (
  indications: readonly ApiFamilyIndication[],
  indication: ApiFamilyIndication,
): ApiFamilyIndication[] => {
  const roi = indication.roi;
  if (!roi) return [];
  const window = roiWindow(roi);
  return indications.filter((other) => {
    if (other.position === indication.position || !other.roi) return false;
    if (normalizeChrom(other.roi.chr) !== normalizeChrom(roi.chr)) return false;
    const otherWindow = roiWindow(other.roi);
    return otherWindow.start <= window.end && window.start <= otherWindow.end;
  });
};
