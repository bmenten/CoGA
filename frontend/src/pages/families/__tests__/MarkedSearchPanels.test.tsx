import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { MarkedSearchOut } from '../../../lib/apiSchema.generated';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { listedSearch } from '../../../test/markedSearch';
import { MarkSearch, ReportMarkedSearches } from '../MarkedSearchPanels';

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), delete: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: api }));

const show = (ui: React.ReactElement) => {
  const client = createTestQueryClient();
  return render(ui, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>
        <MemoryRouter>{children}</MemoryRouter>
      </QueryClientProvider>
    ),
  });
};

const refusal = (detail: string) => Object.assign(new Error('refused'), { response: { status: 409, data: { detail } } });

const report = (readOnly = false) =>
  show(<ReportMarkedSearches familyId="FAM 1" analysis="long_read_wgs" projectId="project-1" readOnly={readOnly} />);

const pagePanel = (given: Partial<React.ComponentProps<typeof MarkSearch>> = {}) => (
  <MarkSearch
    familyId="FAM 1"
    analysis={null}
    kind="small_variants"
    query="impact=HIGH&page=1"
    suggestName={() => 'De novo, Kidney'}
    searchFailed={false}
    readOnly={false}
    {...given}
  />
);

const page = (given: Partial<React.ComponentProps<typeof MarkSearch>> = {}) => show(pagePanel(given));

const startMarking = async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'Mark this search for the analysis' }));
  return screen.getByRole('textbox', { name: 'Name of the marked search' });
};

describe('marked searches', () => {
  let stored: MarkedSearchOut[];

  beforeEach(() => {
    stored = [];
    Object.values(api).forEach((method) => method.mockReset());
    api.get.mockImplementation(() => Promise.resolve({ data: stored }));
  });

  it('lists the searches of the analysis on the report, each opened again from there', async () => {
    stored = [listedSearch({ name: 'Rare', filters: [{ name: 'impact', values: ['HIGH'] }], pedigree_changed: true })];
    report();

    const entry = await screen.findByRole('listitem');
    expect(entry).toHaveTextContent('Rare (small variants)');
    expect(entry).toHaveTextContent('The family’s pedigree changed after this search was marked.');
    expect(within(entry).getByRole('link', { name: 'Open' })).toHaveAttribute(
      'href',
      '/families/FAM%201/small-variants?impact=HIGH&prioritize=false&clinvar_pathogenic_override=false&analysis=long_read_wgs',
    );
    expect(api.get).toHaveBeenCalledWith('/families/FAM%201/marked-searches', {
      params: { analysis: 'long_read_wgs', project_id: 'project-1', kind: undefined },
    });
  });

  it('says that no search is marked, and never when the list could not be loaded', async () => {
    const { unmount } = report();
    expect(await screen.findByText('No search is marked for this analysis.')).toBeInTheDocument();
    unmount();

    api.get.mockRejectedValue(refusal('Name the analysis'));
    report();
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not load the marked searches — this is not an empty result. Name the analysis',
    );
    expect(screen.queryByText('No search is marked for this analysis.')).not.toBeInTheDocument();
  });

  it('removes a marked search and reads the list again', async () => {
    stored = [listedSearch({ id: 'mark-7', name: 'Rare' })];
    api.delete.mockImplementation(() => {
      stored = [];
      return Promise.resolve({});
    });
    report();
    fireEvent.click(await screen.findByRole('button', { name: 'Remove the marked search Rare' }));

    expect(await screen.findByText('No search is marked for this analysis.')).toBeInTheDocument();
    expect(api.delete).toHaveBeenCalledWith('/families/FAM%201/marked-searches/mark-7', {
      params: { project_id: 'project-1' },
    });
  });

  it('says why a marked search could not be removed', async () => {
    stored = [listedSearch()];
    api.delete.mockRejectedValue(refusal('Marked search not found'));
    report();
    fireEvent.click(await screen.findByRole('button', { name: /Remove/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Marked search not found');
  });

  it('shows a reader the list without marking or removing', async () => {
    stored = [listedSearch()];
    report(true);
    expect(await screen.findByRole('link', { name: 'Open' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Remove/ })).not.toBeInTheDocument();
    page({ readOnly: true });
    expect(await screen.findByText('Marked searches (1)')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Mark this search/ })).not.toBeInTheDocument();
  });

  it('marks the search the page shows under the name the analyst gives', async () => {
    api.post.mockImplementation((_path: string, { name }: { name: string }) => {
      stored = [listedSearch({ name })];
      return Promise.resolve({ data: stored[0] });
    });
    page();
    const name = await startMarking();
    expect(name).toHaveValue('De novo, Kidney');
    fireEvent.change(name, { target: { value: 'De novo in the kidney panel' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mark' }));

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Marked “De novo in the kidney panel”: 132 variants in 87 genes.',
    );
    expect(api.post).toHaveBeenCalledWith('/families/FAM%201/small-variants/marked-searches?impact=HIGH&page=1', {
      name: 'De novo in the kidney panel',
    });
    expect(await screen.findByText('Marked searches (1)')).toBeInTheDocument();
  });

  it('marks nothing by itself: without a name, or for a search the page could not run', async () => {
    const { unmount } = page({ suggestName: () => '' });
    await startMarking();
    expect(screen.getByRole('button', { name: 'Mark' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    unmount();

    page({ searchFailed: true });
    expect(await screen.findByRole('button', { name: 'Mark this search for the analysis' })).toBeDisabled();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('says nothing of the search before once the page shows another', async () => {
    api.post.mockResolvedValue({ data: listedSearch({ name: 'De novo, Kidney' }) });
    const { rerender } = page();
    expect(await screen.findByText('No search of this page is marked for this analysis.')).toBeInTheDocument();
    await startMarking();
    fireEvent.click(screen.getByRole('button', { name: 'Mark' }));
    expect(await screen.findByRole('status')).toBeInTheDocument();

    rerender(pagePanel({ query: 'impact=LOW&page=1' }));
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Mark this search for the analysis' })).toBeInTheDocument();
  });

  it('says why the server refused a mark, and keeps the name', async () => {
    api.post.mockRejectedValue(refusal('This family’s variants are being written.'));
    page({ kind: 'structural_variants' });
    await startMarking();
    fireEvent.click(screen.getByRole('button', { name: 'Mark' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('This family’s variants are being written.');
    expect(screen.getByRole('textbox')).toHaveValue('De novo, Kidney');
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        '/families/FAM%201/structural-variants/marked-searches?impact=HIGH&page=1',
        { name: 'De novo, Kidney' },
      ),
    );
  });
});
