import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import GeneNameNotes from '../GeneNameNotes';

const read = { text: 'GBA is a former name of GBA1: the search reads GBA1.', warning: false };
const unknown = { text: 'FOO1: no gene has this name, so it is searched as typed only.', warning: true };

describe('GeneNameNotes', () => {
  it('says the names not read as a gene first, as a warning', () => {
    render(<GeneNameNotes notes={[read, unknown]} />);
    const note = screen.getByRole('note', { name: 'Gene names read' });
    expect(note).toHaveClass('status-note--warning');
    expect([...note.children].map((line) => line.textContent)).toEqual([unknown.text, read.text]);
  });

  it('says a name read as a gene quietly, and nothing for present symbols', () => {
    const { rerender } = render(<GeneNameNotes notes={[read]} />);
    expect(screen.getByRole('note')).not.toHaveClass('status-note--warning');
    rerender(<GeneNameNotes notes={[]} />);
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
  });

  it('folds the lines of a long gene list after the first six', () => {
    render(
      <GeneNameNotes notes={Array.from({ length: 8 }, (_, index) => ({ text: `OLD${index}`, warning: false }))} />,
    );
    const folded = screen.getByText('2 more gene names').closest('details') as HTMLElement;
    expect(within(folded).getByText('OLD7')).toBeInTheDocument();
    expect(within(folded).queryByText('OLD5')).not.toBeInTheDocument();
  });
});
