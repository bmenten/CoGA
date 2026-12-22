import { Fragment } from 'react';
import { Link } from 'react-router';

import type { KnownCnvRegionOut } from '../../lib/apiSchema.generated';
import { formatRegionSize } from '../../lib/format';
import { routePath } from '../../lib/routePath';
import { KEPT_KNOWN_CNV_HINT } from './structuralVariantRecurrence';
import type { StructuralVariant } from './structuralVariantSearch';

// The regions named on the line; the rest are counted, and named in the count's tooltip.
const SHOWN_REGIONS = 3;

/** How much of a known region an SV covers: the whole region, or its share, a sliver as "< 1 %". */
export const knownRegionCoverage = (covered: number): string => {
  if (covered >= 1) return 'whole region';
  return covered < 0.01 ? '< 1 % of the region' : `${Math.floor(covered * 100)} % of the region`;
};

/** What ClinGen holds of a known region, as the card's tooltip and the signed record word it: a
 * recurrent CNV region or a dosage-curated one, and the HI and TS scores it has. */
export const knownRegionBasis = (
  region: Pick<KnownCnvRegionOut, 'recurrent' | 'hi_score' | 'ts_score'>,
): string[] =>
  [
    region.recurrent ? 'ClinGen recurrent CNV region' : 'ClinGen dosage-curated region',
    region.hi_score !== null ? `HI ${region.hi_score}` : null,
    region.ts_score !== null ? `TS ${region.ts_score}` : null,
  ].filter((part): part is string => part !== null);

const regionLine = (region: KnownCnvRegionOut) =>
  [
    ...knownRegionBasis(region),
    `chr${region.chr}:${region.start}-${region.end} (${formatRegionSize(region.end - region.start + 1)})`,
  ].join(' · ');

/**
 * The regions by name, in the order the SV matches them (the largest share first): the
 * knowledgebase can hold one region twice, as ClinGen's recurrent region and as its dosage
 * curation a few kb apart, and the card names it once, at the larger share, its tooltip listing
 * each.
 */
const regionsByName = (regions: KnownCnvRegionOut[]): KnownCnvRegionOut[][] => {
  const byName = new Map<string, KnownCnvRegionOut[]>();
  for (const region of regions) byName.set(region.label, [...(byName.get(region.label) ?? []), region]);
  return [...byName.values()];
};

/**
 * The known CNV regions an SV's loss or gain matches (sv_known_cnv_regions), one line under its
 * heading: each region's name (`regionsByName`), to its page in the CNV explorer, and how much of
 * it the SV covers, red for the whole region; and, for an SV `kept` as one, that the search would
 * have left it out for being common. Nothing for an SV that matches none; for a loss or
 * gain on an assembly without a clinical CNV knowledgebase it says so, as no region could be
 * matched.
 */
export default function SvKnownCnvRegions({
  regions,
  copyChange,
  kept,
}: {
  regions: StructuralVariant['known_cnv_regions'];
  copyChange: StructuralVariant['copy_change'];
  kept: StructuralVariant['kept_as_known_cnv'];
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
  const named = regionsByName(regions);
  const rest = named.slice(SHOWN_REGIONS).map(([region]) => region);
  return (
    <div className="variant-card-diseases">
      <span className="variant-card-col-key">{named.length === 1 ? 'Known CNV region' : 'Known CNV regions'}</span>
      <span className="variant-card-diseases-names">
        {named.slice(0, SHOWN_REGIONS).map((same, index) => {
          const [region] = same;
          return (
            <Fragment key={region.id}>
              {index ? ' · ' : null}
              <Link
                to={routePath`/cnv-details/${region.id}`}
                className="variant-card-disease-link"
                title={same.map(regionLine).join('\n')}
              >
                {region.label}
              </Link>{' '}
              <span
                className={`variant-card-chip ${region.covered >= 1 ? 'variant-card-chip--critical' : 'variant-card-chip--strong'}`}
              >
                {knownRegionCoverage(region.covered)}
              </span>
            </Fragment>
          );
        })}
      </span>
      {rest.length ? (
        <span
          className="variant-card-empty-note"
          title={rest.map((region) => `${region.label}: ${knownRegionCoverage(region.covered)}`).join('\n')}
        >
          +{rest.length} more
        </span>
      ) : null}
      {kept ? (
        <span className="variant-card-empty-note" title={KEPT_KNOWN_CNV_HINT}>
          Kept although common
        </span>
      ) : null}
    </div>
  );
}
