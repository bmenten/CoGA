// The embryos the PGT analysis leaves uncalled at an indication because a QC gate at its ROI holds
// them back (their markers mix both of a parent's homologs, a possible trisomy, or name another
// homolog than their block), and the disease haplotype it withholds when a member it is read from
// fails such a gate: the genome views read no risk state from the haplotype blocks there, with the
// family page's warnings, so the tracks and the family page give the same call.
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '../../test/createTestQueryClient';
import { pgtAnalysis, pgtEmbryo, pgtIndication } from '../../test/pgtAnalysis';
import { diseaseHaplotypeWithheldWarning, markersOffBlockWarning, mixedHomologsWarning } from '../embryoSegregation';

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../api', () => ({ default: apiMock }));

import { useUncalledEmbryos } from '../useUncalledEmbryos';

const renderUncalled = (familyId: string, enabled = true, client = createTestQueryClient()) => {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook(() => useUncalledEmbryos(familyId, enabled), { wrapper });
};

// Lets a query's answer, or its failure, reach the hook.
const settled = () => act(async () => new Promise((resolve) => setTimeout(resolve, 10)));

const TRI_QC = {
  informative_sites: 200,
  mendel_errors: 0,
  mendel_rate: 0,
  paternal_markers: 120,
  maternal_markers: 80,
  paternal_markers_left: 60,
  paternal_markers_right: 60,
  maternal_markers_left: 40,
  maternal_markers_right: 40,
  paternal_discordance: 0.01,
  maternal_discordance: 0.475,
  paternal_block_markers: 0,
  maternal_block_markers: 0,
  paternal_block_discordance: 0,
  maternal_block_discordance: 0,
};

describe('useUncalledEmbryos', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
  });

  it("names each embryo whose markers mix a parent's homologs, with the family page's warning, and no other", async () => {
    apiMock.get.mockResolvedValue({
      data: pgtAnalysis([
        pgtEmbryo({ sample: 'EMB1', call: 'affected_or_at_risk' }),
        pgtEmbryo({ sample: 'EMB2', call: 'uninformative', qc: TRI_QC, mixed_homologs: ['maternal'] }),
      ]),
    });

    const { result } = renderUncalled('F/1');

    await waitFor(() => expect(result.current.get(1)?.uncalled.size).toBe(1));
    expect(result.current.get(1)?.uncalled.get('EMB2')).toBe(
      mixedHomologsWarning([{ side: 'maternal', discordance: 0.475, markers: 80 }], 0.1),
    );
    expect(result.current.get(1)?.uncalled.has('EMB1')).toBe(false);
    // The family ID is one encoded path segment.
    expect(apiMock.get).toHaveBeenCalledWith('/families/F%2F1/pgt-analysis');
  });

  it('names an embryo whose markers near the ROI are off its block, and gives both warnings where both gates hold it', async () => {
    const offBlockQc = { ...TRI_QC, maternal_discordance: 0.02, maternal_block_markers: 88, maternal_block_discordance: 0.955 };
    apiMock.get.mockResolvedValue({
      data: pgtAnalysis([
        pgtEmbryo({ sample: 'EMB1', call: 'uninformative', qc: offBlockQc, markers_off_block: ['maternal'] }),
        pgtEmbryo({
          sample: 'EMB2',
          call: 'uninformative',
          qc: { ...offBlockQc, maternal_discordance: 0.475 },
          mixed_homologs: ['maternal'],
          markers_off_block: ['maternal'],
        }),
      ]),
    });

    const { result } = renderUncalled('F1');

    await waitFor(() => expect(result.current.get(1)?.uncalled.size).toBe(2));
    const offBlock = markersOffBlockWarning([{ side: 'maternal', discordance: 0.955, markers: 88 }], 0.1);
    expect(result.current.get(1)?.uncalled.get('EMB1')).toBe(offBlock);
    expect(result.current.get(1)?.uncalled.get('EMB2')).toBe(
      `${mixedHomologsWarning([{ side: 'maternal', discordance: 0.475, markers: 80 }], 0.1)} ${offBlock}`,
    );
  });

  it('withholds the disease haplotype where a member it is read from fails a gate, with its warning', async () => {
    const gated = { sample: 'INDEX', qc: TRI_QC, mixed_homologs: ['maternal' as const], markers_off_block: [] };
    const served = pgtAnalysis([pgtEmbryo({ sample: 'EMB1', call: 'uninformative' })], {
      disease_haplotype_resolved: false,
      disease_haplotypes: [],
      gated_members: [gated],
    });
    apiMock.get.mockResolvedValue({ data: served });

    const { result } = renderUncalled('F1');

    await waitFor(() => expect(result.current.has(1)).toBe(true));
    expect(result.current.get(1)?.diseaseHaplotypeWithheld).toBe(diseaseHaplotypeWithheldWarning(served, served.indications[0]));
    expect(result.current.get(1)?.diseaseHaplotypeWithheld).toContain(
      "INDEX's markers at the ROI mix both of the mother's homologs (47.5% of 80 markers off one homolog",
    );
    // No embryo's own markers hold it back.
    expect(result.current.get(1)?.uncalled.size).toBe(0);
  });

  it("reads the analysis again when the family's PGT analysis is marked stale by an edit", async () => {
    apiMock.get.mockResolvedValueOnce({
      data: pgtAnalysis([pgtEmbryo({ sample: 'EMB2', call: 'uninformative', qc: TRI_QC, mixed_homologs: ['maternal'] })]),
    });
    // As the app's client: an answer stays fresh, so only the invalidation asks again.
    const client = createTestQueryClient({ defaultOptions: { queries: { staleTime: 30_000 } } });
    const { result } = renderUncalled('F1', true, client);
    await waitFor(() => expect(result.current.get(1)?.uncalled.size).toBe(1));

    // The members, the pedigree or an indication changed: the family page invalidates this key.
    apiMock.get.mockResolvedValueOnce({
      data: pgtAnalysis([pgtEmbryo({ sample: 'EMB2', call: 'affected_or_at_risk' })]),
    });
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['pgt-analysis', 'F1'] });
    });

    await waitFor(() => expect(result.current.get(1)?.uncalled.size).toBe(0));
    expect(apiMock.get).toHaveBeenCalledTimes(2);
  });

  // Each indication's calls are its own: an embryo uncalled at one is named there only.
  it('names each indication its own embryos', async () => {
    const mixed = pgtEmbryo({ sample: 'EMB2', call: 'uninformative', qc: TRI_QC, mixed_homologs: ['maternal'] });
    apiMock.get.mockResolvedValue({
      data: pgtAnalysis([], {}, {
        indications: [
          pgtIndication([pgtEmbryo({ sample: 'EMB2', call: 'affected_or_at_risk' })]),
          pgtIndication([mixed], { position: 2, label: 'GENE2' }),
        ],
      }),
    });

    const { result } = renderUncalled('F1');

    await waitFor(() => expect(result.current.get(2)?.uncalled.size).toBe(1));
    expect(result.current.get(1)?.uncalled.size).toBe(0);
    expect(result.current.get(2)?.uncalled.has('EMB2')).toBe(true);
  });

  it('asks for nothing while disabled or without a family, and names no embryo', async () => {
    const disabled = renderUncalled('F1', false);
    const noFamily = renderUncalled('', true);

    await settled();
    expect(apiMock.get).not.toHaveBeenCalled();
    expect(disabled.result.current.size).toBe(0);
    expect(noFamily.result.current.size).toBe(0);
  });

  it('names no embryo while the analysis fails or holds no embryos', async () => {
    apiMock.get.mockRejectedValueOnce(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));
    const failed = renderUncalled('F1');
    await waitFor(() => expect(apiMock.get).toHaveBeenCalledTimes(1));
    await settled();
    expect(failed.result.current.size).toBe(0);

    // A family without an indication: the analysis holds no calls to read.
    apiMock.get.mockResolvedValueOnce({ data: { ...pgtAnalysis([]), indications: [] } });
    const empty = renderUncalled('F2');
    await waitFor(() => expect(apiMock.get).toHaveBeenCalledTimes(2));
    await settled();
    expect(empty.result.current.size).toBe(0);
  });
});
