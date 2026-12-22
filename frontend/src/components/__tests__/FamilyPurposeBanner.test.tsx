import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import FamilyPurposeBanner from '../FamilyPurposeBanner';

describe('FamilyPurposeBanner', () => {
  it.each([
    ['control', 'Control family.'],
    ['eqa', 'External quality assessment (EQA) family.'],
    ['training', 'Training family.'],
  ] as const)('says that a family for %s is no patient’s and counts in no recurrence', (purpose, name) => {
    render(<FamilyPurposeBanner purpose={purpose} />);
    expect(screen.getByRole('note')).toHaveTextContent(
      `${name} It is no patient's: its variants count in no recurrence, and its classifications are not shown in other families.`,
    );
  });

  it('says nothing of a patient family, nor before the family is read', () => {
    const { rerender } = render(<FamilyPurposeBanner purpose="patient" />);
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
    rerender(<FamilyPurposeBanner />);
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
  });
});
