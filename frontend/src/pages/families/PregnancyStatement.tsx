import React from 'react';
import type { PregnancyOut } from '../../lib/apiSchema.generated';
import { pregnancyOf } from '../../lib/familyAnalyses';

/**
 * Whether a NIPT's pregnancy lies within the population the test is validated for, with every fact
 * it is read from, as the server says it: a warning when it is outside or not known to be within.
 * Only shown (the owner's decision of 2026-12-23): it changes no result and holds no sign-out.
 */
const PregnancyStatement: React.FC<{ pregnancy: PregnancyOut; children?: React.ReactNode }> = ({
  pregnancy,
  children,
}) => (
  <p
    className={pregnancy.population === 'within' ? 'status-note' : 'status-note status-note--warning'}
    role="note"
    data-testid="pregnancy-statement"
  >
    <strong>Pregnancy {pregnancyOf(pregnancy.analysis)}.</strong> {pregnancy.statement}
    {children}
  </p>
);

export default PregnancyStatement;
