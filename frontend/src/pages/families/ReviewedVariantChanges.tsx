import React from 'react';
import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import type { ReviewedVariantChangeOut } from '../../lib/apiSchema.generated';
import { analysisLabel, analysisQuery } from '../../lib/familyAnalyses';
import { formatUtcMinute } from '../../lib/format';
import { listInWords } from './smallVariantGroupView';

/** The query of the lists of a family's reviewed variants an import changed. */
export const reviewedVariantChangesKey = (familyId: string) => ['family', familyId, 'reviewed-variant-changes'];

/** What the review is: the class it shows, and that it holds tags or a note. */
const describeReview = ({ analysis, class_shown, tags, note }: ReviewedVariantChangeOut): string =>
  [
    analysis ? (analysisLabel(analysis) ?? analysis) : null,
    class_shown ?? 'no class',
    tags.length ? `${tags.length} tag${tags.length === 1 ? '' : 's'}` : null,
    note ? 'a note' : null,
  ]
    .filter(Boolean)
    .join(', ');

/**
 * The reviewed variants whose data an overwrite import changed since their review was last saved
 * (backend `reviewed_variant_changes`): of every analysis of the family, or of `analysis` alone.
 * Nothing when there are none.
 */
const ReviewedVariantChanges: React.FC<{ familyId: string; analysis?: string | null }> = ({
  familyId,
  analysis = null,
}) => {
  const { data, isError } = useQuery<ReviewedVariantChangeOut[]>({
    queryKey: [...reviewedVariantChangesKey(familyId), analysis],
    // Read again each time the page opens: a review saved on another page takes its variant off.
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/reviewed-variant-changes${raw(analysisQuery(analysis))}`))
        .data as ReviewedVariantChangeOut[],
  });

  if (isError) {
    return (
      <section className="surface-card report-drift" role="alert">
        <p className="report-drift-title">⚠ The changes an import made to reviewed variants could not be loaded</p>
        <p className="report-paragraph report-drift-lead">
          Whether the data behind a review of this family was replaced since the review was saved is not known.
        </p>
      </section>
    );
  }
  const changes = data ?? [];
  if (!changes.length) return null;
  const notCompared = changes.some(({ status }) => status === 'not_compared');
  return (
    <section className="surface-card report-drift" role="alert">
      <p className="report-drift-title">
        ⚠ An overwrite import changed{notCompared ? ', or may have changed,' : ''} the data of {changes.length} reviewed variant
        {changes.length === 1 ? '' : 's'}
      </p>
      <p className="report-paragraph report-drift-lead">
        The data now differs from the data before the first overwrite import that changed it since its review was saved
        {notCompared ? ', or could not be compared with it' : ''}. Open the variant, look at it again and save its
        review, also when the review stays as it is: the variant then leaves this list. Reload a page that was already
        open during the import first: it still shows the earlier data. A variant that is not in the data now stays on
        the list, with its review.
      </p>
      <ul className="report-drift-list">
        {changes.map((change) => (
          <li key={`${change.modality}:${change.variant_id}:${change.analysis ?? ''}`}>
            <strong>{change.variant_id}</strong>
            {change.modality === 'sv' ? ' (structural variant)' : ''}
            {change.status === 'gone' ? ': not in the data now' : ''} — {change.changes.join('; ')}
            {change.now_as.length
              ? `. After the import that changed it, the same structural variant was called as ${listInWords(
                  change.now_as.map(({ variant_id, source }) => `${variant_id} (${source})`),
                )}`
              : ''}
            <span className="report-drift-meta">
              {' '}
              (review: {describeReview(change)}; change recorded {formatUtcMinute(change.recorded_at)})
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
};

export default ReviewedVariantChanges;
