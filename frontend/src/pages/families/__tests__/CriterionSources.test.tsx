// What a criterion rests on: the analyst's note and the publications, given in the dialogs and
// shown with the criterion.

import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import type { AcmgSelection } from '../../../lib/acmg';
import { AcmgCriterionSourceFields, PmidsInput } from '../CriterionSources';
import { ReportCriteriaList } from '../ReportClassification';

describe('PmidsInput', () => {
  it('records the numbers it reads and names what it does not save', async () => {
    const onChange = vi.fn();
    render(<PmidsInput code="PS3" pmids={['12345678']} onChange={onChange} />);
    const input = screen.getByRole('textbox', { name: 'Publications for PS3' });
    expect(input).toHaveValue('12345678');
    expect(screen.queryByRole('alert')).toBeNull();

    await userEvent.type(input, ', PMC9');
    expect(onChange).toHaveBeenLastCalledWith(['12345678']);
    expect(input).toHaveValue('12345678, PMC9');
    expect(input).toBeInvalid();
    expect(screen.getByRole('alert')).toHaveTextContent('Not a PubMed number, not saved: PMC9');
  });
});

describe('AcmgCriterionSourceFields', () => {
  const selection = (code: AcmgSelection['code'], accepted: boolean): AcmgSelection => ({
    code,
    accepted,
    strength: 'strong',
    autoSuggested: false,
  });

  it('asks a note and publications of each checked criterion alone', async () => {
    const Fields = () => {
      const [selections, setSelections] = useState({
        PM2: selection('PM2', false),
        PS3: selection('PS3', true),
        PVS1: selection('PVS1', true),
      });
      return (
        <AcmgCriterionSourceFields
          selections={selections}
          onChange={(code, sources) =>
            setSelections((current) => ({ ...current, [code]: { ...current[code as 'PS3'], ...sources } }))
          }
        />
      );
    };
    render(<Fields />);
    const rows = screen.getAllByRole('listitem');
    // In the catalogue's order.
    expect(rows.map((row) => within(row).getAllByRole('textbox')[0].getAttribute('aria-label'))).toEqual([
      'Note for PVS1',
      'Note for PS3',
    ]);
    await userEvent.type(screen.getByRole('textbox', { name: 'Note for PS3' }), 'Assay.');
    expect(screen.getByRole('textbox', { name: 'Note for PS3' })).toHaveValue('Assay.');
    expect(screen.getByRole('textbox', { name: 'Note for PVS1' })).toHaveValue('');
  });

  it('is nothing without a checked criterion', () => {
    const { container } = render(
      <AcmgCriterionSourceFields selections={{ PM2: selection('PM2', false) }} onChange={vi.fn()} />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe('ReportCriteriaList', () => {
  it("writes the evidence, the analyst's note and each publication as a link", () => {
    render(
      <ReportCriteriaList
        criteria={[
          {
            code: 'PS3',
            name: 'Functional studies',
            description: 'Supportive of a damaging effect.',
            direction: 'pathogenic',
            strengthLabel: 'Strong',
            evidence: 'Assay reported.',
            note: 'Reduced channel current.',
            pmids: ['12345678'],
          },
        ]}
      />,
    );
    expect(screen.getByRole('listitem')).toHaveTextContent(
      'Functional studies. Supportive of a damaging effect. Evidence: Assay reported. Reduced channel current. PMID 12345678',
    );
    expect(screen.getByRole('link', { name: 'PMID 12345678' })).toHaveAttribute(
      'href',
      'https://pubmed.ncbi.nlm.nih.gov/12345678/',
    );
  });
});
