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
import { getTagDefinitionMap } from './smallVariantTags';
import {
  buildSmallVariantReviewPath,
  useFamilyReviewTags,
  hasReviewContent,
  quickTagTogglePayload,
} from './smallVariantReview';
import { pendingClassifier, pendingNoteAuthorship } from './smallVariantResultUtils';
import { useUnfoldedExcludedCards } from './ExcludedCardBar';
import SmallVariantReviewDialog from './SmallVariantReviewDialog';
import { apiPath } from '../../lib/apiPath';
import { FamilyReadOnlyContext } from '../../lib/familyAccess';
import InfoIcon from '../../components/InfoIcon';
import { useFamilyRecord } from '../../lib/useFamilyRecord';
import { SampleSummaryRow } from './MitoSampleSummaryRow';
import MitoVariantCard from './MitoVariantCard';
import { mitoFamilyLine } from './mitoGenotypes';
import { MitoStructuralVariantsSection } from './MitoStructuralVariantsSection';
import {
  GNOMAD_AF_OPTIONS,
  MITO_SCOPES,
  formatPercent,
  hasHeteroplasmicCall,
  hasHomoplasmicCall,
  isClinicalVariant,
  isSynonymousVariant,
  mtPopulationFrequencies,
  toSmallVariantForAcmg,
  variantMatchesSearch,
  type MitoScope,
} from './mitoVariantFormat';

const FamilyMitoDNAAnalysisPage: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const location = useLocation();
  const projectIdParam = useMemo(
    () => new URLSearchParams(location.search).get('project_id') || undefined,
    [location.search],
  );
  const [searchText, setSearchText] = useState('');
  const [scope, setScope] = useState<MitoScope>('all');
  const [maxGnomadAf, setMaxGnomadAf] = useState('');
  const [excludeSynonymous, setExcludeSynonymous] = useState(false);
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
  const line = useMemo(() => mitoFamilyLine(mtDNA?.samples || []), [mtDNA?.samples]);
  const { maternalLine, others, nonMaternalLabel } = line;
  const mothers = maternalLine.filter((sample) => sample.role === 'mother');
  const motherCount = new Set(mothers.map((sample) => sample.person_id)).size;
  const childSampleCount = maternalLine.length - mothers.length;
  // The tissues can differ only where a person has several samples.
  const scopes = (Object.keys(MITO_SCOPES) as MitoScope[]).filter(
    (key) => key !== 'tissue_difference' || line.hasSeveralSamples,
  );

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
      return MITO_SCOPES[scope].keeps(variant);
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
          ...pendingClassifier(review, payload),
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
                <th>Tissue</th>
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
                <th colSpan={9} scope="rowgroup">
                  Maternal line{' '}
                  <span className="table-subtle">
                    {motherCount} mother{motherCount === 1 ? '' : 's'} · {childSampleCount} child sample
                    {childSampleCount === 1 ? '' : 's'}
                  </span>
                </th>
              </tr>
              {maternalLine.map((sample) => (
                <SampleSummaryRow key={sample.sample_id} sample={sample} />
              ))}
              {maternalLine.length === 0 && (
                <tr>
                  <td colSpan={9} className="table-subtle">
                    No maternal-line samples are available.
                  </td>
                </tr>
              )}
              <tr className="family-mtdna-summary-group">
                <th colSpan={9} scope="rowgroup">
                  {nonMaternalLabel}
                </th>
              </tr>
              {others.map((sample) => (
                <SampleSummaryRow key={sample.sample_id} sample={sample} />
              ))}
              {others.length === 0 && (
                <tr>
                  <td colSpan={9} className="table-subtle">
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
            {scopes.map((key) => (
              <button
                key={key}
                type="button"
                className={scope === key ? 'is-active' : ''}
                onClick={() => setScope(key)}
              >
                {MITO_SCOPES[key].label}
              </button>
            ))}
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
          {filteredVariants.map((variant) => (
            <MitoVariantCard
              key={variant.variant_id}
              variant={variant}
              line={line}
              familyId={family.family_id}
              projectId={resolvedProjectId}
              tagMap={tagMap}
              readOnly={Boolean(family.read_only)}
              pending={reviewMutation.isPending}
              unfolded={excludedCards.isUnfolded(variant.variant_id)}
              onToggleFold={() => excludedCards.toggle(variant.variant_id)}
              onToggleTag={(tagKey) => void toggleReviewTag(variant, tagKey)}
              onOpenNotes={() => {
                setReviewError(null);
                setNotesVariant(variant);
              }}
              onOpenAcmg={() => openAcmgModal(variant)}
            />
          ))}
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
