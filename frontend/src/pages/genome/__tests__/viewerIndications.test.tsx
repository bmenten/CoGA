// The family's indications as the genome overview and the chromosome view show them: each with its
// region of interest on the assembly shown, its members' statuses for its disorder, and the
// embryos its calls leave uncalled for markers mixing both of a parent's homologs; until the PGT
// analysis that says so is read, no disease haplotype at any of them.
import { QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ApiFamilyIndication, ApiFamilyMember, ApiFamilyRelationship } from '../../../lib/apiTypes';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { indicationsAt } from '../../../test/familyIndication';
import { familyMember } from '../../../test/familyMember';
import { pgtAnalysis, pgtEmbryo, pgtIndication } from '../../../test/pgtAnalysis';
import { trackIndication } from '../../../test/trackIndication';
import { ANALYSIS_FAILED_WARNING, ANALYSIS_LOADING_WARNING } from '../../../lib/useUncalledEmbryos';

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

import {
  legendInheritanceModels,
  roiViewWindow,
  useViewerIndications,
  viewerRois,
  type ViewerIndication,
} from '../viewerIndications';

const FATHER = familyMember({ sample_id: 'FATHER1', role: 'father', affected: false, sex: 'male' });
const MOTHER = familyMember({ sample_id: 'MOTHER', role: 'mother', affected: true, sex: 'female' });
const EMBRYO = familyMember({ sample_id: 'EMB1', role: 'embryo', affected: false, sex: 'female' });

const indication = (position: number, chr: string, assemblyId: string, affected: string): ApiFamilyIndication => ({
  ...indicationsAt(
    { query: `GENE${position}`, label: `GENE${position}`, source: 'gene', assembly_id: assemblyId, chr, start: 1_000, end: 2_000 },
    position === 1 ? 'AD' : 'AR',
    [
      {
        sample_id: affected,
        clinical_status: 'affected',
        carrier_status: 'unknown',
        carrier_type: null,
        carrier_evidence: {},
        pgt_role: null,
      },
    ],
  )[0],
  position,
  label: `Disorder ${position}`,
});

// EMB1's markers at indication 2 mix both of its mother's homologs.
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

const renderIndications = (
  members: ApiFamilyMember[],
  indications: ApiFamilyIndication[],
  assemblyId = 'asm1',
  relationships: ApiFamilyRelationship[] = [],
) => {
  const client = createTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook(() => useViewerIndications('F1', { members, indications, relationships }, assemblyId), { wrapper });
};

describe('useViewerIndications', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
    apiMock.get.mockResolvedValue({
      data: pgtAnalysis([], {}, {
        indications: [
          pgtIndication([pgtEmbryo({ sample: 'EMB1', call: 'affected_or_at_risk' })]),
          pgtIndication(
            [pgtEmbryo({ sample: 'EMB1', call: 'uninformative', qc: TRI_QC, mixed_homologs: ['maternal'] })],
            { position: 2, label: 'Disorder 2' },
          ),
        ],
      }),
    });
  });

  // The dominant rule needs two people: two samples of one person are one, as the PGT analysis
  // counts them (backend/app/services/pgt_analysis.py).
  it('gives each member the person it is a sample of, by the same-individual links', () => {
    const second = familyMember({ sample_id: 'MOTHER_2', role: 'relative', affected: true, sex: 'female' });
    const { result } = renderIndications(
      [FATHER, MOTHER, second, EMBRYO],
      [indication(1, '1', 'asm1', 'MOTHER')],
      'asm1',
      [
        {
          id: 'link',
          relationship_type: 'same_individual',
          sample_id_a: 'MOTHER_2',
          sample_id_b: 'MOTHER',
          role_a: null,
          role_b: null,
          source: 'manual',
          metadata: {},
        },
      ],
    );
    expect(result.current[0].members.map((member) => [member.sample_id, member.person_id])).toEqual([
      ['FATHER1', 'FATHER1'],
      ['MOTHER', 'MOTHER'],
      ['MOTHER_2', 'MOTHER'],
      ['EMB1', 'EMB1'],
    ]);
  });

  it("gives each indication its members' statuses for its disorder, its region on the assembly, and its uncalled embryos", async () => {
    const { result } = renderIndications(
      [FATHER, MOTHER, EMBRYO],
      [indication(1, '1', 'asm1', 'FATHER1'), indication(2, '7', 'asm1', 'EMB1'), indication(3, '2', 'asm2', 'MOTHER')],
    );

    const affected = (item: ViewerIndication) =>
      item.members.filter((member) => member.affected).map((member) => member.sample_id);
    expect(result.current.map(affected)).toEqual([['FATHER1'], ['EMB1'], ['MOTHER']]);
    expect(result.current.map((item) => item.inheritanceModel)).toEqual(['AD', 'AR', 'AR']);
    // The third's region is on another assembly than the one shown.
    expect(result.current.map((item) => item.region?.label ?? null)).toEqual(['GENE1', 'GENE2', null]);

    await waitFor(() => expect(result.current[1].uncalled.has('EMB1')).toBe(true));
    expect(result.current[0].uncalled.size).toBe(0);
    expect(result.current[2].uncalled.size).toBe(0);
    expect(apiMock.get).toHaveBeenCalledWith('/families/F1/pgt-analysis');
  });

  // It fails closed: the tracks read no disease haplotype, and so no risk state, at any indication
  // while the analysis loads or after it failed, so they never give a call the family page does not.
  it('withholds every disease haplotype while the PGT analysis loads, and after it failed', async () => {
    let answer: (value: unknown) => void = () => undefined;
    apiMock.get.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    const indications = [indication(1, '1', 'asm1', 'FATHER1'), indication(2, '7', 'asm1', 'EMB1')];
    const loading = renderIndications([FATHER, MOTHER, EMBRYO], indications);

    expect(loading.result.current.map((item) => item.diseaseHaplotypeWithheld)).toEqual([
      ANALYSIS_LOADING_WARNING,
      ANALYSIS_LOADING_WARNING,
    ]);
    answer({ data: pgtAnalysis([pgtEmbryo({ sample: 'EMB1', call: 'carrier' })]) });
    await waitFor(() => expect(loading.result.current[0].diseaseHaplotypeWithheld).toBeNull());

    apiMock.get.mockRejectedValueOnce(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));
    const failed = renderIndications([FATHER, MOTHER, EMBRYO], indications);
    await waitFor(() => expect(failed.result.current[0].diseaseHaplotypeWithheld).toBe(ANALYSIS_FAILED_WARNING));
    expect(failed.result.current[1].diseaseHaplotypeWithheld).toBe(ANALYSIS_FAILED_WARNING);
  });

  // The PGT analysis is read only where a track can use it: an embryo, and a region to read at.
  it('reads no PGT analysis without an embryo, or without a region on the assembly', async () => {
    renderIndications([FATHER, MOTHER], [indication(1, '1', 'asm1', 'FATHER1')]);
    renderIndications([FATHER, MOTHER, EMBRYO], [indication(1, '1', 'asm2', 'FATHER1')]);
    renderIndications([FATHER, MOTHER, EMBRYO], []);

    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(apiMock.get).not.toHaveBeenCalled();
  });
});

describe('viewerRois', () => {
  const withRegion = (position: number, label: string, region: ViewerIndication['region']): ViewerIndication => ({
    ...trackIndication({ position, label }),
    region,
  });
  const region = (label: string, start: number) => ({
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
      [withRegion(1, 'Disorder A', region('GENE1', 100)), withRegion(2, 'Disorder B', region('GENE2', 900)), withRegion(3, 'Disorder C', null)],
      (roi) => (roi.start < 500 ? { startX: roi.start / 10, endX: roi.end / 10 } : null),
    );
    expect(rois).toEqual([{ startX: 10, endX: 20, title: 'Disorder A · ROI GENE1 chr1:100-200' }]);
  });

  it('names a region once: not again where the label is its gene, nor by the region as written', () => {
    const written = { ...region('chr1:100-200', 100), source: 'region' as const };
    const named = (label: string, roi: ViewerIndication['region']) =>
      viewerRois([withRegion(1, label, roi)], () => ({ startX: 0, endX: 1 }))[0].title;

    expect(named('GENE1', region('GENE1', 100))).toBe('GENE1 · ROI chr1:100-200');
    expect(named('chr1:100-200', written)).toBe('ROI chr1:100-200');
  });

  it("explains the risk colours of the indications with a region on the assembly", () => {
    expect(
      legendInheritanceModels([
        { ...withRegion(1, 'Disorder A', region('GENE1', 100)), inheritanceModel: 'AD' },
        { ...withRegion(2, 'Disorder B', region('GENE2', 900)), inheritanceModel: 'AR' },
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
