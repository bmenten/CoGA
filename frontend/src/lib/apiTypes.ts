// The API types the frontend names: aliases of the generated ones (apiSchema.generated.ts), each
// extended only where the client reads more narrowly than the backend serves (a string read as the
// union of the values it writes, a review's ACMG blocks read as a review always carries them) or
// the response is shaped by a query (WithoutNulls). Edit a field in the backend's model, not here.
import type * as Schema from './apiSchema.generated';
import type {
  FamilyOut,
  IdeogramBandOut,
  RepeatExpansionRowOut,
  SampleIntegrityPaternityCheckOut,
  TrackAvailabilityOut,
} from './apiSchema.generated';

/**
 * A response the backend serialises without its null fields (`exclude_none`): each field that
 * can be null is left out instead, at every depth. The SV list answers so in track mode
 * (`track_mode=true`), to keep the genome tracks' payload small.
 */
export type WithoutNulls<T> = T extends (infer Item)[]
  ? WithoutNulls<Item>[]
  : T extends object
    ? {
        [K in keyof T as null extends T[K] ? never : K]: WithoutNulls<T[K]>;
      } & {
        [K in keyof T as null extends T[K] ? K : never]?: WithoutNulls<
          Exclude<T[K], null>
        >;
      }
    : T;

export type ApiFamilyMember = Schema.FamilyMemberOut;

export type ApiSampleSequencingQcMetric = Schema.SampleSequencingQcMetricOut;

export type ApiSampleSequencingQcEvaluation =
  Schema.SampleSequencingQcEvaluationOut;

export type ApiQcThreshold = Schema.QcThresholdOut;

export type ApiQcThresholdProfile = Schema.QcThresholdProfileOut;

export type ApiQcThresholdChange = Schema.QcThresholdChangeOut;

export type ApiQcThresholdCatalogue = Schema.QcThresholdCatalogueOut;

export type ApiFamilyMemberImpact = Schema.FamilyMemberImpactOut;

export type ApiFamilyMemberDetail = Schema.FamilyMemberDetailOut;

export type ApiFamilyRelationship = Schema.FamilyRelationshipOut;

export type ApiFamilyStructureVersion = Schema.FamilyStructureVersionOut;

export type ApiFamilyRegionOfInterest = Schema.FamilyRegionOfInterestOut;

export type ApiUserRef = Schema.UserRefOut;

export type ApiFamilyStatusRef = Schema.FamilyStatusRef;

// A family as the family endpoints serve it (FamilyOut).
export type ApiFamilyRecord = FamilyOut;

export type ApiHpoTerm = Schema.HpoTermOut;

export type ApiHpoAnnotation = Schema.HpoAnnotationOut;

export type ApiSmallVariantReviewSummary = Schema.SmallVariantReviewSummaryOut;

export type ApiNiptFetalFraction = Schema.NiptFetalFractionOut;

export type ApiNiptSummary = Schema.NiptSummaryOut;

export type ApiNiptCoverageRegion = Schema.NiptCoverageRegionOut;

// The reasons the backend writes; it serves `NiptCoverageLowRegionOut.reason` as a string.
export type NiptLowCoverageReason =
  'no_coverage' | 'low_depth' | 'partial_coverage';

export type ApiNiptCoverageLowRegion = Omit<
  Schema.NiptCoverageLowRegionOut,
  'reason'
> & {
  reason: NiptLowCoverageReason;
};

export type ApiNiptCoverageSummary = Omit<
  Schema.NiptCoverageSummaryOut,
  'low_coverage_regions'
> & {
  low_coverage_regions: ApiNiptCoverageLowRegion[];
};

// The vocabulary the QC verdicts share. The sequencing-QC verdict is served as this union
// (SampleSequencingQcMetricOut.verdict); the sample-integrity statuses as strings of it.
export type QcStatus = 'pass' | 'warn' | 'fail' | 'skip';

export type ApiSampleIntegritySexCheck = Omit<
  Schema.SampleIntegritySexCheckOut,
  'status'
> & {
  status: QcStatus;
};

export type ApiSampleIntegrityRelatednessCheck = Omit<
  Schema.SampleIntegrityRelatednessCheckOut,
  'status'
> & {
  status: QcStatus;
};

export type ApiSampleIntegrityMendelianCheck = Omit<
  Schema.SampleIntegrityMendelianCheckOut,
  'status'
> & {
  status: QcStatus;
};

// The NIPT paternity check as served (its generated type), its status read as a QC verdict.
export type ApiSampleIntegrityPaternityCheck = Omit<
  SampleIntegrityPaternityCheckOut,
  'status'
> & {
  status: QcStatus;
};

export type ApiSampleIntegrityFetalSexCheck = Omit<
  Schema.SampleIntegrityFetalSexCheckOut,
  'status'
> & {
  status: QcStatus;
};

export type ApiSampleIntegrityCategoryQc = Omit<
  Schema.SampleIntegrityCategoryQcOut,
  'status'
> & {
  status: QcStatus;
};

// The applications the backend names; it serves `SampleIntegrityQcOut.application` as a string.
export type SampleQcApplication =
  'wgs' | 'pgt' | 'nipt' | 'couple' | 'single' | 'unknown';

export type ApiAnnotationModule = Schema.AnnotationModuleOut;

export type ApiAnalysisAnnotationManifest =
  Schema.AnalysisAnnotationManifestOut;

export type ApiAnnotationManifest = Schema.AnnotationManifestOut;

// The primary transcript, its consequence, the population frequencies and in-silico scores, and
// (for a missense variant) the gene's missense Z and its source a small-variant classification
// rested on, as frozen and as they are now, by field (backend
// services/small_variant_review_acmg.py::small_variant_evidence).
export type ApiSmallVariantEvidence = Record<string, unknown>;

export type ApiClassificationDriftItem = Schema.ClassificationDriftItem;

// The evidence a structural-variant / CNV classification rested on, as frozen and as it
// is now (backend services/structural_variant_evidence.py). The backend serves it as an open
// object; this names the fields it writes.
export interface ApiStructuralEvidence {
  source?: string | null;
  sv_type?: string | null;
  chrom?: string | null;
  start?: number | null;
  end?: number | null;
  gene_symbols?: string[] | null;
  gene_count?: number | null;
  pli?: number | null;
  inheritance?: string | null;
  [field: string]: unknown;
}

export type ApiStructuralClassificationDriftItem =
  Schema.StructuralClassificationDriftItem;

export type ApiStructuralClassificationDrift =
  Schema.StructuralClassificationDriftOut;

export type ApiClassificationDrift = Schema.ClassificationDriftOut;

export type ApiClinicalAuditEvent = Schema.ClinicalAuditEventOut;

export type ApiClinicalAudit = Schema.ClinicalAuditOut;

export type ApiSampleIntegrityQc = Omit<
  Schema.SampleIntegrityQcOut,
  | 'overall_status'
  | 'application'
  | 'sex_checks'
  | 'relatedness_checks'
  | 'mendelian_checks'
  | 'paternity_check'
  | 'fetal_sex_check'
  | 'category_qc_check'
> & {
  overall_status: QcStatus;
  application: SampleQcApplication;
  sex_checks: ApiSampleIntegritySexCheck[];
  relatedness_checks: ApiSampleIntegrityRelatednessCheck[];
  mendelian_checks: ApiSampleIntegrityMendelianCheck[];
  paternity_check: ApiSampleIntegrityPaternityCheck | null;
  fetal_sex_check: ApiSampleIntegrityFetalSexCheck | null;
  category_qc_check: ApiSampleIntegrityCategoryQc | null;
};

export type ApiClinicalCnv = Schema.ClinicalCnvOut;

export type ApiChromosomeBand = IdeogramBandOut;

export type ApiChromosome = Schema.ChromosomeOut;

/** What a coverage track holds, as the track availability serves it. */
export type CoverageContent = TrackAvailabilityOut['coverage_contents'][string];

/**
 * A repeat allele's, call's or locus's status. `not_assessed` is a call at a locus without
 * thresholds (no catalogue row names its TRID, or the row states none) whose count is
 * outside any benign range the row states; `unknown` a no-call.
 */
export type ApiRepeatStatus = RepeatExpansionRowOut['status'];

/** Why a call or a locus reads `review`: a count the catalogue cannot classify, or a man's two
 *  different chrX alleles. */
export type ApiRepeatReviewReason = NonNullable<
  RepeatExpansionRowOut['review_reason']
>;

export type ApiRepeatExpansionMotifCount = Schema.RepeatExpansionMotifCountOut;

export type ApiRepeatExpansionAllele = Schema.RepeatExpansionAlleleOut;

export type ApiRepeatExpansionSampleCall = Schema.RepeatExpansionSampleCallOut;

export type ApiRepeatExpansionRow = Schema.RepeatExpansionRowOut;

export type ApiFamilyRepeatExpansionTable =
  Schema.FamilyRepeatExpansionTableOut;

export type ApiParaphaseMetric = Schema.ParaphaseMetricOut;

export type ApiParaphaseHaplotypeGroup = Schema.ParaphaseHaplotypeGroupOut;

export type ApiParaphaseDisorder = Schema.ParaphaseDisorderOut;

export type ApiParaphaseClinical = Schema.ParaphaseClinicalOut;

export type ApiParaphaseGuideTerm = Schema.ParaphaseGuideTermOut;

export type ApiParaphaseGuideSection = Schema.ParaphaseGuideSectionOut;

export type ApiParaphaseRegionInfo = Schema.ParaphaseRegionInfoOut;

export type ApiParaphaseExtraField = Schema.ParaphaseExtraFieldOut;

export type ApiParaphaseSampleResult = Schema.ParaphaseSampleResultOut;

export type ApiParaphaseGeneResult = Schema.ParaphaseGeneResultOut;

export type ApiFamilyParaphaseTable = Schema.FamilyParaphaseTableOut;

export type ApiMitoDNACoverage = Schema.MitoDNACoverageOut;

export type ApiMitoDNAQc = Schema.MitoDNAQcOut;

export type ApiMitoDNASample = Schema.MitoDNASampleOut;

export type ApiMitoDNAVariantSampleCall = Schema.MitoDNAVariantSampleCallOut;

export type ApiMitoDNAVariantAnnotation = Schema.MitoDNAVariantAnnotationOut;

// An mtDNA variant reuses the small-variant review store (shared ACMG, tags and notes), its ACMG
// blocks read as a review's are (SmallVariantReview). The type-only import is erased at compile time.
export type ApiMitoDNAVariant = Omit<Schema.MitoDNAVariantOut, 'review'> & {
  review:
    import('../pages/families/smallVariantSearch').SmallVariantReview | null;
};

export type ApiMitoDNAStructuralVariantCall =
  Schema.MitoDNAStructuralVariantCallOut;

export type ApiMitoDNAStructuralVariant = Schema.MitoDNAStructuralVariantOut;

export type ApiFamilyMitoDNAAnalysis = Omit<
  Schema.FamilyMitoDNAAnalysisOut,
  'variants'
> & {
  variants: ApiMitoDNAVariant[];
};

export type ApiRepeatExpansionTrackItem = Schema.RepeatExpansionTrackItemOut;

export type ApiRepeatExpansionTrackResponse =
  Schema.RepeatExpansionTrackResponse;

export type ApiGithubRelease = Schema.GithubReleaseOut;

export type ApiGithubReleaseCatalog = Schema.GithubReleaseCatalogOut;

export type GeneLocation = Schema.GeneLocation;

export type GenePanelRegionSpan = Schema.GenePanelRegionSpan;

export type GenePanelSummary = Schema.GenePanelSummaryOut;

export type GenePanel = Schema.GenePanelOut;

export type GenePanelVersionSummary = Schema.GenePanelVersionSummary;

export type GenePanelVersionList = Schema.GenePanelVersionListOut;
