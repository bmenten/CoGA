import { useEffect, useState } from 'react';
import { useModalDialog } from '../../lib/useModalDialog';
import type { ClassifiedFor } from '../../lib/apiSchema.generated';
import type {
  SmallVariant,
  SmallVariantPriority,
  SmallVariantReviewSavePayload,
  SmallVariantTagDefinition,
} from './smallVariantTypes';
import {
  ACMG_AUTO_MANAGED_TAG_KEYS,
  ACMG_CLASSIFICATION_TAG_KEYS,
  ACMG_CLASSIFICATION_TAGS,
  addableTagDefinitions,
  getClassificationLabelFromTagKey,
  getReviewClassTagKey,
  heldTagOptions,
  normalizeReviewClassification,
  normalizeTagKeys,
  sortTagDefinitions,
} from './smallVariantTags';
import ClassDifferenceReason from './ClassDifferenceReason';
import ClassifiedForFields from './ClassifiedForFields';
import EarlierClassifications from './EarlierClassifications';
import { formatLocus, SEGREGATION_MODE_LABELS } from './smallVariantResultUtils';
import ReadOnlyNote from '../../components/ReadOnlyNote';
import { READ_ONLY_HINT, useFamilyReadOnly } from '../../lib/familyAccess';

const CLASS_TAG_KEYS: readonly string[] = ACMG_CLASSIFICATION_TAG_KEYS;
const isClassTag = (tagKey: string) => CLASS_TAG_KEYS.includes(tagKey);
// No tag option: the class tags are the class boxes, and the VUS tier tags are the ACMG
// classification's, which sets them (the server keeps a small variant's as it gives them).
const ACMG_OWNED_TAG_KEYS: readonly string[] = ACMG_AUTO_MANAGED_TAG_KEYS;
const isTagOption = (tag: SmallVariantTagDefinition) => !ACMG_OWNED_TAG_KEYS.includes(tag.key);

// The fields of a small or structural variant the dialog reads.
type ReviewableVariant = Pick<
  SmallVariant,
  | 'id'
  | 'chr'
  | 'start'
  | 'end'
  | 'type'
  | 'gene'
  | 'gene_id'
  | 'hgvsp'
  | 'hgvsc'
  | 'effect'
  | 'alpha_missense_class'
  | 'alpha_missense_pathogenicity'
  | 'gene_pli'
  | 'gene_missense_z'
  | 'review'
  | 'priority'
> &
  Partial<Pick<SmallVariant, 'earlier_classifications'>>;

type SmallVariantReviewDialogProps = {
  familyId?: string;
  members: { sample_id: string }[];
  projectId?: string;
  variant: ReviewableVariant;
  tags: SmallVariantTagDefinition[];
  onClose: () => void;
  onSave: (payload: SmallVariantReviewSavePayload) => Promise<void>;
  isPending?: boolean;
  errorMessage?: string | null;
};

function PriorityBreakdown({
  priority,
  variant,
}: {
  priority: SmallVariantPriority;
  variant: ReviewableVariant;
}) {
  const modes = priority.segregation_modes
    .map((mode) => SEGREGATION_MODE_LABELS[mode] || mode)
    .join(', ');
  const constraintBits = [
    variant.alpha_missense_class
      ? `AlphaMissense ${variant.alpha_missense_class.replace(/_/g, ' ')}${
          typeof variant.alpha_missense_pathogenicity === 'number'
            ? ` (${variant.alpha_missense_pathogenicity.toFixed(2)})`
            : ''
        }`
      : null,
    typeof variant.gene_pli === 'number' ? `gene pLI ${variant.gene_pli.toFixed(2)}` : null,
    typeof variant.gene_missense_z === 'number'
      ? `missense Z ${variant.gene_missense_z.toFixed(2)}`
      : null,
  ].filter(Boolean);
  return (
    <section className="variant-review-modal-section">
      <div className="variant-review-note-header">
        <p className="analysis-section-title">
          Priority score {priority.combined_score.toFixed(2)}
          {priority.rank ? ` · rank ${priority.rank}` : ''}
        </p>
        <p className="table-subtle">
          Exomiser-style: variant impact + rarity + segregation, ranked by gene–phenotype
          match.
        </p>
      </div>
      <div className="variant-priority-grid">
        <div>
          <span className="variant-priority-label">Variant</span>
          <span className="variant-priority-value">{priority.variant_score.toFixed(2)}</span>
        </div>
        <div>
          <span className="variant-priority-label">Pathogenicity</span>
          <span className="variant-priority-value">
            {priority.pathogenicity_score.toFixed(2)}
          </span>
        </div>
        <div>
          <span className="variant-priority-label">Rarity</span>
          <span className="variant-priority-value">{priority.frequency_score.toFixed(2)}</span>
        </div>
        <div>
          <span className="variant-priority-label">Phenotype</span>
          <span className="variant-priority-value">
            {typeof priority.phenotype_score === 'number'
              ? priority.phenotype_score.toFixed(2)
              : 'n/a'}
          </span>
        </div>
      </div>
      {modes ? (
        <p className="table-subtle">Compatible inheritance: {modes}</p>
      ) : priority.segregation_weight >= 1 ? (
        <p className="table-subtle">
          Segregation not evaluated (no affected individuals flagged).
        </p>
      ) : (
        <p className="table-subtle">No compatible inheritance mode for the pedigree.</p>
      )}
      {constraintBits.length ? (
        <p className="table-subtle">{constraintBits.join(' · ')}</p>
      ) : null}
      {priority.phenotype_matches.length ? (
        <p className="table-subtle">
          Phenotype match{priority.phenotype_gene ? ` (${priority.phenotype_gene})` : ''}:{' '}
          {priority.phenotype_matches.map((m) => m.label || m.hpo_id).join(', ')}
        </p>
      ) : typeof priority.phenotype_score !== 'number' ? (
        <p className="table-subtle">No Monarch phenotype data for this gene.</p>
      ) : null}
    </section>
  );
}

export default function SmallVariantReviewDialog({
  variant,
  tags,
  onClose,
  onSave,
  isPending = false,
  errorMessage = null,
}: SmallVariantReviewDialogProps) {
  // A reader in the family's projects sees the review but cannot change it.
  const readOnly = useFamilyReadOnly();
  const [classificationTagKey, setClassificationTagKey] = useState('');
  // The class shown when the dialog opened, to tell a classification left alone from one
  // the user changed.
  const [shownClassificationTagKey, setShownClassificationTagKey] = useState('');
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [note, setNote] = useState('');
  const [differenceReason, setDifferenceReason] = useState('');
  const [classifiedFor, setClassifiedFor] = useState<ClassifiedFor | null>(null);

  useEffect(() => {
    // The class the review shows on the page, by the one rule: a class word in its
    // text before its class tag ("VUS" beside the tag of class 4 shows class 3, and opens so).
    const variantClassificationTagKey = getReviewClassTagKey(
      variant.review?.classification,
      variant.review?.tags,
    );
    setClassificationTagKey(variantClassificationTagKey);
    setShownClassificationTagKey(variantClassificationTagKey);
    // The class tags are the class boxes, not tag options: the save keeps or replaces them all.
    setSelectedTags(normalizeTagKeys((variant.review?.tags || []).filter((tag) => !isClassTag(tag))));
    setNote(variant.review?.note || '');
    setClassifiedFor(variant.review?.classified_for ?? null);
  }, [variant]);

  const classificationOptions = ACMG_CLASSIFICATION_TAGS.map((option) => ({
    value: option.key,
    label: option.label,
  }));
  const sortedTagDefinitions = sortTagDefinitions(addableTagDefinitions(tags));
  const standardTagOptions = sortedTagDefinitions
    .filter(isTagOption)
    .filter((tag) => !tag.is_custom)
    .map((tag) => ({
      value: tag.key,
      label: tag.label,
    }));
  const customTagOptions = sortedTagDefinitions
    .filter(isTagOption)
    .filter((tag) => tag.is_custom)
    .map((tag) => ({
      value: tag.key,
      label: tag.label,
    }));
  // A tag the review holds that no option offers, a deleted tag above all: listed, marked,
  // so it can be unticked. Left ticked the save keeps it; no save adds it to a review anew.
  const reviewHeldTagOptions = heldTagOptions(variant.review?.tags || [], tags, [
    ...ACMG_OWNED_TAG_KEYS,
    ...standardTagOptions.map((option) => option.value),
    ...customTagOptions.map((option) => option.value),
  ]);
  const customColumnOptions = [...customTagOptions, ...reviewHeldTagOptions];

  const toggleTag = (
    key: string,
    selected: string[],
    setSelected: (tags: string[]) => void,
  ) => {
    const next = new Set(selected);
    if (next.has(key)) {
      next.delete(key);
    } else {
      next.add(key);
    }
    setSelected(normalizeTagKeys(next));
  };

  const classLeftAlone = classificationTagKey === shownClassificationTagKey;
  // The class the save leaves the variant: '' for none.
  const nextClass = classLeftAlone
    ? normalizeReviewClassification(variant.review?.classification, variant.review?.tags)
    : getClassificationLabelFromTagKey(classificationTagKey);

  const handleSave = async () => {
    try {
      // Left alone, the class goes back as stored, its text and its class tags, as a
      // quick tag toggle sends it: a save of the tags or the note changes no classification. So
      // does a stored label the class boxes cannot show (the ClinGen CNV dialog writes one
      // without a class tag); left out, the save would erase it. A class the user chose, or
      // cleared, replaces the text and every class tag, so the review then shows that class:
      // a milder class tag kept beside it would not show, a more severe one would.
      const heldClassTags = (variant.review?.tags || []).filter(isClassTag);
      const combinedTags = normalizeTagKeys(
        [...selectedTags, ...(classLeftAlone ? heldClassTags : [classificationTagKey])].filter(Boolean),
      );
      const payload: SmallVariantReviewSavePayload = {
        classification: classLeftAlone
          ? variant.review?.classification || undefined
          : // The class the user ticked, or an explicit clear when they unticked the class shown.
            getClassificationLabelFromTagKey(classificationTagKey) || null,
        tags: combinedTags,
        note: note.trim() || undefined,
        class_difference_reason: differenceReason.trim() || undefined,
        classified_for: classifiedFor,
      };
      await onSave(payload);
    } catch {
      // Parent keeps the dialog open and surfaces the error.
    }
  };

  // Escape, focus trap, and a check before unsaved input is discarded.
  const dialog = useModalDialog({
    onClose,
    discardMessage: 'Discard your unsaved changes to this review?',
  });

  return (
    <div className="modal-backdrop" role="presentation" {...dialog.backdropProps}>
      <div
        className="modal-surface surface-card variant-review-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="small-variant-review-title"
        ref={dialog.dialogRef}
        tabIndex={-1}
        {...dialog.surfaceProps}
      >
        <div className="variant-review-modal-header">
          <div className="variant-review-modal-summary">
            <p className="page-kicker">Variant review</p>
            <h2 id="small-variant-review-title" className="catalog-card-title">
              {variant.gene || variant.gene_id || 'Intergenic variant'}
            </h2>
            <p className="variant-review-modal-subtitle">
              {formatLocus(variant)} · {variant.hgvsp || variant.hgvsc || variant.effect || variant.type}
            </p>
          </div>
          <button type="button" className="button-secondary" onClick={dialog.requestClose}>
            Close
          </button>
        </div>

        <div className="variant-review-modal-body">
          {errorMessage ? (
            <div className="variant-workspace-feedback variant-workspace-feedback--error">
              {errorMessage}
            </div>
          ) : null}

          <EarlierClassifications earlier={variant.earlier_classifications} open />

          {variant.priority ? (
            <PriorityBreakdown priority={variant.priority} variant={variant} />
          ) : null}

          <section className="variant-review-modal-section">
            <div className="variant-review-note-header">
              <p className="analysis-section-title">Variant-level review</p>
              <p className="table-subtle">Tags and note.</p>
            </div>
            <div className="variant-review-curation-columns">
              <div className="variant-review-tag-column">
                <p className="variant-annotation-impact-title">Classification</p>
                <div className="variant-review-tag-list">
                  {classificationOptions.map((option) => (
                    <label key={option.value} className="analysis-checkbox variant-compact-checkbox">
                      <input
                        type="checkbox"
                        checked={classificationTagKey === option.value}
                        onChange={() =>
                          setClassificationTagKey((current) =>
                            current === option.value ? '' : option.value,
                          )
                        }
                      />
                      {option.label}
                    </label>
                  ))}
                </div>
              </div>
              <div className="variant-review-tag-column">
                <p className="variant-annotation-impact-title">Standard tags</p>
                <div className="variant-review-tag-list">
                  {standardTagOptions.map((option) => (
                    <label key={option.value} className="analysis-checkbox variant-compact-checkbox">
                      <input
                        type="checkbox"
                        checked={selectedTags.includes(option.value)}
                        onChange={() => toggleTag(option.value, selectedTags, setSelectedTags)}
                      />
                      {option.label}
                    </label>
                  ))}
                </div>
              </div>
              <div className="variant-review-tag-column">
                <p className="variant-annotation-impact-title">Custom tags</p>
                {customColumnOptions.length ? (
                  <div className="variant-review-tag-list">
                    {customColumnOptions.map((option) => (
                      <label key={option.value} className="analysis-checkbox variant-compact-checkbox">
                        <input
                          type="checkbox"
                          checked={selectedTags.includes(option.value)}
                          onChange={() => toggleTag(option.value, selectedTags, setSelectedTags)}
                        />
                        {option.label}
                      </label>
                    ))}
                  </div>
                ) : (
                  <p className="table-subtle">No custom tags available.</p>
                )}
              </div>
            </div>
            <ClassifiedForFields
              gene={variant.gene}
              earlier={variant.earlier_classifications}
              nextClass={nextClass}
              value={classifiedFor}
              onChange={setClassifiedFor}
            />
            <textarea
              className="variant-review-textarea"
              value={note}
              onChange={(event) => setNote(event.target.value)}
              rows={3}
              placeholder="Note or rationale"
            />
            <ClassDifferenceReason
              earlier={variant.earlier_classifications}
              shownClass={getClassificationLabelFromTagKey(shownClassificationTagKey)}
              nextClass={getClassificationLabelFromTagKey(classificationTagKey)}
              reason={differenceReason}
              onChange={setDifferenceReason}
            />
          </section>
        </div>

        {readOnly ? <ReadOnlyNote /> : null}
        <div className="variant-search-actions variant-review-modal-actions">
          <button
            type="button"
            className="button-secondary"
            onClick={() => {
              setClassificationTagKey('');
              setSelectedTags([]);
              setNote('');
              setClassifiedFor(null);
            }}
          >
            Clear
          </button>
          <button
            type="button"
            className="form-button"
            onClick={() => {
              void handleSave();
            }}
            disabled={readOnly || isPending}
            title={readOnly ? READ_ONLY_HINT : undefined}
          >
            {isPending ? 'Saving…' : 'Save review'}
          </button>
        </div>
      </div>
    </div>
  );
}
