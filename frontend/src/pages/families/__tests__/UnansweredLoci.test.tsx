import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { UnansweredLociOut, UnansweredLocusOut } from '../../../lib/apiSchema.generated';
import UnansweredLoci from '../UnansweredLoci';

// The repeat loci and Paraphase regions without an answer: named with who has none and why, so
// that their absence is not read as a normal result.

const locus = (name: string, disease: string, gaps: Partial<UnansweredLocusOut>): UnansweredLocusOut => ({
  locus_id: name,
  name,
  genes: [name],
  disease,
  no_call: [],
  not_in_file: [],
  ...gaps,
});

const unanswered = (overrides: Partial<UnansweredLociOut> = {}): UnansweredLociOut => ({
  loci: [
    locus('FMR1', 'Fragile X syndrome', { no_call: ['PROBAND'], not_in_file: ['MOTHER'] }),
    locus('FXN', 'Friedreich ataxia', { not_in_file: ['MOTHER', 'PROBAND'] }),
    locus('HTT', 'Huntington disease', { not_in_file: ['MOTHER', 'PROBAND'] }),
  ],
  weak_evidence_loci: [locus('TBX1', 'Tetralogy of Fallot', { not_in_file: ['PROBAND'] })],
  without_calls: ['FATHER1'],
  targeted: false,
  ...overrides,
});

const TARGETED = /reads only its target regions deeply, so a locus outside them can have no call/;

describe('UnansweredLoci', () => {
  it('names each locus once, under who has no answer there and why', () => {
    render(<UnansweredLoci kind="repeat" unanswered={unanswered()} />);

    const list = screen.getByRole('group', { name: 'repeat loci without an answer' });
    expect(list).toHaveTextContent('No answer at 4 repeat loci. This is not a normal result.');
    const [named] = within(list).getAllByRole('list');
    expect(within(named).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'PROBAND: no call; MOTHER: not in the file under a name CoGA knows — FMR1 (Fragile X syndrome)',
      'MOTHER and PROBAND: not in the file under a name CoGA knows — ' +
        'FXN (Friedreich ataxia); HTT (Huntington disease)',
    ]);
    expect(list).toHaveTextContent('FATHER1 has no repeat calls.');
    expect(list).not.toHaveTextContent(TARGETED);
  });

  it('gives the loci with weaker evidence as a number that opens to their names', () => {
    render(<UnansweredLoci kind="repeat" unanswered={unanswered()} />);

    const summary = screen.getByText('1 with less than moderate evidence that they cause disease');
    const weak = summary.closest('details') as HTMLDetailsElement;
    expect(weak.open).toBe(false);
    expect(weak).toHaveTextContent('TBX1 (Tetralogy of Fallot)');
  });

  it('says that an assay reading only its targets can have no call outside them', () => {
    render(<UnansweredLoci kind="repeat" unanswered={unanswered({ targeted: true })} />);
    expect(screen.getByText(TARGETED)).toBeInTheDocument();
  });

  it('says when every region gave an answer, and still who has no result', () => {
    render(
      <UnansweredLoci
        kind="paraphase"
        unanswered={unanswered({ loci: [], weak_evidence_loci: [], without_calls: ['FATHER1', 'MOTHER'], targeted: true })}
      />,
    );
    const list = screen.getByRole('group', { name: 'Paraphase regions without an answer' });
    expect(list.textContent).toBe(
      'Every Paraphase region of the catalogue gave an answer in each member with Paraphase results.' +
        'FATHER1 and MOTHER have no Paraphase results.',
    );
  });

  it('says that a family without a call has none', () => {
    render(<UnansweredLoci kind="repeat" unanswered={null} />);
    expect(screen.getByText('This family has no repeat calls.')).toBeInTheDocument();
  });
});
