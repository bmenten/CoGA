// Population-frequency (BA1 / BS1 / PM2) and homozygote (BS2) ACMG rules.

import { NUCLEAR_CHROMOSOMES, normalizeChrom } from '../chromosomes';
import { reducedPenetranceReason } from './penetrance';
import type { AcmgVariantInput } from './evaluate';
import type { AcmgCriterionCode, AcmgDisposition, AcmgGeneContext, AcmgStrength } from './types';

// gnomAD allele-frequency cut-offs.
const BA1_AF = 0.05; // stand-alone benign
const BS1_AF = 0.01; // greater than expected for most Mendelian disorders
const PM2_AF = 1e-4; // rare enough to support pathogenicity

// The gnomAD datasets the variant's callset was annotated with (the backend's
// variant_annotation_parser.GNOMAD_ANNOTATED_KEY), as the PM2 evidence names them.
const GNOMAD_DATASET_LABELS: Record<string, string> = {
  exomes: 'gnomAD exomes',
  genomes: 'gnomAD genomes',
  joint: "gnomAD's joint exomes and genomes",
  unspecified: 'a gnomAD frequency of a set it does not name',
};

// gnomAD's genomes and its joint set cover the genome; its exomes only the exome capture
// regions, where an intronic or intergenic variant is never found.
const GNOMAD_GENOME_WIDE = new Set(['genomes', 'joint']);

// The chromosomes gnomAD's genome and exome sets hold: chrM is gnomAD-MT's own dataset, and an
// alternate or unplaced contig none of gnomAD's.
const GNOMAD_CHROMOSOMES = new Set(NUCLEAR_CHROMOSOMES);

const NO_GNOMAD_FREQUENCY = 'No gnomAD allele frequency in the annotation';

export function fmtAf(af: number): string {
  return af < 1e-4 ? af.toExponential(1) : `${(af * 100).toPrecision(3)}%`;
}

function isRecessiveGene(gene?: AcmgGeneContext): boolean {
  return (gene?.modesOfInheritance ?? []).some((moi) =>
    moi.toLowerCase().includes('recessive'),
  );
}

/**
 * Whether a variant without a gnomAD allele frequency is absent from gnomAD, with the PM2
 * evidence that says why or why not. Absent where its callset was annotated with gnomAD's
 * genomes or joint set (VEP's cache counts as annotated; exomes alone do not), on a
 * chromosome those sets hold, and the annotation holds no other gnomAD frequency of it
 * (popmax, FAF95, or a field that lists several values, of which none is read). Anywhere else
 * the annotation does not say it is absent from gnomAD.
 */
export function gnomadAbsence(variant: AcmgVariantInput): { absent: boolean; evidence: string } {
  if (variant.gnomad_af_unread?.length) {
    return {
      absent: false,
      evidence: `gnomAD holds this position, but the annotation lists several allele frequencies and CoGA reads none of them (${variant.gnomad_af_unread.join('; ')}) — check which one is this variant's before applying.`,
    };
  }
  const datasets = (variant.gnomad_annotated ?? []).filter((dataset) => dataset in GNOMAD_DATASET_LABELS);
  if (!datasets.length) {
    return {
      absent: false,
      evidence: `${NO_GNOMAD_FREQUENCY}: gnomAD was not annotated for this variant's callset — check gnomAD before applying.`,
    };
  }
  const chrom = normalizeChrom(variant.chr ?? '');
  if (chrom === 'MT') {
    return {
      absent: false,
      evidence: `${NO_GNOMAD_FREQUENCY}: gnomAD's exome and genome sets hold no mtDNA variants — check gnomAD-MT before applying.`,
    };
  }
  if (!GNOMAD_CHROMOSOMES.has(chrom)) {
    return {
      absent: false,
      evidence: `${NO_GNOMAD_FREQUENCY}: gnomAD holds no variants on ${variant.chr || 'this contig'} — check gnomAD before applying.`,
    };
  }
  const annotated = datasets.map((dataset) => GNOMAD_DATASET_LABELS[dataset]).join(' and ');
  if (!datasets.some((dataset) => GNOMAD_GENOME_WIDE.has(dataset))) {
    return {
      absent: false,
      evidence:
        datasets.length === 1 && datasets[0] === 'exomes'
          ? `${NO_GNOMAD_FREQUENCY}: the callset was annotated with gnomAD exomes only, which cover the exome capture regions — check gnomAD genomes before applying.`
          : `${NO_GNOMAD_FREQUENCY}: the callset was annotated with ${annotated}, not with gnomAD genomes — check gnomAD genomes before applying.`,
    };
  }
  const frequencies = variant.population_frequencies ?? {};
  const other = ['gnomad_popmax_af', 'gnomad_faf95_af'].find((key) => typeof frequencies[key] === 'number');
  if (other) {
    return {
      absent: false,
      evidence: `${NO_GNOMAD_FREQUENCY}, though it holds a gnomAD ${other === 'gnomad_faf95_af' ? 'FAF95' : 'popmax frequency'} — check gnomAD before applying.`,
    };
  }
  return {
    absent: true,
    evidence: `Absent from gnomAD: the callset was annotated with ${annotated}, which hold no allele frequency for this variant.`,
  };
}

export type AddSuggestionFn = (
  code: AcmgCriterionCode,
  strength: AcmgStrength,
  evidence: string,
  disposition?: AcmgDisposition,
) => void;

export function evaluatePopulationCriteria(
  variant: AcmgVariantInput,
  gene: AcmgGeneContext | undefined,
  add: AddSuggestionFn,
  notApplicable: (code: AcmgCriterionCode, evidence: string) => void,
): void {
  const af = variant.gnomad_af;
  // Frequency: BA1 / BS1 / PM2 — only the matching band applies, the rest are ruled out by
  // the observed frequency (marked not applicable). BA1 and BS1 read gnomAD's filtering allele
  // frequency (FAF95, the highest over its genetic ancestry groups) where annotated, else the
  // allele frequency; PM2 reads the allele frequency.
  const annotatedFaf = variant.population_frequencies?.gnomad_faf95_af;
  const faf = typeof annotatedFaf === 'number' && Number.isFinite(annotatedFaf) ? annotatedFaf : null;
  const benignAf = faf ?? af;
  const benignLabel = faf != null ? 'gnomAD filtering allele frequency (FAF95)' : 'gnomAD allele frequency';
  if (benignAf != null && benignAf >= BA1_AF) {
    add('BA1', 'stand_alone', `${benignLabel} ${fmtAf(benignAf)} ≥ 5% — stand-alone benign.`);
    notApplicable('PM2', `Not rare: ${benignLabel} ${fmtAf(benignAf)}.`);
    notApplicable('BS1', `Subsumed by BA1 at ${benignLabel} ${fmtAf(benignAf)}.`);
  } else if (benignAf != null && benignAf >= BS1_AF) {
    add('BS1', 'strong', `${benignLabel} ${fmtAf(benignAf)} is higher than expected for a Mendelian disorder.`);
    notApplicable('BA1', `${benignLabel} ${fmtAf(benignAf)} is below 5%.`);
    notApplicable('PM2', `Not rare: ${benignLabel} ${fmtAf(benignAf)}.`);
  } else if (af != null && (af >= PM2_AF || !variant.gnomad_af_unread?.length)) {
    if (af < PM2_AF) {
      add('PM2', 'supporting', `gnomAD allele frequency ${fmtAf(af)} is very rare.`);
      notApplicable('BA1', `Rare: ${benignLabel} ${fmtAf(benignAf ?? af)} (< 5%).`);
      notApplicable('BS1', `Rare: ${benignLabel} ${fmtAf(benignAf ?? af)}.`);
    } else {
      // Borderline band — none of the frequency criteria apply.
      notApplicable('PM2', `gnomAD allele frequency ${fmtAf(af)} is not rare enough for PM2.`);
      notApplicable('BA1', `${benignLabel} ${fmtAf(benignAf ?? af)} is below 5%.`);
      notApplicable('BS1', `${benignLabel} ${fmtAf(benignAf ?? af)} is below the BS1 threshold.`);
    }
  } else {
    // No gnomAD allele frequency in the annotation, or a rare one beside a gnomAD field that lists
    // several, which may be higher. The variant is absent from gnomAD where its callset was
    // annotated with gnomAD's genomes or its joint set (`gnomadAbsence`): PM2 applies, and BA1
    // and BS1 are ruled out. Anywhere else the annotation does not say how rare it is, so PM2 is
    // offered for review, never applied, and BA1 / BS1 are left open (unless a FAF95 rules them
    // out).
    const absence = gnomadAbsence(variant);
    if (absence.absent) {
      add('PM2', 'supporting', absence.evidence);
      notApplicable('BA1', 'Absent from gnomAD.');
      notApplicable('BS1', 'Absent from gnomAD.');
    } else {
      add('PM2', 'supporting', absence.evidence, 'consider');
      if (faf != null) {
        notApplicable('BA1', `${benignLabel} ${fmtAf(faf)} is below 5%.`);
        notApplicable('BS1', `${benignLabel} ${fmtAf(faf)} is below the BS1 threshold.`);
      }
    }
  }

  // BS2: observed homozygous in population; ruled out when gnomAD counts none. An annotation
  // without a homozygote count says nothing either way, so BS2 is left unmarked for the analyst
  // to check in gnomAD. Where a healthy homozygote is expected (incomplete penetrance), BS2 is
  // offered at supporting strength for review, never applied.
  const homCount = variant.gnomad_hom_count;
  const reducedPenetrance = reducedPenetranceReason(variant);
  if (homCount != null && homCount > 0 && reducedPenetrance) {
    add(
      'BS2',
      'supporting',
      `${homCount} homozygote(s) in gnomAD, but ${reducedPenetrance}: a homozygote without the disorder is not unexpected.`,
      'consider',
    );
  } else if (homCount != null && homCount > 0) {
    const recessive = isRecessiveGene(gene);
    add(
      'BS2',
      recessive ? 'strong' : 'supporting',
      `${homCount} homozygote(s) in gnomAD${
        recessive
          ? ' for a recessive-associated gene'
          : gene?.unavailable
            ? ' (the gene profile could not be loaded: confirm inheritance mode)'
            : ' (confirm inheritance mode)'
      }.`,
      recessive ? 'applies' : 'consider',
    );
  } else if (homCount === 0) {
    notApplicable('BS2', 'No homozygotes observed in gnomAD.');
  }
}
