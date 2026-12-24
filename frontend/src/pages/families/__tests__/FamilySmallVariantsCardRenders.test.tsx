import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import FamilySmallVariantsPage from '../FamilySmallVariantsPage';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { smallVariant } from '../../../test/variants';

const apiMock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

// A card builds its navigation links once per render: the count of those calls is the count of
// card renders.
const cardRenders = vi.hoisted(() => ({ byVariant: new Map<string, number>() }));
vi.mock('../smallVariantResultUtils', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../smallVariantResultUtils')>();
  return {
    ...actual,
    buildSmallVariantNavigation: (args: Parameters<typeof actual.buildSmallVariantNavigation>[0]) => {
      cardRenders.byVariant.set(args.variant.id, (cardRenders.byVariant.get(args.variant.id) ?? 0) + 1);
      return actual.buildSmallVariantNavigation(args);
    },
  };
});

const CARD_COUNT = 30;
const variants = () =>
  Array.from({ length: CARD_COUNT }, (_, index) =>
    smallVariant({
      id: `v${index}`,
      chr: '1',
      start: 100 + index,
      end: 100 + index,
      type: 'SNV',
      ref: 'A',
      alt: 'G',
      gene: `GENE${index}`,
    }),
  );

const totalRenders = () => [...cardRenders.byVariant.values()].reduce((sum, count) => sum + count, 0);
const rendersOf = (id: string) => cardRenders.byVariant.get(id) ?? 0;
const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

describe('FamilySmallVariantsPage card renders', () => {
  let served = variants();

  beforeEach(() => {
    localStorage.clear();
    cardRenders.byVariant.clear();
    served = variants();
    for (const mock of Object.values(apiMock)) mock.mockReset();
    apiMock.get.mockImplementation((url: string, config?: { params?: { symbol?: string[] } }) => {
      if (url === '/families/F1') return Promise.resolve({ data: { members: [], projects: [], requests: [], requested_panels: [] } });
      if (url === '/panels') return Promise.resolve({ data: [] });
      if (url === '/families/F1/small-variant-filter-presets') return Promise.resolve({ data: [] });
      if (url === '/families/F1/small-variant-tags') return Promise.resolve({ data: [] });
      if (url === '/genes/disease-links') {
        return Promise.resolve({
          data: (config?.params?.symbol ?? []).map((symbol) => ({
            symbol,
            monarch: [],
            omim: [],
            inheritance: [],
            dosage: null,
            acmg_secondary_finding: { status: 'not_listed' },
          })),
        });
      }
      if (url.startsWith('/families/F1/small-variants?')) {
        return Promise.resolve({ data: { variants: structuredClone(served), total: served.length } });
      }
      return Promise.resolve({ data: {} });
    });
    apiMock.put.mockImplementation((_url: string, payload: { tags?: string[] }) =>
      Promise.resolve({
        data: { variant_id: 'v3', version: 1, classification: null, tags: payload.tags ?? [], tag_metadata: {} },
      }),
    );
  });

  const renderList = async () => {
    renderFamilyRoute(
      '/families/:familyId/small-variants',
      '/families/F1/small-variants',
      <FamilySmallVariantsPage />,
    );
    await screen.findAllByText('GENE0');
    await settle();
    cardRenders.byVariant.clear();
  };

  it('does not render the cards again while a filter is edited', async () => {
    await renderList();

    fireEvent.change(screen.getByLabelText('Maximum AF, all populations'), { target: { value: '0.01' } });
    fireEvent.change(screen.getByLabelText('Maximum AF, all populations'), { target: { value: '0.02' } });
    await settle();

    expect(totalRenders()).toBe(0);
  });

  it('renders a card at most twice when a search is applied: the link to the new search, and the new data', async () => {
    await renderList();
    served = variants();
    served[7] = { ...served[7], impact: 'HIGH' };

    fireEvent.change(screen.getByLabelText(/Quick pathogenicity/i), { target: { value: 'not_benign' } });
    fireEvent.click(screen.getByRole('button', { name: /^Apply/i }));
    await waitFor(() => expect(rendersOf('v7')).toBeGreaterThan(0));
    await settle();

    for (let index = 0; index < CARD_COUNT; index += 1) {
      expect(rendersOf(`v${index}`)).toBeLessThanOrEqual(2);
    }
  });

  it('renders no other card when a review is saved', async () => {
    await renderList();
    const card = screen.getByText('GENE3').closest('article') as HTMLElement;

    fireEvent.click(within(card).getByRole('button', { name: 'Exclude' }));
    await waitFor(() => expect(screen.getByText('Variant review saved.')).toBeInTheDocument());
    await settle();

    expect(rendersOf('v3')).toBeGreaterThan(0);
    expect(totalRenders()).toBe(rendersOf('v3'));
    expect(apiMock.put).toHaveBeenCalledTimes(1);
  });

  it('renders only the saved card again with its new review; the others only for the save in flight', async () => {
    await renderList();
    let finishSave: () => void = () => undefined;
    apiMock.put.mockImplementation(
      (_url: string, payload: { tags?: string[] }) =>
        new Promise((resolve) => {
          finishSave = () =>
            resolve({
              data: { variant_id: 'v3', version: 1, classification: null, tags: payload.tags ?? [], tag_metadata: {} },
            });
        }),
    );
    const card = screen.getByText('GENE3').closest('article') as HTMLElement;

    fireEvent.click(within(card).getByRole('button', { name: 'Exclude' }));
    await waitFor(() => expect(apiMock.put).toHaveBeenCalledTimes(1));
    finishSave();
    await waitFor(() => expect(screen.getByText('Variant review saved.')).toBeInTheDocument());
    await settle();

    // The save in flight disables every card's review controls: one render at its start, one at
    // its end. The saved card renders for its new review besides.
    expect(rendersOf('v3')).toBeGreaterThanOrEqual(rendersOf('v0'));
    for (let index = 0; index < CARD_COUNT; index += 1) {
      expect(rendersOf(`v${index}`)).toBeLessThanOrEqual(index === 3 ? 4 : 2);
    }
    expect(within(card).getByText(/excluded/i)).toBeInTheDocument();
  });
});
