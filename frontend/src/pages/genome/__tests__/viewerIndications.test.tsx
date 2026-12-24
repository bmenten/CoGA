// The family's indications as the genome overview and the chromosome view show them: each with its
// region of interest on the assembly shown and what the PGT analysis read at it; until that is read,
// no risk state at any of them.
import { QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ApiFamilyIndication, ApiFamilyMember } from '../../../lib/apiTypes';
import { ANALYSIS_FAILED_WARNING, ANALYSIS_LOADING_WARNING, readingOf, unreadIndication } from '../../../lib/haplotypeIndicationRisk';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { indicationsAt } from '../../../test/familyIndication';
import { familyMember } from '../../../test/familyMember';
import { pgtAnalysis, pgtEmbryo, pgtIndication, pgtMember } from '../../../test/pgtAnalysis';
import { trackIndication } from '../../../test/trackIndication';

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

import {
  legendInheritanceModels,
  roiViewWindow,
  useViewerIndications,
  viewerRois,
  type ViewerIndication,
} from '../viewerIndications';

const FATHER = familyMember({ sample_id: 'FATHER1', role: 'father', affected: true, sex: 'male' });
const MOTHER = familyMember({ sample_id: 'MOTHER', role: 'mother', affected: false, sex: 'female' });
const EMBRYO = familyMember({ sample_id: 'EMB1', role: 'embryo', affected: false, sex: 'female' });

const region = (position: number, chr: string, assemblyId: string) =>
  ({ query: `GENE${position}`, label: `GENE${position}`, source: 'gene', assembly_id: assemblyId, chr, start: 1_000, end: 2_000 }) as const;

const indication = (position: number, chr: string, assemblyId = 'asm1'): ApiFamilyIndication => ({
  ...indicationsAt(region(position, chr, assemblyId), position === 1 ? 'AD' : 'AR')[0],
  position,
  label: `Disorder ${position}`,
});

/** What the PGT analysis read at `of`: the father and EMB1 at risk. */
const readAt = (of: ApiFamilyIndication) =>
  pgtIndication([pgtEmbryo({ sample: 'EMB1', call: 'affected_or_at_risk' })], {
    position: of.position,
    label: of.label,
    inheritance_model: of.inheritance_model,
    region_of_interest: of.roi && { query: of.roi.query, label: of.roi.label, source: 'gene', chrom: of.roi.chr, start: of.roi.start, end: of.roi.end },
    members: [pgtMember({ sample: 'FATHER1', risk_state: 'affected_or_at_risk' })],
  });

const renderIndications = (
  indications: ApiFamilyIndication[],
  { members = [FATHER, MOTHER, EMBRYO], hasHaplotypeTracks = true }: { members?: ApiFamilyMember[]; hasHaplotypeTracks?: boolean } = {},
) => {
  const client = createTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const family = { family_id: 'F1', members, indications, relationships: [], metadata: {} };
  return renderHook(() => useViewerIndications(family, 'asm1', hasHaplotypeTracks), { wrapper });
};

describe('useViewerIndications', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
  });

  it('gives each indication its region on the assembly and what the PGT analysis read at it', async () => {
    // The third's region is on another assembly than the one shown.
    const indications = [indication(1, '1'), indication(2, '7'), indication(3, '2', 'asm2')];
    const analysis = pgtAnalysis([], {}, { indications: indications.map(readAt) });
    apiMock.get.mockResolvedValue({ data: analysis });
    const { result } = renderIndications(indications);

    expect(result.current.map((item) => item.inheritanceModel)).toEqual(['AD', 'AR', 'AR']);
    expect(result.current.map((item) => item.region?.label ?? null)).toEqual(['GENE1', 'GENE2', null]);
    await waitFor(() =>
      expect(result.current.map((item) => item.reading)).toEqual(
        analysis.indications.map((read) => readingOf(analysis, read)),
      ),
    );
    expect(result.current[1].reading.states.get('FATHER1')).toBe('affected_or_at_risk');
  });

  // A family without an embryo reads its tracks' states from the same answer.
  it("reads the analysis of a family without an embryo too", async () => {
    const [only] = [indication(1, '1')];
    apiMock.get.mockResolvedValue({ data: pgtAnalysis([], {}, { indications: [{ ...readAt(only), embryos: [] }] }) });
    const { result } = renderIndications([only], { members: [FATHER, MOTHER] });
    await waitFor(() => expect(result.current[0].reading.states).toEqual(new Map([['FATHER1', 'affected_or_at_risk']])));
  });

  // An answer that is not there never reads as no risk.
  it('gives no reading, and says why, while the PGT analysis loads and after it failed', async () => {
    let answer: (value: unknown) => void = () => undefined;
    apiMock.get.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    const indications = [indication(1, '1'), indication(2, '7')];
    const loading = renderIndications(indications);
    const loadingReading = unreadIndication(ANALYSIS_LOADING_WARNING);
    expect(loading.result.current.map((item) => item.reading)).toEqual([loadingReading, loadingReading]);
    answer({ data: pgtAnalysis([], {}, { indications: indications.map(readAt) }) });
    await waitFor(() => expect(loading.result.current[0].reading.withheld).toBeNull());

    apiMock.get.mockRejectedValueOnce(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));
    const failed = renderIndications(indications);
    const failedReading = unreadIndication(ANALYSIS_FAILED_WARNING);
    await waitFor(() => expect(failed.result.current.map((item) => item.reading)).toEqual([failedReading, failedReading]));
  });

  // The indication was edited since this record was read: its answer is of another locus or model.
  it.each<[string, Partial<ReturnType<typeof readAt>>]>([
    ['is not in the analysis', { position: 9 }],
    ['was read at another region of interest', { region_of_interest: { ...readAt(indication(1, '1')).region_of_interest!, start: 5 } }],
    ['was read without a region of interest', { region_of_interest: null }],
    ['was read under another model', { inheritance_model: 'AR' }],
  ])('gives no reading for an indication that %s', async (_what, read) => {
    const indications = [indication(1, '1'), indication(2, '7')];
    const served = [{ ...readAt(indications[0]), ...read }, readAt(indications[1])];
    apiMock.get.mockResolvedValue({ data: pgtAnalysis([], {}, { indications: served }) });
    const { result } = renderIndications(indications);
    await waitFor(() => expect(result.current[1].reading.withheld).toBeNull());
    expect(result.current[0].reading).toEqual(unreadIndication(ANALYSIS_FAILED_WARNING));
  });

  // The PGT analysis is read only where a track can show it.
  it('reads no PGT analysis without a haplotype track, or without a region on the assembly', async () => {
    renderIndications([indication(1, '1')], { hasHaplotypeTracks: false });
    renderIndications([indication(1, '1', 'asm2')]);
    renderIndications([]);

    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(apiMock.get).not.toHaveBeenCalled();
  });
});

describe('viewerRois', () => {
  const withRegion = (position: number, label: string, region: ViewerIndication['region']): ViewerIndication => ({
    ...trackIndication({ position, label }),
    region,
  });
  const locus = (label: string, start: number) => ({
    query: label,
    label,
    source: 'gene' as const,
    assembly_id: null,
    chr: '1',
    start,
    end: start + 100,
  });

  it('places each region the track draws, named by its indication and its genes and coordinates, and leaves out the rest', () => {
    const rois = viewerRois(
      [withRegion(1, 'Disorder A', locus('GENE1', 100)), withRegion(2, 'Disorder B', locus('GENE2', 900)), withRegion(3, 'Disorder C', null)],
      (roi) => (roi.start < 500 ? { startX: roi.start / 10, endX: roi.end / 10 } : null),
    );
    expect(rois).toEqual([{ startX: 10, endX: 20, title: 'Disorder A · ROI GENE1 chr1:100-200' }]);
  });

  it('names a region once: not again where the label is its gene, nor by the region as written', () => {
    const written = { ...locus('chr1:100-200', 100), source: 'region' as const };
    const named = (label: string, roi: ViewerIndication['region']) =>
      viewerRois([withRegion(1, label, roi)], () => ({ startX: 0, endX: 1 }))[0].title;

    expect(named('GENE1', locus('GENE1', 100))).toBe('GENE1 · ROI chr1:100-200');
    expect(named('chr1:100-200', written)).toBe('ROI chr1:100-200');
  });

  it("explains the risk colours of the indications with a region on the assembly", () => {
    expect(
      legendInheritanceModels([
        { ...withRegion(1, 'Disorder A', locus('GENE1', 100)), inheritanceModel: 'AD' },
        { ...withRegion(2, 'Disorder B', locus('GENE2', 900)), inheritanceModel: 'AR' },
        { ...withRegion(3, 'Disorder C', null), inheritanceModel: 'XLR' },
      ]),
    ).toEqual(['AD', 'AR']);
  });
});

describe('roiViewWindow', () => {
  it('opens the region with a tenth of its span on each side, at least 5 kb, within the chromosome', () => {
    const roi = { query: 'G', label: 'G', source: 'gene' as const, assembly_id: null, chr: '1', start: 1_000_000, end: 1_200_000 };
    expect(roiViewWindow(roi)).toEqual({ start: 980_000, end: 1_220_000 });
    expect(roiViewWindow({ ...roi, start: 1_000, end: 1_040 })).toEqual({ start: 0, end: 6_040 });
    expect(roiViewWindow(roi, 1_210_000)).toEqual({ start: 980_000, end: 1_210_000 });
  });
});
