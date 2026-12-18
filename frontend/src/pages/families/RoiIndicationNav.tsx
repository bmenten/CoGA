import React from 'react';
import { Link } from 'react-router';
import type { ApiFamilyIndication } from '../../lib/apiTypes';
import { raw, routePath } from '../../lib/routePath';
import { overlappingIndications } from './roiMarkerWindow';

interface RoiIndicationNavProps {
  familyId: string;
  indications: readonly ApiFamilyIndication[];
  /** The indication whose markers the page reviews. */
  indication: ApiFamilyIndication;
  projectQuery: string;
}

/**
 * The family's other indications with a region of interest, to review theirs instead, and a note
 * where another one's window overlaps this one's: their phasing QC counts then read some of the
 * same markers.
 */
const RoiIndicationNav: React.FC<RoiIndicationNavProps> = ({ familyId, indications, indication, projectQuery }) => {
  const reviewable = indications.filter((item) => item.roi);
  const overlapping = overlappingIndications(indications, indication);
  return (
    <>
      {reviewable.length > 1 && (
        <nav className="analysis-toolbar" aria-label="Indications">
          {reviewable.map((item) =>
            item.position === indication.position ? (
              <span key={item.position} className="badge-chip badge-chip--signature" aria-current="page">
                {item.label}
              </span>
            ) : (
              <Link
                key={item.position}
                to={routePath`/families/${familyId}/roi-markers/${item.position}${raw(projectQuery ? `?${projectQuery}` : '')}`}
                className="badge-chip badge-chip-button"
              >
                {item.label}
              </Link>
            ),
          )}
        </nav>
      )}
      {overlapping.length > 0 && (
        <p className="status-note" role="note">
          The window of {overlapping.map((item) => item.label).join(', ')} overlaps this one: their phasing QC counts
          read some of the same markers.
        </p>
      )}
    </>
  );
};

export default RoiIndicationNav;
