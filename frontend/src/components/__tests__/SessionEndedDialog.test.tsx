import { QueryClientProvider, useQuery } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import api, { endExpiredSession } from '../../lib/api';
import { getAuthToken, getStoredUsername, keepIdleMinutes, persistSession } from '../../lib/auth';
import { createTestQueryClient } from '../../test/createTestQueryClient';
import { inAnotherTab } from '../../test/otherTab';
import ModalDialog from '../ModalDialog';
import SessionEndedDialog from '../SessionEndedDialog';

const [token, next] = ['first', 'next'].map((part) => [part, 'session'].join('-'));

const page = () => ({ pathname: '/families/F1', search: '', hash: '', replace: vi.fn() });

const refuseSession = (location = page()) => {
  act(() => endExpiredSession(location));
  return location;
};

describe('SessionEndedDialog', () => {
  beforeEach(() => {
    localStorage.clear();
    keepIdleMinutes(60);
    persistSession(token, 'analyst@example.org', 'analyst');
    render(
      <>
        <ModalDialog label="Classify" onClose={() => undefined}>
          <textarea aria-label="Note" />
        </ModalDialog>
        <SessionEndedDialog />
      </>,
    );
  });
  afterEach(() => localStorage.clear());

  const writeNote = () => fireEvent.change(screen.getByLabelText('Note'), { target: { value: 'half a note' } });

  it('sends a page without unsaved work to sign in', () => {
    const location = refuseSession();
    expect(location.replace).toHaveBeenCalledWith('/login?next=%2Ffamilies%2FF1');
    expect(screen.queryByRole('dialog', { name: 'Your session has ended' })).not.toBeInTheDocument();
  });

  it('keeps a page with unsaved work, and says when the same account is signed in again', () => {
    writeNote();
    const location = refuseSession();

    expect(location.replace).not.toHaveBeenCalled();
    expect(getAuthToken()).toBeNull();
    // The account stays known, so that a sign-in of another one ends this page.
    expect(getStoredUsername()).toBe('analyst@example.org');
    const dialog = screen.getByRole('dialog', { name: 'Your session has ended' });
    expect(dialog).toHaveTextContent('Sign in again in a new tab with the same account');
    expect(screen.getByRole('link', { name: 'Sign in in a new tab' })).toHaveAttribute('target', '_blank');

    inAnotherTab(() => persistSession(next, 'analyst@example.org', 'analyst'));

    expect(screen.getByRole('dialog', { name: 'You are signed in again' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Back to my changes' }));
    expect(screen.getByLabelText('Note')).toHaveValue('half a note');
    expect(getAuthToken()).toBe(next);
  });

  it('keeps the page when a read of its data is refused, and reads it once signed in again', async () => {
    const adapter = api.defaults.adapter;
    let answer: () => unknown = () => ({ response: { status: 401 } });
    api.defaults.adapter = async (config) => {
      const given = answer();
      if (given instanceof Object && 'response' in given) throw Object.assign(new Error('refused'), { config, ...given });
      return { data: given, status: 200, statusText: 'OK', headers: {}, config };
    };
    // A page as the family pages are: a failed read takes the place of what it held.
    const FamilyPage = () => {
      const { data, isError, refetch } = useQuery({
        queryKey: ['family', 'F1'],
        queryFn: async () => (await api.get<string>('/families/F1')).data,
        initialData: 'as it was',
      });
      return isError ? (
        <p>Could not load the family</p>
      ) : (
        <>
          <p>Family {data}</p>
          <button type="button" onClick={() => void refetch()}>
            Read again
          </button>
          <ModalDialog label="Review" onClose={() => undefined}>
            <textarea aria-label="Review note" />
          </ModalDialog>
        </>
      );
    };
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <FamilyPage />
      </QueryClientProvider>,
    );
    fireEvent.change(screen.getByLabelText('Review note'), { target: { value: 'half a review' } });

    fireEvent.click(screen.getByRole('button', { name: 'Read again' }));
    expect(await screen.findByRole('dialog', { name: 'Your session has ended' })).toBeInTheDocument();
    expect(screen.getByText('Family as it was')).toBeInTheDocument();

    answer = () => 'as it is';
    inAnotherTab(() => persistSession(next, 'analyst@example.org', 'analyst'));
    expect(await screen.findByText('Family as it is')).toBeInTheDocument();
    expect(screen.getByLabelText('Review note')).toHaveValue('half a review');
    api.defaults.adapter = adapter;
  });

  it('covers the page of a locked session until the same account is signed in again', () => {
    document.title = 'FAM1 · Small variants · CoGA';
    writeNote();
    // Ended first, as an expiry is, and unused since.
    refuseSession();
    expect(screen.getByLabelText('Note')).toBeVisible();
    localStorage.setItem('last_use', String(Date.now() - 60 * 60_000));
    refuseSession();

    // Found by its role, so shown, while the document around it is not.
    const dialog = screen.getByRole('dialog', { name: 'CoGA is locked' });
    expect(dialog.parentElement).toHaveClass('modal-backdrop--opaque');
    expect(screen.getByLabelText('Note')).not.toBeVisible();
    expect(document.title).toBe('CoGA is locked');
    // No way back to the work without a sign-in.
    expect(screen.queryByRole('button', { name: 'Back to my changes' })).not.toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: 'CoGA is locked' })).toBeInTheDocument();
    // The key that wakes the computer, or came a moment too late to keep the session, lands on the
    // way to sign in, never on the button that gives the work up.
    const signIn = screen.getByRole('link', { name: 'Sign in in a new tab' });
    expect(signIn).toHaveAttribute('href', '/login');
    expect(signIn).toHaveFocus();

    inAnotherTab(() => persistSession(next, 'analyst@example.org', 'analyst'));

    fireEvent.click(screen.getByRole('button', { name: 'Back to my changes' }));
    expect(screen.getByLabelText('Note')).toBeVisible();
    expect(screen.getByLabelText('Note')).toHaveValue('half a note');
    expect(document.title).toBe('FAM1 · Small variants · CoGA');
  });

  it('stays covered at a sign-in of another account, which ends the page (Layout)', () => {
    writeNote();
    localStorage.setItem('last_use', String(Date.now() - 60 * 60_000));
    refuseSession();

    inAnotherTab(() => persistSession(next, 'colleague@example.org', 'analyst'));

    expect(screen.getByRole('dialog', { name: 'CoGA is locked' })).toBeInTheDocument();
    expect(screen.getByLabelText('Note')).not.toBeVisible();
  });

  it('goes back to the work, and asks again at the next refused save', () => {
    writeNote();
    refuseSession();
    fireEvent.click(screen.getByRole('button', { name: 'Back to my changes' }));
    expect(screen.queryByRole('dialog', { name: 'Your session has ended' })).not.toBeInTheDocument();
    refuseSession();
    expect(screen.getByRole('dialog', { name: 'Your session has ended' })).toBeInTheDocument();
  });
});
