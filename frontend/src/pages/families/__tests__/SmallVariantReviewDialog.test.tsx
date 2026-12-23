import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import SmallVariantReviewDialog from '../SmallVariantReviewDialog';
import { FamilyReadOnlyContext } from '../../../lib/familyAccess';
import type {
  SmallVariantReview,
  SmallVariantReviewSavePayload,
  SmallVariantTagDefinition,
} from '../smallVariantTypes';
import {
  ACMG_CLASSIFICATION_TAGS,
  REVIEW_CLASSIFICATION_OPTIONS,
} from '../smallVariantTags';
import { review as reviewOf, smallVariant } from '../../../test/variants';
import { renderWithQueries } from '../../../test/renderWithQueries';
import reviewClassCases from './fixtures/review-class-cases.json';

// The gene's conditions, which the dialog offers: none unless a test gives them.
vi.mock('../../../lib/api', () => ({ default: { get: vi.fn(async () => ({ data: [] })) } }));

// The review dialog is the tag and note editor for small and structural variants. It
// shows a classification as one of the ACMG class boxes; a stored label it cannot show
// (the ClinGen CNV dialog writes "Pathogenic - class 5" without a class tag) must survive
// a save in which the user leaves the classification alone.

const saveWith = async (
  review: Partial<SmallVariantReview>,
  act: () => void = () => undefined,
): Promise<SmallVariantReviewSavePayload> => {
  let saved: SmallVariantReviewSavePayload | undefined;
  const onSave = vi.fn(async (payload: SmallVariantReviewSavePayload) => {
    saved = payload;
  });
  renderWithQueries(
    <SmallVariantReviewDialog
      members={[]}
      variant={smallVariant({
        id: 'sv1',
        chr: 'chr1',
        start: 1000,
        end: 250000,
        type: 'DEL',
        review: reviewOf({ variant_id: 'sv1', ...review }),
      })}
      tags={[]}
      onClose={vi.fn()}
      onSave={onSave}
    />,
  );
  act();
  fireEvent.click(screen.getByRole('button', { name: /save review/i }));
  await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
  return saved!;
};

const box = (label: string) => screen.getByRole('checkbox', { name: label });

describe('SmallVariantReviewDialog classification', () => {
  it('keeps a stored label it cannot show when the classification is left alone', async () => {
    const payload = await saveWith({
      classification: 'Pathogenic - class 5',
      tags: ['report'],
      note: 'scored with ClinGen',
    });
    expect(payload.classification).toBe('Pathogenic - class 5');
    expect(payload.tags).toEqual(['report']); // no class tag is added
    expect(payload.note).toBe('scored with ClinGen');
  });

  it('keeps that label when a class box is ticked and unticked again', async () => {
    const payload = await saveWith({ classification: 'Pathogenic - class 5' }, () => {
      fireEvent.click(box('VUS - class 3'));
      fireEvent.click(box('VUS - class 3'));
    });
    expect(payload.classification).toBe('Pathogenic - class 5');
    expect(payload.tags).toEqual([]);
  });

  it('replaces it with the class the user ticks', async () => {
    const payload = await saveWith({ classification: 'Pathogenic - class 5' }, () =>
      fireEvent.click(box('Likely pathogenic - class 4')),
    );
    expect(payload.classification).toBe('Likely pathogenic - class 4');
    expect(payload.tags).toEqual(['acmg_class_4']);
  });

  it('keeps a class shown from its tag as it is', async () => {
    const payload = await saveWith({
      classification: 'Likely pathogenic - class 4',
      tags: ['acmg_class_4', 'report'],
    });
    expect(payload.classification).toBe('Likely pathogenic - class 4');
    expect(payload.tags).toEqual(['acmg_class_4', 'report']);
  });

  it('sends an explicit clear when the user unticks the class shown', async () => {
    const payload = await saveWith(
      { classification: 'Likely pathogenic - class 4', tags: ['acmg_class_4'] },
      () => fireEvent.click(box('Likely pathogenic - class 4')),
    );
    expect(payload).toHaveProperty('classification', null);
    expect(payload.tags).toEqual([]);
  });

  it('sends no classification for a review that has none', async () => {
    const payload = await saveWith({ note: 'just a note' });
    expect(payload.classification).toBeUndefined();
  });
});

// The dialog opens on the class the review shows on the page, by the one rule (a class
// word in the text before a class tag), and changes the classification only when the user
// chooses another class: a review of text "VUS" beside the tag of class 4, shown as class 3,
// opens on class 3, and its save, the class left alone, sends the text and tags back as stored.
// A chosen class replaces every class tag, so the review shows it, and a cleared class takes
// every class tag off.
describe('SmallVariantReviewDialog opens on the class the review shows', () => {
  const ticked = () =>
    ACMG_CLASSIFICATION_TAGS.map((option) => option.label).filter((label) =>
      (box(label) as HTMLInputElement).checked,
    );

  it.each(reviewClassCases.cases)('ticks the class shown: $why', ({ classification, tags, shown }) => {
    renderWithQueries(
      <SmallVariantReviewDialog
        members={[]}
        variant={smallVariant({
          id: '1-1000-A-G',
          chr: '1',
          start: 1000,
          end: 1000,
          type: 'SNV',
          review: reviewOf({ variant_id: '1-1000-A-G', classification, tags }),
        })}
        tags={[]}
        onClose={vi.fn()}
        onSave={vi.fn()}
      />,
    );
    // The box of the class shown; text shown as stored ticks none (as a label stored without its
    // class tag, above).
    const classLabels: readonly string[] = REVIEW_CLASSIFICATION_OPTIONS;
    expect(ticked()).toEqual(classLabels.includes(shown) ? [shown] : []);
  });

  it('sends the text and the class tags back as stored when the class is left alone', async () => {
    const payload = await saveWith(
      { classification: 'VUS', tags: ['acmg_class_4', 'report'], note: 'first' },
      () => fireEvent.change(screen.getByRole('textbox'), { target: { value: 'second' } }),
    );
    expect(payload).toEqual({
      classification: 'VUS',
      classified_for: null,
      tags: ['acmg_class_4', 'report'],
      note: 'second',
    });
  });

  it('adds no text to a review classified by its class tag alone when the class is left alone', async () => {
    const payload = await saveWith({ classification: null, tags: ['acmg_class_4', 'acmg_vus_hot'] });
    expect(payload.classification).toBeUndefined();
    expect(payload.tags).toEqual(['acmg_class_4', 'acmg_vus_hot']);
  });

  it('replaces every class tag with the class the user chooses, so the review shows it', async () => {
    const payload = await saveWith({ classification: null, tags: ['acmg_class_4', 'acmg_class_5', 'report'] }, () =>
      fireEvent.click(box('VUS - class 3')),
    );
    expect(payload.classification).toBe('VUS - class 3');
    expect(payload.tags).toEqual(['acmg_class_3', 'report']);
  });

  it('takes every class tag off when the user unticks the class shown', async () => {
    const payload = await saveWith({ classification: 'VUS', tags: ['acmg_class_4', 'acmg_vus_warm'] }, () =>
      fireEvent.click(box('VUS - class 3')),
    );
    expect(payload).toHaveProperty('classification', null);
    expect(payload.tags).toEqual(['acmg_vus_warm']); // a VUS tier is the ACMG classification's, kept
  });
});

// A deleted custom tag stays on the reviews that hold it. The tag lists serve it flagged
// inactive; the dialog lists it, marked, where the review holds it, so it can be removed,
// and offers it to no other review.
const tagDefinition = (
  key: string,
  label: string,
  fields: Partial<SmallVariantTagDefinition> = {},
): SmallVariantTagDefinition => ({
  key,
  label,
  description: null,
  group: 'custom',
  color: '#336699',
  sort_order: 500,
  scope: 'global',
  project_id: null,
  shared_project_ids: [],
  is_custom: true,
  is_active: true,
  ...fields,
});

const TAG_DEFINITIONS: SmallVariantTagDefinition[] = [
  tagDefinition('review', 'Review', { group: 'collaboration', scope: 'system', is_custom: false }),
  tagDefinition('report', 'Report', { group: 'collaboration', scope: 'system', is_custom: false }),
  tagDefinition('needs_segregation', 'Needs segregation'),
  tagDefinition('probe_x', 'Probe X', { is_active: false }),
];

const renderWithTags = (reviewTags: string[], tagDefinitions = TAG_DEFINITIONS) => {
  const onSave = vi.fn(async (payload: SmallVariantReviewSavePayload) => {
    void payload;
  });
  renderWithQueries(
    <SmallVariantReviewDialog
      members={[]}
      variant={smallVariant({
        id: '1-1000-A-G',
        chr: '1',
        start: 1000,
        end: 1000,
        type: 'SNV',
        review: reviewOf({ variant_id: '1-1000-A-G', tags: reviewTags }),
      })}
      tags={tagDefinitions}
      onClose={vi.fn()}
      onSave={onSave}
    />,
  );
  const save = async (): Promise<SmallVariantReviewSavePayload> => {
    fireEvent.click(screen.getByRole('button', { name: /save review/i }));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    return onSave.mock.calls[0][0];
  };
  return { save };
};

describe('SmallVariantReviewDialog deleted tags', () => {
  it('lists a deleted tag the review holds, marked and ticked, and keeps it on save', async () => {
    const { save } = renderWithTags(['probe_x', 'report']);
    expect(box('Probe X (deleted)')).toBeChecked();
    expect(box('Needs segregation')).not.toBeChecked();
    expect((await save()).tags).toEqual(['probe_x', 'report']);
  });

  it('removes a deleted tag the user unticks', async () => {
    const { save } = renderWithTags(['probe_x', 'report']);
    fireEvent.click(box('Probe X (deleted)'));
    expect((await save()).tags).toEqual(['report']);
  });

  it('offers a deleted tag to no review that does not hold it', () => {
    renderWithTags(['report']);
    expect(screen.queryByRole('checkbox', { name: /Probe X/ })).toBeNull();
    expect(box('Needs segregation')).not.toBeChecked();
  });

  it('lists a key the tag list does not hold as it is, so it can be removed', async () => {
    const { save } = renderWithTags(['other_key', 'report']);
    expect(box('other_key')).toBeChecked();
    fireEvent.click(box('other_key'));
    expect((await save()).tags).toEqual(['report']);
  });

  it('offers no VUS tier tag, nor lists a held one to untick: the ACMG classification sets them', async () => {
    const tierTag = tagDefinition('acmg_vus_hot', 'VUS — hot', {
      group: 'classification',
      scope: 'system',
      is_custom: false,
    });
    const { save } = renderWithTags(['acmg_vus_hot', 'report'], [...TAG_DEFINITIONS, tierTag]);
    expect(screen.queryByRole('checkbox', { name: /VUS — hot|acmg_vus_hot/ })).toBeNull();
    expect((await save()).tags).toEqual(['acmg_vus_hot', 'report']);
  });

  it('lists no held tag while the tag list is still loading', () => {
    renderWithTags(['probe_x', 'report'], []);
    expect(screen.queryByRole('checkbox', { name: /probe_x|Probe X/ })).toBeNull();
  });
});

// A reader in the family's projects reads the review but cannot save it.
describe('SmallVariantReviewDialog for a reader', () => {
  const renderDialog = (readOnly: boolean) => {
    const onSave = vi.fn(async () => undefined);
    renderWithQueries(
      <FamilyReadOnlyContext.Provider value={readOnly}>
        <SmallVariantReviewDialog
          members={[]}
          variant={smallVariant({
            id: 'v1',
            chr: 'chr1',
            start: 1000,
            end: 1000,
            type: 'SNV',
            review: reviewOf({ variant_id: 'v1', tags: ['report'], note: 'kept' }),
          })}
          tags={[]}
          onClose={vi.fn()}
          onSave={onSave}
        />
      </FamilyReadOnlyContext.Provider>,
    );
    return onSave;
  };

  it('shows a reader the review, says why it cannot be saved and does not save it', () => {
    const onSave = renderDialog(true);
    expect(screen.getByDisplayValue('kept')).toBeInTheDocument();
    expect(screen.getByRole('note')).toHaveTextContent(/you are a reader in this family/);
    const save = screen.getByRole('button', { name: /save review/i });
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(onSave).not.toHaveBeenCalled();
  });

  it('lets an analyst save it', () => {
    renderDialog(false);
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /save review/i })).toBeEnabled();
  });
});
