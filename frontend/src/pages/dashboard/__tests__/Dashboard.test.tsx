import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { Link, MemoryRouter, useLocation } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import Dashboard from '../Dashboard';
import {
  answerFamilyCatalog,
  answerFamilyCatalogFilters,
  catalogFamily,
  catalogProject,
} from '../../../test/familyCatalog';
import { createTestQueryClient } from '../../../test/createTestQueryClient';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: { get } }));

const ANN = { id: 'u1', username: 'ann', email: 'ann@example.com', first_name: 'Ann', last_name: 'Lee' };
// F1 in Project One, F2 in no project.
const FAMILIES = [
  catalogFamily('F1', ['S1', 'S2'], ['p1'], {
    status: { key: 'solved', label: 'Solved', color: '#1f9d57' },
    assigned_to: ANN,
  }),
  catalogFamily('F2', ['S3', 'S4'], []),
];

function serve(families = FAMILIES, projects = [catalogProject('p1', 'Project One', { family_count: 1, sample_count: 2 })]) {
  get.mockImplementation((url: string) => {
    if (url === '/projects') return Promise.resolve({ data: projects });
    const catalog = answerFamilyCatalog(url, families, { p1: 'Project One' }, ANN.id) ?? answerFamilyCatalogFilters(url, families);
    return Promise.resolve({ data: catalog ?? [] });
  });
}

/** The searches the dashboard sent, in order. */
const searchesSent = () =>
  get.mock.calls
    .map(([url]) => new URLSearchParams(String(url).split('?')[1] ?? '').get('search'))
    .filter((term): term is string => term !== null);

const Address = () => {
  const { pathname, search } = useLocation();
  return <p data-testid="address">{pathname + search}</p>;
};

const renderDashboard = (entry = '/dashboard') => {
  const queryClient = createTestQueryClient();
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[entry]}>
        <Dashboard />
        <Address />
        <Link to="/dashboard">Home</Link>
      </MemoryRouter>
    </QueryClientProvider>,
  );
};

describe('Dashboard', () => {
  beforeEach(() => {
    localStorage.clear();
    get.mockReset();
    serve();
  });

  it('shows admin shortcuts for admin users', () => {
    localStorage.setItem('role', 'admin');
    renderDashboard();
    expect(screen.getByRole('link', { name: /open admin dashboard/i })).toHaveAttribute(
      'href',
      '/admin',
    );
    expect(screen.getByRole('link', { name: /family & sample data/i })).toHaveAttribute(
      'href',
      '/admin/data/families',
    );
    const packageImport = screen.getByRole('link', { name: /package import/i });
    expect(packageImport).toHaveAttribute('href', '/package-import');
    // Package import leads the admin toolbar as its one primary button.
    expect(packageImport).toHaveClass('form-button');
    expect(packageImport.parentElement?.firstElementChild).toBe(packageImport);
    expect(screen.getByRole('link', { name: /audit logs/i })).toHaveAttribute(
      'href',
      '/admin/monitoring/audit-logs',
    );
    // The way into the admin area is the section's, not the toolbar's: the menu has it too.
    expect(
      screen.getAllByRole('link').filter((link) => link.getAttribute('href') === '/admin'),
    ).toHaveLength(1);
    expect(screen.queryByRole('link', { name: /^tags$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /preset filters/i })).not.toBeInTheDocument();
  });

  it('hides admin section for non-admin users', () => {
    localStorage.setItem('role', 'viewer');
    renderDashboard();
    expect(screen.queryByText('Admin')).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Operational controls and setup' })).not.toBeInTheDocument();
    // No link into the admin area at all.
    expect(
      screen.queryAllByRole('link').filter((link) => link.getAttribute('href')?.startsWith('/admin')),
    ).toEqual([]);
  });

  // Every user's toolbar: the cross-family explorers, the panel catalogue, the family builder and
  // the user guide.
  it.each([
    [/gene explorer/i, '/genes'],
    [/variant explorer/i, '/variant-explorer'],
    [/clinical cnv explorer/i, '/cnv-explorer'],
    [/panel catalog/i, '/panels'],
    [/family builder/i, '/family-builder'],
    [/user guide/i, '/docs'],
  ])('links a viewer to %s', (name, href) => {
    localStorage.setItem('role', 'viewer');
    renderDashboard();
    expect(screen.getByRole('link', { name })).toHaveAttribute('href', href);
  });

  it('keeps release notes, issue requests, reference setup and the family workflow off the viewer’s dashboard', () => {
    localStorage.setItem('role', 'viewer');
    renderDashboard();

    // The new-features and issue-request links are not in the dashboard toolbar.
    expect(screen.queryByRole('link', { name: /new features/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /issues & requests/i })).not.toBeInTheDocument();
    // Nor is reference setup, an admin task.
    expect(screen.queryByRole('link', { name: /organisms/i })).not.toBeInTheDocument();
    // The top workspace card is the catalogue only.
    expect(screen.queryByRole('heading', { name: /family workflow/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /browse families/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /^import family$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /upload sample data/i })).not.toBeInTheDocument();
  });

  it('links to the family intake workspace instead of embedding the form', () => {
    localStorage.setItem('role', 'admin');
    renderDashboard();
    expect(screen.queryByRole('heading', { name: /family builder/i })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Family builder' })).toHaveAttribute('href', '/family-builder');
  });

  it('shows the project catalog overview directly on the dashboard', async () => {
    localStorage.setItem('role', 'viewer');
    renderDashboard();

    await waitFor(() =>
      expect(screen.getByRole('button', { name: /project one/i })).toBeInTheDocument(),
    );
    const catalogHeading = screen.getByRole('heading', { name: /project catalog/i });
    const projectButton = screen.getByRole('button', { name: /project one/i });

    expect(screen.getByText(/projects 1/i)).toBeInTheDocument();
    expect(screen.getByText(/families 2/i)).toBeInTheDocument();
    expect(screen.getByText(/samples 4/i)).toBeInTheDocument();
    expect(catalogHeading).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /open full catalog/i })).not.toBeInTheDocument();
    expect(projectButton.closest('section')).toBe(catalogHeading.closest('section'));
  });

  it('searches the families on the server, once the typing stops, and lists the matches with their projects', async () => {
    localStorage.setItem('role', 'viewer');
    renderDashboard();
    await screen.findByRole('button', { name: /project one/i });

    const search = screen.getByRole('textbox', { name: /search projects, families, samples, or requests/i });
    fireEvent.change(search, { target: { value: 'S' } });
    fireEvent.change(search, { target: { value: ' S3 ' } });

    const matches = await screen.findByRole('region', { name: 'Matching families' });
    await waitFor(() => expect(within(matches).getByRole('link', { name: 'F2' })).toBeInTheDocument());
    // One search, of the last term, trimmed.
    expect(searchesSent()).toEqual(['S3']);
    expect(screen.getByText(/families 1/i)).toBeInTheDocument();
    expect(screen.getByText(/samples 2/i)).toBeInTheDocument();
    // The matches replace the project tree and the families in no project; such a
    // family says so.
    expect(screen.queryByRole('button', { name: /project one/i })).not.toBeInTheDocument();
    expect(screen.queryByTestId('families-in-no-project')).not.toBeInTheDocument();
    expect(within(matches).getByRole('link', { name: 'F2' }).closest('tr')).toHaveTextContent('No project');
  });

  it.each([
    ['a sample id', 's1'],
    ['a family id', 'F1'],
    ['a project name', 'one'],
  ])('finds the linked family by %s, naming its project', async (_by, term) => {
    localStorage.setItem('role', 'viewer');
    renderDashboard();
    await screen.findByRole('button', { name: /project one/i });

    fireEvent.change(screen.getByRole('textbox', { name: /search projects, families, samples, or requests/i }), {
      target: { value: term },
    });

    const matches = await screen.findByRole('region', { name: 'Matching families' });
    const link = await within(matches).findByRole('link', { name: 'F1' });
    expect(link.closest('tr')).toHaveTextContent('Project One');
    expect(screen.queryByRole('link', { name: 'F2' })).not.toBeInTheDocument();
  });

  it('says so when no family matches, and shows the projects again once the search is cleared', async () => {
    localStorage.setItem('role', 'viewer');
    renderDashboard();
    await screen.findByRole('button', { name: /project one/i });
    const search = screen.getByRole('textbox', { name: /search projects, families, samples, or requests/i });

    fireEvent.change(search, { target: { value: 'NOTHING' } });
    expect(await screen.findByText('No families match the current search and filters.')).toBeInTheDocument();

    fireEvent.change(search, { target: { value: '' } });
    expect(await screen.findByRole('button', { name: /project one/i })).toBeInTheDocument();
  });

  it('reads a project’s families only once it is opened, and pages through them, last added first', async () => {
    localStorage.setItem('role', 'viewer');
    // F001 added first, F060 last.
    const many = Array.from({ length: 60 }, (_, index) =>
      catalogFamily(`F${String(index + 1).padStart(3, '0')}`, ['S'], ['p1'], {
        created_at: new Date(Date.UTC(2026, 0, index + 1)).toISOString(),
      }),
    );
    serve(many, [catalogProject('p1', 'Project One', { family_count: 60, sample_count: 60 })]);
    renderDashboard();

    const projectButton = await screen.findByRole('button', { name: /project one/i });
    expect(projectButton).toHaveTextContent('60 families, 60 samples');
    const projectReads = () => get.mock.calls.filter(([url]) => String(url).includes('project_id=p1')).length;
    expect(projectReads()).toBe(0);

    fireEvent.click(projectButton);
    expect(await screen.findByRole('link', { name: 'F060' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'F010' })).not.toBeInTheDocument();
    expect(screen.getByText('1–50 of 60')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByRole('link', { name: 'F010' })).toBeInTheDocument();
    expect(screen.getAllByRole('link').map((link) => link.textContent).filter((name) => /^F\d{3}$/.test(name ?? '')))
      .toEqual(['F010', 'F009', 'F008', 'F007', 'F006', 'F005', 'F004', 'F003', 'F002', 'F001']);
    expect(screen.getByText('51–60 of 60')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
    expect(get).toHaveBeenCalledWith('/families?page=2&page_size=50&project_id=p1&sort=created_at&descending=true');
  });

  it('lists the families in no project last added first too', async () => {
    localStorage.setItem('role', 'viewer');
    serve([
      catalogFamily('U1', ['S1'], [], { created_at: '2026-02-01T00:00:00Z' }),
      catalogFamily('U2', ['S2'], [], { created_at: '2026-03-01T00:00:00Z' }),
      catalogFamily('U3', ['S3'], [], { created_at: '2026-01-01T00:00:00Z' }),
    ]);
    renderDashboard();

    const unassigned = await screen.findByTestId('families-in-no-project');
    await within(unassigned).findByRole('link', { name: 'U2' });
    expect(within(unassigned).getAllByRole('link').map((link) => link.textContent)).toEqual(['U2', 'U1', 'U3']);
  });

  it('filters the families by status, assignee and reviewer, and lists the matches with their projects', async () => {
    localStorage.setItem('role', 'viewer');
    const BOB = { id: 'u2', username: 'bob', email: 'bob@example.com', first_name: 'Bob', last_name: 'Ray' };
    const SOLVED = { key: 'solved', label: 'Solved', color: '#1f9d57' };
    serve([
      catalogFamily('F1', ['S1'], ['p1'], { status: SOLVED, assigned_to: ANN, reviewed_by: BOB }),
      catalogFamily('F2', ['S2'], [], {
        status: { key: 'in_review', label: 'In review', color: '#5b6b79' },
        assigned_to: BOB,
      }),
      catalogFamily('F3', ['S3'], ['p1'], { status: SOLVED, assigned_to: BOB, created_at: '2026-02-01T00:00:00Z' }),
    ]);
    renderDashboard();
    await screen.findByRole('button', { name: /project one/i });

    // Each filter offers what is set on a family, and every family to begin with.
    const status = screen.getByRole('combobox', { name: /^status/i });
    const assignedTo = screen.getByRole('combobox', { name: /^assigned to/i });
    const reviewedBy = screen.getByRole('combobox', { name: /^reviewed by/i });
    await within(status).findByRole('option', { name: 'Solved' });
    expect(within(status).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'All statuses',
      'Solved',
      'In review',
    ]);
    expect(within(assignedTo).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Anyone',
      'Me',
      'Nobody',
      'Ann Lee',
      'Bob Ray',
    ]);
    expect(within(reviewedBy).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Anyone',
      'Bob Ray',
    ]);

    // A status: its families, every project's together, last added first.
    fireEvent.change(status, { target: { value: 'solved' } });
    const matches = await screen.findByRole('region', { name: 'Matching families' });
    await within(matches).findByRole('link', { name: 'F3' });
    expect(within(matches).getAllByRole('link').map((link) => link.textContent)).toEqual(['F3', 'F1']);
    expect(within(matches).getByRole('link', { name: 'F1' }).closest('tr')).toHaveTextContent('Project One');
    expect(screen.queryByRole('button', { name: /project one/i })).not.toBeInTheDocument();
    expect(screen.queryByTestId('families-in-no-project')).not.toBeInTheDocument();
    expect(screen.getByText(/families 2/i)).toBeInTheDocument();

    // And an assignee: the families both hold for.
    fireEvent.change(assignedTo, { target: { value: 'u2' } });
    await waitFor(() =>
      expect(within(matches).getAllByRole('link').map((link) => link.textContent)).toEqual(['F3']),
    );
    expect(get).toHaveBeenCalledWith(
      '/families?page=1&page_size=50&status=solved&assigned_to=u2&sort=created_at&descending=true',
    );

    // A reviewer as well: none holds for all three.
    fireEvent.change(reviewedBy, { target: { value: 'u2' } });
    expect(await screen.findByText('No families match the current search and filters.')).toBeInTheDocument();

    // Every filter back to all: the projects again.
    fireEvent.change(status, { target: { value: '' } });
    fireEvent.change(assignedTo, { target: { value: '' } });
    fireEvent.change(reviewedBy, { target: { value: '' } });
    expect(await screen.findByRole('button', { name: /project one/i })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Matching families' })).not.toBeInTheDocument();
  });

  it('marks a family that is no patient’s, and lists those of one purpose', async () => {
    localStorage.setItem('role', 'viewer');
    serve([catalogFamily('F1', ['S1'], ['p1']), catalogFamily('F2', ['S2'], ['p1'], { purpose: 'training' })]);
    renderDashboard();
    const purpose = await screen.findByRole('combobox', { name: /^purpose/i });
    await within(purpose).findByRole('option', { name: 'Training' });
    // The purposes offered are those a family has.
    expect(within(purpose).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Any purpose',
      'Patient',
      'Training',
    ]);

    fireEvent.change(purpose, { target: { value: 'training' } });
    const matches = await screen.findByRole('region', { name: 'Matching families' });
    const row = (await within(matches).findByRole('link', { name: 'F2' })).closest('tr')!;
    expect(row).toHaveTextContent('Training');
    expect(within(matches).queryByRole('link', { name: 'F1' })).not.toBeInTheDocument();
  });

  describe('worklists', () => {
    const signed = { analysis: 'long_read_wgs', request_id: 'REQ-1', signed_version: 2, signed_at: '2026-11-12T09:00:00Z' };
    const open = (analysis: string) => ({ analysis, request_id: null, signed_version: null, signed_at: null });
    const names = async () => {
      const matches = await screen.findByRole('region', { name: 'Matching families' });
      await waitFor(() => expect(within(matches).queryByText('Loading families…')).not.toBeInTheDocument());
      return within(matches).queryAllByRole('link').map((link) => link.textContent);
    };

    beforeEach(() => {
      localStorage.setItem('role', 'viewer');
      serve([
        catalogFamily('F1', ['S1'], ['p1'], { assigned_to: ANN, analyses: [signed, open('pgt')] }),
        catalogFamily('F2', ['S2'], ['p1'], { analyses: [open('conventional_nipt:ZW1')], import_incomplete: true }),
      ]);
    });

    it('lists the families assigned to the user, or to nobody, in one click, and lifts it with the next', async () => {
      renderDashboard();
      const mine = await screen.findByRole('button', { name: 'Assigned to me' });
      const nobody = screen.getByRole('button', { name: 'Assigned to nobody' });

      fireEvent.click(mine);
      await waitFor(async () => expect(await names()).toEqual(['F1']));
      expect(mine).toHaveAttribute('aria-pressed', 'true');
      expect(screen.getByRole('combobox', { name: /^assigned to/i })).toHaveValue('me');

      fireEvent.click(nobody);
      await waitFor(async () => expect(await names()).toEqual(['F2']));
      expect(mine).toHaveAttribute('aria-pressed', 'false');

      fireEvent.click(nobody);
      expect(await screen.findByRole('button', { name: /project one/i })).toBeInTheDocument();
    });

    it('narrows to an analysis type and to what is not signed of it', async () => {
      renderDashboard();
      const analysis = await screen.findByRole('combobox', { name: /^analysis/i });
      await within(analysis).findByRole('option', { name: 'Long-read WGS' });
      expect(within(analysis).getAllByRole('option').map((option) => option.textContent)).toEqual([
        'All analyses',
        'Long-read WGS',
        'PGT',
        'Conventional NIPT',
      ]);

      fireEvent.change(analysis, { target: { value: 'long_read_wgs' } });
      await waitFor(async () => expect(await names()).toEqual(['F1']));
      // F1's PGT is not signed, its long-read WGS is.
      fireEvent.change(screen.getByRole('combobox', { name: /^sign-out/i }), { target: { value: 'unsigned' } });
      expect(await screen.findByText('No families match the current search and filters.')).toBeInTheDocument();
    });

    it('shows each analysis with its request number and latest signed version, and an import that did not complete', async () => {
      renderDashboard('/dashboard?search=F');
      const first = (await screen.findByRole('link', { name: 'F1' })).closest('tr');
      expect(first).toHaveTextContent(/Long-read WGS request REQ-1, signed v2, .*2026/);
      expect(first).toHaveTextContent('PGT not signed');
      expect(first).not.toHaveTextContent('Import incomplete');
      const second = screen.getByRole('link', { name: 'F2' }).closest('tr');
      expect(second).toHaveTextContent('Conventional NIPT of pregnancy ZW1 not signed');
      expect(second).toHaveTextContent('Import incomplete');

      fireEvent.click(screen.getByRole('button', { name: 'Import incomplete' }));
      await waitFor(async () => expect(await names()).toEqual(['F2']));
    });

    it('finds a family by the request number of one of its analyses', async () => {
      renderDashboard('/dashboard?search=req-1');
      await waitFor(async () => expect(await names()).toEqual(['F1']));
    });

    it('holds the search and the filters in the address, and opens as an address says', async () => {
      renderDashboard('/dashboard?project_id=p1&search=s1&assigned_to=me');
      await waitFor(async () => expect(await names()).toEqual(['F1']));
      const search = screen.getByRole('textbox', { name: /search projects, families, samples, or requests/i });
      expect(search).toHaveValue('s1');

      // A filter set before the typing has stopped searches the text typed so far at once.
      fireEvent.change(search, { target: { value: 's2' } });
      fireEvent.click(screen.getByRole('button', { name: 'Assigned to me' }));
      await waitFor(() => expect(screen.getByTestId('address')).toHaveTextContent('/dashboard?project_id=p1&search=s2'));
      expect(await names()).toEqual(['F2']);

      // The link to the dashboard clears the search box with the list.
      fireEvent.click(screen.getByRole('link', { name: 'Home' }));
      expect(await screen.findByRole('button', { name: /project one/i })).toBeInTheDocument();
      expect(search).toHaveValue('');
    });
  });

  it('lists the families in no project apart, and never asks for every family at once', async () => {
    localStorage.setItem('role', 'viewer');
    renderDashboard();

    expect(await screen.findByTestId('families-in-no-project')).toHaveTextContent('F2');
    expect(get).not.toHaveBeenCalledWith('/families');
    for (const [url] of get.mock.calls.filter(([url]) => String(url).startsWith('/families'))) {
      expect(Number(new URLSearchParams(String(url).split('?')[1]).get('page_size'))).toBeLessThanOrEqual(50);
    }
  });

  // A family workspace's project crumb leads here with ?project_id=: that project is open.
  it('opens the project a family breadcrumb leads back to, and only that one', async () => {
    localStorage.setItem('role', 'viewer');
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    try {
      renderDashboard('/dashboard?project_id=p1');

      const projectButton = await screen.findByRole('button', { name: /project one/i });
      expect(projectButton).toHaveAttribute('aria-expanded', 'true');
      expect(await screen.findByRole('link', { name: 'F1' })).toHaveAttribute('href', '/families/F1');
      // Its families are brought into view, once.
      expect(scrollIntoView).toHaveBeenCalledTimes(1);
      expect(scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' });

      // It closes and opens as any project does, without scrolling again.
      fireEvent.click(projectButton);
      expect(projectButton).toHaveAttribute('aria-expanded', 'false');
      expect(screen.queryByRole('link', { name: 'F1' })).not.toBeInTheDocument();
      fireEvent.click(projectButton);
      expect(screen.getByRole('link', { name: 'F1' })).toBeInTheDocument();
      expect(scrollIntoView).toHaveBeenCalledTimes(1);
    } finally {
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });

  it('shows every project closed without a project_id', async () => {
    localStorage.setItem('role', 'viewer');
    renderDashboard();

    const projectButton = await screen.findByRole('button', { name: /project one/i });
    expect(projectButton).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('link', { name: 'F1' })).not.toBeInTheDocument();
  });

  it('uses a consistent nested family table column layout for project details', async () => {
    localStorage.setItem('role', 'viewer');
    renderDashboard();

    const projectButton = await screen.findByRole('button', { name: /project one/i });
    fireEvent.click(projectButton);

    const familyLink = await screen.findByRole('link', { name: 'F1' });
    const nestedTable = familyLink.closest('table');

    expect(nestedTable).not.toBeNull();
    // Family ID, Samples, Analyses, Status, Assigned to, Reviewed by, Date added.
    expect(nestedTable?.querySelectorAll('colgroup col')).toHaveLength(7);
    expect(nestedTable?.querySelector('.family-catalog-family-column')).not.toBeNull();
    expect(nestedTable?.querySelector('.family-catalog-status-column')).not.toBeNull();
    expect(nestedTable?.querySelector('.family-catalog-added-column')).not.toBeNull();
    expect(familyLink.closest('td')).toHaveClass('family-catalog-family-cell');

    // Individual sample IDs are not listed inline; hovering the sample count
    // reveals them in a tooltip.
    const familyRow = familyLink.closest('tr');
    const sampleCount = familyRow?.querySelector('.family-catalog-sample-count') as HTMLElement;
    expect(sampleCount?.textContent).toBe('2');
    expect(familyRow?.textContent).not.toContain('S1, S2');
    fireEvent.mouseEnter(sampleCount, { clientX: 20, clientY: 20 });
    expect(await screen.findByText('S1, S2')).toBeInTheDocument();

    // Status and assignee from the project catalog render in the nested row.
    expect(familyRow?.textContent).toContain('Solved');
    expect(familyRow?.textContent).toContain('Ann Lee');
  });
});
