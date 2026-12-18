import React from 'react';
import type { ApiFamilyRegionOfInterest } from '../../lib/apiTypes';
import type { ViewerIndication } from './viewerIndications';
import { formatRoiCoordinates } from './viewerShared';

interface IndicationRoiChipsProps {
  indications: readonly ViewerIndication[];
  /** Takes the view to the region. */
  onJump: (roi: ApiFamilyRegionOfInterest) => void;
}

/** The family's regions of interest to jump to: one chip per indication with a region on the
 * assembly shown, named by its indication. */
const IndicationRoiChips: React.FC<IndicationRoiChipsProps> = ({ indications, onJump }) => (
  <>
    {indications.map(({ position, label, region }) =>
      region ? (
        <button
          key={position}
          type="button"
          className="badge-chip badge-chip--signature badge-chip-button"
          onClick={() => onJump(region)}
          title={`Go to the region of interest of ${label}`}
        >
          {label} · ROI {region.label} · {formatRoiCoordinates(region)}
        </button>
      ) : null,
    )}
  </>
);

export default IndicationRoiChips;
