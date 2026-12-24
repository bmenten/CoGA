import React from 'react';
import { Link } from 'react-router';

import type {
  FamilyHomozygosityOut,
  HomozygosityLimitsOut,
  HomozygousStretchOut,
  MemberHomozygosityOut,
  TrioOriginOut,
} from '../../lib/apiSchema.generated';
import { formatRegionSize } from '../../lib/format';
import HomozygosityStrip from './HomozygosityStrip';

/** A region of the genome, and the page that shows it: none in a signed record. */
type Region = Pick<HomozygousStretchOut, 'chromosome' | 'start' | 'end'>;
type RegionPath = (region: Region) => string;

const describeRegion = ({ chromosome, start, end }: Region): string =>
  `${chromosome}:${start.toLocaleString('en-US')}-${end.toLocaleString('en-US')}`;

// The finding is sensitive: a click is recorded in the UI events by a fixed name, never by the
// region or the sample its text names.
const RegionName: React.FC<{ region: Region; regionPath?: RegionPath }> = ({ region, regionPath }) =>
  regionPath ? (
    <Link to={regionPath(region)} data-audit-label="Region of the parental origin or a homozygous stretch">
      {describeRegion(region)}
    </Link>
  ) : (
    <>{describeRegion(region)}</>
  );

const percent = (share: number): string => `${(share * 100).toFixed(1)}%`;

/** The limits the genotypes were read with, in one sentence: provisional, and frozen with a signed reading. */
const describeLimits = (limits: HomozygosityLimitsOut): string =>
  `Provisional limits: SNVs that passed the caller’s filter, with genotype quality ${limits.min_genotype_quality} and ` +
  `${limits.min_depth} reads or more; a stretch where at least ${formatRegionSize(limits.min_length)} was read and ` +
  `${percent(limits.min_homozygous_share)} of the SNVs are homozygous; one parent’s alleles alone at ` +
  `${percent(limits.min_one_parent_share)} of at least ${limits.min_one_parent_sites} sites over the same length; ` +
  `a deletion below ${limits.max_deletion_depth} of the genome’s depth.`;

const StretchTable: React.FC<{ member: MemberHomozygosityOut; regionPath?: RegionPath }> = ({ member, regionPath }) => (
  <details>
    <summary data-audit-label="Homozygous stretches of a member">
      {member.sample_id}: {member.stretches.length} stretch{member.stretches.length === 1 ? '' : 'es'}
    </summary>
    <div className="data-table-shell overflow-x-auto">
      <table className="depth-table" aria-label={`Homozygous stretches of ${member.sample_id}`}>
        <thead>
          <tr>
            <th scope="col">Region</th>
            <th scope="col">Size</th>
            <th scope="col">Heterozygous SNVs</th>
            <th scope="col">Depth, genome = 1</th>
          </tr>
        </thead>
        <tbody>
          {member.stretches.map((stretch) => (
            <tr key={describeRegion(stretch)}>
              <th scope="row">
                <RegionName region={stretch} regionPath={regionPath} />
              </th>
              <td>{formatRegionSize(stretch.end - stretch.start + 1)}</td>
              <td>{percent(stretch.het_share)}</td>
              <td>{stretch.depth_ratio?.toFixed(2) ?? 'not given'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  </details>
);

const TrioOrigin: React.FC<{ trio: TrioOriginOut; regionPath?: RegionPath }> = ({ trio, regionPath }) => (
  <li>
    <strong>{trio.child}</strong>, child of {trio.father} and {trio.mother}: {trio.message}
    {trio.regions.map((region) => (
      <p
        key={describeRegion(region)}
        role="note"
        className={`status-note${region.reading === 'possible_upd' ? ' status-note--warning' : ''}`}
      >
        <strong>{region.reading === 'possible_upd' ? 'Possible uniparental disomy.' : 'Possible deletion.'}</strong>{' '}
        {region.message}
        {regionPath ? (
          <>
            {' '}
            <RegionName region={region} regionPath={regionPath} />
          </>
        ) : null}
      </p>
    ))}
  </li>
);

/**
 * A family's homozygous stretches and parental origin (`family_homozygosity.py`), as the Sample QC
 * page shows them and as a signed version froze them. The sentences are the server's, so both read
 * alike; `regionPath` opens a region in the chromosome view, which a signed record does not offer.
 */
const HomozygosityReading: React.FC<{ reading: FamilyHomozygosityOut; regionPath?: RegionPath }> = ({
  reading,
  regionPath,
}) =>
  reading.status === 'not_assessed' ? (
    <p className="report-paragraph">{reading.message}</p>
  ) : (
    <>
      <h3 className="font-semibold">Homozygous stretches</h3>
      <ul className="homozygosity-members">
        {reading.members.map((member) => (
          <li key={member.sample_id}>
            <strong>{member.sample_id}</strong>: {member.message}
            {member.read_length > 0 ? <HomozygosityStrip member={member} lengths={reading.chromosome_lengths} /> : null}
            {member.relatedness ? <p className="table-subtle">{member.relatedness}</p> : null}
            {member.warning ? (
              <p role="note" className="status-note status-note--warning">
                {member.warning}
              </p>
            ) : null}
            {member.stretches.length ? <StretchTable member={member} regionPath={regionPath} /> : null}
          </li>
        ))}
      </ul>
      <p className="table-subtle">{reading.expected}</p>
      <h3 className="font-semibold">Parental origin</h3>
      {reading.trios.length ? (
        <ul className="homozygosity-members">
          {reading.trios.map((trio) => (
            <TrioOrigin key={`${trio.child}|${trio.father}|${trio.mother}`} trio={trio} regionPath={regionPath} />
          ))}
        </ul>
      ) : (
        <p className="report-paragraph">Not read: no member has both parents sampled.</p>
      )}
      <p className="status-note">{reading.not_shown}</p>
      <p className="table-subtle">{describeLimits(reading.limits)}</p>
    </>
  );

export default HomozygosityReading;
