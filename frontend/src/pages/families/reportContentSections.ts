// The sections of the report's content, which the sign-out check compares with the live data and the
// list of what changed between two signed versions compares with each other, in words a reviewer reads.

import type { ReportSignoutCheckOut, ReportSnapshot } from '../../lib/apiSchema.generated';
import { joinWithAnd } from '../../lib/format';

/** What a sign-out adds to the report's content: what the record is and of what, the build, the
 * version, its signer and what the signer gave. */
type SignOutField =
  | 'record_format'
  | 'record_statement'
  | 'family_id'
  | 'analysis_type'
  | 'software'
  | 'version'
  | 'generated_at'
  | 'signed_out_by'
  | 'outcome'
  | 'amendment'
  | 'indications_confirmed'
  | `acknowledged_${string}`
  | `${string}_acknowledgement_reason`;

/** A section of the report's content, which the sign-out check compares (`signout_check.py`,
 * REPORT_CONTENT_SECTIONS). */
export type ReportContentSection = Exclude<keyof ReportSnapshot, SignOutField>;

// The sections of the report's content, in words a reviewer reads.
const REPORT_SECTION_LABELS: Record<ReportContentSection, string> = {
  family_purpose: 'purpose of the family',
  request_id: 'request number',
  assembly: 'reference assembly',
  modules: 'annotation and pipeline versions',
  reported_variants: 'reported small variants',
  reported_structural_variants: 'reported structural variants',
  drift: 'evidence drift',
  structural_drift: 'structural-variant evidence drift',
  sample_qc: 'sample-integrity QC',
  sequencing_qc: 'sequencing QC cut-offs',
  import_incomplete: 'import completeness',
  import_unfinished: 'unfinished imports',
  package_source_changes: 'package folders after their import',
  members: 'members the analysis read',
  clinical_question: 'phenotype and indications',
  variant_descriptions: 'variant descriptions',
  second_hits: 'second hits',
  unreported_pathogenic: 'class 4 and 5 variants not on the report',
  marked_searches: 'marked searches',
  requested_panels: 'requested gene panels',
  known_pathogenic: 'ClinVar pathogenic variants',
  gene_panels: 'gene panels applied',
  reference_data: 'reference-data releases',
  repeat_expansions: 'repeat expansions',
  paraphase: 'Paraphase results',
  mitochondrial: 'mitochondrial DNA',
  homozygosity: 'homozygous stretches and parental origin',
  coverage_tracks: 'coverage tracks',
  gene_coverage: 'gene coverage',
  package_intake: 'delivered package and its corrections',
  carrier_couple: 'carrier couple',
  pregnancy: 'pregnancy and validated population',
  pgt_analysis: 'PGT embryo results',
  nipt: 'NIPT results',
  cnipt: 'conventional NIPT results',
  repeat_expansion_reviews: 'repeat locus reviews',
  paraphase_reviews: 'Paraphase region reviews',
  finding_review_drift: 'repeat and Paraphase review drift',
  unreviewed_findings: 'findings whose review is not finished',
};

export const REPORT_CONTENT_SECTIONS = Object.keys(REPORT_SECTION_LABELS) as ReportContentSection[];

type ReportChanges = Pick<
  ReportSignoutCheckOut,
  'changed_sections' | 'changed_indications' | 'changed_copy_number' | 'changed_conclusions'
>;

/** The parts of the PGT embryo results that changed: "at indication 2; copy number; conclusions". */
const changedPgtParts = ({
  changed_indications: indications,
  changed_copy_number: copyNumber,
  changed_conclusions: conclusions,
}: ReportChanges): string =>
  [
    ...(indications.length
      ? [`at indication${indications.length === 1 ? '' : 's'} ${joinWithAnd(indications.map(String))}`]
      : []),
    ...(copyNumber ? ['copy number'] : []),
    ...(conclusions ? ['conclusions'] : []),
  ].join('; ');

/** The sections the sign-out check names as changed: "reported small variants and …", with the
 * parts of the PGT embryo results that did: "PGT embryo results (at indication 2; copy number)". */
export const describeReportSections = (check: ReportChanges | undefined): string =>
  joinWithAnd(
    (check?.changed_sections ?? []).map((section) => {
      const label = REPORT_SECTION_LABELS[section as ReportContentSection] ?? section;
      const parts = check && section === 'pgt_analysis' ? changedPgtParts(check) : '';
      return parts ? `${label} (${parts})` : label;
    }),
  );
