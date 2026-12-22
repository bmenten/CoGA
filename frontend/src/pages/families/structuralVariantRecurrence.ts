import type { SvRecurrenceOut } from '../../lib/apiSchema.generated';

// How many other patient families in CoGA carry the SV, and how many of their samples: their calls of
// it are found with breakpoints a little apart (sv_cohort_recurrence).
export const formatSvRecurrence = (recurrence: SvRecurrenceOut | null) => {
  if (!recurrence) return '—';
  if (!recurrence.other_families) return 'No other family';
  const families = `${recurrence.other_families} famil${recurrence.other_families === 1 ? 'y' : 'ies'}`;
  return `${families} · ${recurrence.other_samples} sample${recurrence.other_samples === 1 ? '' : 's'}`;
};

export const SV_RECURRENCE_HINT =
  'Other patient families in CoGA, in every project, with a call of this SV: of the same kind on the same ' +
  'chromosome, overlapping by at least 80% of the longer span, or for an insertion or breakend ' +
  'within 1 kb (its mate too). Only the counts are shown.';

export const KEPT_KNOWN_CNV_HINT =
  'Too common for this search: above its population frequency or its number of other patient ' +
  'families in CoGA. Kept because its loss or gain covers at least half of a known CNV region, which recurs by nature.';
