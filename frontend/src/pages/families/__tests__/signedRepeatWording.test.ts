import { describe, expect, it } from 'vitest';

import { describeCountUnitWarning } from '../../../lib/repeatStatus';
import { SIGNED_REPEAT_EXPANSIONS } from '../../../test/signedAnalysisFixture';
import {
  describeCountUnitMargin,
  describeCountUnits,
  describeRepeatCall,
  describeRepeatLocusCalls,
  describeRepeatLocusEvidence,
  describeRepeatThresholds,
} from '../signedRepeatWording';

// Each repeat call's near-boundary warning and each locus's QA count correction, as the signed view
// words them in the repeat page's words (signed_record_findings.repeat_expansion_calls,
// repeat_count_units.py).
describe('the repeat calls as worded', () => {
  it('says the warning beside the call in the repeat page’s words, and each locus’s record', () => {
    const [htt, fmr1] = SIGNED_REPEAT_EXPANSIONS.loci;
    expect(describeRepeatCall(fmr1.calls[0])).toBe(
      'MOTHER 1/2: 30, 53 repeats — Grey zone ⚠ Near a boundary: 53 is within 3 repeats of 55 (Premutation)',
    );
    // In the words of the repeat page's own warning.
    expect(describeRepeatCall(fmr1.calls[0])).toContain(
      describeCountUnitWarning({ repeat_count: 53, margin: 3, boundaries: [{ repeat_count: 55, status: 'premutation' }] }),
    );
    expect(describeRepeatLocusCalls(fmr1)).toBe(
      'MOTHER 1/2: 30, 53 repeats — Grey zone ⚠ Near a boundary: 53 is within 3 repeats of 55 (Premutation). Count correction: none (no QA record).',
    );
    expect(describeRepeatLocusCalls(htt)).toBe(
      'PROBAND 0/1: 18, 40 repeats — Pathogenic. Count correction: none — Report 7 (qa-lead, 2026-10-15 09:00 UTC).',
    );
    // A locus without calls says its record alone.
    expect(describeRepeatLocusCalls({ ...fmr1, calls: [] })).toBe('Count correction: none (no QA record).');
    // A record that confirms no correction: its reason, by whom and when.
    expect(
      describeCountUnits({
        count_offset: 0,
        reason: 'New TRGT catalogue',
        updated_by: 'qa-lead',
        updated_at: '2026-10-21T08:00:00+00:00',
      }),
    ).toBe('none — New TRGT catalogue (qa-lead, 2026-10-21 08:00 UTC)');
    expect(describeCountUnitMargin(3)).toBe(
      'A count within 3 repeats of a classification boundary was marked ⚠ Near a boundary: TRGT’s count need not be the clinical repeat number the cut-offs count, and a difference of that size could change its status. The status stands as classified.',
    );
    expect(describeRepeatThresholds(fmr1)).toBe(
      'benign 5–44, grey zone from 45, premutation from 55, pathogenic 201–2000',
    );
    expect(
      describeRepeatCall({
        ...htt.calls[0],
        alleles: [
          { ...htt.calls[0].alleles[0], interruption_label: 'AGG interrupted' },
          htt.calls[0].alleles[1],
        ],
      }),
    ).toBe('PROBAND 0/1: 18 [AGG interrupted], 40 repeats — Pathogenic');
  });

  it('says what each count rested on, leaving out what TRGT did not give', () => {
    const [htt] = SIGNED_REPEAT_EXPANSIONS.loci;
    expect(describeRepeatLocusEvidence(htt)).toBe('PROBAND 18: 54 bp; 40: 120 bp (117–126), 12 reads, purity 98 %.');
    const [call] = htt.calls;
    const nothing = { bp_length: null, length_range: null, support_reads: null, purity: null, methylation: null };
    const oneRead = { ...nothing, repeat_count: null, support_reads: 1, methylation: 0.42 };
    expect(
      describeRepeatLocusEvidence({
        ...htt,
        calls: [
          { ...call, alleles: [{ ...call.alleles[0], ...nothing }] },
          { ...call, sample: 'MOTHER', alleles: [{ ...call.alleles[0], ...oneRead }] },
        ],
      }),
    ).toBe('MOTHER ?: 1 read, methylation 42 %.');
    expect(describeRepeatLocusEvidence({ ...htt, calls: [] })).toBeNull();
  });
});
