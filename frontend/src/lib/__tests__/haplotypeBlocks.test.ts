// The lanes a member's haplotype block is drawn on, and the homolog of the embryos' parents each shows.
import { describe, expect, it } from 'vitest';
import { getHaplotypeLaneSignature, getRenderableHaplotypeLanes } from '../haplotypeBlocks';

describe('getHaplotypeLaneSignature', () => {
  // The paternal grandmother is stored with role "mother", but the backend tags the homolog she
  // shares paternal and her other one untransmitted.
  const grandmother = { sample_id: 'GM', role: 'mother', sex: 'female' };
  const block = { chr: '1', start: 0, end: 100, hap1: '0', hap2: '1' };

  it('uses the lineage tag, not the role, to pick the origin', () => {
    const tagged = { ...block, hap1_lineage: 'untransmitted', hap2_lineage: 'paternal' };
    expect(getHaplotypeLaneSignature(grandmother, tagged, 'hap2', '1')).toEqual({ origin: 'paternal', value: '1' });
    // Untransmitted: no homolog of the embryos' parents, drawn grey.
    expect(getHaplotypeLaneSignature(grandmother, tagged, 'hap1', '1')).toBeNull();
    // Unknown: it may be any of theirs, and names none.
    expect(getHaplotypeLaneSignature(grandmother, { ...block, hap2_lineage: 'unknown' }, 'hap2', '1')).toBeNull();
  });

  it('reads the origin from the role on a block without a lineage tag', () => {
    expect(getHaplotypeLaneSignature(grandmother, block, 'hap1', '1')).toEqual({ origin: 'maternal', value: '0' });
    expect(getHaplotypeLaneSignature(grandmother, block, 'hap2', '1')).toEqual({ origin: 'maternal', value: '1' });
  });
});

describe('getRenderableHaplotypeLanes', () => {
  const son = { sample_id: 'SON', role: 'embryo', sex: 'male' };
  const block = { chr: 'X', start: 600_000, end: 650_000, hap1: '0', hap2: '1' };

  it("draws a son's one X outside the pseudo-autosomal regions, and both his copies within one", () => {
    expect(getRenderableHaplotypeLanes(son, { ...block, hemizygous_in_males: true }, 'X')).toEqual(['hap2']);
    expect(getRenderableHaplotypeLanes(son, { ...block, hemizygous_in_males: false }, 'X')).toEqual(['hap1', 'hap2']);
    expect(getRenderableHaplotypeLanes({ ...son, sex: 'female' }, { ...block, hemizygous_in_males: true }, 'X')).toEqual([
      'hap1',
      'hap2',
    ]);
  });

  it("draws a father's one X from his first lane, where the import stores it", () => {
    const father = { sample_id: 'FATHER', role: 'father', sex: 'male' };
    expect(getRenderableHaplotypeLanes(father, { ...block, hemizygous_in_males: true }, 'X')).toEqual(['hap1']);
  });
});
