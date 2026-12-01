// A monogenic NIPT family's NIPT results in a signed record (REQ-TRACE-007), worded for the signed
// view as the NIPT page words them: the fetal fraction and sex, the filters and counts, the target
// coverage and the coverage check's notes, the QC gate, the locked diagnostic candidates, each
// recessive gene's fetal status, and each reported variant's classification or why it has none, as
// `signed_record_nipt.py` froze them. `signedReportRecord.ts` reads the section.

import type {
  SnapshotNiptCoverageNotes,
  SnapshotNiptCoverageRegion,
  SnapshotNiptDiagnosticCandidate,
  SnapshotNiptExpectedFetalReads,
  SnapshotNiptFetalFraction,
  SnapshotNiptFetalSex,
  SnapshotNiptRecessiveGene,
  SnapshotNiptRecurrence,
  SnapshotNiptTargetCoverage,
  SnapshotNiptVariant,
} from '../../lib/apiSchema.generated';
import { formatCount } from '../../lib/format';
import {
  FATHER_STATE_LABELS,
  RECESSIVE_STATUS_LABELS,
  depth,
  niptEvidenceSummary,
  pct,
  readsText,
  recessivePairText,
  recessiveProbabilitiesText,
  recurrenceText,
} from './niptClassification';
import { DIAGNOSTIC_FLAG_LABELS } from './NiptDiagnosticCandidates';

const sitesWord = (count: number): string => `${formatCount(count)} category-7 site${count === 1 ? '' : 's'}`;

/** The fetal fraction as signed: "12.0% (95% CI 10.9%–13.1%) from 40 category-7 sites; per-site median 11.8%". */
export const describeNiptFetalFraction = (ff: SnapshotNiptFetalFraction): string => {
  if (ff.ff_computed === null) return `not estimated, from ${sitesWord(ff.n_sites)}`;
  const interval = ff.ci_low !== null && ff.ci_high !== null ? ` (95% CI ${pct(ff.ci_low)}–${pct(ff.ci_high)})` : '';
  const median = ff.ff_median !== null ? `; per-site median ${pct(ff.ff_median)}` : '';
  return `${pct(ff.ff_computed)}${interval} from ${sitesWord(ff.n_sites)}${median}`;
};

/** The fetal sex as signed, with what each signal read. */
export const describeNiptFetalSex = (sex: SnapshotNiptFetalSex): string =>
  `${sex.call.charAt(0).toUpperCase()}${sex.call.slice(1)} (the father's X alleles read ${
    sex.paternal_x
  }; the plasma's chrY coverage reads ${sex.chry})`;

/** The quality and artifact filters as signed: "48 cfDNA calls: 1 quality-filtered, 1 artifact-filtered, 46 analysed". */
export const describeNiptFunnel = (counts: Record<string, number>): string => {
  const parts = [
    `${formatCount(counts.total_in ?? 0)} cfDNA calls: ${formatCount(counts.failed_quality ?? 0)} quality-filtered`,
    `${formatCount(counts.failed_artifact ?? 0)} artifact-filtered`,
    `${formatCount(counts.passed ?? 0)} analysed`,
  ];
  const paternalOnly = counts.paternal_only ?? 0;
  return `${parts.join(', ')}${
    paternalOnly ? `; ${formatCount(paternalOnly)} paternal allele${paternalOnly === 1 ? '' : 's'} without a plasma call of ${paternalOnly === 1 ? 'its' : 'their'} own` : ''
  }`;
};

/** A count keyed by name ({"low_quality": 3}), as [name, count], in key order. */
export const countEntries = (counts: Record<string, number>): [string, number][] =>
  Object.keys(counts)
    .sort()
    .map((key) => [key, counts[key]]);

/** The NIPT categories' counts as [category, count], in category order. */
export const categoryCountEntries = (counts: Record<string, number>): [number, number][] =>
  Object.entries(counts)
    .map(([category, count]): [number, number] => [Number(category), count])
    .sort((a, b) => a[0] - b[0]);

/** The target coverage as signed: "median 800x over 60,000 targets; 1,500 below 300x, 1,000 with uncovered bases". */
export const describeNiptCoverage = (coverage: SnapshotNiptTargetCoverage): string =>
  `median ${depth(coverage.median_mean)} over ${formatCount(coverage.targets)} targets; ${formatCount(
    coverage.below_critical,
  )} below ${depth(coverage.critical_mean_depth)}, ${formatCount(coverage.incomplete)} with uncovered bases`;

const describeCoverageRegion = (region: SnapshotNiptCoverageRegion): string =>
  `${region.label ?? 'a region'} (${region.chrom}:${region.start.toLocaleString()}–${region.end.toLocaleString()})`;

/**
 * The notes of the coverage check without a per-target table as signed, word for word,
 * then what the check ran for: "CFDNA1: the coverage BED does not declare whether it holds read
 * depth or a log2 ratio; it is not read as depth. The coverage check ran without a gene or panel,
 * over the family’s region of interest GENEA locus (7:1–1,000)." "none." when it named no track.
 */
export const describeNiptCoverageNotes = (coverage: SnapshotNiptCoverageNotes): string => {
  const asked = [coverage.gene ? `gene ${coverage.gene}` : null, coverage.panel ? `panel ${coverage.panel}` : null]
    .filter((part): part is string => Boolean(part));
  const regions = coverage.regions.map(describeCoverageRegion).join('; ');
  const ranFor = asked.length
    ? `for ${asked.join(' and ')}, over ${regions || 'no region'}`
    : regions
      ? `without a gene or panel, over the family’s region of interest ${regions}`
      : 'without a gene or panel, over no region: the family had no region of interest';
  return `${coverage.notes.length ? coverage.notes.join(' ') : 'none.'} The coverage check ran ${ranFor}.`;
};

/**
 * A locked diagnostic candidate as signed: what the analysis said of it and what the criteria
 * read of it, worded as the report's variant card words them.
 */
export const describeSignedDiagnosticCandidate = (candidate: SnapshotNiptDiagnosticCandidate): string => {
  const parts = [
    candidate.category !== null ? `category ${candidate.category}` : 'unclassified',
    candidate.cf_vaf !== null
      ? `plasma ${pct(candidate.cf_vaf)}${
          candidate.cf_alt_reads !== null && candidate.cf_depth !== null
            ? ` (${candidate.cf_alt_reads} of ${candidate.cf_depth} reads)`
            : ''
        }`
      : 'no plasma call',
    candidate.father_state ? `father ${FATHER_STATE_LABELS[candidate.father_state] ?? candidate.father_state}` : null,
    candidate.paternal_transmission_probability !== null
      ? `paternal inherited ${pct(candidate.paternal_transmission_probability)}`
      : null,
    candidate.maternal_allele_probability !== null
      ? `maternal inherited ${pct(candidate.maternal_allele_probability)}`
      : null,
    `population AF ${candidate.max_population_af !== null ? candidate.max_population_af.toString() : 'none'}`,
    candidate.impact ? `${candidate.impact} impact` : null,
    candidate.spliceai_max !== null ? `SpliceAI ${candidate.spliceai_max}` : null,
    candidate.clinvar_pathogenic ? 'ClinVar pathogenic' : null,
    candidate.other_cfdna_carriers ? `in ${candidate.other_cfdna_carriers} other cfDNA sample(s)` : null,
    candidate.other_fathers ? `carried by ${candidate.other_fathers} other father(s)` : null,
  ].filter(Boolean);
  const flags = candidate.flags.map((flag) => DIAGNOSTIC_FLAG_LABELS[flag] ?? flag).join(', ');
  const low = candidate.confidence === 'low' ? `; low confidence: ${flags}` : flags ? `; ${flags}` : '';
  return `${candidate.genes.join('/') || '—'} ${candidate.variant_id}: ${parts.join(', ')}${low}`;
};

/**
 * The QC gate as signed: its sentence, then the bound it applied, QA's or provisional, as the
 * NIPT page words it.
 */
export const describeSignedGate = (gate: SnapshotNiptExpectedFetalReads): string =>
  `${gate.message} Bound: ${gate.error_value === null ? 'no error bound set' : `at least ${gate.error_value}`}${
    gate.warn_value !== null ? `, warning below ${gate.warn_value}` : ''
  } (${gate.provisional ? 'provisional: QA had not set it' : 'set by QA'}).`;

/** The pair a recessive gene's status rests on, as signed: " (maternal A, paternal B)". */
export const describeSignedRecessivePair = (gene: SnapshotNiptRecessiveGene): string => {
  const pair = recessivePairText(gene.maternal_variant_id, gene.paternal_variant_id);
  return pair ? ` (${pair})` : '';
};

/**
 * A recessive gene's fetal status as signed, worded as the NIPT page words it:
 * "Affected: affected 92.0%, carrier 7.6%, unaffected 0.4%"; an X-linked gene says so, and of a
 * fetus whose sex is not known that nothing is told.
 */
export const describeSignedRecessiveStatus = (gene: SnapshotNiptRecessiveGene): string => {
  const probabilities = recessiveProbabilitiesText(
    gene.risk,
    gene.carrier_probability,
    gene.unaffected_probability,
    gene.mode,
  );
  return `${RECESSIVE_STATUS_LABELS[gene.status]}${gene.mode === 'autosomal' ? '' : ' (X-linked)'}: ${
    probabilities ?? 'not told, the fetal sex is not known'
  }`;
};

// The recurrence as signed, in the NIPT page's words: the record does not hold how many other
// samples there were.
const describeSignedRecurrence = (recurrence: SnapshotNiptRecurrence): string =>
  recurrenceText({ other_samples: null, ...recurrence });

/** A reported variant's NIPT classification as signed, worded as the NIPT page words it. */
export const describeNiptVariant = (variant: SnapshotNiptVariant): string => {
  const category =
    variant.category !== null
      ? `Category ${variant.category} (${variant.category_label})`
      : `Unclassified (${variant.category_label})`;
  const confidence = variant.confidence !== null ? `, confidence ${variant.confidence.toFixed(2)}` : '';
  const father = variant.father.state
    ? `; father ${FATHER_STATE_LABELS[variant.father.state] ?? variant.father.state}${
        variant.father.vaf !== null ? ` · ${pct(variant.father.vaf)}` : ''
      }${variant.father.depth !== null ? ` · ${variant.father.depth}×` : ''}`
    : '';
  const reads = readsText({
    cf_alt_reads: variant.plasma.alt_reads,
    cf_depth: variant.plasma.depth,
    cf_depth_estimated: variant.plasma.depth_estimated,
  });
  const evidence = niptEvidenceSummary(variant);
  return `${category}${confidence}: maternal ${variant.maternal_state}, fetal ${variant.fetal_inheritance}; VAF ${pct(
    variant.observed_vaf,
  )} (expected ${pct(variant.expected_vaf)}); plasma reads ${reads}${father}${
    evidence ? `. ${evidence}` : ''
  }. Other cfDNA samples: ${describeSignedRecurrence(variant.recurrence)}.`;
};

/** Why a reported variant has no NIPT classification in the record. */
export const NIPT_NOT_CLASSIFIED_REASONS: Record<string, string> = {
  not_in_data: 'it was not in the family’s NIPT data',
  artifact_list: 'it is on the assay’s recurrent-artifact list, which the analysis leaves out',
  no_plasma_call: 'the plasma has no call of it, so the analysis does not classify it',
};
