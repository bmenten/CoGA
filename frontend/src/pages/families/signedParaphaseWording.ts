// A signed record's Paraphase results (REQ-TRACE-007), worded for the signed view as the Paraphase
// page words them: a status, the status and allele rules of a region, and what an allele rule read
// of a call, as `signed_record_findings.py` froze them.

import type { SnapshotParaphaseAlleleReading } from '../../lib/apiSchema.generated';
import { isRecord } from '../../lib/isRecord';
import { asText } from './signedSmallVariantEvidence';

const PARAPHASE_STATUS_WORDS: Record<string, string> = {
  pathogenic: 'Pathogenic',
  carrier: 'Carrier',
  normal: 'Normal',
  review: 'Review',
  no_call: 'No-call',
  none: 'No change',
};

export const paraphaseStatusWords = (status: string | null): string =>
  status ? (PARAPHASE_STATUS_WORDS[status] ?? status) : 'Not assessed';

// A Paraphase region's status rule, allele rule and allele readings are frozen as the
// catalogue defines them, open JSON in the contract: their words read them by key.
const stringList = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];

const RULE_OPERATORS: Record<string, string> = { eq: '=', lte: '≤', gte: '≥', lt: '<', gt: '>' };

/** A Paraphase status rule as words: "status by smn1_cn: pathogenic = 0, carrier = 1, normal ≥ 2"; null without one. */
export const describeStatusRule = (rule: Record<string, unknown> | null): string | null => {
  if (!rule || !asText(rule.field)) return null;
  const parts = ['pathogenic', 'carrier', 'normal']
    .filter((status) => isRecord(rule[status]))
    .map(
      (status) =>
        `${status} ${Object.entries(rule[status] as Record<string, unknown>)
          .map(([operator, bound]) => `${RULE_OPERATORS[operator] ?? operator} ${String(bound)}`)
          .join(' and ')}`,
    );
  return `status by ${String(rule.field)}: ${parts.join(', ')}`;
};

/**
 * A Paraphase allele rule as words: "review unless phasing_success and 2 labels in
 * annotated_alleles, each one of WT, …, duplication_WT_plus_…"; null without one.
 */
export const describeAlleleRule = (rule: Record<string, unknown> | null): string | null => {
  if (!rule || !asText(rule.field)) return null;
  const normal = [...stringList(rule.normal), ...stringList(rule.normal_prefixes).map((prefix) => `${prefix}…`)].join(', ');
  const count = typeof rule.alleles === 'number' ? rule.alleles : null;
  const phasing = asText(rule.phasing_field);
  const labels =
    count === null
      ? `every label in ${String(rule.field)} one of ${normal}`
      : `${count} labels in ${String(rule.field)}, each one of ${normal}`;
  return `review unless ${phasing ? `${phasing} and ` : ''}${labels}`;
};

/**
 * What an allele rule read of a call, in words: "alleles WT / Q319X", and ", phasing failed"
 * or ", phasing not given" where Paraphase did not join the copies or did not say. A label can
 * hold commas of its own (deletion_P31L,G111Vfs), so the labels are joined by a slash.
 */
export const describeAlleleReading = (reading: SnapshotParaphaseAlleleReading): string => {
  const alleles = stringList(reading.alleles);
  const phasing =
    reading.phasing_success === false
      ? ', phasing failed'
      : typeof reading.phasing_success !== 'boolean'
        ? ', phasing not given'
        : '';
  return `alleles ${alleles.length ? alleles.join(' / ') : 'not given'}${phasing}`;
};
