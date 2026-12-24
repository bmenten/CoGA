// What moved in a reported variant's evidence since its classification, and why the
// classification counted as drift (REQ-TRACE-003, REQ-TRACE-014, REQ-TRACE-021), worded as the
// live report's drift banner, the sign-out's gate and the signed view all list it: a small
// variant's ClinVar in CoGA's release and its frozen values, an SV/CNV's inputs and the call that
// is gone.

import type {
  ClinvarCogaOut,
  CnvDosageOut,
  SnapshotClassificationDrift,
  SnapshotStructuralClassificationDrift,
} from '../../lib/apiSchema.generated';
import type { ApiSmallVariantEvidence, ApiStructuralEvidence } from '../../lib/apiTypes';
import { clinvarReleaseLabel, clinvarValueText } from '../../lib/clinvar';
import { cnvBenignFact, cnvGeneFact, cnvRegionFact } from '../../lib/cnvAcmg';
import {
  asText,
  CONSEQUENCE_FIELDS,
  formatEvidenceValue,
  FREQUENCY_FIELDS,
  GENE_CONSTRAINT_FIELDS,
  IN_SILICO_FIELDS,
  MISSENSE_Z_SOURCE_KEY,
  missenseZSourceLabel,
  type EvidenceField,
} from './signedSmallVariantEvidence';
import { formatLocus } from './smallVariantResultUtils';
import { svParentsText } from './structuralVariantParents';

/** What moved in each ALT's ClinVar value: "ClinVar 2026-11-15: Likely pathogenic ★★★☆,
 * reviewed by expert panel → ClinVar 2026-11-22: Pathogenic ★★★☆, reviewed by expert panel";
 * null when no ALT's classification, stars or review status moved. */
export const describeClinvarCogaChange = (
  from: ClinvarCogaOut[] | null | undefined,
  to: ClinvarCogaOut[] | null | undefined,
): string | null => {
  if (!from) return null;
  const now = new Map((to ?? []).map((value) => [value.alt, value]));
  const of = (alt: string) => (from.length > 1 ? ` for ${alt}` : '');
  const said = (entry: ClinvarCogaOut | undefined) =>
    entry
      ? `${clinvarReleaseLabel(entry.release)}${of(entry.alt)}: ${clinvarValueText(entry)}${
          entry.review_status ? `, ${entry.review_status}` : ''
        }`
      : 'n/a';
  const parts = from.flatMap((value) => {
    const current = now.get(value.alt);
    if (
      current &&
      value.classification === current.classification &&
      value.stars === current.stars &&
      value.review_status === current.review_status
    ) {
      return [];
    }
    return [`${said(value)} → ${said(current)}`];
  });
  return parts.length ? parts.join('; ') : null;
};

/**
 * What moved in a small-variant classification's frozen values ("consequence stop_gained →
 * stop_gained&splice_region_variant; REVEL 0.412 → 0.951; gnomAD missense Z 2.95 → 3.52");
 * null when none of them moved. A missense Z read from another source names both sources
 * ("gnomAD missense Z 3.52 (gene profile) → 3.52 (VCF)"). The live report and the
 * signed version both describe drift this way.
 */
export const describeSmallVariantEvidenceChange = (
  changed: string[],
  from: ApiSmallVariantEvidence | null,
  to: ApiSmallVariantEvidence | null,
): string | null => {
  const parts: string[] = [];
  if (changed.includes('transcript_id')) {
    parts.push(`primary transcript ${asText(from?.transcript_id) ?? 'n/a'} → ${asText(to?.transcript_id) ?? 'n/a'}`);
  }
  // A missense Z read from another source names each side's source, also when its value stayed.
  const sourceMoved = changed.includes(MISSENSE_Z_SOURCE_KEY);
  const namesSource = (field: EvidenceField) => sourceMoved && GENE_CONSTRAINT_FIELDS.includes(field);
  const written = (field: EvidenceField, value: string | null, evidence: ApiSmallVariantEvidence | null) => {
    const source = namesSource(field) ? missenseZSourceLabel(evidence?.[MISSENSE_Z_SOURCE_KEY]) : null;
    return `${value ?? 'n/a'}${source ? ` (${source})` : ''}`;
  };
  [...CONSEQUENCE_FIELDS, ...FREQUENCY_FIELDS, ...IN_SILICO_FIELDS, ...GENE_CONSTRAINT_FIELDS]
    .filter((field) => changed.includes(field.key) || namesSource(field))
    .forEach((field) => {
      let before = formatEvidenceValue(field, from?.[field.key]);
      let after = formatEvidenceValue(field, to?.[field.key]);
      // Two values that differ past the digits the report writes are written in full.
      if (before !== null && before === after && changed.includes(field.key)) {
        before = String(from?.[field.key]);
        after = String(to?.[field.key]);
      }
      parts.push(`${field.label} ${written(field, before, from)} → ${written(field, after, to)}`);
    });
  return parts.length ? parts.join('; ') : null;
};

/**
 * What moved in a small-variant classification's evidence: its ClinVar in CoGA's release, then
 * its values. The live drift check and the signed record list an entry the same way.
 */
export const describeSmallVariantDrift = (
  item: Pick<SnapshotClassificationDrift, 'clinvar_coga_from' | 'clinvar_coga_to' | 'changed' | 'evidence_from' | 'evidence_to'>,
): string | null => {
  const parts = [
    describeClinvarCogaChange(item.clinvar_coga_from, item.clinvar_coga_to),
    describeSmallVariantEvidenceChange(item.changed, item.evidence_from, item.evidence_to),
  ].filter((part): part is string => part !== null);
  return parts.length ? parts.join('; ') : null;
};

/**
 * A drift list split into the entries the sign-out counts and the `noted` ones: only the review
 * status or the stars of CoGA's same ClinVar classification moved (the owner's decision B5), shown
 * apart from the drift.
 */
export const splitNotedDrift = <T extends { status: string }>(items: T[]): { counted: T[]; noted: T[] } => ({
  counted: items.filter((item) => item.status !== 'noted'),
  noted: items.filter((item) => item.status === 'noted'),
});

/** Why a classification counted as drift, or was noted, when the version was signed. */
export const describeSignedDrift = (item: SnapshotClassificationDrift): string => {
  if (item.status === 'variant_missing') return 'no longer present in the data';
  if (item.status === 'no_snapshot') return 'no frozen evidence (not saved through ACMG classify)';
  if (item.status === 'unknown') return 'its evidence could not be compared';
  return describeSmallVariantDrift(item) ?? 'annotation set changed';
};

/**
 * The inputs an SV/CNV classification's evidence names, as the live drift check
 * (`ApiStructuralEvidence`) and the signed record (`SnapshotStructuralEvidence`) both hold them.
 */
export type StructuralEvidenceFields = Pick<
  ApiStructuralEvidence,
  | 'source'
  | 'sv_type'
  | 'chrom'
  | 'start'
  | 'end'
  | 'gene_symbols'
  | 'gene_count'
  | 'gene_count_tier'
  | 'dosage'
  | 'inheritance'
  | 'parents'
>;

const genesOf = (evidence: StructuralEvidenceFields | null): string =>
  evidence?.gene_symbols?.length ? evidence.gene_symbols.join(', ') : 'none';

// Null where CoGA could not read the genes.
const geneCountOf = (evidence: StructuralEvidenceFields | null): string =>
  typeof evidence?.gene_count === 'number' ? `${evidence.gene_count} (${evidence.gene_count_tier})` : 'not known';

// What ClinGen's dosage curation said, per compared fact (backend cnv_dosage.compared_dosage), in the
// words of the dialog; 'n/a' for an SV that changes no copy.
const DOSAGE_CHANGES: [group: string, label: string, facts: (dosage: CnvDosageOut) => string[] | null][] = [
  ['copy_change', 'copy change', ({ change }) => [change]],
  ['dosage_regions', 'known regions', ({ regions, change }) => regions && regions.map((region) => cnvRegionFact(region, change))],
  [
    'dosage_genes',
    'genes ClinGen scores 3',
    ({ genes }) => genes && genes.flatMap((gene) => gene.established.map((curation) => cnvGeneFact(gene, curation))),
  ],
  ['constrained_genes', 'constrained genes', ({ constrained_genes: genes }) => genes.map(({ gene, pli }) => `${gene} (pLI ${pli.toFixed(3)})`)],
  ['benign_regions', 'regions of unlikely dosage sensitivity', ({ benign, change }) => (benign ? [cnvBenignFact(benign, change)] : [])],
];

const dosageFactsOf = (
  evidence: StructuralEvidenceFields | null,
  facts: (dosage: CnvDosageOut) => string[] | null,
): string => {
  if (!evidence?.dosage) return 'n/a';
  const said = facts(evidence.dosage);
  if (!said) return 'not read';
  return said.length ? said.join(', ') : 'none';
};

const locusOf = (evidence: StructuralEvidenceFields | null): string =>
  evidence && typeof evidence.start === 'number' && typeof evidence.end === 'number'
    ? formatLocus({ chr: String(evidence.chrom ?? ''), start: evidence.start, end: evidence.end })
    : 'n/a';

/**
 * What moved in an SV/CNV classification's evidence, in the words of its inputs ("genes A, B →
 * A; inheritance de_novo → n/a"); null when none of the named inputs moved. The live report and the
 * signed version both describe drift this way.
 */
export const describeStructuralEvidenceChange = (
  changed: string[],
  from: StructuralEvidenceFields | null,
  to: StructuralEvidenceFields | null,
): string | null => {
  const parts: string[] = [];
  if (changed.includes('gene_symbols')) parts.push(`genes ${genesOf(from)} → ${genesOf(to)}`);
  DOSAGE_CHANGES.filter(([group]) => changed.includes(group)).forEach(([, label, facts]) => {
    parts.push(`${label}: ${dosageFactsOf(from, facts)} → ${dosageFactsOf(to, facts)}`);
  });
  if (changed.includes('gene_count_tier')) {
    parts.push(`protein-coding genes with an exon hit ${geneCountOf(from)} → ${geneCountOf(to)}`);
  }
  if (changed.includes('inheritance')) {
    parts.push(`inheritance ${from?.inheritance || 'n/a'} → ${to?.inheritance || 'n/a'}`);
  }
  if (changed.includes('parents')) {
    parts.push(`parents: ${(from && svParentsText(from)) ?? 'n/a'} → ${(to && svParentsText(to)) ?? 'n/a'}`);
  }
  if (changed.includes('sv_type')) parts.push(`type ${from?.sv_type || 'n/a'} → ${to?.sv_type || 'n/a'}`);
  if (changed.includes('locus')) parts.push(`locus ${locusOf(from)} → ${locusOf(to)}`);
  if (changed.includes('source')) parts.push(`caller ${from?.source || 'n/a'} → ${to?.source || 'n/a'}`);
  return parts.length ? parts.join('; ') : null;
};

/**
 * What is gone when an SV/CNV classification's variant is missing: the call of the caller its
 * evidence was frozen from ("its needlr call is no longer present"), which another caller may
 * still call under the same id. Unnamed when the frozen evidence names no caller.
 */
export const describeMissingStructuralCall = (evidence: StructuralEvidenceFields | null): string =>
  evidence?.source ? `its ${evidence.source} call is no longer present` : 'no longer present';

/** Why an SV/CNV classification counted as drift when the version was signed. */
export const describeSignedStructuralDrift = (item: SnapshotStructuralClassificationDrift): string => {
  if (item.status === 'variant_missing') return `${describeMissingStructuralCall(item.evidence_from)} in the data`;
  if (item.status === 'no_snapshot') {
    return 'no frozen evidence (no CNV scoring saved)';
  }
  if (item.status === 'unknown') return 'its evidence could not be compared';
  return (
    describeStructuralEvidenceChange(item.changed, item.evidence_from, item.evidence_to) ??
    (item.changed.includes('annotations') ? 'annotation changed' : 'evidence changed')
  );
};
