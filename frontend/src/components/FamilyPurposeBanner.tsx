import React from 'react';
import { type FamilyPurpose, NOT_A_PATIENT } from '../lib/familyPurpose';

/**
 * "Control family" — on every page and report of a family that is no patient's, so its analysis is
 * never read as a patient's, and its reader knows that no count of CoGA's families holds it.
 */
const FamilyPurposeBanner: React.FC<{ purpose?: FamilyPurpose }> = ({ purpose }) =>
  !purpose || purpose === 'patient' ? null : (
    <div className="family-purpose-banner" role="note">
      <strong>{NOT_A_PATIENT[purpose]}</strong> It is no patient&apos;s: its variants count in no
      recurrence, and its classifications are not shown in other families.
    </div>
  );

export default FamilyPurposeBanner;
