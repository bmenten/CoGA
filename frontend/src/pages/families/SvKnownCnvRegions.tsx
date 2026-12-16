import { Fragment } from 'react';
import { Link } from 'react-router';

import type { KnownCnvRegionOut } from '../../lib/apiSchema.generated';
import { formatRegionSize } from '../../lib/format';
import { routePath } from '../../lib/routePath';
import type { StructuralVariant } from './structuralVariantSearch';

// The regions named on the line; the rest are counted, and named in the count's tooltip.
const SHOWN_REGIONS = 3;

/** How much of a known region an SV covers: the whole region, or its share, a sliver as "< 1 %". */
export const knownRegionCoverage = (covered: number): string => {
  if (covered >= 1) return 'whole region';
  return covered < 0.01 ? '< 1 % of the region' : `${Math.floor(covered * 100)} % of the region`;
};

const regionTitle = (region: KnownCnvRegionOut) =>
  [
    region.recurrent ? 'ClinGen recurrent CNV region' : 'ClinGen dosage-curated region',
    typeof region.hi_score === 'number' ? `HI ${region.hi_score}` : null,
    typeof region.ts_score === 'number' ? `TS ${region.ts_score}` : null,
    `chr${region.chr}:${region.start}-${region.end} (${formatRegionSize(region.end - region.start + 1)})`,
  ]
    .filter((part): part is string => part !== null)
    .join(' · ');

/**
 * The known CNV regions an SV's loss or gain matches (sv_known_cnv_regions), one line under its
 * heading: each region's name, to its page in the CNV explorer, and how much of it the SV covers,
 * red for the whole region. Nothing for an SV that matches none; for a loss or gain on an assembly
 * without a clinical CNV knowledgebase it says so, as no region could be matched.
 */
export default function SvKnownCnvRegions({
  regions,
  copyChange,
}: {
  regions: StructuralVariant['known_cnv_regions'];
  copyChange: StructuralVariant['copy_change'];
}) {
  if (!regions) {
    return copyChange ? (
      <div className="variant-card-diseases">
        <span className="variant-card-col-key">Known CNV regions</span>
        <span className="variant-card-empty-note">No clinical CNV knowledgebase for this assembly</span>
      </div>
    ) : null;
  }
  if (!regions.length) return null;
  const rest = regions.slice(SHOWN_REGIONS);
  return (
    <div className="variant-card-diseases">
      <span className="variant-card-col-key">{regions.length === 1 ? 'Known CNV region' : 'Known CNV regions'}</span>
      <span className="variant-card-diseases-names">
        {regions.slice(0, SHOWN_REGIONS).map((region, index) => (
          <Fragment key={region.id}>
            {index ? ' · ' : null}
            <Link
              to={routePath`/cnv-details/${region.id}`}
              className="variant-card-disease-link"
              title={regionTitle(region)}
            >
              {region.label}
            </Link>{' '}
            <span
              className={`variant-card-chip ${region.covered >= 1 ? 'variant-card-chip--critical' : 'variant-card-chip--strong'}`}
            >
              {knownRegionCoverage(region.covered)}
            </span>
          </Fragment>
        ))}
      </span>
      {rest.length ? (
        <span
          className="variant-card-empty-note"
          title={rest.map((region) => `${region.label}: ${knownRegionCoverage(region.covered)}`).join('\n')}
        >
          +{rest.length} more
        </span>
      ) : null}
    </div>
  );
}
