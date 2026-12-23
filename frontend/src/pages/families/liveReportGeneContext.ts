import type { GeneProfileOut, HpoAnnotationOut } from '../../lib/apiSchema.generated';
import type { ApiClassificationDriftItem, ApiStructuralClassificationDriftItem } from '../../lib/apiTypes';
import {
  describeMissingStructuralCall,
  describeSmallVariantDrift,
  describeStructuralEvidenceChange,
} from './signedDriftWording';
import type { SmallVariant } from './smallVariantTypes';
import type { StructuralVariant } from './structuralVariantSearch';

export interface GeneHpoTerm {
  hpo_id?: string | null;
  label?: string | null;
}

export interface GeneGenccAssertion {
  disease_title?: string | null;
  moi_title?: string | null;
}

// GET /genes/profile: its `extra`, which the backend serves as an open object, holds what the
// gene reference sync wrote.
export type GeneProfileResponse = GeneProfileOut & {
  extra: {
    hpo_terms?: GeneHpoTerm[];
    gencc_assertions?: GeneGenccAssertion[];
    omim_diseases?: Array<string | { disease?: string | null; title?: string | null }>;
  };
};

export type FamilyHpoAnnotation = Pick<HpoAnnotationOut, 'sample_id' | 'hpo_id' | 'label' | 'status'>;

/** What the live report reads of each gene and of the family's phenotype, for its variant cards. */
export interface ReportGeneContext {
  geneProfiles: Map<string, GeneProfileResponse>;
  /** The genes whose profile could not be loaded: said as such, not as "no curated description". */
  failedGeneProfiles: Set<string>;
  /** The labels of the family's present HPO terms, by their id. */
  presentHpoTerms: Map<string, string>;
  hpoFailed: boolean;
}

export const STRUCTURAL_TYPE_HEADINGS: Record<string, string> = {
  DEL: 'Deletion',
  DUP: 'Duplication',
  INS: 'Insertion',
  INV: 'Inversion',
  BND: 'Breakend / translocation',
  TRA: 'Translocation',
  CNV: 'Copy-number variant',
};

export const structuralTypeHeading = (variant: StructuralVariant): string =>
  STRUCTURAL_TYPE_HEADINGS[(variant.type || '').trim().toUpperCase()] ||
  (variant.type ? `${variant.type} structural variant` : 'Structural variant');

export const uniqueGeneSymbols = (variants: SmallVariant[]): string[] =>
  Array.from(
    new Set(
      variants
        .map((variant) => variant.gene?.trim())
        .filter((gene): gene is string => Boolean(gene)),
    ),
  );

export const omimDiseaseTitles = (profile?: GeneProfileResponse): string[] => {
  const entries = profile?.extra?.omim_diseases ?? [];
  return entries
    .map((entry) => (typeof entry === 'string' ? entry : entry.disease || entry.title || ''))
    .map((value) => value.trim())
    .filter(Boolean);
};

export const genccDiseases = (profile?: GeneProfileResponse): string[] =>
  Array.from(
    new Set(
      (profile?.extra?.gencc_assertions ?? [])
        .map((entry) => entry.disease_title?.trim())
        .filter((value): value is string => Boolean(value)),
    ),
  );

export const modesOfInheritance = (profile?: GeneProfileResponse): string[] =>
  Array.from(
    new Set(
      (profile?.extra?.gencc_assertions ?? [])
        .map((entry) => entry.moi_title?.trim())
        .filter((value): value is string => Boolean(value)),
    ),
  );

// What moved in the evidence of a small variant's classification: its ClinVar in CoGA's release,
// its frozen consequence, frequencies, in-silico scores and gene missense Z, else its
// annotation set.
export const describeClassificationDrift = (item: ApiClassificationDriftItem): string => {
  // Worded as the signed version words it.
  if (item.status === 'variant_missing') return 'no longer present in the data';
  return describeSmallVariantDrift(item) ?? 'annotation set changed';
};

// What moved in the evidence of an SV/CNV classification, in the words of its inputs. A missing
// one names the caller whose call is gone: another caller may still call the SV.
export const describeStructuralDrift = (item: ApiStructuralClassificationDriftItem): string => {
  if (item.status === 'variant_missing') return `${describeMissingStructuralCall(item.evidence_from)} in the data`;
  if (item.status === 'unknown') return 'its frozen evidence cannot be compared';
  return (
    describeStructuralEvidenceChange(item.changed, item.evidence_from, item.evidence_to) ??
    (item.changed.includes('annotations') ? 'annotation changed' : 'evidence changed')
  );
};
