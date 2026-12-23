import type { ApiRepeatExpansionTrackItem } from '../../lib/apiTypes';
import type { RepeatCountUnitWarningOut } from '../../lib/apiSchema.generated';
import { cssVar } from '../../lib/colors';
import {
  COUNT_UNIT_MARK,
  COUNT_UNITS_CAVEAT,
  REPEAT_READING_LABEL,
  REPEAT_READING_NOTE,
  describeCountOffset,
  describeCountUnitWarning,
  formatCorrectedCounts,
  repeatColourStatus,
  repeatStatusLabel,
} from '../../lib/repeatStatus';
import VizTooltip from './VizTooltip';

/**
 * The repeat tracks' colours: one per status, and the track's grid line. Each is a cssVar()
 * (a getComputedStyle flush), so a track reads them once, in a memo, and never per locus in
 * its render. Shared by RepeatExpansionTrack and GenomeRepeatExpansionTrack.
 */
export const repeatTrackColors = () => ({
  normal: cssVar('--color-repeat-normal'),
  review: cssVar('--color-repeat-review'),
  not_assessed: cssVar('--color-repeat-not-assessed'),
  intermediate: cssVar('--color-repeat-intermediate'),
  premutation: cssVar('--color-repeat-premutation'),
  pathogenic: cssVar('--color-repeat-pathogenic'),
  unknown: cssVar('--color-repeat-unknown'),
  grid: cssVar('--color-grid'),
});

/** A locus's colour: that of the status it is coloured as (repeatColourStatus), as on the repeat page. */
export const repeatLocusColor = (
  colors: ReturnType<typeof repeatTrackColors>,
  item: Pick<ApiRepeatExpansionTrackItem, 'status' | 'inheritance_reading'>,
): string => colors[repeatColourStatus(item)] || colors.unknown;

// The statuses a track draws in their own colour; any other is drawn, and counted, as unknown.
const CALLED_STATUSES = new Set<string>([
  'normal',
  'review',
  'not_assessed',
  'intermediate',
  'premutation',
  'pathogenic',
]);
// Pathogenic loci named in a track's accessible name before the rest are only counted.
const NAMED_PATHOGENIC_LOCI = 3;

/**
 * The drawn loci in words, for a repeat track's accessible name: how many, the pathogenic ones
 * by name, with the "one of two alleles" their colour says, and how many are premutations,
 * intermediate, not assessed (a locus without thresholds), need review or are unknown — "40, 1
 * pathogenic (FMR1), 2 intermediate" — and how many have a count near a boundary.
 */
export const describeRepeatLoci = (
  items: Pick<
    ApiRepeatExpansionTrackItem,
    'status' | 'display_name' | 'gene' | 'locus_id' | 'count_unit_warnings' | 'inheritance_reading'
  >[],
): string => {
  const countOf = (status: string) => items.filter((item) => item.status === status).length;
  const pathogenic = items
    .filter((item) => item.status === 'pathogenic')
    .map((item) => {
      const name = item.display_name || item.gene || item.locus_id;
      return item.inheritance_reading === 'one_of_two' ? `${name}: one of two alleles` : name;
    });
  const unnamed = pathogenic.length - NAMED_PATHOGENIC_LOCI;
  const named = pathogenic.slice(0, NAMED_PATHOGENIC_LOCI).join(', ');
  const pathogenicNames = unnamed > 0 ? `${named} +${unnamed.toLocaleString()} more` : named;
  const premutation = countOf('premutation');
  const intermediate = countOf('intermediate');
  const notAssessed = countOf('not_assessed');
  const review = countOf('review');
  const unknown = items.filter((item) => !CALLED_STATUSES.has(item.status)).length;
  const parts = [
    pathogenic.length ? `${pathogenic.length.toLocaleString()} pathogenic (${pathogenicNames})` : null,
    premutation ? `${premutation.toLocaleString()} premutation` : null,
    intermediate ? `${intermediate.toLocaleString()} intermediate` : null,
    notAssessed ? `${notAssessed.toLocaleString()} not assessed` : null,
    review ? `${review.toLocaleString()} needing review` : null,
    unknown ? `${unknown.toLocaleString()} unknown` : null,
  ].filter((part): part is string => part !== null);
  const nearBoundary = items.filter((item) => (item.count_unit_warnings ?? []).length > 0).length;
  const near = nearBoundary ? `, ${nearBoundary.toLocaleString()} near a boundary` : '';
  return `${items.length.toLocaleString()}, ${parts.length ? parts.join(', ') : 'all normal'}${near}`;
};

type RepeatLocusTooltipItem = Pick<ApiRepeatExpansionTrackItem, 'status' | 'inheritance_reading'> & {
  display_name: string;
  disease: string;
  // The counts classified, with QA's correction for the locus (CLIN-57), and TRGT's own.
  allele_repeat_counts: Array<number | string>;
  allele_trgt_repeat_counts?: number[];
  count_offset?: number;
  // A count near a boundary, and what is known of TRGT's count at the gene.
  count_unit_warnings?: RepeatCountUnitWarningOut[];
  count_units_note?: string | null;
};

export const RepeatLocusTooltip = ({
  x,
  y,
  item,
}: {
  x: number;
  y: number;
  item: RepeatLocusTooltipItem;
}) => (
  <VizTooltip x={x} y={y}>
    <div>{item.display_name}</div>
    <div>{item.disease}</div>
    <div>
      {formatCorrectedCounts(
        item.allele_repeat_counts.map((count) => (count === '' ? null : Number(count))),
        item.allele_trgt_repeat_counts ?? [],
      ) ?? 'no call'}{' '}
      repeats
    </div>
    {item.inheritance_reading && (
      <>
        <div>
          {repeatStatusLabel(item.status)}: {REPEAT_READING_LABEL[item.inheritance_reading]}
        </div>
        {REPEAT_READING_NOTE[item.inheritance_reading] && <div>{REPEAT_READING_NOTE[item.inheritance_reading]}</div>}
      </>
    )}
    {describeCountOffset(item.count_offset) && <div>QA’s count correction: {describeCountOffset(item.count_offset)}</div>}
    {(item.count_unit_warnings ?? []).length > 0 && (
      <>
        <div>
          {COUNT_UNIT_MARK}: {(item.count_unit_warnings ?? []).map(describeCountUnitWarning).join('; ')}
        </div>
        <div>{COUNT_UNITS_CAVEAT}</div>
        {item.count_units_note && <div>Known: {item.count_units_note}</div>}
      </>
    )}
  </VizTooltip>
);
