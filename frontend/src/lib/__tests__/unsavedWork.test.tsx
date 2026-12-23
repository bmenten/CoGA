import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { asksBeforeUnload } from '../../test/leavingPage';
import { confirmLeavingPage, discardUnsavedWork, hasUnsavedWork, useUnsavedWork } from '../unsavedWork';

const Form = () => {
  const [note, setNote] = useState('');
  useUnsavedWork(() => note !== '');
  return <input aria-label="Note" value={note} onChange={(event) => setNote(event.target.value)} />;
};

const type = (value: string) => fireEvent.change(screen.getByLabelText('Note'), { target: { value } });

describe('unsaved work', () => {
  afterEach(() => vi.restoreAllMocks());

  it('asks before the page is closed or reloaded only while a form holds unsaved input', () => {
    const { unmount } = render(<Form />);
    expect(asksBeforeUnload()).toBe(false);
    type('half a note');
    expect(asksBeforeUnload()).toBe(true);
    type('');
    expect(asksBeforeUnload()).toBe(false);
    type('half a note');
    // The form went with its save.
    unmount();
    expect(hasUnsavedWork()).toBe(false);
    expect(asksBeforeUnload()).toBe(false);
  });

  it('leaves without a question when there is nothing to lose, and as the user answers otherwise', () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    render(<Form />);
    expect(confirmLeavingPage()).toBe(true);
    expect(confirm).not.toHaveBeenCalled();
    type('half a note');
    expect(confirmLeavingPage()).toBe(false);
    confirm.mockReturnValue(true);
    expect(confirmLeavingPage()).toBe(true);
  });

  it('asks nothing more once the work is given up', () => {
    render(<Form />);
    type('half a note');
    discardUnsavedWork();
    expect(asksBeforeUnload()).toBe(false);
  });
});
