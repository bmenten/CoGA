import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createMemoryRouter, Link, Outlet, RouterProvider, useNavigate } from 'react-router';

import ModalDialog from '../ModalDialog';
import UnsavedWorkGuard from '../UnsavedWorkGuard';

const FamilyPage = () => {
  const navigate = useNavigate();
  const [open, setOpen] = useState(true);
  return (
    <>
      <h1>Family page</h1>
      <Link to="/dashboard">Dashboard</Link>
      <Link to="/families/F1?page=2">Page 2</Link>
      <Link to="/login">Sign-in</Link>
      {open && (
        <ModalDialog label="Classify" onClose={() => setOpen(false)}>
          <textarea aria-label="Note" />
          <button
            type="button"
            onClick={() => {
              setOpen(false);
              navigate('/dashboard');
            }}
          >
            Save and leave
          </button>
        </ModalDialog>
      )}
    </>
  );
};

const renderApp = () => {
  const router = createMemoryRouter(
    [
      {
        element: (
          <>
            <UnsavedWorkGuard />
            <Outlet />
          </>
        ),
        children: [
          { path: '/dashboard', element: <h1>Dashboard page</h1> },
          { path: '/families/:familyId', element: <FamilyPage /> },
          { path: '/login', element: <h1>Sign-in page</h1> },
        ],
      },
    ],
    { initialEntries: ['/dashboard', '/families/F1'] },
  );
  render(<RouterProvider router={router} />);
  return router;
};

const writeNote = () => fireEvent.change(screen.getByLabelText('Note'), { target: { value: 'half a note' } });

describe('UnsavedWorkGuard', () => {
  const confirm = vi.fn<typeof window.confirm>();

  beforeEach(() => vi.spyOn(window, 'confirm').mockImplementation(confirm));
  afterEach(() => {
    vi.restoreAllMocks();
    confirm.mockReset();
  });

  it('opens another page at once when there is nothing to lose', async () => {
    renderApp();
    fireEvent.click(screen.getByRole('link', { name: 'Dashboard' }));
    expect(await screen.findByRole('heading', { name: 'Dashboard page' })).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
  });

  it('keeps the page and its half-written note when the user stays, by a link and by Back', async () => {
    confirm.mockReturnValue(false);
    const router = renderApp();
    writeNote();

    fireEvent.click(screen.getByRole('link', { name: 'Dashboard' }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    void router.navigate(-1);
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(2));

    expect(router.state.location.pathname).toBe('/families/F1');
    expect(screen.getByLabelText('Note')).toHaveValue('half a note');
  });

  it('leaves the page when the user gives the note up', async () => {
    confirm.mockReturnValue(true);
    renderApp();
    writeNote();
    fireEvent.click(screen.getByRole('link', { name: 'Dashboard' }));
    expect(await screen.findByRole('heading', { name: 'Dashboard page' })).toBeInTheDocument();
    expect(confirm).toHaveBeenCalledTimes(1);
  });

  it('asks nothing when the page changes its own address, or a save closes the dialog and leaves', async () => {
    const router = renderApp();
    writeNote();
    fireEvent.click(screen.getByRole('link', { name: 'Page 2' }));
    await waitFor(() => expect(router.state.location.search).toBe('?page=2'));
    expect(screen.getByLabelText('Note')).toHaveValue('half a note');

    fireEvent.click(screen.getByRole('button', { name: 'Save and leave' }));
    expect(await screen.findByRole('heading', { name: 'Dashboard page' })).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
  });

  it('never holds back the way to a sign-in page', async () => {
    renderApp();
    writeNote();
    fireEvent.click(screen.getByRole('link', { name: 'Sign-in' }));
    expect(await screen.findByRole('heading', { name: 'Sign-in page' })).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
  });
});
