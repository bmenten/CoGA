import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Link, MemoryRouter, Route, Routes } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { CoupleScreenOut } from '../../../lib/apiSchema.generated';
import { createAppQueryClient } from '../../../lib/queryClient';
import { coupleFinding, coupleGene, coupleScreen } from '../../../test/coupleScreen';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import FamilyCouplePage from '../FamilyCouplePage';

// What the two partners of a carrier screen carry together (REQ-CARR-005): the page shows what the
// server read and judged, says first what was not read, and links each finding to its own page.

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const familyOf = (analyses: string[]) => ({
  family_id: 'F1',
  requests: [], requested_panels: [],
  pedigree: '',
  members: [{ sample_id: 'WOMAN' }, { sample_id: 'MAN' }],
  projects: [],
  metadata: { analyses },
  case_version: 'case-v1',
});

let answered: CoupleScreenOut | Error;
let family: ReturnType<typeof familyOf>;

const renderPage = (client = createTestQueryClient()) =>
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/families/F1/carrier-couple']}>
        <Routes>
          <Route path="/families/:familyId/carrier-couple" element={<FamilyCouplePage />} />
          <Route path="*" element={<Link to="/families/F1/carrier-couple">Back to the couple</Link>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );

const cells = (table: HTMLElement) =>
  within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell').map((cell) => cell.textContent));

describe('FamilyCouplePage', () => {
  beforeEach(() => {
    answered = coupleScreen();
    family = familyOf(['expanded_carrier_screening']);
    apiMock.get.mockReset();
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') return Promise.resolve({ data: family });
      if (url === '/families/F1/couple-screen') {
        return answered instanceof Error ? Promise.reject(answered) : Promise.resolve({ data: answered });
      }
      return Promise.resolve({ data: [] });
    });
  });

  it('lists a gene once with what each partner carries, by every data type', async () => {
    answered = coupleScreen({
      at_risk: [
        coupleGene('GENEA', {
          partners: [
            { findings: [coupleFinding()], not_read: [] },
            {
              findings: [
                coupleFinding({
                  kind: 'structural_variant',
                  key: '1-1000-2000-DEL',
                  name: 'DEL 1:1000-2000',
                  basis: 'Pathogenic - class 5',
                  locus: '1:1000-2000',
                  other_families: 1,
                }),
              ],
              not_read: ['partly assessed by depth'],
            },
          ],
        }),
      ],
    });
    renderPage();
    const table = await screen.findByRole('table', { name: 'At risk' });
    expect(within(table).getAllByRole('columnheader').map((header) => header.textContent)).toEqual([
      'Gene',
      'WOMAN (female)',
      'MAN (male)',
    ]);
    expect(cells(table)).toEqual([
      [
        'GENEABoth partners carry a disease-causing finding',
        'Disease-causing GENEA c.1A>G 0/1 ClinVar Pathogenic',
        'Disease-causing DEL 1:1000-2000 0/1 Pathogenic - class 5; in 1 other family in CoGANot fully read partly assessed by depth',
      ],
    ]);
  });

  it("links each finding to the page it is reviewed on, in the carrier screening's own data", async () => {
    answered = coupleScreen({
      at_risk: [
        coupleGene('HBA1/HBA2', {
          partners: [
            {
              findings: [
                coupleFinding({ name: 'a small variant' }),
                coupleFinding({ kind: 'structural_variant', key: 'sv', name: 'an SV', locus: '16:1-2' }),
              ],
              not_read: [],
            },
            {
              findings: [
                coupleFinding({ kind: 'paraphase', key: 'hba', name: 'a Paraphase result', genotype: null, locus: null }),
                coupleFinding({ kind: 'repeat', key: 'FXS_FMR1', name: 'a repeat', genotype: null, locus: null }),
              ],
              not_read: [],
            },
          ],
        }),
      ],
    });
    renderPage();
    const table = await screen.findByRole('table', { name: 'At risk' });
    expect(within(table).getAllByRole('link').map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      ['HBA1', '/genes?gene=HBA1&family_id=F1'],
      ['HBA2', '/genes?gene=HBA2&family_id=F1'],
      ['a small variant', '/families/F1/small-variants?locus=1%3A100-100&analysis=expanded_carrier_screening'],
      ['an SV', '/families/F1/structural-variants?locus=16%3A1-2&analysis=expanded_carrier_screening'],
      ['a Paraphase result', '/families/F1/paraphase?analysis=expanded_carrier_screening'],
      ['a repeat', '/families/F1/repeat-expansions?analysis=expanded_carrier_screening'],
    ]);
  });

  it('reads the couple again at every visit, and never shows what it held before a review', async () => {
    answered = coupleScreen({ at_risk: [coupleGene('GENEA')] });
    // As the app keeps its queries: an answer of the last half minute is not asked for again.
    renderPage(createAppQueryClient());
    const table = await screen.findByRole('table', { name: 'At risk' });
    await userEvent.click(within(table).getAllByRole('link', { name: 'GENEA c.1A>G' })[0]);
    // The variant is classed benign on its own page meanwhile.
    answered = coupleScreen({ set_aside: ['GENEA'] });
    await userEvent.click(screen.getByRole('link', { name: 'Back to the couple' }));
    expect(screen.queryByRole('table', { name: 'At risk' })).not.toBeInTheDocument();
    expect(await screen.findByText('No gene is at risk by the criteria below.')).toBeInTheDocument();
  });

  it('says first what was not read, and never that nothing was found there', async () => {
    answered = coupleScreen({
      not_read: ['MAN: no SVs loaded.'],
      to_assess: [
        coupleGene('SMN1', {
          reason: 'One partner carries a disease-causing finding, and the other was not fully read in this gene',
          partners: [
            { findings: [coupleFinding()], not_read: [] },
            { findings: [], not_read: ['SVs not loaded', 'no Paraphase result'] },
          ],
        }),
      ],
    });
    renderPage();
    expect(await screen.findByRole('note', { name: 'Not read' })).toHaveTextContent(
      'Not everything was read. A gene that was not read is not a gene without a finding.MAN: no SVs loaded.',
    );
    expect(cells(screen.getByRole('table', { name: 'To assess' }))[0][2]).toBe(
      'No finding in what was readNot fully read SVs not loaded; no Paraphase result',
    );
    expect(screen.queryByText(/Every gene of the screen was read/)).not.toBeInTheDocument();
  });

  it('says so when everything was read and no gene is listed, with the panel version and the criteria', async () => {
    renderPage();
    expect(await screen.findByText('Every gene of the screen was read in both partners, in every data type.')).toBeInTheDocument();
    expect(screen.getByText('BeGECS v3 version 2, 1,252 genes.')).toBeInTheDocument();
    expect(screen.getByText('No gene is at risk by the criteria below.')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Not on the panel' })).not.toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Criteria' })).getAllByRole('listitem')).toHaveLength(1);
  });

  it('shows a gene off the panel apart, and names what a review set aside', async () => {
    answered = coupleScreen({
      unmatched: [coupleGene('GENEX', { on_panel: false })],
      set_aside: ['GENEB', 'GENEC'],
    });
    renderPage();
    const table = await screen.findByRole('table', { name: 'Not on the panel' });
    expect(cells(table)[0][0]).toMatch(/^GENEX Not on the panel/);
    expect(
      screen.getByText('Not listed, as a review classes a finding (likely) benign or excludes it: GENEB, GENEC.'),
    ).toBeInTheDocument();
  });

  it('shows why a family is not read as a couple, never as an empty result', async () => {
    answered = Object.assign(new Error('refused'), {
      isAxiosError: true,
      response: { status: 409, data: { detail: 'The gene panel BeGECS v3 is not in CoGA, so the couple was not read.' } },
    });
    renderPage();
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('this is not an empty result');
    expect(alert).toHaveTextContent('The gene panel BeGECS v3 is not in CoGA, so the couple was not read.');
  });

  it('names no analysis for a family that holds none', async () => {
    family = familyOf([]);
    renderPage();
    await screen.findByText('BeGECS v3 version 2, 1,252 genes.');
    expect(apiMock.get).toHaveBeenCalledWith('/families/F1/couple-screen', { params: {} });
  });
});
