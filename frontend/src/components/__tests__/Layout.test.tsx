// Logout — it clears the session and the user's query cache. A session signed in with
// Microsoft also forgets the Microsoft account's tokens in the tab.
// Main menu — the main sections behind the arrow at the right of the header; Admin only for an
// admin.
// Footer — the device label (TF-15 §1): the running build, the in-house IVD status and the
// manufacturer, and a problem report that goes to the CMGG route, not to GitHub.

import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import Layout from '../Layout';
import { SESSION_ENDED_UNDER_WORK } from '../../lib/api';
import { keepIdleMinutes, persistSession } from '../../lib/auth';
import { useUnsavedWork } from '../../lib/unsavedWork';
import { createTestQueryClient } from '../../test/createTestQueryClient';
import { inAnotherTab } from '../../test/otherTab';

const telemetry = vi.hoisted(() => ({ flushUiEventsNow: vi.fn() }));
vi.mock('../../lib/telemetry', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/telemetry')>()),
  flushUiEventsNow: telemetry.flushUiEventsNow,
}));

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
const serverLogout = vi.hoisted(() => ({ endServerSession: vi.fn(() => Promise.resolve()) }));
const expiry = vi.hoisted(() => ({ endExpiredSession: vi.fn() }));
vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  default: apiMock,
  endServerSession: serverLogout.endServerSession,
  endExpiredSession: expiry.endExpiredSession,
}));

const microsoftSignIn = vi.hoisted(() => ({ forgetMicrosoftAccount: vi.fn() }));
vi.mock('../../lib/microsoftSignIn', () => microsoftSignIn);

const RUNNING_BUILD = { version: '0.1.0-beta.1', git_sha: '0123456789abcdef' };
const CMGGMC_ROUTE = 'https://cmggmc.example.org/probleemmelding';

beforeEach(() => {
  keepIdleMinutes(60);
  apiMock.get.mockImplementation((url: string) =>
    url === '/version'
      ? Promise.resolve({ data: RUNNING_BUILD })
      : Promise.reject(new Error(`unexpected request ${url}`)),
  );
});

// The sign-in page, and the query string it was opened with.
const LoginPageProbe = () => (
  <>
    <p>Login page</p>
    <p data-testid="login-query">{useLocation().search}</p>
  </>
);

const UnsavedForm = () => {
  useUnsavedWork(() => true);
  return <p>A half-written form</p>;
};

// As in the app, the sign-in page is shown in the layout too.
const renderLayout = (
  queryClient = createTestQueryClient(),
  page = '/dashboard',
  dashboard = <p>Dashboard</p>,
) =>
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[page]}>
        <Routes>
          <Route element={<Layout />}>
            <Route path="/dashboard" element={dashboard} />
            <Route path="/login" element={<LoginPageProbe />} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe('Layout logout', () => {
  it('flushes telemetry, then clears the cached data and the session', () => {
    persistSession('token-1', 'alice@example.org', 'analyst');
    const queryClient = createTestQueryClient();
    queryClient.setQueryData(['family', 'F1'], { family_id: 'F1' });

    renderLayout(queryClient);

    fireEvent.click(screen.getByRole('button', { name: /logout/i }));

    expect(telemetry.flushUiEventsNow).toHaveBeenCalledTimes(1);
    expect(queryClient.getQueryData(['family', 'F1'])).toBeUndefined();
    expect(localStorage.getItem('token')).toBeNull();
    expect(screen.getByText('Login page')).toBeInTheDocument();
    // The server ends the session too, with the token the tab held, after the flush.
    expect(serverLogout.endServerSession).toHaveBeenCalledTimes(1);
    expect(serverLogout.endServerSession).toHaveBeenCalledWith(
      'token-1',
      telemetry.flushUiEventsNow.mock.results[0].value,
    );
    // A password session has no Microsoft account to forget.
    expect(microsoftSignIn.forgetMicrosoftAccount).not.toHaveBeenCalled();
  });

  it('asks before it leaves unsaved work, and keeps the session while the user stays', () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    persistSession('token-1', 'alice@example.org', 'analyst');
    renderLayout(createTestQueryClient(), '/dashboard', <UnsavedForm />);

    fireEvent.click(screen.getByRole('button', { name: /logout/i }));
    expect(localStorage.getItem('token')).toBe('token-1');
    expect(screen.getByText('A half-written form')).toBeInTheDocument();

    confirm.mockReturnValue(true);
    fireEvent.click(screen.getByRole('button', { name: /logout/i }));
    expect(localStorage.getItem('token')).toBeNull();
    expect(screen.getByText('Login page')).toBeInTheDocument();
    confirm.mockRestore();
  });

  it('forgets the Microsoft account in the tab too after a Microsoft sign-in', () => {
    microsoftSignIn.forgetMicrosoftAccount.mockResolvedValue(undefined);
    persistSession(['microsoft', 'session'].join('-'), 'alice@example.org', 'analyst', 'microsoft');

    renderLayout();

    fireEvent.click(screen.getByRole('button', { name: /logout/i }));

    expect(microsoftSignIn.forgetMicrosoftAccount).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem('token')).toBeNull();
    expect(localStorage.getItem('sign_in')).toBeNull();
    expect(screen.getByText('Login page')).toBeInTheDocument();
  });
});

// A logout in another tab of the browser removes the session the tabs share, and the browser
// tells this tab of each key removed: this tab ends its session too, and shows none of the
// user's family data, nor keeps its Microsoft account and tokens in the tab. A sign-in of
// another account there replaces the session without a logout: this tab ends that session too,
// and never goes on showing the first account's pages while its requests go out as the other.
describe('Layout: the session ended or replaced in another tab', () => {
  const [token, renewed, next] = ['microsoft', 'renewed', 'next'].map((part) => [part, 'session'].join('-'));

  const signInWithMicrosoft = () => persistSession(token, 'analyst@example.org', 'viewer', 'microsoft');

  // Another tab: the same browser storage, and a page of its own.
  const anotherTab = async () => {
    vi.resetModules();
    return import('../../lib/auth');
  };

  const renderSignedIn = () => {
    signInWithMicrosoft();
    const queryClient = createTestQueryClient();
    queryClient.setQueryData(['family', 'F1'], { family_id: 'F1' });
    renderLayout(queryClient);
    expect(screen.getByText('Dashboard', { selector: 'p' })).toBeInTheDocument();
    return queryClient;
  };

  // This tab's session ended: its data, its Microsoft account and its page.
  const expectSessionEnded = (queryClient: ReturnType<typeof createTestQueryClient>) => {
    expect(queryClient.getQueryData(['family', 'F1'])).toBeUndefined();
    // How the session signed in may have gone with the other tab's write: the tab forgets a
    // Microsoft account whichever it was.
    expect(microsoftSignIn.forgetMicrosoftAccount).toHaveBeenCalledTimes(1);
    // The tab's queued events are kept for their account, never sent under another.
    expect(telemetry.flushUiEventsNow).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Login page')).toBeInTheDocument();
    expect(screen.getByTestId('login-query')).toHaveTextContent(/^\?logged_out=1$/);
    expect(screen.queryByRole('button', { name: 'Logout' })).not.toBeInTheDocument();
  };

  it('a logout there ends the session in this tab too', async () => {
    microsoftSignIn.forgetMicrosoftAccount.mockResolvedValue(undefined);
    const queryClient = renderSignedIn();
    const tabB = await anotherTab();

    inAnotherTab(() => tabB.clearSession());

    expectSessionEnded(queryClient);
  });

  it('a sign-in there of another account ends the session in this tab, and no tab goes on as that account', async () => {
    microsoftSignIn.forgetMicrosoftAccount.mockResolvedValue(undefined);
    const queryClient = renderSignedIn();
    const tabB = await anotherTab();

    inAnotherTab(() => tabB.persistSession(next, 'colleague@example.org', 'viewer', 'microsoft'));

    expectSessionEnded(queryClient);
    // The other account's session is cleared with it, in every tab: it signs in again.
    expect(localStorage.getItem('token')).toBeNull();
    expect(localStorage.getItem('username')).toBeNull();
  });

  it('a sign-in there of the same account keeps this tab signed in: the token is replaced, the account stays', async () => {
    const queryClient = renderSignedIn();
    const tabB = await anotherTab();

    inAnotherTab(() => tabB.persistSession(next, 'analyst@example.org', 'viewer', 'microsoft'));

    expect(screen.getByText('Dashboard', { selector: 'p' })).toBeInTheDocument();
    expect(queryClient.getQueryData(['family', 'F1'])).toEqual({ family_id: 'F1' });
    expect(microsoftSignIn.forgetMicrosoftAccount).not.toHaveBeenCalled();
    expect(localStorage.getItem('token')).toBe(next);
  });

  it('a session the API refused there expires in this tab too, as at its own refused request', async () => {
    const queryClient = renderSignedIn();
    const tabB = await anotherTab();

    inAnotherTab(() => tabB.expireSession());

    expect(expiry.endExpiredSession).toHaveBeenCalledTimes(1);
    // Not a logout: the way to sign in returns to this page (endExpiredSession).
    expect(queryClient.getQueryData(['family', 'F1'])).toEqual({ family_id: 'F1' });
    expect(screen.queryByText('Login page')).not.toBeInTheDocument();
  });

  it('a sign-in there of another account takes the session dialog with it', async () => {
    renderSignedIn();
    act(() => void window.dispatchEvent(new Event(SESSION_ENDED_UNDER_WORK)));
    expect(screen.getByRole('dialog', { name: 'Your session has ended' })).toBeInTheDocument();
    const tabB = await anotherTab();
    tabB.expireSession();

    inAnotherTab(() => tabB.persistSession(next, 'colleague@example.org', 'viewer', 'microsoft'));

    expect(screen.getByText('Login page')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('a sign-in there of another account ends a page this tab kept under the idle lock', async () => {
    renderSignedIn();
    localStorage.setItem('last_use', String(Date.now() - 60 * 60_000));
    const tabB = await anotherTab();
    tabB.expireSession();
    act(() => void window.dispatchEvent(new Event(SESSION_ENDED_UNDER_WORK)));
    expect(screen.getByRole('dialog', { name: 'CoGA is locked' })).toBeInTheDocument();
    expect(screen.getByText('Dashboard', { selector: 'p' })).not.toBeVisible();

    inAnotherTab(() => tabB.persistSession(next, 'colleague@example.org', 'viewer', 'microsoft'));

    expect(screen.getByText('Login page')).toBeVisible();
    expect(screen.queryByText('Dashboard', { selector: 'p' })).not.toBeInTheDocument();
  });

  it('a renewal of the token there keeps this tab signed in', async () => {
    const queryClient = renderSignedIn();
    const tabB = await anotherTab();

    inAnotherTab(() => tabB.updateSessionToken(renewed));

    expect(screen.getByText('Dashboard', { selector: 'p' })).toBeInTheDocument();
    expect(queryClient.getQueryData(['family', 'F1'])).toEqual({ family_id: 'F1' });
    expect(microsoftSignIn.forgetMicrosoftAccount).not.toHaveBeenCalled();
    expect(localStorage.getItem('token')).toBe(renewed);
  });

  it('leaves a sign-in page as it is: it has no session to end', async () => {
    // A session another tab holds, which it logs out of while this tab shows the sign-in page.
    signInWithMicrosoft();
    renderLayout(createTestQueryClient(), '/login?next=%2Ffamilies%2FF1');
    const tabB = await anotherTab();

    inAnotherTab(() => tabB.clearSession());

    expect(screen.getByTestId('login-query')).toHaveTextContent(/^\?next=%2Ffamilies%2FF1$/);
    expect(microsoftSignIn.forgetMicrosoftAccount).not.toHaveBeenCalled();
    expect(telemetry.flushUiEventsNow).not.toHaveBeenCalled();
  });
});

describe('Layout: the idle lock', () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it('says before the session locks that a key or the mouse keeps it, then locks it', () => {
    persistSession('token-1', 'alice@example.org', 'analyst');
    renderLayout();
    const wait = (seconds: number) => act(() => void vi.advanceTimersByTime(seconds * 1000));
    const notice = 'CoGA locks in less than a minute. Move the mouse or press a key to stay signed in.';

    wait(59 * 60);
    expect(screen.getByRole('alert')).toHaveTextContent(notice);
    fireEvent.keyDown(document.body, { key: 'Shift' });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    wait(60 * 60);
    expect(expiry.endExpiredSession).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows the signed-in header again once the same account has signed in for a page it kept', () => {
    const signIn = () => persistSession('token-1', 'alice@example.org', 'analyst');
    signIn();
    renderLayout(createTestQueryClient(), '/dashboard', <UnsavedForm />);
    act(() => void vi.advanceTimersByTime(59 * 60_000));
    act(() => void vi.advanceTimersByTime(60_000));
    expect(screen.queryByRole('button', { name: 'Logout' })).not.toBeInTheDocument();

    inAnotherTab(signIn);
    act(() => void vi.advanceTimersByTime(1000));

    expect(screen.getByRole('button', { name: 'Logout' })).toBeInTheDocument();
    expect(screen.getByText('alice@example.org')).toBeInTheDocument();
  });
});

describe('Layout main menu', () => {
  afterEach(() => {
    localStorage.clear();
  });

  const signIn = (role: string) => persistSession('token-1', 'alice@example.org', role);

  it('keeps the main sections behind the arrow until it is opened', () => {
    signIn('viewer');
    renderLayout();

    const toggle = screen.getByRole('button', { name: 'Main menu' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('navigation', { name: 'Main' })).not.toBeInTheDocument();

    fireEvent.click(toggle);

    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const nav = screen.getByRole('navigation', { name: 'Main' });
    const projects = within(nav).getByRole('link', { name: 'Projects' });
    expect(projects).toHaveAttribute('href', '/dashboard');
    expect(projects).toHaveAttribute('aria-current', 'page');
    expect(within(nav).getByRole('link', { name: 'Variant explorer' })).toHaveAttribute(
      'href',
      '/variant-explorer',
    );
    expect(within(nav).getByRole('link', { name: 'Gene explorer' })).toHaveAttribute(
      'href',
      '/genes',
    );
    expect(within(nav).getByRole('link', { name: 'CNV explorer' })).toHaveAttribute(
      'href',
      '/cnv-explorer',
    );
    expect(within(nav).getByRole('link', { name: 'Panels' })).toHaveAttribute('href', '/panels');
    expect(within(nav).getByRole('link', { name: 'Sign-out queue' })).toHaveAttribute('href', '/sign-out-queue');
    expect(within(nav).getByRole('link', { name: 'Report codes' })).toHaveAttribute(
      'href',
      '/report-codes',
    );
    expect(within(nav).getByRole('link', { name: 'Re-analysis signals' })).toHaveAttribute(
      'href',
      '/reanalysis',
    );
    expect(within(nav).getByRole('link', { name: 'User guide' })).toHaveAttribute('href', '/docs');
    // Not an admin: no way into the admin pages from the menu.
    expect(within(nav).queryByRole('link', { name: 'Admin' })).not.toBeInTheDocument();
  });

  it('adds Admin for an admin', () => {
    signIn('admin');
    renderLayout();

    fireEvent.click(screen.getByRole('button', { name: 'Main menu' }));

    const nav = screen.getByRole('navigation', { name: 'Main' });
    expect(within(nav).getByRole('link', { name: 'Admin' })).toHaveAttribute('href', '/admin');
  });

  it('closes on Escape, back to the arrow, and on a click elsewhere', () => {
    signIn('viewer');
    renderLayout();
    const toggle = screen.getByRole('button', { name: 'Main menu' });

    fireEvent.click(toggle);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveFocus();

    fireEvent.click(toggle);
    fireEvent.pointerDown(document.body);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('navigation', { name: 'Main' })).not.toBeInTheDocument();
  });

  it('closes when a section is chosen', () => {
    signIn('viewer');
    renderLayout();

    fireEvent.click(screen.getByRole('button', { name: 'Main menu' }));
    fireEvent.click(
      within(screen.getByRole('navigation', { name: 'Main' })).getByRole('link', { name: 'Projects' }),
    );

    expect(screen.queryByRole('navigation', { name: 'Main' })).not.toBeInTheDocument();
  });

  it('shows no menu before sign-in', () => {
    renderLayout();

    expect(screen.queryByRole('button', { name: 'Main menu' })).not.toBeInTheDocument();
  });
});

describe('Layout footer: the device label', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('names the running build, the in-house IVD status and the manufacturer', async () => {
    renderLayout();
    const footer = screen.getByRole('contentinfo');

    // The build as the backend reports it, SHA shortened and in its own case.
    expect(await within(footer).findByText('Version 0.1.0-beta.1 (0123456)')).toBeInTheDocument();
    expect(apiMock.get).toHaveBeenCalledWith('/version');
    expect(footer).toHaveTextContent('CoGA, Comprehensive Genomic Analysis');
    expect(footer).toHaveTextContent(
      'In-house IVD per IVDR Article 5(5) · Not CE-marked · For internal CMGG use only',
    );
    expect(footer).toHaveTextContent(
      'Manufacturer: Center for Medical Genetics, Ghent University Hospital, C. Heymanslaan 10, 9000 Ghent',
    );
  });

  it('says the version is unavailable when it could not be loaded, instead of leaving it out', async () => {
    apiMock.get.mockRejectedValue(Object.assign(new Error('HTTP 503'), { response: { status: 503 } }));
    renderLayout();

    expect(
      await within(screen.getByRole('contentinfo')).findByText('Version unavailable'),
    ).toBeInTheDocument();
  });

  it("names no person's address: the configured problem-report route is the way to reach the lab", () => {
    renderLayout();
    const footer = screen.getByRole('contentinfo');

    expect(within(footer).queryByRole('link', { name: 'Contact' })).not.toBeInTheDocument();
    expect(
      within(footer)
        .getAllByRole('link')
        .filter((link) => link.getAttribute('href')?.startsWith('mailto:')),
    ).toEqual([]);
  });

  it('sends a problem report to the configured CMGGMC route, not to GitHub', () => {
    vi.stubEnv('VITE_PROBLEM_REPORT_URL', CMGGMC_ROUTE);
    renderLayout();

    const link = screen.getByRole('link', { name: 'Report a problem' });
    expect(link).toHaveAttribute('href', CMGGMC_ROUTE);
    expect(link).toHaveAttribute('target', '_blank');
    expect(screen.queryByRole('link', { name: 'Submit issue / request' })).not.toBeInTheDocument();
  });

  it('offers no GitHub issue form in a production build without that route', () => {
    vi.stubEnv('VITE_PROBLEM_REPORT_URL', '');
    vi.stubEnv('PROD', true);
    vi.stubEnv('DEV', false);
    renderLayout();

    const footer = screen.getByRole('contentinfo');
    expect(within(footer).queryByRole('link', { name: /submit issue|report a problem/i })).not.toBeInTheDocument();
    expect(
      within(footer)
        .getAllByRole('link')
        .filter((link) => link.getAttribute('href')?.includes('/issues')),
    ).toEqual([]);
    // The rest of the footer is unchanged.
    expect(within(footer).getByRole('link', { name: 'New features' })).toBeInTheDocument();
    expect(within(footer).getByRole('link', { name: 'GitHub' })).toBeInTheDocument();
  });

  it('keeps the GitHub issue form in a development build without that route', () => {
    vi.stubEnv('VITE_PROBLEM_REPORT_URL', '');
    renderLayout();

    expect(screen.getByRole('link', { name: 'Submit issue / request' })).toHaveAttribute(
      'href',
      'https://github.com/bmenten/coga/issues/new/choose',
    );
  });
});
