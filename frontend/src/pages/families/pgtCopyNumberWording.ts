// Each embryo's gains and losses of more than 10 Mb (REQ-PGT-015, `pgt_copy_number.py`), worded once for
// the embryo results of the family page and the live report and for the signed view. The words say what
// was called and within which limits, and never that an embryo's chromosomes are normal: an embryo
// without a call, one without segments and a list that could not be read each have words of their own.

import type {
  PgtCopyNumberChangeOut,
  PgtCopyNumberOut,
  PgtEmbryoCopyNumberOut,
  PgtSegmentCallerOut,
  PgtSegmentCallOut,
} from '../../lib/apiSchema.generated';
import { coverageSourceLabel } from '../../lib/coverageSources';
import { formatLog2Ratio, formatRegionSize, joinWithAnd } from '../../lib/format';
import { formatLocus } from './smallVariantResultUtils';

export const NO_COPY_NUMBER_DATA = 'No copy-number data';
export const NO_COPY_NUMBER_DATA_REASON = 'No QDNAseq or WisecondorX segments of this embryo were imported.';

/** What a row without a gain or loss does not show, whatever its callers' limits. */
export const COPY_NUMBER_LIMITS_NOTE =
  'None called does not mean normal chromosomes: a mosaic change below the limits given here, one called in shorter pieces, triploidy and a balanced rearrangement are not listed.';

/** "more than 10 Mb" */
export const listedLength = ({ longer_than: longerThan }: Pick<PgtCopyNumberOut, 'longer_than'>): string =>
  `more than ${longerThan / 1_000_000} Mb`;

export const noneCalled = (copyNumber: Pick<PgtCopyNumberOut, 'longer_than'>): string =>
  `None of ${listedLength(copyNumber)} called`;

export const shorterCalls = (count: number): string => `${count} shorter call${count === 1 ? '' : 's'}`;

export const callLocus = (change: PgtCopyNumberChangeOut, call: PgtSegmentCallOut): string =>
  formatLocus({ chr: change.chr, start: call.start, end: call.end });

/** The callers that call a change: "QDNAseq and WisecondorX". */
export const changeCallers = (change: PgtCopyNumberChangeOut): string =>
  joinWithAnd(change.calls.map(({ source }) => coverageSourceLabel(source)));

/**
 * A change with each caller's own call: "Gain: QDNAseq seq[GRCh38] (21)x3, chr21:14,000,001-46,500,000,
 * 32.50 Mb, log2 ratio +0.58 (0 expected)".
 */
export const describeChange = (change: PgtCopyNumberChangeOut): string =>
  `${change.change === 'gain' ? 'Gain' : 'Loss'}: ${change.calls
    .map((call) =>
      [
        `${coverageSourceLabel(call.source)} ${call.iscn ?? 'without an ISCN code'}`,
        callLocus(change, call),
        formatRegionSize(call.end - call.start),
        `log2 ratio ${formatLog2Ratio(call.log2_ratio)} (${String(call.expected_log2).replace('-', '−')} expected)`,
      ].join(', '),
    )
    .join('; ')}`;

/** The chromosomes each caller could call nothing on: "chr22 not read by QDNAseq". */
export const unreadChromosomes = ({ callers }: PgtEmbryoCopyNumberOut): string[] =>
  callers
    .filter(({ unread_chromosomes: unread }) => unread.length)
    .map(
      ({ source, unread_chromosomes: unread }) =>
        `${joinWithAnd(unread.map((chrom) => `chr${chrom}`))} not read by ${coverageSourceLabel(source)}`,
    );

const bound = (value: number, profile: string): string => `${value < 0 ? '−' : '+'}${Math.abs(value)} (${profile})`;

const ofTheCells = (percent: number | null): string =>
  percent === null ? 'not even when every cell has it' : `from about ${percent}% of the cells on`;

/** What a caller's segments were called with, each bound with its QC profile as the SV's card names it,
 * and the share of mosaic cells that follows from it (`mosaic_percent`). */
const describeBounds = (caller: PgtSegmentCallerOut): string => {
  const profile = (name: string) => caller.bound_profiles[`segment_calls.${name}`];
  return [
    `a gain above ${bound(caller.gain_log2, profile('gain_log2'))}, a third copy ${ofTheCells(caller.gain_mosaic_percent)}`,
    `a loss below ${bound(caller.loss_log2, profile('loss_log2'))}, one of two copies lost ${ofTheCells(caller.loss_mosaic_percent)}`,
    `both of at least ${caller.min_length_kb} kb (${profile('min_length_kb')})`,
  ].join('; ');
};

/**
 * The limits the embryos were called with, one sentence for all callers alike: "Limits of QDNAseq and
 * WisecondorX, as log2 ratio against the level expected: a gain above +0.35 (provisional), a third copy
 * from about 55% of the cells on; …". Where they differ, each names its embryos.
 */
export const copyNumberLimits = (embryos: PgtEmbryoCopyNumberOut[]): string => {
  const samplesBySource = new Map<string, Map<string, string[]>>();
  embryos.forEach(({ sample, callers }) =>
    callers.forEach((caller) => {
      const bounds = describeBounds(caller);
      const sources = samplesBySource.get(bounds) ?? new Map<string, string[]>();
      sources.set(caller.source, [...(sources.get(caller.source) ?? []), sample]);
      samplesBySource.set(bounds, sources);
    }),
  );
  return [...samplesBySource]
    .map(([bounds, sources]) => {
      const callers = [...sources].map(([source, samples]) =>
        samplesBySource.size > 1
          ? `${coverageSourceLabel(source)} (${joinWithAnd(samples)})`
          : coverageSourceLabel(source),
      );
      return `Limits of ${joinWithAnd(callers)}, as log2 ratio against the level expected: ${bounds}.`;
    })
    .join(' ');
};

/** An embryo's gains and losses as signed, on one line. */
export const describeEmbryoCopyNumber = (embryo: PgtEmbryoCopyNumberOut, copyNumber: PgtCopyNumberOut): string => {
  if (!embryo.callers.length) return `${NO_COPY_NUMBER_DATA}. ${NO_COPY_NUMBER_DATA_REASON}`;
  const karyotypes = embryo.callers.flatMap(({ source, karyotype }) =>
    karyotype ? [`Sex chromosomes read as ${karyotype} by ${coverageSourceLabel(source)}`] : [],
  );
  return [
    ...(embryo.changes.length ? embryo.changes.map(describeChange) : [noneCalled(copyNumber)]),
    ...unreadChromosomes(embryo),
    ...(embryo.shorter_calls ? [shorterCalls(embryo.shorter_calls)] : []),
    ...karyotypes,
  ]
    .map((sentence) => `${sentence}.`)
    .join(' ');
};
