import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useNavigate } from 'react-router';
import { QueryClientProvider } from '@tanstack/react-query';
import { createTestQueryClient } from '../../test/createTestQueryClient';
import { beforeEach, vi } from 'vitest';
import Breadcrumbs from '../Breadcrumbs';

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../lib/api', () => ({ default: apiMock }));

// The project list a family workspace's crumb names its project by.
const PROJECTS = [
  { id: 'p-first-listed', name: 'Cardiogenetics' },
  { id: 'p-linked-first', name: 'Rare disease WGS' },
];

// The family records the workspace pages load (['family', id]), which the crumb reads from the
// cache: PROBAND_FAM is linked to both projects, the second one first; TRIO_FAM to one;
// UNLINKED_FAM to none.
const FAMILIES: Record<string, { projects: string[] }> = {
  PROBAND_FAM: { projects: ['p-linked-first', 'p-first-listed'] },
  TRIO_FAM: { projects: ['p-linked-first'] },
  UNLINKED_FAM: { projects: [] },
};

beforeEach(() => {
  apiMock.get.mockReset();
  apiMock.get.mockImplementation((url: string) =>
    url === '/projects/summaries'
      ? Promise.resolve({ data: PROJECTS })
      : Promise.reject(new Error(`unexpected request ${url}`)),
  );
});

const renderAt = (entry: string) => {
  const queryClient = createTestQueryClient();
  for (const [familyId, family] of Object.entries(FAMILIES)) {
    queryClient.setQueryData(['family', familyId], family);
  }
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[entry]}>
        <Breadcrumbs />
      </MemoryRouter>
    </QueryClientProvider>,
  );
};

/** The crumbs' text, in order, separators left out. */
const crumbTexts = () =>
  Array.from(
    screen.getByRole('navigation').querySelectorAll('.breadcrumb-link, .breadcrumb-current'),
  ).map((crumb) => crumb.textContent);

test('preserves variant filters when navigating from chromosome to genome', () => {
  renderAt('/families/123/chromosome/1?af=0.5&start=1&end=2');

  const link = screen.getByText('Chromosome').closest('a');
  expect(link).toHaveAttribute('href', '/families/123/genome?af=0.5');
});

test('admin breadcrumb links back to admin dashboard', () => {
  renderAt('/admin/users');

  const adminLink = screen.getByText('Admin').closest('a');
  expect(adminLink).toHaveAttribute('href', '/admin');
});

test('admin access intermediate breadcrumb points to admin dashboard', () => {
  renderAt('/admin/access/projects');

  const accessLink = screen.getByText('Access').closest('a');
  expect(accessLink).toHaveAttribute('href', '/admin');
});

test('admin data intermediate breadcrumb points to admin dashboard', () => {
  renderAt('/admin/data/families');

  expect(screen.getByText('Data').closest('a')).toHaveAttribute('href', '/admin');
});

test('shows the clinical CNV name in the breadcrumb instead of its id', () => {
  const queryClient = createTestQueryClient();
  queryClient.setQueryData(['clinical-cnv', 'cnv-1'], {
    id: 'cnv-1',
    chr: '5',
    start: 1,
    end: 2,
    label: '1q21.1 recurrent (TAR syndrome) region',
  });

  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/cnv-details/cnv-1']}>
        <Breadcrumbs />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(
    screen.getByText('1q21.1 recurrent (TAR syndrome) region'),
  ).toBeInTheDocument();
  expect(screen.queryByText('Cnv 1')).not.toBeInTheDocument();
  // The "cnv-details" crumb reads "CNV explorer" and links to the overview.
  const explorerLink = screen.getByText('CNV explorer').closest('a');
  expect(explorerLink).toHaveAttribute('href', '/cnv-explorer');
});

test('shows the gene panel name in the breadcrumb instead of its id', () => {
  const panelId = '6f1c2a40-1111-4222-8333-944455556666';
  const queryClient = createTestQueryClient();
  queryClient.setQueryData(['panel', panelId], { id: panelId, name: 'Cardiomyopathy', genes: [], regions: [] });

  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/panels/${panelId}`]}>
        <Breadcrumbs />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(screen.getByText('Cardiomyopathy')).toHaveClass('breadcrumb-current');
  expect(screen.queryByText(panelId)).not.toBeInTheDocument();
  expect(screen.getByText('Panels').closest('a')).toHaveAttribute('href', '/panels');
});

test('shows the gene panel id until its page has read the panel', () => {
  renderAt('/panels/6f1c2a40-1111-4222-8333-944455556666');

  expect(screen.getByText('6f1c2a40-1111-4222-8333-944455556666')).toHaveClass('breadcrumb-current');
});

test.each([
  ['mitochondrial-dna', 'Mitochondrial DNA'],
  ['repeat-expansions', 'Repeat expansions'],
  // A word the table spells keeps its own case, first too.
  ['cnipt', 'cNIPT'],
])('reads %s in sentence case and shows identifiers as they are stored', (route, label) => {
  renderAt(`/families/demo_family/${route}`);

  expect(screen.getByText('Dashboard')).toBeInTheDocument();
  expect(screen.getByText('Families')).toBeInTheDocument();
  // An identifier keeps its case: it is not "Demo_family" or "DEMO_FAMILY".
  expect(screen.getByText('demo_family').closest('a')).toHaveAttribute(
    'href',
    '/families/demo_family',
  );
  expect(screen.getByText(label)).toBeInTheDocument();
});

test('the families crumb leads to the dashboard, where the families are listed', () => {
  renderAt('/families/FAM_TRIO/small-variants');

  expect(screen.getByText('Families').closest('a')).toHaveAttribute('href', '/dashboard');
  expect(screen.getByText('FAM_TRIO').closest('a')).toHaveAttribute('href', '/families/FAM_TRIO');
});

test('a family workspace shows its project between Families and the family, leading to the dashboard with it open', async () => {
  renderAt('/families/TRIO_FAM/small-variants');

  const projectLink = (await screen.findByText('Rare disease WGS')).closest('a');
  expect(projectLink).toHaveAttribute('href', '/dashboard?project_id=p-linked-first');
  expect(crumbTexts()).toEqual(['Dashboard', 'Families', 'Rare disease WGS', 'TRIO_FAM', 'Small variants']);
  // The light project list, never the catalogue with every family.
  expect(apiMock.get.mock.calls).toEqual([['/projects/summaries']]);
});

test('the project crumb is the one the workspace works in: its project_id, else the family’s first linked project', async () => {
  const { unmount } = renderAt('/families/PROBAND_FAM?project_id=p-first-listed');
  expect((await screen.findByText('Cardiogenetics')).closest('a')).toHaveAttribute(
    'href',
    '/dashboard?project_id=p-first-listed',
  );
  expect(screen.queryByText('Rare disease WGS')).not.toBeInTheDocument();
  unmount();

  // Without one, the family's first linked project, not the first the list holds.
  renderAt('/families/PROBAND_FAM');
  expect(await screen.findByText('Rare disease WGS')).toBeInTheDocument();
  expect(screen.queryByText('Cardiogenetics')).not.toBeInTheDocument();
});

test('a project_id the family is not linked to does not name a project', async () => {
  renderAt('/families/TRIO_FAM?project_id=p-first-listed');

  expect(await screen.findByText('Rare disease WGS')).toBeInTheDocument();
  expect(screen.queryByText('Cardiogenetics')).not.toBeInTheDocument();
});

test('a family under no project has no project crumb, and asks for no project list', async () => {
  renderAt('/families/UNLINKED_FAM/small-variants');

  await act(async () => {});
  expect(crumbTexts()).toEqual(['Dashboard', 'Families', 'UNLINKED_FAM', 'Small variants']);
  expect(apiMock.get).not.toHaveBeenCalled();
});

test('a family whose record has not come yet has no project crumb until it does', async () => {
  renderAt('/families/NOT_LOADED_FAM/small-variants');

  await act(async () => {});
  expect(crumbTexts()).toEqual(['Dashboard', 'Families', 'NOT_LOADED_FAM', 'Small variants']);
  expect(apiMock.get).not.toHaveBeenCalled();
});

test('only a family workspace reads the project list', () => {
  renderAt('/admin/data/families');
  renderAt('/panels');

  expect(apiMock.get).not.toHaveBeenCalled();
});

test('the reference crumb of a reference doc leads to the user guide', () => {
  renderAt('/docs/reference/sample-qc');

  expect(screen.getByText('Reference').closest('a')).toHaveAttribute('href', '/docs');
  expect(screen.getByText('Sample QC')).toBeInTheDocument();
});

// The browser tab is named by the trail, the family first: two families open side by side, or
// two pages of one family, are told apart by their tabs.
test.each([
  ['/families/PROBAND_FAM/small-variants', 'PROBAND_FAM · Small variants · CoGA'],
  ['/families/TRIO_FAM/small-variants', 'TRIO_FAM · Small variants · CoGA'],
  ['/families/PROBAND_FAM/structural-variants?gene=GENE1', 'PROBAND_FAM · Structural variants · CoGA'],
  ['/families/PROBAND_FAM', 'PROBAND_FAM · CoGA'],
  ['/families/PROBAND_FAM/nipt/report', 'PROBAND_FAM · NIPT · Report · CoGA'],
  ['/families/PROBAND_FAM/chromosome/chrX', 'PROBAND_FAM · Chromosome · chrX · CoGA'],
  // A report code is an identifier: it reads as it is written, hyphens and all.
  ['/report-codes/0A1B2C-3D4E', 'Report codes · 0A1B2C-3D4E · CoGA'],
  ['/dashboard', 'Dashboard · CoGA'],
  ['/sign-out-queue', 'Sign-out queue · CoGA'],
  ['/reanalysis', 'Re-analysis signals · CoGA'],
  ['/admin/variants/tags', 'Admin · Variants · Tags · CoGA'],
])('titles the tab of %s "%s"', (route, title) => {
  renderAt(route);

  expect(document.title).toBe(title);
});

test('titles a panel\'s tab with its name once its page has read it', () => {
  const panelId = '6f1c2a40-1111-4222-8333-944455556666';
  const queryClient = createTestQueryClient();
  queryClient.setQueryData(['panel', panelId], { id: panelId, name: 'Cardiomyopathy', genes: [], regions: [] });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/panels/${panelId}`]}>
        <Breadcrumbs />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  expect(document.title).toBe('Panels · Cardiomyopathy · CoGA');
});

test('retitles the tab when the page changes, and leaves no family in the title of a sign-in page', () => {
  const Go = () => {
    const navigate = useNavigate();
    return (
      <button type="button" onClick={() => navigate('/login?logged_out=1')}>
        Logout
      </button>
    );
  };
  const queryClient = createTestQueryClient();
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/families/UNLINKED_FAM/report']}>
        <Breadcrumbs />
        <Go />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(document.title).toBe('UNLINKED_FAM · Report · CoGA');

  fireEvent.click(screen.getByRole('button', { name: 'Logout' }));

  expect(document.title).toBe('CoGA');
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
});
