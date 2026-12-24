// What changed between two signed versions of an analysis (REQ-TRACE-028), read from their two
// frozen records alone: the outcome, each reported variant and each repeat or Paraphase review that
// one of the two holds or holds otherwise, part by part, and every other section of the report's
// content that differs. Nothing is left out: a part or section whose record differs is named, also when its
// words read the same.

import type {
  ReportSnapshot,
  SnapshotParaphaseReview,
  SnapshotRepeatReview,
  SnapshotReportedStructuralVariant,
  SnapshotReportedVariant,
} from '../../lib/apiSchema.generated';
import { formatCnvPoints } from '../../lib/cnvAcmg/format';
import { formatUtcMinute } from '../../lib/format';
import { describeClassifiedFor } from './classifiedFor';
import { describeCompoundHetPair, signedSmallVariant, signedStructuralVariant } from './signedReportedVariants';
import {
  describeReportSections,
  REPORT_CONTENT_SECTIONS,
  type ReportContentSection,
} from './reportContentSections';
import { describeOutcome } from './outcome';
import { FINDING_DRIFT_WORDS, FINDING_NOUN } from './signedFindingWording';
import { describeSmallVariantDescription, describeStructuralVariantDescription } from './signedVariantDescriptions';

/** The outcome, or a part of a finding's review, the two versions hold otherwise, in the words of
 * each: the same words, or none (null), when what differs is not in them. */
export interface PartChange {
  part: string;
  before: string | null;
  after: string | null;
}

export interface FindingChange {
  kind: 'small_variant' | 'structural_variant' | 'repeat' | 'paraphase';
  key: string;
  /** What it is: "GENE1 c.100A>G …, small variant". */
  name: string;
  change: 'added' | 'removed' | 'changed';
  /** The class of an added or removed finding; the parts of a changed one. */
  shownClass: string;
  parts: PartChange[];
}

export interface SignedVersionChanges {
  /** Null when both versions hold the same outcome, or none is asked. */
  outcome: PartChange | null;
  findings: FindingChange[];
  /** The other sections of the report's content that differ, in words; empty when none does. */
  sections: string;
}

/** The two records hold it alike, but for the keys `leftOut` at any depth. Both are JSON as the
 * server serves it, its keys in one order. */
const same = (before: unknown, after: unknown, leftOut: readonly string[] = []): boolean => {
  const [was, is] = [before, after].map((value) =>
    JSON.stringify(value, (key, held: unknown) => (leftOut.includes(key) ? undefined : held)),
  );
  return was === is;
};

/** A part of a review: the keys of its record, and their words. */
interface Part<T> {
  part: string;
  keys: readonly (keyof T)[];
  words: (entry: T) => string | null;
}

interface FindingSection<T> {
  kind: FindingChange['kind'];
  section: ReportContentSection;
  entries: (snapshot: ReportSnapshot) => T[];
  key: (entry: T) => string;
  name: (entry: T, snapshot: ReportSnapshot) => string;
  parts: readonly [Part<T>, ...Part<T>[]];
}

const NOT_CLASSIFIED = 'Not classified';
const list = (items: string[]): string => items.join(', ') || 'none';
const quoted = (note: string | null): string => (note ? `“${note}”` : 'none');
const byAt = (by: string | null, at: string | null): string =>
  [by, at ? formatUtcMinute(at) : null].filter(Boolean).join(', ') || 'not recorded';

type ReportedVariant = SnapshotReportedVariant | SnapshotReportedStructuralVariant;
type FindingReview = SnapshotRepeatReview | SnapshotParaphaseReview;

const CONDITION: Part<ReportedVariant> = {
  part: 'Condition',
  keys: ['classified_for'],
  words: ({ classified_for }) => (classified_for ? describeClassifiedFor(classified_for) : 'none named'),
};
const REVIEW_PARTS: readonly Part<ReportedVariant>[] = [
  { part: 'Tags', keys: ['tags'], words: ({ tags }) => list(tags) },
  { part: 'Note', keys: ['note'], words: ({ note }) => quoted(note) },
  {
    part: 'Classified by',
    keys: ['classified_by', 'classified_at'],
    words: ({ classified_by, classified_at }) => byAt(classified_by, classified_at),
  },
  { part: 'Evidence frozen when classified', keys: ['evidence_snapshot'], words: () => null },
];

export const SMALL_VARIANT_PARTS: readonly [Part<SnapshotReportedVariant>, ...Part<SnapshotReportedVariant>[]] = [
  {
    part: 'Class',
    keys: ['class_shown', 'classification', 'acmg_class'],
    words: ({ class_shown }) => class_shown ?? NOT_CLASSIFIED,
  },
  CONDITION,
  {
    part: 'ACMG scoring',
    keys: ['acmg'],
    words: (entry) => {
      const { criteria, pointTotal } = signedSmallVariant(entry);
      return criteria.length
        ? `${criteria.map(({ code, strengthLabel }) => `${code} (${strengthLabel})`).join(', ')}${
            pointTotal === null ? '' : `, ${pointTotal} points`
          }`
        : 'none';
    },
  },
  {
    part: 'Compound-het pair',
    keys: ['compound_het'],
    words: ({ compound_het }) => (compound_het ? describeCompoundHetPair(compound_het) : 'none'),
  },
  ...REVIEW_PARTS,
];

export const STRUCTURAL_VARIANT_PARTS: readonly [
  Part<SnapshotReportedStructuralVariant>,
  ...Part<SnapshotReportedStructuralVariant>[],
] = [
  {
    part: 'Class',
    keys: ['class_shown', 'classification', 'cnv_class'],
    words: ({ class_shown }) => class_shown ?? NOT_CLASSIFIED,
  },
  CONDITION,
  {
    part: 'CNV scoring',
    keys: ['cnv_acmg', 'cnv_point_total'],
    words: (entry) => {
      const { criteria, pointTotal } = signedStructuralVariant(entry);
      return criteria.length
        ? `${criteria
            .map(({ code, points }) => (points === null ? code : `${code} (${formatCnvPoints(points)})`))
            .join(', ')}${pointTotal === null ? '' : `, ${formatCnvPoints(pointTotal)} points`}`
        : 'none';
    },
  },
  ...REVIEW_PARTS,
];

export const FINDING_REVIEW_PARTS: readonly [Part<FindingReview>, ...Part<FindingReview>[]] = [
  {
    part: 'Class',
    keys: ['classification', 'classification_label'],
    words: ({ classification, classification_label }) => classification_label ?? classification ?? NOT_CLASSIFIED,
  },
  { part: 'Tags', keys: ['tags', 'reported'], words: ({ tags }) => list(tags) },
  { part: 'Note', keys: ['note'], words: ({ note }) => quoted(note) },
  {
    part: 'Reviewed by',
    keys: ['reviewed_by', 'reviewed_at'],
    words: ({ reviewed_by, reviewed_at }) => byAt(reviewed_by, reviewed_at),
  },
  { part: 'Calls the review rests on', keys: ['evidence_snapshot'], words: () => null },
  {
    part: 'Calls at sign-out',
    keys: ['drift'],
    words: ({ drift }) => FINDING_DRIFT_WORDS[drift.status] ?? 'unchanged since the review',
  },
];

const reviewName = (gene: string | null | undefined, { key, reported }: FindingReview, noun: string): string =>
  `${gene ?? key}, ${noun}${reported ? '' : ' (not on the report)'}`;

const SMALL_VARIANTS: FindingSection<SnapshotReportedVariant> = {
  kind: 'small_variant',
  section: 'reported_variants',
  entries: (snapshot) => snapshot.reported_variants,
  key: ({ variant_id }) => variant_id,
  name: ({ variant_id }, { variant_descriptions }) => {
    const described =
      'small' in variant_descriptions
        ? variant_descriptions.small.find((entry) => entry.variant_id === variant_id)
        : undefined;
    return `${described ? `${describeSmallVariantDescription(described)} · ` : ''}${variant_id}`;
  },
  parts: SMALL_VARIANT_PARTS,
};

const STRUCTURAL_VARIANTS: FindingSection<SnapshotReportedStructuralVariant> = {
  kind: 'structural_variant',
  section: 'reported_structural_variants',
  entries: (snapshot) => snapshot.reported_structural_variants,
  key: ({ variant_id }) => variant_id,
  name: ({ variant_id }, { variant_descriptions }) => {
    const described =
      'structural' in variant_descriptions
        ? variant_descriptions.structural.find((entry) => entry.variant_id === variant_id)
        : undefined;
    return described ? describeStructuralVariantDescription(described) : variant_id;
  },
  parts: STRUCTURAL_VARIANT_PARTS,
};

const REPEATS: FindingSection<SnapshotRepeatReview> = {
  kind: 'repeat',
  section: 'repeat_expansion_reviews',
  entries: (snapshot) => snapshot.repeat_expansion_reviews,
  key: ({ key }) => key,
  name: (review) => reviewName(review.evidence_snapshot?.evidence.gene, review, FINDING_NOUN.repeat),
  parts: FINDING_REVIEW_PARTS,
};

const PARAPHASE: FindingSection<SnapshotParaphaseReview> = {
  kind: 'paraphase',
  section: 'paraphase_reviews',
  entries: (snapshot) => snapshot.paraphase_reviews,
  key: ({ key }) => key,
  name: (review) => reviewName(review.evidence_snapshot?.evidence.region, review, FINDING_NOUN.paraphase),
  parts: FINDING_REVIEW_PARTS,
};

const changedParts = <T>({ parts }: FindingSection<T>, before: T, after: T): PartChange[] =>
  parts
    .filter(({ keys }) => keys.some((key) => !same(before[key], after[key])))
    .map(({ part, words }) => ({ part, before: words(before), after: words(after) }));

const findingChanges = <T>(section: FindingSection<T>, from: ReportSnapshot, to: ReportSnapshot): FindingChange[] => {
  const [before, after] = [from, to].map(
    (snapshot) => new Map(section.entries(snapshot).map((entry) => [section.key(entry), entry])),
  );
  const entry = (finding: T, snapshot: ReportSnapshot, change: FindingChange['change'], parts: PartChange[]) => ({
    kind: section.kind,
    key: section.key(finding),
    name: section.name(finding, snapshot),
    change,
    shownClass: section.parts[0].words(finding) ?? NOT_CLASSIFIED,
    parts,
  });
  return [
    ...[...after].flatMap(([key, finding]) => {
      const earlier = before.get(key);
      if (earlier === undefined) return [entry(finding, to, 'added', [])];
      const parts = changedParts(section, earlier, finding);
      return parts.length ? [entry(finding, to, 'changed', parts)] : [];
    }),
    ...[...before]
      .filter(([key]) => !after.has(key))
      .map(([, finding]) => entry(finding, from, 'removed', [])),
  ];
};

const FINDING_SECTIONS: readonly ReportContentSection[] = [
  SMALL_VARIANTS.section,
  STRUCTURAL_VARIANTS.section,
  REPEATS.section,
  PARAPHASE.section,
];

const KNOWN_PATHOGENIC_REFERENCE: readonly string[] = [
  'clinvar_release',
  'clinvar',
  'left_out',
  'second_hit',
  'secondary_finding',
  'secondary_finding_not_known',
];

/** What a section is not compared by, as in the sign-out check (`_NOT_COMPARED` in
 * `signout_check.py`): who found a package folder's change and when, the release of ClinGen's dosage
 * file a conventional NIPT's genes were looked up in, the releases the live evidence of an SV
 * classification was read from, whether the whole family's variants or pedigree changed since a search
 * was marked, which another analysis's import changes too, how many other families have an SV of a
 * carrier couple, and what ClinVar, the gene reference and the other families say of a ClinVar
 * pathogenic variant. */
const NOT_COMPARED: Partial<Record<ReportContentSection, readonly string[]>> = {
  package_source_changes: ['detected_at', 'found_at_sign_out'],
  cnipt: ['dosage_releases'],
  structural_drift: ['knowledgebase', 'dosage_releases'],
  marked_searches: ['variants_changed', 'pedigree_changed'],
  carrier_couple: ['other_families'],
  known_pathogenic: KNOWN_PATHOGENIC_REFERENCE,
  unreviewed_findings: KNOWN_PATHOGENIC_REFERENCE,
};

/** The indications whose PGT embryo calls differ, or that only one of the two records holds. */
const changedIndications = (from: ReportSnapshot, to: ReportSnapshot): number[] => {
  const [before, after] = [from, to].map(({ pgt_analysis }) =>
    pgt_analysis && 'indications' in pgt_analysis
      ? new Map(pgt_analysis.indications.map((indication) => [indication.position, indication]))
      : new Map<number, never>(),
  );
  return [...new Set([...before.keys(), ...after.keys()])]
    .filter((position) => !same(before.get(position), after.get(position)))
    .sort((a, b) => a - b);
};

/** Whether the embryos' gains and losses beside those calls differ, or only one of the two records holds them. */
const changedCopyNumber = (from: ReportSnapshot, to: ReportSnapshot): boolean => {
  const [before, after] = [from, to].map(({ pgt_analysis }) =>
    pgt_analysis && 'copy_number' in pgt_analysis ? pgt_analysis.copy_number : null,
  );
  return !same(before, after);
};

/** Whether what the analyst concluded of the embryos differs, whatever the results it was made of. */
const changedConclusions = (from: ReportSnapshot, to: ReportSnapshot): boolean => {
  const [before, after] = [from, to].map(({ pgt_analysis }) =>
    pgt_analysis && 'combined' in pgt_analysis
      ? pgt_analysis.combined.flatMap(({ sample, conclusion }) => (conclusion ? [{ sample, conclusion }] : []))
      : null,
  );
  return !same(before, after, ['current']);
};

/** What the signed version `to` holds otherwise than the earlier one `from` of its analysis. */
export const signedVersionChanges = (from: ReportSnapshot, to: ReportSnapshot): SignedVersionChanges => ({
  outcome: same(from.outcome, to.outcome)
    ? null
    : {
        part: 'Outcome',
        before: from.outcome && describeOutcome(from.outcome),
        after: to.outcome && describeOutcome(to.outcome),
      },
  findings: [
    ...findingChanges(SMALL_VARIANTS, from, to),
    ...findingChanges(STRUCTURAL_VARIANTS, from, to),
    ...findingChanges(REPEATS, from, to),
    ...findingChanges(PARAPHASE, from, to),
  ],
  sections: describeReportSections({
    changed_sections: REPORT_CONTENT_SECTIONS.filter(
      (section) => !FINDING_SECTIONS.includes(section) && !same(from[section], to[section], NOT_COMPARED[section]),
    ),
    changed_indications: changedIndications(from, to),
    changed_copy_number: changedCopyNumber(from, to),
    changed_conclusions: changedConclusions(from, to),
  }),
});

/** A changed part in words: "Class: Uncertain significance → Likely pathogenic". */
export const describePartChange = ({ part, before, after }: PartChange): string => {
  if (before !== after) return `${part}: ${before} → ${after}`;
  return before === null ? `${part}: changed` : `${part}: ${before}; its details changed`;
};
