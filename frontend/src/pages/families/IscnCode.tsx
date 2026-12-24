import React, { Fragment } from 'react';

/**
 * An SV's ISCN code, its technique and assembly (`seq[GRCh38]`) quieter than the rest. In a
 * narrow column it wraps after its bands or its start, never inside a coordinate.
 */
const IscnCode: React.FC<{ iscn: string }> = ({ iscn }) => {
  const [prefix, code] = iscn.split(' ', 2);
  return (
    <span className="sv-iscn">
      <span className="sv-iscn-prefix">{prefix}</span>
      {code.split(/(?<=[(_])/).map((part, index) => (
        <Fragment key={part}>
          {index ? <wbr /> : null}
          {part}
        </Fragment>
      ))}
    </span>
  );
};

export default IscnCode;
