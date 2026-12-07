import { useMutation, useQuery, useQueryClient, type QueryKey } from '@tanstack/react-query';
import { isReviewConflict, withReviewVersion } from '../../lib/reviewConcurrency';
import { analysisQuery } from '../../lib/familyAnalyses';
import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import {
  type SmallVariant,
  type SmallVariantPage,
  type SmallVariantReview,
  type SmallVariantReviewSavePayload,
  type SmallVariantTagDefinition,
} from './smallVariantSearch';
import { pendingNoteAuthorship } from './smallVariantResultUtils';

// Shared small-variant review helpers. The review endpoints are family +
// variant-id scoped, so both the small-variant page and the monogenic NIPT page
// (whose variants are the same underlying records) use these for optimistic
// cache updates.

/**
 * The family's review tags, deleted ones too (flagged inactive): a review that still holds a
 * deleted tag shows it, marked. So does one that holds a tag of a project the family left, or of
 * a deleted project, which the server lists inactive too. Structural and small variants
 * share one tag store, so every family page reads this list.
 */
export const fetchFamilyReviewTags = async (
  familyId: string | undefined,
  projectId?: string,
): Promise<SmallVariantTagDefinition[]> => {
  const res = await api.get(apiPath`/families/${familyId}/small-variant-tags`, {
    params: { include_inactive: true, ...(projectId ? { project_id: projectId } : {}) },
  });
  return res.data as SmallVariantTagDefinition[];
};

/** The family's review tags under the one cache entry every family page shares. */
export const useFamilyReviewTags = (familyId: string | undefined, projectId: string | undefined, enabled: boolean) =>
  useQuery<SmallVariantTagDefinition[]>({
    queryKey: ['family', familyId, 'small-variant-tags', projectId || null],
    enabled,
    queryFn: () => fetchFamilyReviewTags(familyId, projectId),
  });

/**
 * What a quick tag toggle on a variant card or table row saves: the review's tags with the
 * tag added or removed, its classification and note sent back as stored so the save keeps them.
 *
 * The classification goes back as stored, never as the class shown: toggling *Report*
 * on a review of text "VUS - class 3" beside the tag *Likely pathogenic - class 4* rewrote the text
 * as "Likely pathogenic - class 4", a change of classification the user never made, and one the
 * clinical audit records. Only the review dialog's class choice, or ACMG classify,
 * changes it. Small-variant and SV pages share this payload.
 */
export const quickTagTogglePayload = (
  review: SmallVariantReview | null | undefined,
  tagKey: string,
): SmallVariantReviewSavePayload => {
  const nextTags = new Set(review?.tags || []);
  if (nextTags.has(tagKey)) nextTags.delete(tagKey);
  else nextTags.add(tagKey);
  return {
    classification: review?.classification || undefined,
    tags: Array.from(nextTags).sort((left, right) => left.localeCompare(right)),
    note: review?.note || undefined,
  };
};

/** The path a variant's review is saved to: of the analysis the page reads, when it names one
 * (`variantAnalysisOf`), as a review is that analysis's. */
export const buildSmallVariantReviewPath = (
  familyId: string,
  variantId: string,
  analysis?: string | null,
): string => apiPath`/families/${familyId}/small-variants/${variantId}/review${raw(analysisQuery(analysis))}`;

// A review is empty when it holds no classification, tag or note. `compoundHet: false` is the
// structural-variant rule: an SV review has no compound-het pair, so one does not count.
export const hasReviewContent = (review: SmallVariantReview | null | undefined, compoundHet = true): boolean =>
  Boolean(review?.classification || review?.tags?.length || review?.note || (compoundHet && review?.compound_het));

// The search parameters by which a variant list reads the family's reviews: with one of them, a
// saved review can add a variant to the list or drop one from it, so the list is searched again.
const REVIEW_SEARCH_PARAMS = ['review_tag', 'exclude_review_tag', 'classification', 'has_notes'];

/**
 * Whether a variant search (its query string) depends on the reviews. A review saved from a card
 * is already shown on it, from the server's answer; a search that does not read reviews would
 * come back the same, so it is not run again, and the list stays usable without a reload.
 */
export const searchReadsReviews = (queryString: string): boolean => {
  const params = new URLSearchParams(queryString);
  return REVIEW_SEARCH_PARAMS.some((key) => params.has(key));
};

/** A variant as the review save reads it: its id and the review the list loaded. */
export type ReviewedVariant = { _id: string; review?: SmallVariantReview | null };

// The review the card shows while its save is in flight. `compoundHet: false` is the
// structural-variant rule (see hasReviewContent): the pair is neither kept nor counted.
export const buildOptimisticReview = (
  variant: ReviewedVariant,
  payload: ReviewSavePayload,
  compoundHet = true,
): SmallVariantReview | null => {
  const nextReview: SmallVariantReview = {
    variant_id: variant.review?.variant_id || variant._id,
    classification: payload.classification ?? null,
    tags: payload.tags,
    tag_metadata: variant.review?.tag_metadata || {},
    note: payload.note ?? null,
    ...pendingNoteAuthorship(variant.review, payload.note ?? null),
    updated_by: variant.review?.updated_by ?? null,
    // The version the save was made against, not a client clock: a following save sends
    // it back, and a made-up timestamp would read as someone else's edit.
    updated_at: variant.review?.updated_at ?? null,
    compound_het: compoundHet ? (variant.review?.compound_het ?? null) : null,
    // The ACMG and CNV classifications come back with the saved review: the server keeps or
    // replaces it, and recomputes its points and class.
    acmg: null,
    cnv_acmg: null,
    acmg_unreadable: false,
  };

  return hasReviewContent(nextReview, compoundHet) ? nextReview : null;
};

/**
 * A variant's review as the loaded small-variant lists hold it: null when a list holds the
 * variant without a review, undefined when none holds the variant. A compound-het pair save sends
 * its partner's version from here.
 */
export const findLoadedVariantReview = (
  pages: Array<SmallVariantPage | undefined>,
  variantId: string,
): SmallVariantReview | null | undefined => {
  for (const page of pages) {
    const variant =
      page?.variants.find((entry) => entry._id === variantId) ??
      page?.variant_groups
        ?.flatMap((group) => group.variants)
        .find((entry) => entry._id === variantId);
    if (variant) return variant.review ?? null;
  }
  return undefined;
};

export const withUpdatedVariantReview = (
  variant: SmallVariant,
  variantId: string,
  review: SmallVariantReview | null,
): SmallVariant => {
  if (variant._id !== variantId) {
    return variant;
  }
  return { ...variant, review };
};

export const updateSmallVariantPageReview = (
  page: SmallVariantPage | undefined,
  variantId: string,
  review: SmallVariantReview | null,
): SmallVariantPage | undefined => {
  if (!page) {
    return page;
  }

  return {
    ...page,
    variants: page.variants.map((variant) =>
      withUpdatedVariantReview(variant, variantId, review),
    ),
    variant_groups: page.variant_groups?.map((group) => ({
      ...group,
      variants: group.variants.map((variant) =>
        withUpdatedVariantReview(variant, variantId, review),
      ),
    })),
  };
};

/** What a review save sends: the review's content (see SmallVariantReviewSavePayload). */
export type ReviewSavePayload = { classification?: string | null; tags: string[]; note?: string };

export type VariantReviewMutationOptions<V extends ReviewedVariant, Page, Payload extends ReviewSavePayload> = {
  /** The cache key of every list the page's variants are cached under. */
  queryKey: QueryKey;
  /** The review endpoint of a variant; null while the family is not known. */
  reviewPath: ((variant: V) => string) | null;
  projectId: string | undefined;
  updatePage: (page: Page | undefined, variantId: string, review: SmallVariantReview | null) => Page | undefined;
  /** The saved body; the default sends the version the variant's review was loaded at. */
  buildBody?: (variant: V, payload: Payload) => object;
  /** Whether the search reads reviews, so a save can add a variant to the list or drop one. */
  readsReviews: (payload: Payload) => boolean;
  /** The structural-variant rule for compound-het pairs (see hasReviewContent). */
  compoundHet?: boolean;
  /** After a save, once the list is marked stale. */
  onSaved?: () => void;
  /** After a failed save, once the lists are rolled back. */
  onFailed?: (error: unknown) => void;
};

/**
 * Saves a variant review with an optimistic write: the cached lists show it at once, the
 * server's review replaces it, and a failure rolls the lists back. A review conflict (someone
 * else saved meanwhile) searches the list again to show theirs. After a save the list is
 * searched again only when `readsReviews`; other cached searches are marked stale and searched
 * again when next shown.
 */
export const useVariantReviewMutation = <V extends ReviewedVariant, Page, Payload extends ReviewSavePayload>({
  queryKey,
  reviewPath,
  projectId,
  updatePage,
  buildBody,
  readsReviews,
  compoundHet = true,
  onSaved,
  onFailed,
}: VariantReviewMutationOptions<V, Page, Payload>) => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ variant, payload }: { variant: V; payload: Payload }) => {
      if (!reviewPath) {
        throw new Error('Family id is required');
      }
      const path = reviewPath(variant);
      const body = buildBody ? buildBody(variant, payload) : withReviewVersion(payload, variant.review);
      const res = projectId
        ? await api.put(path, body, { params: { project_id: projectId } })
        : await api.put(path, body);
      return { review: res.data as SmallVariantReview, variantId: variant._id };
    },
    onMutate: async ({ variant, payload }) => {
      await queryClient.cancelQueries({ queryKey });
      const snapshots = queryClient.getQueriesData<Page>({ queryKey });
      const optimisticReview = buildOptimisticReview(variant, payload, compoundHet);
      snapshots.forEach(([key]) => {
        queryClient.setQueryData<Page>(key, (current) => updatePage(current, variant._id, optimisticReview));
      });
      return { snapshots };
    },
    onSuccess: ({ review, variantId }, { payload }) => {
      const saved = hasReviewContent(review, compoundHet) ? review : null;
      queryClient.getQueriesData<Page>({ queryKey }).forEach(([key]) => {
        queryClient.setQueryData<Page>(key, (current) => updatePage(current, variantId, saved));
      });
      // The card shows the saved review already.
      void queryClient.invalidateQueries({
        queryKey,
        refetchType: readsReviews(payload) ? 'active' : 'none',
      });
      onSaved?.();
    },
    onError: (error, _variables, context) => {
      context?.snapshots.forEach(([key, snapshot]) => {
        queryClient.setQueryData(key, snapshot);
      });
      onFailed?.(error);
      // Someone else saved this review meanwhile: show theirs rather than a stale copy.
      if (isReviewConflict(error)) {
        void queryClient.invalidateQueries({ queryKey });
      }
    },
  });
};
