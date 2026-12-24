import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { SnapshotGeneCoverage } from '../../../lib/apiSchema.generated';
import { SIGNED_GENE_COVERAGE } from '../../../test/signedAnalysisFixture';
import GeneCoverageSection from '../SignedGeneCoverageSection';
import { describeReportSections } from '../reportContentSections';

// The signed record's gene coverage (gene_coverage.gene_coverage_record): which genes each member
// was not read deep enough in, and against which depths; and why there is none to show.

const show = (value: SnapshotGeneCoverage) =>
  render(<GeneCoverageSection section={{ state: 'recorded', value }} version={3} />);

describe('the signed gene coverage', () => {
  it('names each gene that was partly or not assessed, with its depth and the limits', () => {
    show(SIGNED_GENE_COVERAGE);
    expect(screen.getByRole('heading', { name: 'Gene coverage' })).toBeInTheDocument();
    expect(screen.getByText(/every region at 20x or more \(set in QC profile long_read_wgs\)/)).toHaveTextContent(
      'no region at 10x or more (provisional)',
    );
    const [proband] = screen.getAllByRole('listitem');
    expect(proband).toHaveTextContent('PROBAND: 117 of 120 genes assessed. Read from PROBAND.regions.bed.gz');
    expect(proband).toHaveTextContent('GENEA (lowest 14x, mean 21.5x), GENEB (lowest 22x, mean 24x, 80% of its exons measured)');
    expect(proband).toHaveTextContent('Not assessed (1)GENEC');
    expect(screen.getByText('No depth per gene was delivered for MOTHER.')).toBeInTheDocument();
  });

  it('opens a list of a panel’s length, and keeps a longer one closed under its count', () => {
    const [sample] = SIGNED_GENE_COVERAGE.samples;
    show({
      ...SIGNED_GENE_COVERAGE,
      samples: [{ ...sample, not_assessed: Array.from({ length: 301 }, (_, index) => `GENE${index}`) }],
    });
    expect(screen.getByText('Partly assessed (2)').closest('details')).toHaveAttribute('open');
    expect(screen.getByText('Not assessed (301)').closest('details')).not.toHaveAttribute('open');
  });

  it.each([
    [{ samples: [], without_depth: ['PROBAND'] }, /delivered no depth per gene: this record does not say which genes/],
    [{ gene_count: 0 }, 'The analysis applied no gene panel whose genes could be read for their depth.'],
    [{ missing_panels: ['Panel C version 1'] }, /no longer held the genes of Panel C version 1/],
  ])('says why it names no gene (%#)', (overrides, said) => {
    show({ ...SIGNED_GENE_COVERAGE, ...overrides });
    expect(screen.getByText(said)).toBeInTheDocument();
  });

  it('says it was not captured when it could not be read at sign-out', () => {
    render(
      <GeneCoverageSection
        section={{ state: 'unavailable', reason: "The depth over the panels' genes could not be read." }}
        version={3}
      />,
    );
    expect(screen.getByRole('note')).toHaveTextContent(
      "Not captured: the depth over the panels’ genes could not be read when version 3 was signed (The depth over the panels' genes could not be read.).",
    );
  });

  it('is named by the sign-out check when it changed', () => {
    expect(describeReportSections({ changed_sections: ['gene_coverage'], changed_indications: [], changed_copy_number: false, changed_conclusions: false })).toBe('gene coverage');
  });
});
