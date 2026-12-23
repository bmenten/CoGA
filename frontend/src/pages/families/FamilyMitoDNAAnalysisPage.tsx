import React, { useCallback, useMemo, useState } from 'react';
import { useLocation, useParams } from 'react-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '../../lib/api';
import { isReviewConflict, withReviewVersion } from '../../lib/reviewConcurrency';
import type { ApiFamilyMitoDNAAnalysis, ApiMitoDNAVariant } from '../../lib/apiTypes';
import FamilyCaseHeader from './FamilyCaseHeader';
import PageState from '../../components/PageState';
import FamilyLoadFailure from '../../components/FamilyLoadFailure';
import { analysisLabel, familyAnalysisTypes } from '../../lib/familyAnalyses';
import { formatResolvedReferenceLabel, useFamilyReference } from '../../lib/reference';
import { getErrorMessage } from '../../lib/errorMessage';
import AcmgClassificationModal from './AcmgClassificationModal';
import type { SmallVariantReview, SmallVariantReviewSavePayload } from './smallVariantTypes';
import {
  COLLABORATION_QUICK_TAGS,
  getTagDefinitionMap,
} from './smallVariantTags';
import {
  buildSmallVariantReviewPath,
  useFamilyReviewTags,
  hasReviewContent,
  quickTagTogglePayload,
} from './smallVariantReview';
import {
  cardReviewTagKeys,
  pendingNoteAuthorship,
  reviewClassChips,
  sortReviewTagKeys,
} from './smallVariantResultUtils';
import EarlierClassifications from './EarlierClassifications';
import ReviewAnnotations from './ReviewAnnotations';
import { useUnfoldedExcludedCards } from './ExcludedCardBar';
import SmallVariantReviewDialog from './SmallVariantReviewDialog';
import { apiPath } from '../../lib/apiPath';
import { FamilyReadOnlyContext, READ_ONLY_HINT } from '../../lib/familyAccess';
import GeneDiseaseHeading from '../../components/GeneDiseaseHeading';
import InfoIcon from '../../components/InfoIcon';
import { omimGeneHref, omimSearchHref } from '../../lib/omim';
import { geneInfoHref } from '../../lib/geneInfo';
import FindingCard, { FindingLinks } from './FindingCard';
import FamilyGenotypeGrid from './FamilyGenotypeGrid';
import { useFamilyRecord } from '../../lib/useFamilyRecord';
import { SampleSummaryRow } from './MitoSampleSummaryRow';
import { MitoStructuralVariantsSection } from './MitoStructuralVariantsSection';
import {
  GNOMAD_AF_OPTIONS,
  MITO_GENOTYPE_COLUMNS,
  buildMitoChromosomeHref,
  buildMitoIgvHref,
  buildMitoMitimpactHref,
  buildMitoVarsomeHref,
  formatMtFrequencies,
  formatPercent,
  getMitoIgvLocus,
  hasHeteroplasmicCall,
  hasHomoplasmicCall,
  isClinicalVariant,
  isSynonymousVariant,
  mitoGeneSymbol,
  mitoGenotypeRow,
  mtPopulationFrequencies,
  orderedByFamilyRole,
  significanceChipTone,
  significanceLabel,
  significanceRail,
  toSmallVariantForAcmg,
  transmissionLabel,
  variantMatchesSearch,
} from './mitoVariantFormat';

const FamilyMitoDNAAnalysisPage: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const location = useLocation();
  const projectIdParam = useMemo(
    () => new URLSearchParams(location.search).get('project_id') || undefined,
    [location.search],
  );
  const [searchText, setSearchText] = useState('');
  const [scope, setScope] = useState<'all' | 'clinical' | 'heteroplasmic' | 'homoplasmic' | 'maternal_review'>('all');
  const [maxGnomadAf, setMaxGnomadAf] = useState('');
  const [excludeSynonymous, setExcludeSynonymous] = useState(false);
  const [copiedMitomapVariant, setCopiedMitomapVariant] = useState<string | null>(null);
  const [acmgVariant, setAcmgVariant] = useState<ApiMitoDNAVariant | null>(null);
  // The variant whose tags and note are open in the review dialog.
  const [notesVariant, setNotesVariant] = useState<ApiMitoDNAVariant | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const {
    data: family,
    isLoading: familyLoading,
    isError: familyFailed,
    error: familyError,
    refetch: refetchFamily,
  } = useFamilyRecord(familyId);

  const {
    assemblyName,
    assemblyValidated,
    assemblyVersion,
    projectId: resolvedProjectId,
    isLoading: referenceLoading,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(family?.projects, projectIdParam);

  const {
    data: mtDNA,
    isLoading: mtDNALoading,
    isError: mtDNAFailed,
    error: mtDNAError,
    refetch: refetchMtDNA,
  } = useQuery<ApiFamilyMitoDNAAnalysis>({
    queryKey: ['family', familyId, 'mitochondrial-dna', resolvedProjectId],
    queryFn: async () => {
      const response = await api.get(apiPath`/families/${familyId}/mitochondrial-dna`, {
        params: resolvedProjectId ? { project_id: resolvedProjectId } : undefined,
      });
      return response.data as ApiFamilyMitoDNAAnalysis;
    },
    enabled: Boolean(familyId && (!family?.projects?.length || !referenceLoading)),
  });

  // The review tags the small-variant pages offer: an mtDNA variant's review is the same
  // small-variant review, so it takes the same tags (and the Report tag puts it on the report).
  const { data: tags = [] } = useFamilyReviewTags(
    familyId,
    resolvedProjectId || undefined,
    Boolean(familyId && (!family?.projects?.length || !referenceLoading)),
  );
  const tagMap = useMemo(() => getTagDefinitionMap(tags), [tags]);
  const excludedCards = useUnfoldedExcludedCards();

  const referenceLabel = formatResolvedReferenceLabel(
    { assemblyName, isError: referenceFailed },
    'Not linked',
  );
  const orderedSamples = useMemo(() => orderedByFamilyRole(mtDNA?.samples || []), [mtDNA?.samples]);
  const { mothers, fathers, maternalLine, children, nonMaternalLabel } = useMemo(() => {
    const maternal = orderedSamples.filter((sample) => Boolean(sample.maternal_line));
    const nonMaternal = orderedSamples.filter((sample) => !sample.maternal_line);
    const label = nonMaternal.every((sample) => sample.role === 'father')
      ? 'Father'
      : 'Outside maternal line';
    return {
      mothers: maternal.filter((sample) => sample.role === 'mother'),
      fathers: nonMaternal,
      maternalLine: maternal,
      children: maternal.filter((sample) => sample.role !== 'mother'),
      nonMaternalLabel: label,
    };
  }, [orderedSamples]);

  const gnomadAfThreshold = useMemo(() => {
    const parsed = Number.parseFloat(maxGnomadAf);
    return Number.isFinite(parsed) ? parsed : null;
  }, [maxGnomadAf]);

  const filteredVariants = useMemo(() => {
    const query = searchText.trim().toLowerCase();
    return (mtDNA?.variants || []).filter((variant) => {
      if (!variantMatchesSearch(variant, query)) return false;
      // Population frequency: drop variants whose annotated gnomAD AF, or homoplasmic mtDNA
      // frequency (gnomAD-MT, HelixMTdb), exceeds the cut-off. Variants without either are
      // kept — commonness is unknown.
      const populationAf = Math.max(
        variant.annotation.gnomad_af ?? -1,
        mtPopulationFrequencies(variant.annotation).homoplasmic?.af ?? -1,
      );
      if (gnomadAfThreshold != null && populationAf >= 0 && populationAf > gnomadAfThreshold) {
        return false;
      }
      if (excludeSynonymous && isSynonymousVariant(variant)) return false;
      if (scope === 'clinical') return isClinicalVariant(variant);
      if (scope === 'heteroplasmic') return hasHeteroplasmicCall(variant);
      if (scope === 'homoplasmic') return hasHomoplasmicCall(variant);
      if (scope === 'maternal_review') {
        return ['maternal_not_observed', 'father_only', 'family_private'].includes(
          variant.maternal_transmission,
        );
      }
      return true;
    });
  }, [mtDNA?.variants, scope, searchText, gnomadAfThreshold, excludeSynonymous]);

  const heteroplasmicCount = useMemo(
    () => (mtDNA?.variants || []).filter(hasHeteroplasmicCall).length,
    [mtDNA?.variants],
  );
  const homoplasmicCount = useMemo(
    () => (mtDNA?.variants || []).filter(hasHomoplasmicCall).length,
    [mtDNA?.variants],
  );
  const clinicalCount = useMemo(
    () => (mtDNA?.variants || []).filter(isClinicalVariant).length,
    [mtDNA?.variants],
  );
  const qcWarningCount = useMemo(
    () => (mtDNA?.samples || []).filter((sample) => sample.qc.status === 'warn' || sample.qc.status === 'fail').length,
    [mtDNA?.samples],
  );
  // Of a family that holds several analyses, the one whose import holds the mtDNA calls, named.
  const mtDNAAnalysis =
    familyAnalysisTypes(family?.metadata).length > 1 && mtDNA?.analysis_type
      ? (analysisLabel(mtDNA.analysis_type) ?? mtDNA.analysis_type)
      : null;
  // The family's members whose samples hold mtDNA calls: the people a review's ACMG and notes dialogs list.
  const mtDNAMembers = useMemo(() => {
    const sampleIds = new Set((mtDNA?.samples || []).map((sample) => sample.sample_id));
    return (family?.members || []).filter((member) => sampleIds.has(member.sample_id));
  }, [family?.members, mtDNA?.samples]);
  const openMitomapVariant = useCallback((variant: ApiMitoDNAVariant) => {
    const query = variant.annotation.mitomap_query || variant.label;
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard
        .writeText(query)
        .then(() => {
          setCopiedMitomapVariant(query);
          window.setTimeout(
            () => setCopiedMitomapVariant((current) => (current === query ? null : current)),
            2000,
          );
        })
        .catch(() => undefined);
    }
    window.open(variant.annotation.mitomap_url, '_blank', 'noopener,noreferrer');
  }, []);

  // The page's mtDNA analysis in the query cache, where a saved review is written in place.
  const mtDNAQueryKey = useMemo(
    () => ['family', familyId, 'mitochondrial-dna', resolvedProjectId],
    [familyId, resolvedProjectId],
  );
  const setCachedVariantReview = useCallback(
    (variantId: string, review: SmallVariantReview | null) => {
      queryClient.setQueryData<ApiFamilyMitoDNAAnalysis>(mtDNAQueryKey, (current) =>
        current
          ? {
              ...current,
              variants: current.variants.map((variant) =>
                variant.variant_id === variantId ? { ...variant, review } : variant,
              ),
            }
          : current,
      );
    },
    [queryClient, mtDNAQueryKey],
  );

  const reviewMutation = useMutation({
    mutationFn: async ({
      variantId,
      review,
      payload,
    }: {
      variantId: string;
      review?: SmallVariantReview | null;
      payload: SmallVariantReviewSavePayload;
    }) => {
      if (!familyId) {
        throw new Error('Family id is required');
      }
      // Saved to the analysis whose chrM calls the page read (of a family with several).
      const path = buildSmallVariantReviewPath(familyId, variantId, mtDNA?.analysis_type);
      const body = withReviewVersion(payload, review);
      const res = resolvedProjectId
        ? await api.put(path, body, { params: { project_id: resolvedProjectId } })
        : await api.put(path, body);
      return res.data as SmallVariantReview;
    },
    // A quick tag or a note shows on the card at once; the ACMG classification the review
    // holds stays, as the save keeps it. An ACMG save waits for the server, which computes it.
    onMutate: async ({ variantId, review, payload }) => {
      await queryClient.cancelQueries({ queryKey: mtDNAQueryKey });
      const previous = queryClient.getQueryData<ApiFamilyMitoDNAAnalysis>(mtDNAQueryKey);
      if (!('acmg' in payload)) {
        const optimistic: SmallVariantReview = {
          ...(review ?? { variant_id: variantId, tag_metadata: {}, updated_by: null, updated_at: null }),
          classification: payload.classification ?? null,
          tags: payload.tags,
          note: payload.note ?? null,
          ...pendingNoteAuthorship(review, payload.note ?? null),
        } as SmallVariantReview;
        setCachedVariantReview(variantId, hasReviewContent(optimistic) ? optimistic : null);
      }
      return { previous };
    },
    // The saved review, as the server answers it, replaces the card's: the analysis itself is
    // not computed again, as no filter of this page reads the reviews.
    onSuccess: (saved, { variantId }) => {
      setCachedVariantReview(variantId, hasReviewContent(saved) ? saved : null);
      // The family page's review counts are read again when it next opens.
      void queryClient.invalidateQueries({
        queryKey: ['family', familyId, 'small-variant-review-summary'],
        refetchType: 'none',
      });
    },
    onError: (_error, _variables, context) => {
      if (context?.previous) queryClient.setQueryData(mtDNAQueryKey, context.previous);
    },
  });

  // A save that failed: the message, and a reload when someone else saved the review meanwhile.
  const reportReviewFailure = useCallback(
    (error: unknown, fallback: string) => {
      setReviewError(getErrorMessage(error, fallback));
      if (isReviewConflict(error)) {
        void queryClient.invalidateQueries({
          queryKey: ['family', familyId, 'mitochondrial-dna', resolvedProjectId],
        });
      }
    },
    [queryClient, familyId, resolvedProjectId],
  );

  // Review, Exclude and Report: a quick tag on the review, as on the small-variant cards.
  const toggleReviewTag = useCallback(
    async (variant: ApiMitoDNAVariant, tagKey: string) => {
      setReviewError(null);
      try {
        await reviewMutation.mutateAsync({
          variantId: variant.variant_id,
          review: variant.review,
          payload: quickTagTogglePayload(variant.review, tagKey),
        });
      } catch (error) {
        reportReviewFailure(error, 'Unable to save the variant review.');
      }
    },
    [reviewMutation, reportReviewFailure],
  );

  const handleSaveNotes = useCallback(
    async (payload: SmallVariantReviewSavePayload) => {
      if (!notesVariant) return;
      setReviewError(null);
      try {
        await reviewMutation.mutateAsync({ variantId: notesVariant.variant_id, review: notesVariant.review, payload });
        setNotesVariant(null);
      } catch (error) {
        reportReviewFailure(error, 'Unable to save the variant review.');
        throw error;
      }
    },
    [notesVariant, reviewMutation, reportReviewFailure],
  );

  const openAcmgModal = useCallback((variant: ApiMitoDNAVariant) => {
    setReviewError(null);
    setAcmgVariant(variant);
  }, []);

  const handleSaveAcmg = useCallback(
    async (payload: SmallVariantReviewSavePayload) => {
      if (!acmgVariant) return;
      setReviewError(null);
      try {
        await reviewMutation.mutateAsync({
          variantId: acmgVariant.variant_id,
          review: acmgVariant.review,
          payload,
        });
        setAcmgVariant(null);
      } catch (error) {
        setReviewError(getErrorMessage(error, 'Unable to save the ACMG classification.'));
        // Someone else saved this review meanwhile: reload so the current one is shown.
        if (isReviewConflict(error)) {
          void queryClient.invalidateQueries({
            queryKey: ['family', familyId, 'mitochondrial-dna', resolvedProjectId],
          });
        }
        throw error;
      }
    },
    [acmgVariant, reviewMutation, queryClient, familyId, resolvedProjectId],
  );

  if (familyLoading || mtDNALoading || (family?.projects?.length && referenceLoading)) {
    return (
      <PageState
        loading
        kicker="mtDNA"
        title="Loading mtDNA analysis"
        message="Preparing mitochondrial variant calls, haplogroups, coverage and QC."
      />
    );
  }

  if (familyFailed || mtDNAFailed) {
    return (
      <FamilyLoadFailure
        kicker="mtDNA"
        what={familyFailed ? 'Family' : 'mtDNA analysis'}
        error={familyFailed ? familyError : mtDNAError}
        notFoundMessage="This mtDNA workspace could not resolve the requested family."
        onRetry={() => {
          if (familyFailed) void refetchFamily();
          if (mtDNAFailed) void refetchMtDNA();
        }}
      />
    );
  }

  if (!family || !mtDNA) {
    return (
      <PageState
        kicker="mtDNA"
        title="Family not found"
        message="This mtDNA workspace could not resolve the requested family."
      />
    );
  }

  return (
    <div className="page-shell family-mtdna-page space-y-6">
      <FamilyCaseHeader
        assemblyScope={{
          name: assemblyName,
          validated: assemblyValidated,
          unavailable: referenceFailed,
          onRetry: retryReference,
        }}
        kicker="mtDNA analysis"
        familyId={family.family_id}
        family={family}
        projectId={resolvedProjectId}
        assemblyLabel={referenceLabel}
        current="mitochondrial-dna"
        facts={
          <>
            <div className="family-workspace-stat">
              <span className="stat-label">MT variants</span>
              <strong className="family-workspace-stat-value">{mtDNA.variants.length}</strong>
            </div>
            <div className="family-workspace-stat">
              <span className="stat-label">Heteroplasmic</span>
              <strong className="family-workspace-stat-value">{heteroplasmicCount}</strong>
            </div>
            <div className="family-workspace-stat">
              <span className="stat-label">QC warnings</span>
              <strong className="family-workspace-stat-value">{qcWarningCount}</strong>
            </div>
          </>
        }
      />

      <section className="surface-card space-y-2">
        <div className="paraphase-section-head">
          <h2 className="section-title">Family mitochondrial summary</h2>
          <InfoIcon
            name="About this summary"
            text="Mothers and children are grouped together as the maternal line; fathers are shown apart from it."
          />
        </div>
        {mtDNAAnalysis ? (
          <p className="catalog-card-copy" data-testid="mtdna-analysis">
            The mtDNA calls are the {mtDNAAnalysis} analysis&apos;s: its import holds them, and its QC cut-offs judge
            the mtDNA QC.
          </p>
        ) : null}

        {/* One compact row per sample, the maternal line first and the father apart. */}
        <div className="data-table-shell data-table-shell--fit">
          <table className="analysis-table family-mtdna-summary-table">
            <thead>
              <tr>
                <th>Sample</th>
                <th>Role</th>
                <th>Haplogroup</th>
                <th className="family-mtdna-summary-num">Mean depth</th>
                <th className="family-mtdna-summary-num">Breadth</th>
                <th className="family-mtdna-summary-num">Contam.</th>
                <th>QC</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              <tr className="family-mtdna-summary-group">
                <th colSpan={8} scope="rowgroup">
                  Maternal line{' '}
                  <span className="table-subtle">
                    {mothers.length} mother{mothers.length === 1 ? '' : 's'} · {children.length} child sample
                    {children.length === 1 ? '' : 's'}
                  </span>
                </th>
              </tr>
              {maternalLine.map((sample) => (
                <SampleSummaryRow key={sample.sample_id} sample={sample} />
              ))}
              {maternalLine.length === 0 && (
                <tr>
                  <td colSpan={8} className="table-subtle">
                    No maternal-line samples are available.
                  </td>
                </tr>
              )}
              <tr className="family-mtdna-summary-group">
                <th colSpan={8} scope="rowgroup">
                  {nonMaternalLabel}
                </th>
              </tr>
              {fathers.map((sample) => (
                <SampleSummaryRow key={sample.sample_id} sample={sample} />
              ))}
              {fathers.length === 0 && (
                <tr>
                  <td colSpan={8} className="table-subtle">
                    No father sample is available.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {mtDNA.qc_notes.length > 0 && (
          <div className="family-mtdna-qc-banner">
            {mtDNA.qc_notes.map((note) => (
              <span key={note}>{note}</span>
            ))}
          </div>
        )}
      </section>

      <section className="surface-card space-y-4">
        <div className="page-header">
          <div className="space-y-1">
            <h2 className="section-title">Mitochondrial variants</h2>
            <p className="catalog-card-copy">
              Homoplasmy starts at {formatPercent(mtDNA.homoplasmy_threshold, 0)}; heteroplasmy is shown from {formatPercent(mtDNA.heteroplasmy_threshold, 0)}.
            </p>
          </div>
        </div>

        <div className="analysis-toolbar">
          <label className="analysis-filter-field family-mtdna-filter-field" htmlFor="mtdna-search">
            <span>Search</span>
            <input
              id="mtdna-search"
              type="search"
              value={searchText}
              onChange={(event) => setSearchText(event.target.value)}
              placeholder="Variant, gene or disorder"
            />
          </label>
          <div className="analysis-scope-toggle family-mtdna-scope-toggle" aria-label="mtDNA variant scope">
            <button
              type="button"
              className={scope === 'all' ? 'is-active' : ''}
              onClick={() => setScope('all')}
            >
              All
            </button>
            <button
              type="button"
              className={scope === 'clinical' ? 'is-active' : ''}
              onClick={() => setScope('clinical')}
            >
              Clinical
            </button>
            <button
              type="button"
              className={scope === 'heteroplasmic' ? 'is-active' : ''}
              onClick={() => setScope('heteroplasmic')}
            >
              Heteroplasmic
            </button>
            <button
              type="button"
              className={scope === 'homoplasmic' ? 'is-active' : ''}
              onClick={() => setScope('homoplasmic')}
            >
              Homoplasmic
            </button>
            <button
              type="button"
              className={scope === 'maternal_review' ? 'is-active' : ''}
              onClick={() => setScope('maternal_review')}
            >
              Maternal review
            </button>
          </div>
          <label className="analysis-filter-field family-mtdna-filter-field" htmlFor="mtdna-gnomad-af">
            <span>Population frequency</span>
            <select
              id="mtdna-gnomad-af"
              value={maxGnomadAf}
              onChange={(event) => setMaxGnomadAf(event.target.value)}
            >
              {GNOMAD_AF_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label className="family-mtdna-filter-toggle">
            <input
              type="checkbox"
              checked={excludeSynonymous}
              onChange={(event) => setExcludeSynonymous(event.target.checked)}
            />
            <span>Hide synonymous</span>
          </label>
          <div className="analysis-filter-count family-mtdna-filter-count">
            {filteredVariants.length} of {mtDNA.variants.length} variants · {clinicalCount} clinical · {homoplasmicCount} homoplasmic
          </div>
        </div>

        {/* A quick tag that could not be saved says so here; the dialogs show their own. */}
        {reviewError && !acmgVariant && !notesVariant ? (
          <p className="status-note status-note--error" role="alert">
            {reviewError}
          </p>
        ) : null}
        <div className="variant-card-list family-mtdna-variant-list">
          {filteredVariants.map((variant) => {
            const gene = variant.annotation.gene || variant.annotation.region;
            const mitomapQuery = variant.annotation.mitomap_query || variant.label;
            const mitimpactHref = buildMitoMitimpactHref(variant);
            const sortedReviewTags = sortReviewTagKeys(variant.review?.tags || [], tagMap);
            // The review's class once, by the one rule of the family page: its class
            // tag's chip, or a chip of its own; a class tag that is not the class shown is no chip.
            const reviewClass = reviewClassChips(
              variant.review?.classification,
              variant.review?.tags,
              cardReviewTagKeys(sortedReviewTags),
            );
            const visibleReviewTags = reviewClass.tagKeys;
            const quickTags = [
              { key: COLLABORATION_QUICK_TAGS.review, label: 'Review' },
              { key: COLLABORATION_QUICK_TAGS.excluded, label: 'Exclude' },
              { key: COLLABORATION_QUICK_TAGS.report, label: 'Report' },
            ];
            const isExcluded = sortedReviewTags.includes(COLLABORATION_QUICK_TAGS.excluded);
            return (
              <FindingCard
                key={variant.variant_id}
                aria-label={`${variant.label}${gene ? ` in ${gene}` : ''}`}
                rail={significanceRail(variant.annotation.clinical_significance)}
                className="family-mtdna-card"
                fold={{
                  folded: isExcluded && !excludedCards.isUnfolded(variant.variant_id),
                  toggle: () => excludedCards.toggle(variant.variant_id),
                  subject: variant.label,
                  exclusion: isExcluded
                    ? {
                        tagMetadata: variant.review?.tag_metadata,
                        onUndo: () => {
                          void toggleReviewTag(variant, COLLABORATION_QUICK_TAGS.excluded);
                        },
                        readOnly: Boolean(family.read_only),
                        pending: reviewMutation.isPending,
                      }
                    : null,
                }}
                subhead={
                  <>
                    <ReviewAnnotations
                      review={variant.review}
                      tagKeys={visibleReviewTags}
                      tagMap={tagMap}
                      leading={
                        reviewClass.chipLabel ? (
                          <span className={`variant-card-chip variant-card-chip--${reviewClass.tone}`}>
                            {reviewClass.chipLabel}
                          </span>
                        ) : null
                      }
                    />
                    <EarlierClassifications earlier={variant.earlier_classifications} />
                  </>
                }
                heading={
                  <GeneDiseaseHeading
                    gene={gene || 'mtDNA'}
                    geneHref={geneInfoHref(mitoGeneSymbol(variant), family.family_id, resolvedProjectId)}
                    diseases={variant.annotation.disorders.map((disorder) => ({
                      name: disorder,
                      omimUrl: omimSearchHref(disorder),
                    }))}
                  >
                    {(variant.annotation.gene_consequences ?? []).length > 1 ? (
                      // Two overlapping genes (MT-ATP8/MT-ATP6, MT-ND4L/MT-ND4): each one's
                      // consequence, as the annotation names one per gene.
                      (variant.annotation.gene_consequences ?? []).map((entry) => (
                        <span key={entry.gene} className="variant-card-chip variant-card-chip--impact">
                          {entry.gene}: {entry.consequence || 'no consequence annotated'}
                        </span>
                      ))
                    ) : variant.annotation.consequence ? (
                      <span className="variant-card-chip variant-card-chip--impact">
                        {variant.annotation.consequence}
                      </span>
                    ) : null}
                  </GeneDiseaseHeading>
                }
                tags={
                  <>
                    <span
                      className={`variant-card-chip variant-card-chip--${significanceChipTone(
                        variant.annotation.clinical_significance,
                      )} family-mtdna-significance`}
                    >
                      {significanceLabel(variant.annotation.clinical_significance)}
                    </span>
                    {variant.review?.acmg?.classification && (
                      <span className="variant-card-chip variant-card-chip--strong family-mtdna-acmg-chip">
                        ACMG: {variant.review.acmg.classification}
                      </span>
                    )}
                  </>
                }
                columns={[
                  {
                    key: 'variant',
                    title: 'Variant',
                    content: (
                      <dl className="variant-card-mini-dl">
                        <div>
                          <dt>Change</dt>
                          <dd className="family-mtdna-card-label">{variant.label}</dd>
                        </div>
                        <div>
                          <dt>Position</dt>
                          <dd>
                            MT:{variant.position.toLocaleString()} · {variant.type}
                          </dd>
                        </div>
                        {variant.rsid ? (
                          <div>
                            <dt>dbSNP</dt>
                            <dd>{variant.rsid}</dd>
                          </div>
                        ) : null}
                        <div>
                          <dt>Category</dt>
                          <dd>{variant.annotation.category || 'mitochondrial genome'}</dd>
                        </div>
                        <div>
                          <dt>gnomAD</dt>
                          <dd>
                            {variant.annotation.gnomad_af != null
                              ? formatPercent(variant.annotation.gnomad_af, 3)
                              : '—'}
                          </dd>
                        </div>
                        {variant.annotation.gnomad_mt_af_hom != null || variant.annotation.gnomad_mt_af_het != null ? (
                          <div>
                            <dt>gnomAD-MT</dt>
                            <dd>
                              {formatMtFrequencies(
                                variant.annotation.gnomad_mt_af_hom,
                                variant.annotation.gnomad_mt_af_het,
                                variant.annotation.gnomad_mt_max_hl,
                              )}
                            </dd>
                          </div>
                        ) : null}
                        {variant.annotation.helix_af_hom != null || variant.annotation.helix_af_het != null ? (
                          <div>
                            <dt>HelixMTdb</dt>
                            <dd>
                              {formatMtFrequencies(variant.annotation.helix_af_hom, variant.annotation.helix_af_het)}
                            </dd>
                          </div>
                        ) : null}
                        <div>
                          <dt>Transmission</dt>
                          <dd>
                            <span
                              className={`table-chip family-mtdna-transmission family-mtdna-transmission--${variant.maternal_transmission}`}
                            >
                              {transmissionLabel(variant.maternal_transmission)}
                            </span>
                          </dd>
                        </div>
                        {variant.annotation.polymorphism_notes.length > 0 && (
                          <div>
                            <dt>Notes</dt>
                            <dd>{variant.annotation.polymorphism_notes.slice(0, 2).join(' · ')}</dd>
                          </div>
                        )}
                      </dl>
                    ),
                  },
                  {
                    key: 'genotypes',
                    title: 'Genotypes',
                    // The maternal line apart from the father: mtDNA comes from the mother.
                    content: (
                      <FamilyGenotypeGrid
                        callLabel="Heteroplasmy"
                        columns={MITO_GENOTYPE_COLUMNS}
                        withStatus
                        entries={[
                          {
                            group: 'Mother(s) and children',
                            empty: maternalLine.length ? undefined : 'No maternal-line sample',
                          },
                          ...maternalLine.map((sample) => mitoGenotypeRow(sample, variant.calls[sample.sample_id])),
                          { group: nonMaternalLabel, empty: fathers.length ? undefined : 'No father sample' },
                          ...fathers.map((sample) => mitoGenotypeRow(sample, variant.calls[sample.sample_id])),
                        ]}
                      />
                    ),
                  },
                ]}
                actions={
                  <>
                    {quickTags.map((quickTag) => {
                      const active = sortedReviewTags.includes(quickTag.key);
                      return (
                        <button
                          key={quickTag.key}
                          type="button"
                          className={`variant-quick-toggle${active ? ' variant-quick-toggle--active' : ''}`}
                          aria-pressed={active}
                          disabled={Boolean(family.read_only) || reviewMutation.isPending}
                          title={family.read_only ? READ_ONLY_HINT : undefined}
                          onClick={() => {
                            void toggleReviewTag(variant, quickTag.key);
                          }}
                        >
                          {quickTag.label}
                        </button>
                      );
                    })}
                    <button
                      type="button"
                      className="variant-review-link"
                      onClick={() => {
                        setReviewError(null);
                        setNotesVariant(variant);
                      }}
                    >
                      Tags &amp; notes
                    </button>
                    <button
                      type="button"
                      className="variant-review-link"
                      onClick={() => openAcmgModal(variant)}
                      aria-label={`Classify ${variant.label} with ACMG`}
                    >
                      {variant.review?.acmg ? 'Edit ACMG' : 'ACMG classify'}
                    </button>
                    {copiedMitomapVariant === mitomapQuery && (
                      <span className="family-mtdna-copy-note" aria-live="polite">
                        Copied
                      </span>
                    )}
                  </>
                }
                links={
                  <FindingLinks
                    igv={{
                      href: buildMitoIgvHref(family.family_id, variant, resolvedProjectId),
                      label: `Open IGV at ${getMitoIgvLocus(variant)}`,
                    }}
                    chromosome={{
                      href: buildMitoChromosomeHref(
                        family.family_id,
                        variant.position,
                        variant.position,
                        resolvedProjectId,
                      ),
                      label: `Open chromosome view at MT:${variant.position.toLocaleString()}`,
                    }}
                    omim={mitoGeneSymbol(variant) ? omimGeneHref(mitoGeneSymbol(variant) as string) : null}
                  >
                    <button
                      type="button"
                      className="variant-card-resource variant-card-resource--clinical family-mtdna-mitomap"
                      onClick={() => openMitomapVariant(variant)}
                      aria-label={`Open MITOMAP for ${mitomapQuery}`}
                    >
                      MITOMAP
                    </button>
                    {mitimpactHref ? (
                      <a
                        href={mitimpactHref}
                        target="_blank"
                        rel="noreferrer"
                        className="variant-card-resource variant-card-resource--clinical"
                        aria-label={`Open MitImpact for ${mitomapQuery}`}
                      >
                        MitImpact
                      </a>
                    ) : null}
                    <a
                      href={buildMitoVarsomeHref(variant)}
                      target="_blank"
                      rel="noreferrer"
                      className="variant-card-resource variant-card-resource--clinical"
                      aria-label={`Open VarSome for ${mitomapQuery}`}
                    >
                      VarSome
                    </a>
                  </FindingLinks>
                }
              />
            );
          })}
          {filteredVariants.length === 0 && (
            <p className="table-subtle">
              {mtDNA.variants.length
                ? 'No mtDNA variants match the selected filters.'
                : 'No MT/chrM small variants are loaded for this family.'}
            </p>
          )}
        </div>
      </section>

      {(mtDNA.structural_variants?.length ?? 0) > 0 && (
        <MitoStructuralVariantsSection
          variants={mtDNA.structural_variants ?? []}
          familyId={family.family_id}
          projectId={resolvedProjectId}
        />
      )}

      {acmgVariant && (
        <FamilyReadOnlyContext.Provider value={Boolean(family.read_only)}>
          <AcmgClassificationModal
            familyId={family.family_id}
            projectId={resolvedProjectId ?? undefined}
            variant={toSmallVariantForAcmg(acmgVariant, mtDNA.samples)}
            members={mtDNAMembers}
            assemblyName={assemblyName ?? undefined}
            assemblyVersion={assemblyVersion ?? undefined}
            errorMessage={reviewError}
            isPending={reviewMutation.isPending}
            onClose={() => setAcmgVariant(null)}
            onSave={handleSaveAcmg}
          />
        </FamilyReadOnlyContext.Provider>
      )}

      {notesVariant && (
        <FamilyReadOnlyContext.Provider value={Boolean(family.read_only)}>
          <SmallVariantReviewDialog
            familyId={family.family_id}
            projectId={resolvedProjectId ?? undefined}
            members={mtDNAMembers}
            // No gene constraint or AlphaMissense score for an mtDNA variant: the dialog
            // shows none.
            variant={{
              ...toSmallVariantForAcmg(notesVariant, mtDNA.samples),
              gene_pli: null,
              gene_missense_z: null,
              alpha_missense_pathogenicity: null,
              alpha_missense_class: null,
            }}
            tags={tags}
            errorMessage={reviewError}
            isPending={reviewMutation.isPending}
            onClose={() => setNotesVariant(null)}
            onSave={handleSaveNotes}
          />
        </FamilyReadOnlyContext.Provider>
      )}
    </div>
  );
};

export default FamilyMitoDNAAnalysisPage;
