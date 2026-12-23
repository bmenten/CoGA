import React, { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';

import { getErrorMessage } from '../../lib/errorMessage';
import { FamilyReadOnlyContext } from '../../lib/familyAccess';
import { reviewTagLabel } from '../../lib/reviewTags';
import NiptDiagnosticCandidatesSection from './NiptDiagnosticCandidates';
import { ReportVariant } from './niptReportParts';
import { reviewedVariantChangesKey } from './ReviewedVariantChanges';
import ReviewQuickTags from './ReviewQuickTags';
import SmallVariantReviewDialog from './SmallVariantReviewDialog';
import {
  buildSmallVariantReviewPath,
  hasReviewContent,
  quickTagTogglePayload,
  useFamilyReviewTags,
  useVariantReviewMutation,
} from './smallVariantReview';
import {
  ACMG_CLASSIFICATION_TAG_KEYS,
  getTagDefinitionMap,
  normalizeReviewClassification,
  normalizeTagKeys,
} from './smallVariantTags';
import type {
  FamilyMember,
  NiptDiagnosticCandidate,
  NiptDiagnosticCandidates,
  SmallVariant,
  SmallVariantReview,
  SmallVariantReviewSavePayload,
  SmallVariantTagDefinition,
} from './smallVariantTypes';

const CLASS_TAG_KEYS: readonly string[] = ACMG_CLASSIFICATION_TAG_KEYS;

/** What the review of a candidate says, in one line; null when nobody reviewed it. */
export const describeCandidateReview = (
  review: SmallVariantReview | null | undefined,
  tags: SmallVariantTagDefinition[],
): string | null => {
  if (!review || !hasReviewContent(review)) return null;
  const byKey = getTagDefinitionMap(tags);
  const parts = [
    normalizeReviewClassification(review.classification, review.tags),
    // The class tag is the class the line starts with.
    ...normalizeTagKeys(review.tags)
      .filter((key) => !CLASS_TAG_KEYS.includes(key))
      .map((key) => reviewTagLabel(byKey[key], key)),
  ].filter(Boolean);
  if (review.compound_het) parts.push('reviewed as a compound-heterozygous pair');
  return parts.join(' · ') || 'a note';
};

const withCandidateReview = (
  data: NiptDiagnosticCandidates | undefined,
  variantId: string,
  review: SmallVariantReview | null,
): NiptDiagnosticCandidates | undefined => {
  if (!data) return data;
  const updated = (candidates: NiptDiagnosticCandidate[]) =>
    candidates.map((candidate) =>
      candidate.variant.id === variantId ? { ...candidate, variant: { ...candidate.variant, review } } : candidate,
    );
  return {
    ...data,
    de_novo: updated(data.de_novo),
    paternal: updated(data.paternal),
    maternal: updated(data.maternal),
    recessive_variants: updated(data.recessive_variants),
  };
};

/**
 * The locked diagnostic candidates of the NIPT report, each with what its review says, printed
 * with the report, and on screen the controls that write it: the sign-out lists the candidates
 * nobody reviewed (REQ-TRACE-016). The review is the variant's of this analysis, the one the NIPT
 * page's cards show.
 */
const NiptCandidateReviews: React.FC<{
  familyId: string;
  projectId: string | undefined;
  /** The analysis the reviews are of, when the family holds several (`variantAnalysisOf`). */
  analysis: string | null;
  members: FamilyMember[];
  readOnly: boolean;
  data: NiptDiagnosticCandidates;
  scope: string;
}> = ({ familyId, projectId, analysis, members, readOnly, data, scope }) => {
  const { data: tags = [] } = useFamilyReviewTags(familyId, projectId, true);
  const [open, setOpen] = useState<SmallVariant | null>(null);
  const queryClient = useQueryClient();
  const mutation = useVariantReviewMutation<SmallVariant, NiptDiagnosticCandidates, SmallVariantReviewSavePayload>({
    queryKey: ['family', familyId, 'nipt', 'diagnostic-candidates'],
    summaryKey: ['family', familyId, 'small-variant-review-summary', analysis],
    reviewPath: (variant) => buildSmallVariantReviewPath(familyId, variant.id, analysis),
    projectId,
    updatePage: withCandidateReview,
    // The locked criteria read no review.
    readsReviews: () => false,
    // The report lists the reviewed variants an import changed until their review is saved.
    onSaved: () => {
      void queryClient.invalidateQueries({ queryKey: reviewedVariantChangesKey(familyId) });
    },
  });
  const failure = mutation.isError ? getErrorMessage(mutation.error, 'Unable to save the variant review') : null;

  return (
    <FamilyReadOnlyContext.Provider value={readOnly}>
      {failure && !open ? (
        <p className="report-paragraph no-print" role="alert">
          {failure}
        </p>
      ) : null}
      <NiptDiagnosticCandidatesSection
        data={data}
        scope={scope}
        renderVariant={({ variant }) => {
          const said = describeCandidateReview(variant.review, tags);
          return (
            <>
              <ReportVariant variant={variant} />
              <p className="report-paragraph">
                <strong>Assessment:</strong> {said ?? 'not assessed yet'}
              </p>
              <div className="inline-actions no-print">
                <ReviewQuickTags
                  tagKeys={variant.review?.tags ?? []}
                  readOnly={readOnly}
                  pending={mutation.isPending}
                  onToggle={(tagKey) => mutation.mutate({ variant, payload: quickTagTogglePayload(variant.review, tagKey) })}
                />
                <button
                  type="button"
                  className="variant-quick-toggle"
                  onClick={() => {
                    mutation.reset();
                    setOpen(variant);
                  }}
                >
                  {said ? 'Open the review' : 'Assess'}
                </button>
              </div>
            </>
          );
        }}
      />
      {open ? (
        <SmallVariantReviewDialog
          familyId={familyId}
          members={members}
          projectId={projectId}
          variant={open}
          tags={tags}
          errorMessage={failure}
          isPending={mutation.isPending}
          onClose={() => setOpen(null)}
          onSave={async (payload) => {
            await mutation.mutateAsync({ variant: open, payload });
            setOpen(null);
          }}
        />
      ) : null}
    </FamilyReadOnlyContext.Provider>
  );
};

export default NiptCandidateReviews;
