// What the parents of a child who carries an SV show of it, in words: their own call, or that a missing
// one does not show that the SV is de novo, with their depth as a number and no verdict.
import { describe, expect, it } from 'vitest';

import { svParentCall, svParentDepth, svParentOf } from '../../../test/svParents';
import { svParentsText, svWithParents, type SvWithParents } from '../structuralVariantParents';
import { structuralVariant } from '../../../test/variants';

// Coordinates under 1,000, so the locus reads the same in every locale.
const sv = (parents: SvWithParents['parents'], fields: Partial<SvWithParents> = {}): SvWithParents => ({
  chrom: '16',
  source: 'wisecondorx',
  inheritance: null,
  parents,
  ...fields,
});
const CALL = svParentCall({ start: 100, end: 400, overlap_percent: 91 });

describe('svParentsText', () => {
  it("names the parent's own call, its caller, its place and how much it overlaps, and who has none", () => {
    expect(svParentsText(sv([svParentOf('mother', { call: CALL }), svParentOf('father')], { inheritance: 'maternal' }))).toBe(
      'The mother has the same SV in her own WisecondorX calls: chr16:100-400 (91 % overlap). ' +
        'No matching call in the father.',
    );
    // Both parents; an insertion's breakpoint has no overlap.
    const insertion = svParentCall({ start: 100, end: 100, overlap_percent: null });
    expect(
      svParentsText(
        sv([svParentOf('mother', { call: insertion }), svParentOf('father', { call: insertion })], {
          source: 'sniffles',
          inheritance: 'inherited',
        }),
      ),
    ).toBe(
      'The mother has the same SV in her own sniffles calls: chr16:100-100. ' +
        'The father has the same SV in his own sniffles calls: chr16:100-100.',
    );
  });

  it("says why a father's call gives a son's X no inheritance", () => {
    expect(svParentsText(sv([svParentOf('mother'), svParentOf('father', { call: CALL })], { chrom: 'X' }))).toBe(
      'The father has the same SV in his own WisecondorX calls: chrX:100-400 (91 % overlap). ' +
        'A son does not get this chromosome from his father. No matching call in the mother.',
    );
  });

  it('says that a missing call does not show the SV is de novo, with the depth as a number', () => {
    const none = 'No matching call in the parents. This does not show it is de novo.';
    expect(svParentsText(sv([svParentOf('mother'), svParentOf('father')]))).toBe(none);
    expect(
      svParentsText(
        sv([
          svParentOf('mother', { depth: svParentDepth(0.02, 58) }),
          svParentOf('father', { depth: svParentDepth(-0.04, 1) }),
        ]),
      ),
    ).toBe(`${none} Depth in the parents (log2): mother +0.02 (58 bins), father −0.04 (1 bin).`);
  });

  it('writes a depth that was not measured as such, never as a level', () => {
    expect(
      svParentsText(
        sv([
          svParentOf('mother', { depth: svParentDepth(0.02, 58) }),
          svParentOf('father', { depth: svParentDepth(null, 0) }),
        ]),
      ),
    ).toMatch(/father not measured\.$/);
  });

  it('names one parent, or each sample where the family holds two of them', () => {
    expect(svParentsText(sv([svParentOf('mother', { depth: svParentDepth(null, 0) })]))).toBe(
      'No matching call in the mother. This does not show it is de novo. ' +
        'Depth in the mother (log2): mother not measured.',
    );
    const mothers = [
      svParentOf('mother', { sample: 'MOTHER1', call: CALL }),
      svParentOf('mother', { sample: 'MOTHER2' }),
    ];
    expect(svParentsText(sv([...mothers, svParentOf('father')], { inheritance: 'maternal' }))).toMatch(
      /^The mother \(MOTHER1\) has the same SV.*\. No matching call in the mother \(MOTHER2\) and father\.$/,
    );
  });

  it("says nothing of an SV whose parents' own calls are not read", () => {
    expect(svParentsText(sv([]))).toBeNull();
    expect(svParentsText(svWithParents(structuralVariant({ id: 'sv1', chr: '1', start: 1, end: 2, type: 'DEL', genotypes: [] })))).toBeNull();
  });
});
