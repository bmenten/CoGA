// The condition a class is for: chosen in each classification dialog, shown on the card and on
// the report, live and signed.

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import api from '../../../lib/api';
import type { ClassifiedFor, GeneDiseaseLinksOut } from '../../../lib/apiSchema.generated';
import { earlierClassification, earlierClassifications } from '../../../test/earlierClassifications';
import { renderWithQueries } from '../../../test/renderWithQueries';
import { review, smallVariant } from '../../../test/variants';
import { conditionOptions, describeClassifiedFor } from '../classifiedFor';
import ClassifiedForFields from '../ClassifiedForFields';
import { ReportedCondition } from '../ReportClassification';
import SmallVariantReviewDialog from '../SmallVariantReviewDialog';
import type { SmallVariantReviewSavePayload } from '../smallVariantTypes';

vi.mock('../../../lib/api', () => ({ default: { get: vi.fn() } }));
const get = vi.mocked(api.get);

const LP = 'Likely pathogenic - class 4';
const MARFAN: ClassifiedFor = { condition: 'Marfan syndrome', condition_id: 'MONDO:0007947', inheritance: 'AD' };

const monarch = (disease_label: string, mondo_id: string, causal: boolean) => ({
  disease_label,
  mondo_id,
  causal,
  sources: ['omim'],
  monarch_url: `https://monarchinitiative.org/${mondo_id}`,
});
const LINKS: GeneDiseaseLinksOut = {
  symbol: 'GENE1',
  monarch: [monarch('Associated disorder', 'MONDO:0000009', false), monarch('Marfan syndrome', 'MONDO:0007947', true)],
  omim: [
    { label: 'MARFAN SYNDROME', omim_id: '154700', href: null },
    { label: 'Ectopia lentis', omim_id: '129600', href: null },
    { label: 'Unnumbered disorder', omim_id: null, href: null },
  ],
  inheritance: [],
  limited_dominant: [],
  dosage: null,
  dosage_release: null,
  acmg_secondary_finding: { listed: 'no', source: null } as unknown as GeneDiseaseLinksOut['acmg_secondary_finding'],
};

beforeEach(() => {
  get.mockResolvedValue({ data: [LINKS] });
});

describe('conditionOptions', () => {
  it("lists what earlier reviews name, then the gene's conditions, each name once", () => {
    const earlier = earlierClassifications(
      earlierClassification({ classified_for: { condition: 'Lens dislocation' } }),
      earlierClassification({ family_id: 'FAM3' }),
    );
    expect(conditionOptions(earlier, LINKS)).toEqual([
      { condition: 'Lens dislocation', condition_id: null },
      { condition: 'Marfan syndrome', condition_id: 'MONDO:0007947' },
      { condition: 'Ectopia lentis', condition_id: 'OMIM:129600' },
      { condition: 'Unnumbered disorder', condition_id: null },
      { condition: 'Associated disorder', condition_id: 'MONDO:0000009' },
    ]);
    expect(conditionOptions(null, undefined)).toEqual([]);
  });
});

describe('describeClassifiedFor', () => {
  it('writes the condition with its number and inheritance where given', () => {
    expect(describeClassifiedFor(MARFAN)).toBe('Marfan syndrome (MONDO:0007947), autosomal dominant');
    expect(describeClassifiedFor({ condition: 'Lens dislocation' })).toBe('Lens dislocation');
  });
});

describe('ClassifiedForFields', () => {
  const show = (nextClass: string, held: ClassifiedFor | null = null) => {
    const onChange = vi.fn<(value: ClassifiedFor | null) => void>();
    const Fields = () => {
      const [value, setValue] = useState(held);
      return (
        <ClassifiedForFields
          gene="GENE1"
          earlier={null}
          nextClass={nextClass}
          value={value}
          onChange={(next) => {
            onChange(next);
            setValue(next);
          }}
        />
      );
    };
    renderWithQueries(<Fields />);
    return onChange;
  };
  const condition = () => screen.getByRole('combobox', { name: /^Condition/ });
  const inheritance = () => screen.getByRole('combobox', { name: 'Inheritance' });

  it('gives a condition of the list its number, and keeps any other in words', async () => {
    const onChange = show(LP);
    await waitFor(() => expect(document.querySelectorAll('datalist option')).toHaveLength(4));
    expect(inheritance()).toBeDisabled();

    await userEvent.type(condition(), 'marfan syndrome');
    expect(onChange).toHaveBeenLastCalledWith({
      condition: 'marfan syndrome',
      condition_id: 'MONDO:0007947',
      inheritance: null,
    });
    expect(screen.getByText('Condition · MONDO:0007947')).toBeInTheDocument();

    await userEvent.selectOptions(inheritance(), 'Autosomal dominant');
    await userEvent.type(condition(), ', late onset');
    expect(onChange).toHaveBeenLastCalledWith({
      condition: 'marfan syndrome, late onset',
      condition_id: null,
      inheritance: 'AD',
    });

    await userEvent.clear(condition());
    expect(onChange).toHaveBeenLastCalledWith(null);
  });

  it('is asked of no variant the save leaves without a class', () => {
    show('', MARFAN);
    expect(screen.queryByRole('combobox')).toBeNull();
  });

  it("says when the gene's conditions could not be loaded", async () => {
    get.mockRejectedValue(new Error('down'));
    show(LP);
    expect(await screen.findByRole('status')).toHaveTextContent('The conditions of GENE1 could not be loaded');
  });
});

describe('the review dialog', () => {
  const open = (classified_for: ClassifiedFor | null) => {
    const onSave = vi.fn<(payload: SmallVariantReviewSavePayload) => Promise<void>>(async () => undefined);
    renderWithQueries(
      <SmallVariantReviewDialog
        members={[]}
        variant={smallVariant({
          id: 'V1',
          chr: '1',
          start: 100,
          end: 100,
          type: 'SNV',
          gene: 'GENE1',
          review: review({ variant_id: 'V1', classification: LP, classified_for }),
        })}
        tags={[]}
        onClose={vi.fn()}
        onSave={onSave}
      />,
    );
    return onSave;
  };
  const save = () => userEvent.click(screen.getByRole('button', { name: 'Save review' }));

  it('sends the stored condition back, a new one, or none once cleared', async () => {
    const onSave = open(MARFAN);
    await save();
    expect(onSave.mock.calls[0][0].classified_for).toEqual(MARFAN);

    await userEvent.clear(screen.getByRole('combobox', { name: /^Condition/ }));
    await save();
    expect(onSave.mock.calls[1][0].classified_for).toBeNull();
  });
});

describe('ReportedCondition', () => {
  const show = (shown: string | null, classifiedFor: ClassifiedFor | null) =>
    render(<ReportedCondition shown={shown} classifiedFor={classifiedFor} missing="No condition." />).container;

  it('names the condition of any class, and its absence for a class 4 or 5 alone', () => {
    expect(show('VUS - class 3', MARFAN)).toHaveTextContent(
      'Classified for Marfan syndrome (MONDO:0007947), autosomal dominant.',
    );
    expect(show(LP, null)).toHaveTextContent('No condition.');
    expect(show('Pathogenic - class 5', null)).toHaveTextContent('No condition.');
    expect(show('VUS - class 3', null)).toBeEmptyDOMElement();
    expect(show(null, null)).toBeEmptyDOMElement();
  });
});
