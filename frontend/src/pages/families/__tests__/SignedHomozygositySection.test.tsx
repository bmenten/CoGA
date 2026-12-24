import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import { SIGNED_HOMOZYGOSITY } from '../../../test/signedAnalysisFixture';
import SignedHomozygositySection from '../SignedHomozygositySection';
import { describeReportSections } from '../reportContentSections';

// The signed record's homozygous stretches and parental origin (family_homozygosity): the same
// sentences as the Sample QC panel, without a link to any page, and the section named where the
// sign-out check lists what changed.

describe('the signed homozygosity section', () => {
  it('shows each member’s stretches, the regions and the limits, and opens no region', () => {
    render(
      <MemoryRouter>
        <SignedHomozygositySection section={{ state: 'recorded', value: SIGNED_HOMOZYGOSITY }} version={3} />
      </MemoryRouter>,
    );

    expect(
      screen.getByRole('heading', { name: 'Homozygous stretches and parental origin' }),
    ).toBeInTheDocument();
    expect(screen.getByText(/1 homozygous stretch of 5 Mb or more/)).toBeInTheDocument();
    expect(screen.getByRole('note')).toHaveTextContent('Possible uniparental disomy.');
    expect(screen.getByText(/Provisional limits:/)).toHaveTextContent('a stretch where at least 5.00 Mb was read');
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('says that the section could not be read, and names it among the changed sections', () => {
    render(
      <MemoryRouter>
        <SignedHomozygositySection
          section={{ state: 'unavailable', reason: 'The homozygous stretches could not be read.' }}
          version={2}
        />
      </MemoryRouter>,
    );

    expect(screen.getByRole('note')).toHaveTextContent(
      'Not captured: the homozygous stretches and the parental origin could not be read when version 2 was signed',
    );
    expect(describeReportSections({ changed_sections: ['homozygosity'], changed_indications: [], changed_copy_number: false, changed_conclusions: false })).toBe(
      'homozygous stretches and parental origin',
    );
  });
});
