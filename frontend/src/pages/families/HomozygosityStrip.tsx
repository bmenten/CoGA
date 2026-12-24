import React from 'react';

import type { MemberHomozygosityOut } from '../../lib/apiSchema.generated';
import { compareChromosomes } from '../../lib/chromosomes';

const share = (length: number, of: number): string => `${((100 * length) / of).toFixed(3)}%`;

/** The autosomes side by side, each as wide as it is long, with the member's homozygous stretches
 * filled in and an autosome that was not read hatched. Nothing without the assembly's lengths. */
const HomozygosityStrip: React.FC<{ member: MemberHomozygosityOut; lengths: Record<string, number> }> = ({
  member,
  lengths,
}) => {
  const chromosomes = Object.keys(lengths).sort(compareChromosomes);
  if (!chromosomes.length) return null;
  return (
    <div
      className="homozygosity-strip"
      role="img"
      aria-label={`Homozygous stretches of ${member.sample_id} along the autosomes: ${member.message}`}
    >
      {chromosomes.map((name) => (
        <div key={name} className="homozygosity-strip-chromosome" style={{ flexGrow: lengths[name] }}>
          <div className={`homozygosity-strip-bar${member.not_read.includes(name) ? ' homozygosity-strip-bar--not-read' : ''}`}>
            {member.stretches
              .filter((stretch) => stretch.chromosome === name)
              .map((stretch) => (
                <span
                  key={stretch.start}
                  style={{
                    left: share(stretch.start - 1, lengths[name]),
                    width: share(stretch.end - stretch.start + 1, lengths[name]),
                  }}
                />
              ))}
          </div>
          <span className="homozygosity-strip-name">{name}</span>
        </div>
      ))}
    </div>
  );
};

export default HomozygosityStrip;
