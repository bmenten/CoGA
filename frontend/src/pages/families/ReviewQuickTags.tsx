import { READ_ONLY_HINT } from '../../lib/familyAccess';
import { COLLABORATION_QUICK_TAGS } from './smallVariantSearch';

const QUICK_TAGS = [
  { key: COLLABORATION_QUICK_TAGS.review, label: 'Review' },
  { key: COLLABORATION_QUICK_TAGS.excluded, label: 'Exclude' },
  { key: COLLABORATION_QUICK_TAGS.report, label: 'Report' },
] as const;

/**
 * The one-click tags at the left of every variant card's footer: Review, Exclude and Report, each
 * pressed while the review holds its tag. A reader in the family's projects sees them but cannot
 * press them; nor can anyone while a review save is pending, or where the list takes no tag.
 */
const ReviewQuickTags = ({
  tagKeys,
  readOnly,
  pending,
  onToggle,
}: {
  tagKeys: readonly string[];
  readOnly: boolean;
  pending: boolean;
  onToggle?: (tagKey: string) => void;
}) => (
  <>
    {QUICK_TAGS.map(({ key, label }) => {
      const active = tagKeys.includes(key);
      return (
        <button
          key={key}
          type="button"
          className={`variant-quick-toggle${active ? ' variant-quick-toggle--active' : ''}`}
          aria-pressed={active}
          disabled={readOnly || pending || !onToggle}
          title={readOnly ? READ_ONLY_HINT : undefined}
          onClick={() => onToggle?.(key)}
        >
          {label}
        </button>
      );
    })}
  </>
);

export default ReviewQuickTags;
