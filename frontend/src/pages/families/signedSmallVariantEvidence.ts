// A reported small variant's frozen evidence in a signed record (REQ-TRACE-002, REQ-TRACE-021):
// each ALT's ClinVar in CoGA's release, and the consequence, frequencies, in-silico scores and
// gene missense Z its classification froze from the primary transcript, each with its label and
// how the report writes it, and the words the signed view gives them. `signedReportRecord.ts`
// reads a reported variant's evidence through these fields (and a Paraphase rule's open JSON
// through `asText`); `signedDriftWording.ts` names what moved in them.

import type { ClinvarCogaOut } from '../../lib/apiSchema.generated';
import { clinvarReleaseLabel, clinvarValueText } from '../../lib/clinvar';
import { joinWithAnd } from '../../lib/format';
import { formatAlleleFrequency } from './reportNarrative';

/** A frozen value (a frequency, a score, the consequence), written as the report writes it (null: no value). */
export interface SignedEvidenceValue {
  label: string;
  value: string | null;
}

/** What `build_evidence_snapshot` froze when the variant was classified, written for the signed view. */
export interface SignedEvidence {
  /** Each ALT's ClinVar in CoGA's release, as the classification froze it. */
  clinvarCoga: ClinvarCogaOut[];
  annotationVersion: string | null;
  capturedAt: string;
  /** The primary transcript the consequence, frequencies and scores were read from. */
  transcriptId: string | null;
  consequence: SignedEvidenceValue[];
  frequencies: SignedEvidenceValue[];
  inSilico: SignedEvidenceValue[];
  /** The gene's missense Z PP2 read, which is frozen for a missense variant only; null for any other. */
  geneConstraint: SignedEvidenceValue[] | null;
  /**
   * Where that missense Z came from: 'gene_profile', 'vcf' (the VCF's own MISSENSE_Z, read when
   * the gene profile held none), or null when neither held one.
   */
  geneConstraintSource: string | null;
}

// The consequence, frequencies and in-silico scores a small-variant classification's evidence
// freezes from its primary transcript, and its gene's missense Z (backend
// `small_variant_review_acmg.small_variant_evidence`), in the order a reviewer reads them, each
// with how the report writes it: an allele frequency as the variant description does, a count
// whole, a score to its digits, a consequence or a prediction as annotated, a list of names
// joined. The groups are open maps keyed by field, so each value is read for its field's kind.
export interface EvidenceField {
  key: string;
  label: string;
  format: 'frequency' | 'count' | 'text' | 'names' | number;
}

// The consequence term(s), the HGVS c. description whose intronic position BP7 reads, the impact
// and LOFTEE's loss-of-function call, as the variant card names it (LoF HC).
export const CONSEQUENCE_FIELDS: EvidenceField[] = [
  { key: 'effect', label: 'consequence', format: 'text' },
  { key: 'hgvsc', label: 'HGVS c.', format: 'text' },
  { key: 'impact', label: 'impact', format: 'text' },
  { key: 'lof', label: 'LoF', format: 'text' },
  // LOFTEE's flags and VEP's NMD prediction, which make PVS1 Consider.
  { key: 'lof_flags', label: 'LoF flags', format: 'text' },
  { key: 'nmd', label: 'NMD', format: 'text' },
  // Frozen for a multi-allelic record only: the ALT the values are of.
  { key: 'alt_allele', label: 'of ALT', format: 'text' },
];

export const FREQUENCY_FIELDS: EvidenceField[] = [
  { key: 'gnomad_af', label: 'gnomAD AF', format: 'frequency' },
  // The gnomAD datasets the variant's callset was annotated with, which say whether a variant
  // without a gnomAD AF is absent from gnomAD (PM2).
  { key: 'gnomad_annotated', label: 'gnomAD datasets', format: 'names' },
  { key: 'gnomad_exomes_af', label: 'gnomAD exomes AF', format: 'frequency' },
  { key: 'gnomad_genomes_af', label: 'gnomAD genomes AF', format: 'frequency' },
  { key: 'gnomad_popmax_af', label: 'gnomAD popmax AF', format: 'frequency' },
  { key: 'max_af', label: 'VEP MAX_AF', format: 'frequency' },
  { key: 'gnomad_faf95_af', label: 'gnomAD FAF95', format: 'frequency' },
  { key: 'topmed_af', label: 'TOPMed AF', format: 'frequency' },
  { key: 'gnomad_ac', label: 'gnomAD allele count', format: 'count' },
  { key: 'gnomad_hom_count', label: 'gnomAD homozygotes', format: 'count' },
  { key: 'gnomad_hemi_count', label: 'gnomAD hemizygotes', format: 'count' },
  // Frozen only where a gnomAD field lists several values, of which none is read.
  { key: 'gnomad_af_unread', label: 'unread (several values)', format: 'names' },
  // Frozen for a chrM variant only: the mtDNA population frequencies the mtDNA criteria read.
  { key: 'gnomad_mt_af_hom', label: 'gnomAD-MT homoplasmic AF', format: 'frequency' },
  { key: 'gnomad_mt_af_het', label: 'gnomAD-MT heteroplasmic AF', format: 'frequency' },
  { key: 'helix_af_hom', label: 'HelixMTdb homoplasmic AF', format: 'frequency' },
  { key: 'helix_af_het', label: 'HelixMTdb heteroplasmic AF', format: 'frequency' },
];

export const IN_SILICO_FIELDS: EvidenceField[] = [
  { key: 'cadd_phred', label: 'CADD', format: 1 },
  { key: 'revel', label: 'REVEL', format: 3 },
  { key: 'spliceai_max', label: 'SpliceAI', format: 2 },
  { key: 'sift', label: 'SIFT', format: 'text' },
  { key: 'polyphen', label: 'PolyPhen', format: 'text' },
  { key: 'alpha_missense_class', label: 'AlphaMissense class', format: 'text' },
  { key: 'alpha_missense_pathogenicity', label: 'AlphaMissense score', format: 3 },
];

// The gene's missense constraint the PP2 suggestion reads: frozen for a missense variant only,
// with where it came from (MISSENSE_Z_SOURCE_KEY).
export const GENE_CONSTRAINT_FIELDS: EvidenceField[] = [{ key: 'gene_missense_z', label: 'gnomAD missense Z', format: 2 }];

// The source of the frozen missense Z: the gene's profile, else the VCF's own
// MISSENSE_Z.
export const MISSENSE_Z_SOURCE_KEY = 'gene_missense_z_source';
const MISSENSE_Z_SOURCE_LABEL: Record<string, string> = { gene_profile: 'gene profile', vcf: 'VCF' };

/** A value of an evidence map read as text: null for none, or for a value of another kind. */
export const asText = (value: unknown): string | null => (typeof value === 'string' && value.trim() ? value : null);

export const missenseZSource = (constraint: Record<string, unknown> | null): string | null =>
  asText(constraint?.[MISSENSE_Z_SOURCE_KEY]);

export const missenseZSourceLabel = (source: unknown): string | null => {
  const value = asText(source);
  return value === null ? null : (MISSENSE_Z_SOURCE_LABEL[value] ?? value);
};

// A value of the wrong kind for its field is not guessed: it reads as no value.
export const formatEvidenceValue = (field: EvidenceField, value: unknown): string | null => {
  if (field.format === 'text') return asText(value);
  if (field.format === 'names') {
    const names = Array.isArray(value) ? value.filter((item): item is string => asText(item) !== null) : [];
    return names.length ? names.join(' and ') : null;
  }
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  if (field.format === 'frequency') return formatAlleleFrequency(value);
  return typeof field.format === 'number' ? value.toFixed(field.format) : String(value);
};

export const evidenceValues = (group: Record<string, unknown>, fields: EvidenceField[]): SignedEvidenceValue[] =>
  fields
    .filter((field) => field.key in group)
    .map((field) => ({ label: field.label, value: formatEvidenceValue(field, group[field.key]) }));

/** Each ALT's ClinVar value in words, named by its release: "ClinVar 2026-11-22: Likely
 * pathogenic ★★★☆ (reviewed by expert panel)"; null for none. */
export const describeClinvarCoga = (values: ClinvarCogaOut[] | null): string | null => {
  if (!values?.length) return null;
  return values
    .map((value) => {
      const of = values.length > 1 ? ` for ${value.alt}` : '';
      const status = value.status === 'in_release' && value.review_status ? ` (${value.review_status})` : '';
      return `${clinvarReleaseLabel(value.release)}${of}: ${clinvarValueText(value)}${status}`;
    })
    .join('; ');
};

/**
 * The sentence of a classification's frozen gene missense Z, naming where PP2 read it: "From its
 * gene's profile: gnomAD missense Z 3.52." or "From the VCF's MISSENSE_Z, as its gene's profile
 * held none: …"; null when the record holds none.
 */
const describeFrozenMissenseZ = (evidence: SignedEvidence, list: (values: SignedEvidenceValue[]) => string) => {
  if (!evidence.geneConstraint?.length) return null;
  const values = list(evidence.geneConstraint);
  if (evidence.geneConstraintSource === 'gene_profile') return `From its gene's profile: ${values}.`;
  if (evidence.geneConstraintSource === 'vcf') return `From the VCF's MISSENSE_Z, as its gene's profile held none: ${values}.`;
  if (evidence.geneConstraintSource !== null) return `From ${evidence.geneConstraintSource}: ${values}.`;
  return evidence.geneConstraint.every((entry) => entry.value === null)
    ? "Neither its gene's profile nor the VCF held a gnomAD missense Z."
    : `${values}, from a source the record does not name.`;
};

/**
 * The frozen consequence, frequencies and in-silico scores of a classification and its gene's
 * missense Z, as the signed view writes them: "Read from its primary transcript ENST…:
 * consequence stop_gained, impact HIGH and LoF HC; population frequencies gnomAD AF 3.10e-5, …;
 * in silico scores CADD 24.3, …. From its gene's profile: gnomAD missense Z 3.52." A group
 * the record does not hold is left out; null when it holds none.
 */
export const describeFrozenEvidenceValues = (evidence: SignedEvidence): string | null => {
  const list = (values: SignedEvidenceValue[]) =>
    joinWithAnd(values.map((entry) => `${entry.label} ${entry.value ?? 'not annotated'}`));
  const groups = [
    evidence.consequence.length ? list(evidence.consequence) : null,
    evidence.frequencies.length ? `population frequencies ${list(evidence.frequencies)}` : null,
    evidence.inSilico.length ? `in silico scores ${list(evidence.inSilico)}` : null,
  ].filter((group): group is string => group !== null);
  const sentences = [
    groups.length
      ? `Read from its primary transcript${evidence.transcriptId ? ` ${evidence.transcriptId}` : ''}: ${groups.join('; ')}.`
      : null,
    describeFrozenMissenseZ(evidence, list),
  ].filter((sentence): sentence is string => sentence !== null);
  return sentences.length ? sentences.join(' ') : null;
};
