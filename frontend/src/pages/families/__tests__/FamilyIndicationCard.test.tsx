import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { CLEAR_DONOR_NOTE } from '../IndicationEditForm';
import FamilyIndicationCard, { NEW_INDICATION_NOTE } from '../FamilyIndicationCard';
import type { ApiFamilyIndication, ApiFamilyRecord } from '../../../lib/apiTypes';
import { MAX_INDICATIONS } from '../../../lib/familyIndication';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { asksBeforeUnload } from '../../../test/leavingPage';
import { familyMember } from '../../../test/familyMember';
import { indicationsAt } from '../../../test/familyIndication';

// The indication card of a family with several indications (the owner's decisions of 2026-12-18):
// each listed on its own line, edited or removed on its own, a new one starting unknown beside
// others, and every save sending the whole list with each indication's position.

const apiMock = vi.hoisted(() => ({ put: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const MOTHER = familyMember({ sample_id: 'MOTHER', role: 'mother', affected: true, sex: 'female' });
const FATHER = familyMember({ sample_id: 'FATHER', role: 'father', affected: false, sex: 'male' });

const indication = (position: number, label: string, chr: string): ApiFamilyIndication => ({
  ...indicationsAt({ chr, start: 1_000, end: 2_000, label, query: label }, 'AR', [
    {
      sample_id: 'MOTHER',
      clinical_status: 'unaffected',
      carrier_status: 'carrier',
      carrier_type: 'proven',
      carrier_evidence: {},
      carrier_test: null,
      pgt_role: null,
    },
  ])[0],
  position,
});

const family = (
  indications: ApiFamilyIndication[],
): Pick<ApiFamilyRecord, 'family_id' | 'members' | 'indications' | 'indications_version'> => ({
  family_id: 'F1',
  members: [MOTHER, FATHER],
  indications,
  indications_version: 'v1',
});

const renderCard = (indications: ApiFamilyIndication[], { hasEmbryos = true } = {}) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>
        <FamilyIndicationCard
          family={family(indications)}
          projectId="p1"
          canEdit
          hasEmbryos={hasEmbryos}
          onSaved={() => Promise.resolve()}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );

const savedBody = () =>
  apiMock.put.mock.calls.at(-1)?.[1] as { indications: Record<string, unknown>[]; first_indication_confirmed?: boolean };
const savedList = () => savedBody().indications;

describe('FamilyIndicationCard with several indications', () => {
  beforeEach(() => {
    apiMock.put.mockReset();
    apiMock.put.mockResolvedValue({ data: family([]) });
  });

  it('lists each indication on its line, with its region, marker review and its own edit and removal', () => {
    renderCard([indication(1, 'GENE1', '7'), indication(2, 'GENE2', 'X')]);

    expect(screen.getByRole('heading', { name: 'Indications' })).toBeInTheDocument();
    expect(screen.getByText('1. GENE1')).toBeInTheDocument();
    expect(screen.getByText('2. GENE2')).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'Review ROI markers →' }).map((link) => link.getAttribute('href'))).toEqual([
      '/families/F1/roi-markers/1?project_id=p1',
      '/families/F1/roi-markers/2?project_id=p1',
    ]);
    expect(screen.getByRole('button', { name: 'Edit indication 2' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove indication 1' })).toBeInTheDocument();
  });

  it("shows a region's genes beside its coordinates, once: not where the label is already its gene", () => {
    const written = (label: string): ApiFamilyIndication => ({
      ...indication(1, label, '7'),
      roi_query: 'chr7:1000-2000',
      roi: { query: 'chr7:1000-2000', label: 'GENE7', source: 'region', assembly_id: null, chr: '7', start: 1_000, end: 2_000 },
    });

    const { unmount } = renderCard([written('Disorder')]);
    expect(screen.getByRole('link', { name: 'GENE7 chr7:1,000-2,000' })).toBeInTheDocument();
    unmount();

    renderCard([written('GENE7')]);
    expect(screen.getByText('GENE7')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'chr7:1,000-2,000' })).toBeInTheDocument();
  });

  it('names the label, region and model of the form above their fields', () => {
    renderCard([indication(1, 'GENE1', '7')]);

    fireEvent.click(screen.getByRole('button', { name: 'Edit indication 1' }));

    expect(['Label', 'Region of interest', 'Inheritance model'].map((name) => screen.getByText(name).tagName)).toEqual([
      'LABEL',
      'LABEL',
      'LABEL',
    ]);
    expect(screen.getByLabelText<HTMLInputElement>('Region of interest gene or locus').value).toBe('GENE1');
  });

  it('saves an edit of one indication with the others unchanged, each with the position it had', async () => {
    renderCard([indication(1, 'GENE1', '7'), indication(2, 'GENE2', 'X')]);

    fireEvent.click(screen.getByRole('button', { name: 'Edit indication 2' }));
    expect(screen.getByRole('heading', { name: 'Edit indication 2' })).toBeInTheDocument();
    expect(asksBeforeUnload()).toBe(false);
    fireEvent.change(screen.getByLabelText('Inheritance model'), { target: { value: 'XLR' } });
    expect(asksBeforeUnload()).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Indication saved.')).toBeInTheDocument();
    expect(savedList()).toEqual([
      expect.objectContaining({ position: 1, label: 'GENE1', inheritance_model: 'AR' }),
      expect.objectContaining({ position: 2, label: '', inheritance_model: 'XLR' }),
    ]);
    expect(asksBeforeUnload()).toBe(false);
  });

  // The owner's decision of 2026-12-22: an embryo's donor is no member, so the indication states her
  // or his status, for the X-linked recessive disorders whose calls need it.
  it('states the status of the embryos’ donor under an X-linked recessive model alone', async () => {
    renderCard([indication(1, 'GENE1', 'X')]);
    expect(screen.getByText('· AR')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Edit indication 1' }));
    expect(screen.queryByLabelText('Egg or sperm donor')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Inheritance model'), { target: { value: 'XLR' } });
    const donor = screen.getByLabelText<HTMLSelectElement>('Egg or sperm donor');
    expect([...donor.options].map(({ text }) => text)).toEqual([
      'Nothing stated',
      'Egg donor: not a carrier',
      'Sperm donor: unaffected',
    ]);
    expect(screen.getByText(CLEAR_DONOR_NOTE)).toBeInTheDocument();
    fireEvent.change(donor, { target: { value: 'egg' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Indication saved.')).toBeInTheDocument();
    expect(savedList()).toEqual([expect.objectContaining({ inheritance_model: 'XLR', clear_donor: 'egg' })]);
  });

  it('shows the donor’s status on the indication’s line, and asks for none in a family without embryos', () => {
    const { unmount } = renderCard([{ ...indication(1, 'GENE1', 'X'), inheritance_model: 'XLR', clear_donor: 'sperm' }]);
    expect(screen.getByText('· XLR · Sperm donor: unaffected')).toBeInTheDocument();
    unmount();

    const plain = renderCard([{ ...indication(1, 'GENE1', 'X'), inheritance_model: 'XLR' }], { hasEmbryos: false });
    fireEvent.click(screen.getByRole('button', { name: 'Edit indication 1' }));
    expect(screen.queryByLabelText('Egg or sperm donor')).not.toBeInTheDocument();
    plain.unmount();

    // One a package stated for such a family can be cleared.
    renderCard([{ ...indication(1, 'GENE1', 'X'), inheritance_model: 'XLR', clear_donor: 'egg' }], { hasEmbryos: false });
    fireEvent.click(screen.getByRole('button', { name: 'Edit indication 1' }));
    fireEvent.change(screen.getByLabelText('Egg or sperm donor'), { target: { value: '' } });
    expect(screen.queryByLabelText('Egg or sperm donor')).not.toBeInTheDocument();
  });

  // The owner's decision of 2026-12-23: the family's variant stands on the indication, and a carrier status
  // carries the test it rests on.
  it('takes an indication’s causal variants and each member’s carrier test', async () => {
    renderCard([indication(1, 'GENE1', '7')]);
    expect(screen.getByText('Causal variant: not recorded')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Edit indication 1' }));
    const enter = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } });
    // The father has no carrier status, so there is no test of his to give.
    expect(screen.getByLabelText('FATHER carrier test report number')).toBeDisabled();
    expect(screen.getByLabelText('MOTHER tested for causal variant')).toBeDisabled();
    enter('Causal variant 1 name', 'Deletion of exons 2 and 3');
    enter('Causal variant 2 chromosome', 'chr7');
    enter('Causal variant 2 position', '1,500');
    enter('Causal variant 2 carried by', 'mother');
    const save = screen.getByRole('button', { name: 'Save' });
    expect(screen.getByRole('note')).toHaveTextContent(
      'Causal variant 2: give the chromosome, position, reference and alternate allele together.',
    );
    expect(save).toBeDisabled();
    enter('Causal variant 2 reference', 'G');
    enter('Causal variant 2 alternate', 'A');
    expect(
      [...screen.getByLabelText<HTMLSelectElement>('MOTHER tested for causal variant').options].map(({ text }) => text),
    ).toEqual(['—', 'Variant 1', 'Variant 2', 'Variant 1 and 2']);
    enter('MOTHER tested for causal variant', '2');
    expect(screen.getByRole('note')).toHaveTextContent('MOTHER: give the report number of the carrier test.');
    expect(save).toBeDisabled();
    enter('MOTHER carrier test report number', ' R-1 ');
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
    fireEvent.click(save);

    expect(await screen.findByText('Indication saved.')).toBeInTheDocument();
    const [saved] = savedList();
    expect(saved.causal_variants).toEqual([
      { chr: null, pos: null, ref: null, alt: null, name: 'Deletion of exons 2 and 3', carried_by: null },
      { chr: 'chr7', pos: 1_500, ref: 'G', alt: 'A', name: null, carried_by: 'mother' },
    ]);
    expect(saved.members).toEqual([
      expect.objectContaining({ sample_id: 'MOTHER', carrier_test: { variants: [2], report: 'R-1' } }),
      expect.objectContaining({ sample_id: 'FATHER', carrier_test: null }),
    ]);
  });

  it('shows the causal variants on the indication’s line, and warns of one outside the region', () => {
    const named = { chr: '7', pos: 9_000, ref: 'G', alt: 'A', name: 'c.10G>A', carried_by: 'both' as const };
    const { unmount } = renderCard([{ ...indication(1, 'GENE1', '7'), causal_variants: [named], causal_variants_outside: [1] }]);
    expect(screen.getByText(/^Causal variant: c\.10G>A, 7:9,000 G>A, carried by both parents/)).toHaveTextContent(
      '⚠ Causal variant 1 outside the region of interest: check the variant and the region.',
    );
    unmount();

    // A family without embryos is not told that none is recorded.
    renderCard([indication(1, 'GENE1', '7')], { hasEmbryos: false });
    expect(screen.queryByText(/Causal variant/)).not.toBeInTheDocument();
  });

  it('starts a new indication beside another with every member unknown, and says why', async () => {
    renderCard([indication(1, 'GENE1', '7')]);

    fireEvent.click(screen.getByRole('button', { name: 'Add indication' }));
    expect(screen.getByRole('heading', { name: 'New indication' })).toBeInTheDocument();
    expect(screen.getByText(NEW_INDICATION_NOTE)).toBeInTheDocument();
    expect(screen.getByLabelText<HTMLSelectElement>('MOTHER clinical status').value).toBe('unknown');
    expect(screen.getByLabelText<HTMLSelectElement>('MOTHER carrier status').value).toBe('unknown');
    fireEvent.change(screen.getByLabelText('Indication label'), { target: { value: 'Disorder B' } });
    // Indication 1 keeps its statuses, which may be the members' own: the save waits for the
    // confirmation that they are those of its disorder (the owner's decision of 2026-12-21).
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    fireEvent.click(
      screen.getByRole('checkbox', {
        name: 'Indication 1’s statuses are those of its disorder, GENE1: MOTHER: unaffected, proven carrier.',
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Indication saved.')).toBeInTheDocument();
    expect(savedBody().first_indication_confirmed).toBe(true);
    expect(savedList()).toEqual([
      expect.objectContaining({ position: 1, label: 'GENE1' }),
      expect.objectContaining({ position: null, label: 'Disorder B' }),
    ]);
  });

  it('asks no confirmation for a third indication', async () => {
    renderCard([indication(1, 'GENE1', '7'), indication(2, 'GENE2', 'X')]);

    fireEvent.click(screen.getByRole('button', { name: 'Add indication' }));
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Indication saved.')).toBeInTheDocument();
    expect(savedBody().first_indication_confirmed).toBe(false);
  });

  it('removes one indication, once confirmed, and keeps the other', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    renderCard([indication(1, 'GENE1', '7'), indication(2, 'GENE2', 'X')]);

    // Declined: nothing is saved.
    fireEvent.click(screen.getByRole('button', { name: 'Remove indication 1' }));
    expect(confirm).toHaveBeenLastCalledWith(
      'Remove indication 1, GENE1? Its region, its inheritance model, its causal variants and its members’ statuses and carrier tests go with it.',
    );
    expect(apiMock.put).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Remove indication 1' }));
    expect(await screen.findByText('Indication 1 removed.')).toBeInTheDocument();
    expect(savedList()).toEqual([expect.objectContaining({ position: 2, label: 'GENE2' })]);
    confirm.mockRestore();
  });

  it(`offers no further indication once the family has ${MAX_INDICATIONS}`, () => {
    const { container } = renderCard(
      Array.from({ length: MAX_INDICATIONS }, (_, index) => indication(index + 1, `GENE${index + 1}`, '7')),
    );

    expect(within(container).queryByRole('button', { name: 'Add indication' })).not.toBeInTheDocument();
  });
});
