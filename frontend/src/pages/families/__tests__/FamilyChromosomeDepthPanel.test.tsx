import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '../../../test/createTestQueryClient';
import type { ApiFamilyRecord } from '../../../lib/apiTypes';
import type { SampleChromosomeDepthOut } from '../../../lib/apiSchema.generated';
import FamilyChromosomeDepthPanel from '../FamilyChromosomeDepthPanel';

const api = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: api }));

const member = (sample_id: string, sex: string | null) => ({ sample_id, sex }) as ApiFamilyRecord['members'][number];

const depth = (
  sample_id: string,
  ratios: Record<string, number>,
  analysis = 'long_read_wgs',
): SampleChromosomeDepthOut => ({
  sample_id,
  analysis,
  autosome_depth: 32,
  chromosomes: Object.entries(ratios).map(([chromosome, ratio]) => ({ chromosome, ratio, mean_depth: ratio * 32 })),
});

const renderPanel = (members = [member('PROBAND', 'male'), member('MOTHER', 'female')]) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <FamilyChromosomeDepthPanel familyId="FAM 1" members={members} />
    </QueryClientProvider>,
  );

const cells = (row: string) =>
  within(screen.getByRole('rowheader', { name: row }).closest('tr') as HTMLElement).getAllByRole('cell');

describe('FamilyChromosomeDepthPanel', () => {
  beforeEach(() => api.get.mockReset());

  it('reads each chromosome against the sample’s autosomes, coloured by how far it lies from two copies', async () => {
    api.get.mockResolvedValue({
      data: { samples: [depth('PROBAND', { 1: 1, 21: 1.5, X: 0.51, Y: 0.22 }), depth('MOTHER', { 1: 0.99, X: 1.01, Y: 0 })] },
    });
    renderPanel();

    expect(await screen.findByRole('heading', { name: 'Depth per chromosome' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/families/FAM%201/qc/chromosome-depth');
    const proband = cells('PROBAND');
    expect(proband[0]).toHaveTextContent('32.0×');
    // The cells follow the autosomes' depth in the order 1 to 22, X, Y; one not delivered is a dash.
    expect(proband[1]).toHaveTextContent('1.00');
    expect(proband[2]).toHaveTextContent('–');
    expect(proband[21]).toHaveTextContent('1.50');
    expect(proband[23]).toHaveTextContent('0.51');
    expect(proband[24]).toHaveTextContent('0.22');
    // Two copies have no colour, one more the strongest of one hue and one less of the other.
    expect(proband[1].style.background).toBe('rgba(194, 65, 12, 0)');
    expect(proband[21].style.background).toBe('rgba(194, 65, 12, 0.45)');
    expect(proband[24].style.background).toBe('rgba(37, 99, 235, 0.45)');
    // It says that no check judges it.
    expect(screen.getByText(/No check judges these values and the signed record does not hold them/)).toBeInTheDocument();
  });

  it('plots X against Y with the symbol of the recorded sex', async () => {
    api.get.mockResolvedValue({
      data: { samples: [depth('PROBAND', { X: 0.51, Y: 0.22 }), depth('MOTHER', { X: 1.01, Y: 0 }), depth('OTHER', { X: 1 })] },
    });
    const { container } = renderPanel();

    expect(await screen.findByRole('img', { name: /chromosome X against chromosome Y/ })).toBeInTheDocument();
    const titles = [...container.querySelectorAll('.depth-plot-point title')].map((title) => title.textContent);
    // A sample without a depth on Y has no place in the plot.
    expect(titles).toEqual([
      'PROBAND: X 0.51, Y 0.22 of the autosomes; recorded sex male',
      'MOTHER: X 1.01, Y 0.00 of the autosomes; recorded sex female',
    ]);
  });

  it('names the analysis of each row when the genomes were read in more than one', async () => {
    api.get.mockResolvedValue({
      data: { samples: [depth('PROBAND', { 1: 1 }), depth('PROBAND', { 1: 1 }, 'short_read_wgs')] },
    });
    renderPanel();

    expect(await screen.findByRole('rowheader', { name: 'PROBAND (long-read WGS)' })).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'PROBAND (short-read WGS)' })).toBeInTheDocument();
    // No depth on X and Y: no plot.
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });

  it('shows nothing for a family without a depth per chromosome', async () => {
    api.get.mockResolvedValue({ data: { samples: [] } });
    const { container } = renderPanel();
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it('says that the depth could not be loaded and loads it on Retry', async () => {
    api.get.mockRejectedValueOnce(new Error('down'));
    api.get.mockResolvedValue({ data: { samples: [depth('PROBAND', { 1: 1 })] } });
    renderPanel();

    expect(await screen.findByRole('alert')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('rowheader', { name: 'PROBAND' })).toBeInTheDocument();
  });
});
