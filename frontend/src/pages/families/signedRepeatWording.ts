// A signed record's repeat calls (REQ-DIAG-004, REQ-TRACE-007), worded for the signed view as the
// repeat page words them: a locus's thresholds, each sample's call with TRGT's own count beside a
// count QA's correction changed and the counts near a boundary, and QA's count correction at the
// locus, as `signed_record_findings.py` froze them. `signedReportRecord.ts` reads the section.

import type {
  SnapshotCountUnits,
  SnapshotRepeatCall,
  SnapshotRepeatExpansions,
  SnapshotRepeatLocus,
} from '../../lib/apiSchema.generated';
import {
  COUNT_UNIT_MARK,
  describeCountOffset,
  describeCountUnitWarning,
  repeatStatusLabel,
} from '../../lib/repeatStatus';
import { formatReportTime } from './signedReportRecord';

/** A locus's thresholds as the record froze them: "grey zone from 27, pathogenic from 36". */
export const describeRepeatThresholds = (locus: SnapshotRepeatLocus): string => {
  const parts = [
    locus.thresholds.intermediate_min !== null ? `grey zone from ${locus.thresholds.intermediate_min}` : null,
    locus.thresholds.premutation_min !== null ? `premutation from ${locus.thresholds.premutation_min}` : null,
    locus.thresholds.pathogenic_min !== null ? `pathogenic from ${locus.thresholds.pathogenic_min}` : null,
  ].filter((part): part is string => part !== null);
  return parts.length ? parts.join(', ') : 'no thresholds';
};

/** An allele's size as frozen: its count, with TRGT's own where QA's correction changed it. */
const describeRepeatAlleleSize = (allele: SnapshotRepeatCall['alleles'][number]): string => {
  if (allele.repeat_count === null) return allele.bp_length !== null ? `${allele.bp_length} bp` : '?';
  return allele.trgt_repeat_count !== null && allele.trgt_repeat_count !== allele.repeat_count
    ? `${allele.repeat_count} (TRGT ${allele.trgt_repeat_count})`
    : String(allele.repeat_count);
};

/**
 * One sample's call: "PROBAND 0/1: 18, 40 repeats — Pathogenic", with TRGT's own count beside a
 * count QA's correction changed ("17 (TRGT 18), 39 (TRGT 40) repeats"), and beside it each of its
 * counts the record froze near a boundary, in the repeat page's words: "… — Grey zone ⚠ Near a
 * boundary: 53 is within 3 repeats of 55 (Premutation)".
 */
export const describeRepeatCall = (call: SnapshotRepeatCall): string => {
  const sizes = call.alleles.map(describeRepeatAlleleSize).join(', ');
  const warnings = call.alleles.flatMap((allele) =>
    allele.count_unit_warning ? [describeCountUnitWarning(allele.count_unit_warning)] : [],
  );
  return `${call.sample} ${call.genotype ?? 'no call'}${sizes ? `: ${sizes} repeats` : ''} — ${repeatStatusLabel(call.status)}${
    call.note ? ` (${call.note})` : ''
  }${warnings.length ? ` ⚠ ${COUNT_UNIT_MARK}: ${warnings.join(', ')}` : ''}`;
};

/**
 * QA's count correction at a locus as the record froze it: "TRGT's count −1 — Offset from VAL-7
 * (qa-lead, 2026-10-20 09:30 UTC)", "none — Checked on TRGT 5 (…)", or "none (no QA record)".
 */
export const describeCountUnits = (units: SnapshotCountUnits): string => {
  const state = describeCountOffset(units.count_offset) ?? 'none';
  if (!units.reason) return `${state} (no QA record)`;
  const recorded = [units.updated_by, units.updated_at ? formatReportTime(units.updated_at) : null]
    .filter((part): part is string => Boolean(part))
    .join(', ');
  return `${state} — ${units.reason}${recorded ? ` (${recorded})` : ''}`;
};

/**
 * A locus's calls on one line, as the signed view lists them, and QA's count correction there:
 * "PROBAND 1/2: 30, 53 repeats — Grey zone ⚠ Near a boundary: …; MOTHER 1/2: 30, 40 repeats —
 * Normal. Count correction: none (no QA record)."
 */
export const describeRepeatLocusCalls = (locus: SnapshotRepeatLocus): string => {
  const calls = locus.calls.map(describeRepeatCall).join('; ');
  const units = `Count correction: ${describeCountUnits(locus.count_units)}.`;
  return calls ? `${calls}. ${units}` : units;
};

/** Why a count was marked near a boundary, said once for the section. */
export const describeCountUnitMargin = (margin: number): string =>
  `A count within ${margin} repeats of a classification boundary was marked ⚠ ${COUNT_UNIT_MARK}: TRGT’s count need not be the clinical repeat number the cut-offs count, and a difference of that size could change its status. The status stands as classified.`;

/**
 * Why a count differs from TRGT's, said once for the section, where the record froze a count
 * correction at any locus (CLIN-57); null where none was recorded.
 */
export const describeCountCorrections = (repeats: SnapshotRepeatExpansions): string | null =>
  repeats.loci.some((locus) => locus.count_units.count_offset !== 0)
    ? 'Where QA had recorded a count correction for a locus, each count there is TRGT’s count with that correction, the count its status was classified from; TRGT’s own count follows in brackets.'
    : null;
