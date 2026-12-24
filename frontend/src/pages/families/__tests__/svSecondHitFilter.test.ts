import { describe, expect, it } from 'vitest';
import { describeSvSecondHitFilter } from '../svSecondHitFilter';

describe('describeSvSecondHitFilter', () => {
  const LEFT_OUT = 'left out: too common, too weakly called, or seen by depth alone.';

  it.each([
    [{ svs: 1, left_out: 0 }, '“Also hit by an SV” kept the genes that 1 SV damages in an affected person.'],
    [
      { svs: 12, left_out: 3 },
      `“Also hit by an SV” kept the genes that 12 SVs damage in an affected person. 3 more were ${LEFT_OUT}`,
    ],
    [{ svs: 0, left_out: 1 }, `“Also hit by an SV” kept no gene. 1 was ${LEFT_OUT}`],
    [
      { svs: 0, left_out: 0 },
      '“Also hit by an SV” kept no gene: no SV of this analysis damages a gene in an affected person, or no SVs are loaded.',
    ],
  ])('says what %o means', (read, text) => {
    expect(describeSvSecondHitFilter(read)).toBe(text);
  });
});
