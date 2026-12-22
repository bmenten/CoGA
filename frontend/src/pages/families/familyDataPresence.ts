import { useStructuralVariantAnalysis, useVariantAnalysis } from './useVariantAnalysis';
import { ANALYSIS_PARAM, holdsAnalysis } from '../../lib/familyAnalyses';
import { useQuery } from '@tanstack/react-query';
import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import type {
  FamilyGeneCoverageOut,
  FamilyMitoDNAAnalysisOut,
  FamilyParaphaseTableOut,
  FamilyRepeatExpansionTableOut,
  VariantPage,
} from '../../lib/apiSchema.generated';

/** The analysis type of a PGT, among a family's analysis types (`familyAnalysisTypes`). */
const PGT_ANALYSIS_TYPE = 'pgt';

/** Whether a family holds a PGT, whose small variants are the genotypes of its haplotypes. */
export const isPgt = (metadata: unknown): boolean => holdsAnalysis(metadata, PGT_ANALYSIS_TYPE);

/**
 * Which kinds of data a family has, for the links every family page shows: the analyses, and
 * the family's Sample QC and report.
 *
 * Presence-only reads: `count_only` returns a flag instead of the full small, structural,
 * repeat, Paraphase or mtDNA payloads; for small and structural variants this skips the
 * bounded row count and summary aggregation, which scan the whole family. The queries share
 * their keys across pages, so moving from one family page to another reads them once. The keys
 * sit under the family (`['family', id, 'has-data', …]`), apart from each page's own list: a review
 * saved on the small-variant page writes into its list's cached pages, which must hold no
 * presence answer (`{ total }`).
 *
 * A PGT's small variants are read differently (`isPgt`): they are the imputed genotypes its
 * haplotypes are read from, which the Sample QC reads and no page offers for review.
 *
 * A check that failed leaves it unknown whether the family has that data: its link is shown,
 * so its page can say for itself, rather than hidden as if there were none.
 */
export interface FamilyDataPresence {
  /** Every check has answered or failed, so "Checking…" never stays up for good. */
  loaded: boolean;
  /** The family's samples have genotypes (small-variant rows), which the Sample QC reads. */
  hasGenotypes: boolean;
  /** Small variants to review, on the small-variant page and in the variant summary: the
   *  genotypes, but for a PGT's. */
  hasSmallVariants: boolean;
  /** Structural-variant calls. */
  hasStructuralVariants: boolean;
  hasRepeatExpansions: boolean;
  hasParaphase: boolean;
  hasMitoDna: boolean;
  /** A member with a depth per gene, which is no variant data (`hasAnyVariantData`). */
  hasGeneCoverage: boolean;
  /**
   * The variant summary summarises the variants to review of every kind: offered when the
   * family has any, or when a check failed.
   */
  hasVariantSummary: boolean;
  /** Any of the family's data the checks look for: what the report is offered for. */
  hasAnyVariantData: boolean;
  /** The checks that failed, named for the failure notice. */
  failedChecks: string[];
  retryFailedChecks: () => void;
}

export const useFamilyDataPresence = ({
  familyId,
  metadata,
  projectId,
  ready,
}: {
  familyId: string | undefined;
  /** The family's `metadata`: the analyses it holds. */
  metadata: unknown;
  projectId: string | null | undefined;
  /** The family is loaded and, when it has projects, the project resolved. */
  ready: boolean;
}): FamilyDataPresence => {
  const presenceParams = (() => {
    const params = new URLSearchParams({ count_only: 'true' });
    if (projectId) params.set('project_id', projectId);
    return `?${params.toString()}`;
  })();
  const enabled = Boolean(familyId) && ready;
  // `&analysis=…` for a check that names the analysis it reads, or ''.
  const analysisSuffix = (analysis: string | null) =>
    analysis ? `&${ANALYSIS_PARAM}=${encodeURIComponent(analysis)}` : '';

  // Of a family with several analyses with structural variants of their own, the one the page
  // reads, as the SV page does.
  const structuralAnalysis = useStructuralVariantAnalysis(familyId);
  const structural = useQuery<Pick<VariantPage, 'total'>>({
    queryKey: ['family', familyId, 'has-data', 'structural-variants', projectId || null, structuralAnalysis],
    enabled,
    queryFn: async () =>
      (
        await api.get(
          apiPath`/families/${familyId}/structural-variants${raw(presenceParams)}${raw(analysisSuffix(structuralAnalysis))}`,
        )
      ).data as VariantPage,
  });
  // Of a family with several analyses with small variants, the one the page reads.
  const analysis = useVariantAnalysis(familyId);
  const small = useQuery<Pick<VariantPage, 'total'>>({
    queryKey: ['family', familyId, 'has-data', 'small-variants', projectId || null, analysis],
    enabled,
    queryFn: async () =>
      (
        await api.get(
          apiPath`/families/${familyId}/small-variants${raw(presenceParams)}${raw(analysisSuffix(analysis))}`,
        )
      ).data as VariantPage,
  });
  const repeats = useQuery<Pick<FamilyRepeatExpansionTableOut, 'loci_count'>>({
    queryKey: ['family', familyId, 'has-data', 'repeat-expansions', projectId || null],
    enabled,
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/repeat-expansions${raw(presenceParams)}`))
        .data as FamilyRepeatExpansionTableOut,
  });
  const paraphase = useQuery<Pick<FamilyParaphaseTableOut, 'genes_count'>>({
    queryKey: ['family', familyId, 'has-data', 'paraphase', projectId || null],
    enabled,
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/paraphase${raw(presenceParams)}`)).data as FamilyParaphaseTableOut,
  });
  const mito = useQuery<Pick<FamilyMitoDNAAnalysisOut, 'variant_count' | 'has_coverage'>>({
    queryKey: ['family', familyId, 'has-data', 'mitochondrial-dna', projectId || null],
    enabled,
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/mitochondrial-dna${raw(presenceParams)}`))
        .data as FamilyMitoDNAAnalysisOut,
  });
  const coverage = useQuery<Pick<FamilyGeneCoverageOut, 'samples'>>({
    queryKey: ['family', familyId, 'has-data', 'gene-coverage', projectId || null, analysis],
    enabled,
    queryFn: async () =>
      (
        await api.get(
          apiPath`/families/${familyId}/gene-coverage${raw(presenceParams)}${raw(analysisSuffix(analysis))}`,
        )
      ).data as FamilyGeneCoverageOut,
  });

  const pgt = isPgt(metadata);

  const hasStructuralVariants = (structural.data?.total ?? 0) > 0 || structural.isError;
  const hasGenotypes = (small.data?.total ?? 0) > 0 || small.isError;
  const hasSmallVariants = hasGenotypes && !pgt;
  const hasRepeatExpansions = (repeats.data?.loci_count ?? 0) > 0 || repeats.isError;
  const hasParaphase = (paraphase.data?.genes_count ?? 0) > 0 || paraphase.isError;
  // mtDNA data is present when there are chrM variants or any sample carries mtDNA coverage
  // (coverage-only families still have something to show).
  const hasMitoDna =
    (mito.data?.variant_count ?? 0) > 0 || (mito.data?.has_coverage ?? false) || mito.isError;
  const hasVariantSummary =
    hasStructuralVariants || hasSmallVariants || hasRepeatExpansions || hasParaphase || hasMitoDna;
  const checks = [
    { query: small, name: pgt ? 'genotypes' : 'small variants' },
    { query: structural, name: 'structural variants' },
    { query: repeats, name: 'repeat expansions' },
    { query: paraphase, name: 'Paraphase results' },
    { query: mito, name: 'mtDNA data' },
    { query: coverage, name: 'a depth per gene' },
  ];
  return {
    loaded: enabled && checks.every(({ query }) => query.data !== undefined || query.isError),
    hasGenotypes,
    hasSmallVariants,
    hasStructuralVariants,
    hasRepeatExpansions,
    hasParaphase,
    hasMitoDna,
    hasGeneCoverage: Boolean(coverage.data?.samples?.length) || coverage.isError,
    hasVariantSummary,
    hasAnyVariantData: hasVariantSummary || hasGenotypes,
    failedChecks: checks.filter(({ query }) => query.isError).map(({ name }) => name),
    retryFailedChecks: () => {
      checks.forEach(({ query }) => {
        if (query.isError) void query.refetch();
      });
    },
  };
};
