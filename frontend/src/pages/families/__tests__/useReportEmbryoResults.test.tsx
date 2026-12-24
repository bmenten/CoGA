import { QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ApiFamilyRecord } from '../../../lib/apiTypes';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { familyMember } from '../../../test/familyMember';
import { pgtAnalysis, pgtEmbryo } from '../../../test/pgtAnalysis';
import { useReportEmbryoResults } from '../useReportEmbryoResults';
import { useReportPageAnalysis } from '../useReportPageAnalysis';

// On which live reports the embryo results stand: those whose signed record holds them
// (signed_record_sections.build_record_sections, SignoutScope.holds_application).

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const blocksOf = (sample: string) => ({
  inputs: {
    haplotype_sources: [
      {
        sample,
        source: 'glimpse2',
        filename: 'f.vcf.gz',
        blocks: 3,
        loaded_at: null,
      },
    ],
    blocks_outdated: false,
  },
});

const reportOf = (analyses: string[], childRole: 'embryo' | 'fetus' | 'proband', search = '') => {
  const family = {
    family_id: 'F1',
    members: [
      familyMember({
        sample_id: 'E1',
        role: childRole,
        affected: false,
        sex: 'female',
      }),
      familyMember({
        sample_id: 'MOTHER',
        role: 'mother',
        affected: false,
        sex: 'female',
      }),
    ],
    indications: [],
    metadata: { analyses },
  } as unknown as ApiFamilyRecord;
  const client = createTestQueryClient();
  return renderHook(
    () => useReportEmbryoResults(family, useReportPageAnalysis('F1', family.metadata, search).holdsEmbryoResults),
    {
      wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
    },
  ).result;
};

describe('the embryo results on the live report', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
    apiMock.get.mockResolvedValue({
      data: pgtAnalysis([pgtEmbryo({ sample: 'E1' })], {}, blocksOf('E1')),
    });
  });

  it('stand on the report of a family with an embryo', async () => {
    expect(reportOf(['pgt'], 'embryo').current.shown).toBe(true);
    await waitFor(() => expect(apiMock.get).toHaveBeenCalledWith('/families/F1/pgt-analysis'));
  });

  it('are not asked for in a family without an embryo, a pregnancy’s fetus included', () => {
    expect(reportOf(['long_read_wgs'], 'proband').current.shown).toBe(false);
    expect(reportOf(['monogenic_nipt'], 'fetus').current.shown).toBe(false);
    expect(apiMock.get).not.toHaveBeenCalled();
  });

  it('stand in a family with a monogenic NIPT only where an embryo has haplotype blocks of its own', async () => {
    const withBlocks = reportOf(['monogenic_nipt'], 'embryo');
    await waitFor(() => expect(withBlocks.current.shown).toBe(true));

    apiMock.get.mockClear();
    apiMock.get.mockResolvedValue({
      data: pgtAnalysis([pgtEmbryo({ sample: 'E1' })], {}, blocksOf('MOTHER')),
    });
    const without = reportOf(['monogenic_nipt'], 'embryo');
    await waitFor(() => expect(apiMock.get).toHaveBeenCalled());
    expect(without.current.shown).toBe(false);
  });

  it('are of the PGT alone where the family holds several analyses', () => {
    expect(reportOf(['pgt', 'long_read_wgs'], 'embryo', '?analysis=pgt').current.shown).toBe(true);
    expect(reportOf(['pgt', 'long_read_wgs'], 'embryo', '?analysis=long_read_wgs').current.shown).toBe(false);
    // A family that holds none of the analyses the section is read for shows them with each.
    expect(reportOf(['short_read_wgs', 'long_read_wgs'], 'embryo', '?analysis=long_read_wgs').current.shown).toBe(
      true,
    );
  });

  it('make the report incomplete when they could not be loaded', async () => {
    apiMock.get.mockRejectedValue(new Error('offline'));
    const report = reportOf(['pgt'], 'embryo');
    await waitFor(() => expect(report.current.failedParts.map(({ name }) => name)).toEqual(['the embryo results']));
  });

  it('make the report incomplete when the embryos’ gains and losses could not be read, until they are', async () => {
    const analysis = pgtAnalysis([pgtEmbryo({ sample: 'E1' })], {}, blocksOf('E1'));
    apiMock.get.mockResolvedValueOnce({ data: { ...analysis, copy_number: { unavailable: 'Not read.' } } });
    const report = reportOf(['pgt'], 'embryo');
    await waitFor(() =>
      expect(report.current.failedParts.map(({ name }) => name)).toEqual(['the embryos’ copy number']),
    );
    expect(report.current.shown).toBe(true);

    report.current.failedParts[0].retry();
    await waitFor(() => expect(report.current.failedParts).toEqual([]));
  });
});
