import React, { useEffect, useState } from 'react';

import type { CniptTargetOut } from '../../lib/apiSchema.generated';
import { useModalDialog } from '../../lib/useModalDialog';
import {
  CNIPT_ASSESSMENT_LABEL,
  CNIPT_VERDICT_CHIP,
  CNIPT_VERDICT_LABEL,
  cniptTargetLabel,
  type CniptAssessment,
} from './cniptResult';

/** What each assessment means, under its name. */
const MEANING: Record<CniptAssessment, string> = {
  agreed: 'The automatic result stands.',
  maternal_or_mosaic: "The signal is the mother's own, or of a mosaic (placental or fetal).",
  technical_artifact: 'The signal is of the analysis, not of the pregnancy.',
  repeat_needed: 'This plasma does not decide it: repeat the analysis or take a new sample.',
};

/**
 * An analyst's assessment of one target of a conventional NIPT: what they say of the automatic
 * result, which it never changes, and why (needed when they do not agree with it).
 */
const CniptAssessmentDialog: React.FC<{
  sampleId: string;
  target: CniptTargetOut;
  isPending: boolean;
  errorMessage: string | null;
  onClose: () => void;
  /** Saves the assessment; null removes it. */
  onSave: (assessment: CniptAssessment | null, note: string | null) => void;
}> = ({ sampleId, target, isPending, errorMessage, onClose, onSave }) => {
  const made = target.assessment;
  const [assessment, setAssessment] = useState<CniptAssessment | null>(null);
  const [note, setNote] = useState('');
  useEffect(() => {
    setAssessment(made?.assessment ?? null);
    setNote(made?.note ?? '');
  }, [made]);
  const dialog = useModalDialog({ onClose, discardMessage: 'Discard your unsaved assessment?' });
  const says = note.trim() || null;
  const needsNote = assessment !== null && assessment !== 'agreed' && says === null;
  return (
    <div className="modal-backdrop" role="presentation" {...dialog.backdropProps}>
      <div
        className="modal-surface surface-card variant-review-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="cnipt-assessment-title"
        ref={dialog.dialogRef}
        tabIndex={-1}
        {...dialog.surfaceProps}
      >
        <div className="variant-review-modal-header">
          <div className="variant-review-modal-summary">
            <p className="page-kicker">Assessment</p>
            <h2 id="cnipt-assessment-title" className="catalog-card-title">
              {cniptTargetLabel(target.target)} · {sampleId}
            </h2>
            <p className="variant-review-modal-subtitle">
              <span className={CNIPT_VERDICT_CHIP[target.verdict]}>{CNIPT_VERDICT_LABEL[target.verdict]}</span>{' '}
              {target.reasons.join('; ')}
            </p>
          </div>
          <button type="button" className="button-secondary" onClick={dialog.requestClose}>
            Close
          </button>
        </div>
        {errorMessage ? (
          <div className="variant-workspace-feedback variant-workspace-feedback--error" role="alert">
            {errorMessage}
          </div>
        ) : null}
        <div className="variant-review-modal-body">
          <section className="variant-review-modal-section">
            <fieldset className="cnipt-assessment-options">
              <legend className="variant-annotation-impact-title">Assessment</legend>
              {(Object.keys(CNIPT_ASSESSMENT_LABEL) as CniptAssessment[]).map((option) => (
                <label key={option}>
                  <input
                    type="radio"
                    name="cnipt-assessment"
                    checked={assessment === option}
                    onChange={() => setAssessment(option)}
                  />
                  <span>
                    {CNIPT_ASSESSMENT_LABEL[option]}
                    <span className="table-subtle"> {MEANING[option]}</span>
                  </span>
                </label>
              ))}
            </fieldset>
          </section>
          <section className="variant-review-modal-section">
            <label className="variant-annotation-impact-title" htmlFor="cnipt-assessment-note">
              Note
            </label>
            <textarea
              id="cnipt-assessment-note"
              className="variant-review-textarea"
              value={note}
              onChange={(event) => setNote(event.target.value)}
              rows={5}
              placeholder={assessment === null || assessment === 'agreed' ? undefined : 'Why (needed for this assessment)'}
            />
            <p className="table-subtle">
              Your assessment stands beside the automatic result and never changes it. The signed record holds both.
            </p>
          </section>
        </div>
        <div className="variant-search-actions variant-review-modal-actions">
          {made ? (
            <button type="button" className="button-secondary" disabled={isPending} onClick={() => onSave(null, null)}>
              Remove the assessment
            </button>
          ) : null}
          <button
            type="button"
            className="form-button"
            disabled={isPending || assessment === null || needsNote}
            title={needsNote ? 'Say why in the note' : undefined}
            onClick={() => onSave(assessment, says)}
          >
            {isPending ? 'Saving…' : 'Save assessment'}
          </button>
        </div>
      </div>
    </div>
  );
};

export default CniptAssessmentDialog;
