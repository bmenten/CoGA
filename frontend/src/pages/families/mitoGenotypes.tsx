import React from 'react';
import { sortFamilyMembersProbandFirst } from '../../lib/familyMembers';
import { tissueLabel } from '../../lib/sampleTissue';
import type { ApiMitoDNASample, ApiMitoDNAVariantSampleCall } from '../../lib/apiTypes';
import type { GenotypeColumn, GenotypeRow, GenotypeTone } from './FamilyGenotypeGrid';
import { formatNumber, formatPercent, zygosityLabel } from './mitoVariantFormat';

/** A sample as the mtDNA page lists it: with the role of the person it is of. */
export type MitoFamilySample = ApiMitoDNASample & {
  /** The person's sample listed first, for each of their others. */
  anotherSampleOf?: string;
};

/** The family's samples as the mtDNA page lists them: mtDNA comes from the mother. */
export interface MitoFamilyLine {
  /** The proband's maternal line, the proband first. */
  maternalLine: MitoFamilySample[];
  others: MitoFamilySample[];
  nonMaternalLabel: string;
  /** Whether a person of the family has several samples. */
  hasSeveralSamples: boolean;
  /** The genotype grid's columns after the call: the tissue where one tells samples apart. */
  columns: GenotypeColumn[];
}

const LEVEL_COLUMNS: GenotypeColumn[] = [
  {
    key: 'level',
    label: '0–100%',
    hint: 'The heteroplasmy between 0 and 100%, with its 95% interval at the depth read: the sampling of the reads alone, not the bias of the assay',
  },
  { key: 'dp', label: 'DP', hint: 'Depth: the reads covering the position', numeric: true },
  { key: 'ad', label: 'AD', hint: 'Allelic depth: the reads carrying the alternate allele', numeric: true },
];

/**
 * The samples in the order of the family's roles, a person's samples together: each takes the
 * role of the person's first one, as the muscle of a proband is the proband's.
 */
export const mitoFamilyLine = (samples: ApiMitoDNASample[]): MitoFamilyLine => {
  const people = new Map<string, ApiMitoDNASample[]>();
  sortFamilyMembersProbandFirst(samples).forEach((sample) => {
    const person = sample.person_id ?? sample.sample_id;
    people.set(person, [...(people.get(person) ?? []), sample]);
  });
  const ordered = Array.from(people.values()).flatMap(([first, ...rest]): MitoFamilySample[] => [
    { ...first, role: first.role || 'relative' },
    ...rest.map((sample) => ({
      ...sample,
      role: first.role || 'relative',
      anotherSampleOf: first.sample_id,
    })),
  ]);
  const others = ordered.filter((sample) => !sample.maternal_line);
  const hasSeveralSamples = people.size < samples.length;
  return {
    maternalLine: ordered.filter((sample) => sample.maternal_line),
    others,
    nonMaternalLabel: others.every((sample) => sample.role === 'father') ? 'Father' : 'Outside maternal line',
    hasSeveralSamples,
    columns:
      hasSeveralSamples || samples.some((sample) => sample.tissue)
        ? [{ key: 'tissue', label: 'Tissue' }, ...LEVEL_COLUMNS]
        : LEVEL_COLUMNS,
  };
};

/** A sample's tissue, marked where the sample is another one of the person listed above it. */
export const SampleTissue: React.FC<{ sample: MitoFamilySample }> = ({ sample }) => {
  const tissue = tissueLabel(sample.tissue) || 'not recorded';
  return sample.anotherSampleOf ? (
    <span title={`Another sample of ${sample.anotherSampleOf}`}>↳ {tissue}</span>
  ) : (
    tissue
  );
};

/** A call's heteroplasmy as a dot on a line from 0 to 100%, over its 95% interval. */
const LevelMark: React.FC<{ fraction: number; interval: ApiMitoDNAVariantSampleCall['interval'] }> = ({
  fraction,
  interval,
}) => {
  const label = `${formatPercent(fraction)}${
    interval ? `, 95% interval ${formatPercent(interval.low)}–${formatPercent(interval.high)}` : ''
  }`;
  return (
    <span className="mito-level" role="img" aria-label={label} title={label}>
      {interval ? (
        <span
          className="mito-level-interval"
          style={{ left: `${interval.low * 100}%`, width: `${(interval.high - interval.low) * 100}%` }}
        />
      ) : null}
      <span className="mito-level-dot" style={{ left: `${fraction * 100}%` }} />
    </span>
  );
};

const ZYGOSITY_TONE: Record<ApiMitoDNAVariantSampleCall['zygosity'], GenotypeTone> = {
  homoplasmic: 'alert',
  heteroplasmic: 'warn',
  low_level: 'warn',
  reference: 'ref',
  no_call: 'na',
  unknown: 'na',
};

// One sample's call on the variant: the heteroplasmy (the result) as the call, where it lies
// between 0 and 100% and the read depth behind it, the zygosity as its status. A sample whose
// mtDNA was sequenced and whose callset has no record of the variant was not called.
export const mitoGenotypeRow = (sample: MitoFamilySample, call?: ApiMitoDNAVariantSampleCall): GenotypeRow => {
  const sequenced = sample.coverage.source != null || sample.coverage.mean_depth != null;
  return {
    member: sample,
    tone: call ? ZYGOSITY_TONE[call.zygosity] : 'na',
    call: call ? call.display : sequenced ? 'Not called' : 'No data',
    values: {
      tissue: <SampleTissue sample={sample} />,
      ...(call
        ? {
            level:
              call.allele_fraction != null ? (
                <LevelMark fraction={call.allele_fraction} interval={call.interval} />
              ) : undefined,
            dp: formatNumber(call.depth),
            ad: formatNumber(call.alt_depth),
          }
        : {}),
    },
    status: call ? { label: zygosityLabel(call.zygosity), tone: ZYGOSITY_TONE[call.zygosity] } : null,
  };
};
