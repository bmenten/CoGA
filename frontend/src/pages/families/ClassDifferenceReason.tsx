import type { EarlierClassificationsOut } from '../../lib/apiSchema.generated';

// The longest reason the save takes (class_difference_reason).
const MAX_REASON_LENGTH = 1000;

/**
 * Asks why a new class differs from one CoGA's other reviews give the variant; nothing when they
 * all give it, or when the save leaves the review's class as it was. The reason goes to the
 * clinical audit trail with the change of class. It is asked, not required: the class is the
 * analyst's to choose.
 */
export default function ClassDifferenceReason({
  earlier,
  shownClass,
  nextClass,
  reason,
  onChange,
}: {
  earlier: EarlierClassificationsOut | null | undefined;
  /** The class the review shows now, and the one the save gives it; '' for none. */
  shownClass: string;
  nextClass: string;
  reason: string;
  onChange: (reason: string) => void;
}) {
  const differing = (earlier?.classes ?? []).filter(({ classification }) => classification !== nextClass);
  if (!nextClass || nextClass === shownClass || !differing.length) return null;
  return (
    <label className="class-difference">
      <span role="status">
        You classify the variant as <strong>{nextClass}</strong>. Elsewhere in CoGA it is{' '}
        {differing
          .map(({ classification, reviews }) => `${classification} (${reviews} review${reviews === 1 ? '' : 's'})`)
          .join(', ')}
        . Why does it differ?
      </span>
      <textarea
        className="variant-review-textarea"
        value={reason}
        onChange={(event) => onChange(event.target.value)}
        rows={2}
        maxLength={MAX_REASON_LENGTH}
        placeholder="Short reason, kept in the clinical audit trail"
      />
    </label>
  );
}
