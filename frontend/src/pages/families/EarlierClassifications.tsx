import { Link } from 'react-router';

import { STRENGTH_LABELS, type AcmgStrength } from '../../lib/acmg';
import type { EarlierClassificationOut, EarlierClassificationsOut } from '../../lib/apiSchema.generated';
import { analysisLabel } from '../../lib/familyAnalyses';
import { formatDate } from '../../lib/format';
import { raw, routePath } from '../../lib/routePath';
import { getReviewClassificationTone } from './smallVariantResultUtils';

const ClassChip = ({ classification, count = 1 }: { classification: string; count?: number }) => (
  <span className={`variant-card-chip variant-card-chip--${getReviewClassificationTone(classification)}`}>
    {classification}
    {count > 1 ? ` × ${count}` : ''}
  </span>
);

/** What the latest signed version of the review's analysis holds of the class. */
const signedWords = ({ signed, classification }: EarlierClassificationOut): string => {
  if (!signed) return 'not signed';
  const version = `signed v${signed.version}, ${formatDate(signed.signed_out_at)}`;
  return signed.classification === classification
    ? version
    : `changed since ${version} as ${signed.classification ?? 'not classified'}`;
};

const EarlierReview = ({ review }: { review: EarlierClassificationOut }) => (
  <li>
    <span className="earlier-classes-head">
      <ClassChip classification={review.classification} />
      {typeof review.point_total === 'number' ? (
        <span>
          {review.point_total} {review.point_total === 1 ? 'point' : 'points'}
        </span>
      ) : null}
      <Link
        className="table-link"
        to={routePath`/families/${review.family_id}${raw(`?${new URLSearchParams({ project_id: review.project_id })}`)}`}
      >
        {review.family_id}
      </Link>
      {review.analysis ? <span>{analysisLabel(review.analysis)}</span> : null}
      <span className="table-subtle">
        {formatDate(review.classified_at)} · {signedWords(review)}
      </span>
    </span>
    {review.criteria.length ? (
      <span className="earlier-classes-criteria">
        {review.criteria
          .map((criterion) => `${criterion.code} ${STRENGTH_LABELS[criterion.strength as AcmgStrength]}`)
          .join(', ')}
      </span>
    ) : null}
    {review.note ? <span className="variant-card-review-note">{review.note}</span> : null}
  </li>
);

/**
 * How CoGA's other reviews classify the variant: the classes with how many reviews give each,
 * and, opened, the newest reviews with their family, date, criteria, note and whether the class
 * is signed. Only families the reader may open are in it (earlier_classifications.py). Nothing
 * for a variant no other review classifies.
 */
export default function EarlierClassifications({
  earlier,
  open = false,
}: {
  earlier: EarlierClassificationsOut | null | undefined;
  open?: boolean;
}) {
  if (!earlier) return null;
  const total = earlier.classes.reduce((sum, { reviews }) => sum + reviews, 0);
  return (
    <details className="earlier-classes" open={open}>
      <summary>
        <span className="variant-card-col-key">Classified before in CoGA</span>
        {earlier.classes.map(({ classification, reviews }) => (
          <ClassChip key={classification} classification={classification} count={reviews} />
        ))}
      </summary>
      <ul>
        {earlier.reviews.map((review) => (
          <EarlierReview key={`${review.family_id}:${review.analysis ?? ''}`} review={review} />
        ))}
      </ul>
      {total > earlier.reviews.length ? (
        <p className="table-subtle">
          The newest {earlier.reviews.length} of {total} reviews.
        </p>
      ) : null}
    </details>
  );
}
