import React from 'react';
import type { GeneInfoSourceStatusOut, GeneProfileOut } from '../../lib/apiSchema.generated';

// A source's answer for the gene. `not_consulted` means the source was never queried for this
// gene, not a statement about whether it has anything; `release` is the issue of the source that
// answered (dbNSFP's version, HGNC's newest modification date, ClinGen's file date). The backend
// serves `release_detail` as an open object; these are the fields the sources write in it.
export type GeneSourceStatus = GeneInfoSourceStatusOut & {
  release_detail: { label?: string | null; checksum?: string | null; size_bytes?: number | null };
};

// Readable names for the raw source keys, so the provenance strip reads as data sources
// rather than as column names.
export const SOURCE_LABELS: Record<string, string> = {
  dbnsfp_gene: 'dbNSFP',
  hgnc_complete_set: 'HGNC',
  clingen_gene_validity: 'ClinGen validity',
  clingen_dosage: 'ClinGen dosage',
  gencc: 'GenCC',
  clinvar_gene_condition: 'ClinVar',
  ncbi: 'NCBI Gene',
  acmg_sf: 'ACMG SF',
};

interface GeneClingenCurationCounts {
  gene_disease_validity?: number | null;
  dosage_sensitivity?: number | null;
}

interface GeneClingenFacts {
  hgnc_name?: string | null;
  previous_symbols?: string[];
  alias_symbols?: string[];
  gencc_classifications?: Record<string, number>;
  pli?: number | null;
  loeuf?: number | null;
  function?: string | null;
}

// The gene's entry on the ACMG secondary-findings list (data/ref-data/acmg-sf), as the gene
// reference sync stores it for a listed gene: the list's version, and the gene's row of the
// list's Table 1 with the footnotes that name the gene.
export interface GeneAcmgSecondaryFinding {
  version?: string | null;
  gene?: string | null;
  phenotype?: string | null;
  category?: string | null;
  inheritance?: string | null;
  variants_to_report?: string | null;
  notes?: Array<{ footnote?: string | null; text?: string | null }>;
  source_url?: string | null;
}

export interface GeneConstraintMetrics {
  missense_z?: number | null;
  shet?: number | null;
  phaplo?: number | null;
  ptriplo?: number | null;
  /** dbNSFP's P(HI): a probability, high for a haploinsufficient gene. */
  p_hi?: number | null;
  hipred_score?: number | null;
  ghis?: number | null;
  p_rec?: number | null;
  rvis_evs?: number | null;
  rvis_percentile_evs?: number | null;
  lof_fdr_exac?: number | null;
  rvis_exac?: number | null;
  rvis_percentile_exac?: number | null;
  exac_pli?: number | null;
  exac_prec?: number | null;
  exac_pnull?: number | null;
  gnomad_pli?: number | null;
  gnomad_prec?: number | null;
  gnomad_pnull?: number | null;
  gnomad_lof_oe?: number | null;
  gnomad_mis_oe?: number | null;
  gnomad_loeuf?: number | null;
  gnomad_moeuf?: number | null;
  exac_del_score?: number | null;
  exac_dup_score?: number | null;
  exac_cnv_score?: number | null;
  gdi?: number | null;
  gdi_phred?: number | null;
  loftool_score?: number | null;
  gene_indispensability_score?: number | null;
}

interface GeneOmimDiseaseEntry {
  label?: string | null;
  disease?: string | null;
  name?: string | null;
  omim_id?: string | number | null;
  href?: string | null;
}

interface GeneDbnsfpAssociationEntry {
  label?: string | null;
  disease?: string | null;
  title?: string | null;
  source?: string | null;
  significance?: string | null;
  details?: string | null;
}

export interface GeneHpoTerm {
  hpo_id?: string | null;
  label?: string | null;
}

interface GeneOntology {
  biological_process?: string[];
  cellular_component?: string[];
  molecular_function?: string[];
}

interface GeneDbnsfpPathways {
  uniprot?: string[];
  biocarta_short?: string[];
  biocarta_full?: string[];
  consensus_path_db?: string[];
  kegg_ids?: string[];
  kegg?: string[];
}

export interface GeneOrphanetAssertion {
  orphanet_id?: string | null;
  disease_title?: string | null;
  association_type?: string | null;
}

export interface GeneGenccAssertion {
  gencc_id?: string | null;
  disease_title?: string | null;
  classification_title?: string | null;
  moi_title?: string | null;
  pmids?: string[];
}

// Two sources write these. dbNSFP's copy of ClinGen's haploinsufficiency curation has a
// score, its description, a disease and PMIDs; ClinGen's own dosage file has both curations
// in words, the report page and the curation's date.
export interface GeneClingenDosageAssertion {
  haploinsufficiency?: string | null;
  description?: string | null;
  disease?: string | null;
  pmids?: string[];
  hgnc_id?: string | null;
  triplosensitivity?: string | null;
  online_report?: string | null;
  date?: string | null;
}

interface GeneModelOrganism {
  symbol?: string | null;
  phenotypes?: string[];
  structures?: string[];
  phenotype_quality?: string[];
  phenotype_tags?: string[];
}

interface GeneDbnsfpModelOrganisms {
  mouse?: GeneModelOrganism;
  zebrafish?: GeneModelOrganism;
}

interface GeneDbnsfpExpression {
  tissue_specificity?: string | null;
  hpa_consensus_tpm?: Record<string, number>;
  hpa_highly_expressed?: string[];
}

// The profile's `extra` is served as an open object (GeneProfileOut.extra): these name what the
// gene reference sync writes into it.
interface GeneProfileExtra {
  hgnc_name?: string | null;
  hgnc_gene_group?: string[];
  ensembl_description?: string | null;
  ncbi_other_designations?: string[];
  clingen_curation_counts?: GeneClingenCurationCounts;
  clingen_gene_facts?: GeneClingenFacts;
  acmg_secondary_finding?: GeneAcmgSecondaryFinding;
  // HGNC's identifiers live in their own block, mirroring the complete set.
  hgnc_identifiers?: {
    vega_id?: string | null;
    ucsc_id?: string | null;
    mgd_id?: string | null;
    ccds_id?: string[];
    uniprot_ids?: string[];
    mane_select?: string[];
  };
  refseq_accessions?: string[];
  omim_diseases?: Array<string | GeneOmimDiseaseEntry>;
  dbnsfp_disease_associations?: Array<string | GeneDbnsfpAssociationEntry>;
  hpo_terms?: GeneHpoTerm[];
  dbnsfp_orphanet_assertions?: GeneOrphanetAssertion[];
  dbnsfp_trait_associations?: string[];
  gencc_assertions?: GeneGenccAssertion[];
  clingen_dosage_assertions?: GeneClingenDosageAssertion[];
  gene_ontology?: GeneOntology;
  dbnsfp_pathways?: GeneDbnsfpPathways;
  dbnsfp_tissue_expression?: GeneDbnsfpExpression;
  dbnsfp_model_organisms?: GeneDbnsfpModelOrganisms;
  constraint_metrics?: GeneConstraintMetrics;
}

export type GeneProfile = GeneProfileOut & {
  source_status: Record<string, GeneSourceStatus>;
  extra: GeneProfileExtra;
};

export interface DetailRow {
  label: string;
  value: React.ReactNode;
}

export interface NamedLink {
  label: string;
  href: string;
}

export interface ParsedOmimDisease {
  label: string;
  href?: string;
}

export interface ParsedDbnsfpAssociation {
  label: string;
  meta?: string | null;
}

export interface NamedStringGroup {
  label: string;
  items: string[];
}

type TranscriptBadgeTone = 'success' | 'warning' | 'accent' | 'strong' | 'neutral';

export interface TranscriptBadge {
  label: string;
  tone: TranscriptBadgeTone;
}

export interface TranscriptAnnotationContext {
  // HGNC-curated RefSeq accessions (the representative / RefSeq Select set).
  refseqSelect?: string[];
}
