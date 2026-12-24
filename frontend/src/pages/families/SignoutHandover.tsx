import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type {
  SignoutConcernOut,
  SignoutPreviewOut,
  SignoutReturnRequest,
  SignoutSubmissionOut,
  SignoutSubmissionRequest,
} from '../../lib/apiSchema.generated';
import { formatUtcMinute } from '../../lib/format';
import { SIGNOUT_QUEUE_KEY } from '../../lib/signoutQueue';
import ModalDialog from '../../components/ModalDialog';
import { analysisTypeQuery, apiErrorMessage } from './reportSignoutQueries';
import UnfinishedReviewList from './UnfinishedReviewList';

/** What a sign-out has its signer acknowledge, each with the checks and findings its sentence does not name. */
const ConcernList: React.FC<{
  familyId: string;
  analysis: string | null;
  concerns: readonly SignoutConcernOut[];
}> = ({ familyId, analysis, concerns }) => (
  <ul className="report-signed-list" aria-label="To acknowledge at sign-out">
    {concerns.map((concern) => (
      <li key={concern.gate}>
        {concern.message}
        {concern.details.length ? (
          <ul>
            {concern.details.map((detail) => (
              <li key={detail}>{detail}</li>
            ))}
          </ul>
        ) : null}
        {concern.findings.length ? (
          <UnfinishedReviewList familyId={familyId} analysis={analysis} findings={concern.findings} />
        ) : null}
      </li>
    ))}
  </ul>
);

/** Posts a step of the hand-over, and reads what shows it again. */
const useHandoverStep = <Body,>(familyId: string, path: string, onDone: () => void) => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: Body) => api.post(path, body),
    onSuccess: () => {
      for (const queryKey of [
        ['family', familyId, 'report-signouts'],
        ['family', familyId, 'clinical-audit'],
        SIGNOUT_QUEUE_KEY,
      ]) {
        void queryClient.invalidateQueries({ queryKey });
      }
      onDone();
    },
  });
};

interface DialogProps {
  familyId: string;
  analysis: string | null;
  onClose: () => void;
}

const SubmitDialog: React.FC<DialogProps> = ({ familyId, analysis, onClose }) => {
  const preview = useQuery<SignoutPreviewOut>({
    queryKey: ['family', familyId, 'sign-out-preview', analysis],
    // What the sign-out would ask now, never what it asked before.
    gcTime: 0,
    staleTime: 0,
    retry: false,
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/report/sign-out-preview${analysisTypeQuery(analysis)}`))
        .data as SignoutPreviewOut,
  });
  const submit = useHandoverStep<SignoutSubmissionRequest>(
    familyId,
    apiPath`/families/${familyId}/report/submission`,
    onClose,
  );
  const failure = preview.error ?? submit.error;
  return (
    <ModalDialog label="Submit for sign-out" className="modal-surface surface-card report-qc-ack-modal" onClose={onClose}>
      <h2 className="report-paragraph">
        <strong>Submit for sign-out</strong>
      </h2>
      {preview.isPending ? (
        <p className="report-paragraph" role="status">
          Running the sign-out’s checks…
        </p>
      ) : null}
      {preview.data ? (
        <p className="report-paragraph">
          {preview.data.concerns.length
            ? 'The sign-out will ask its signer to acknowledge the following, each with a reason. Solve here what you can; what remains is shown to the signer.'
            : 'The sign-out’s checks find nothing to acknowledge.'}
        </p>
      ) : null}
      {preview.data?.concerns.length ? (
        <ConcernList familyId={familyId} analysis={analysis} concerns={preview.data.concerns} />
      ) : null}
      {failure ? (
        <p className="report-signed-warning" role="alert">
          {apiErrorMessage(failure, 'The analysis could not be submitted')}
        </p>
      ) : null}
      <div className="inline-actions modal-actions">
        <button type="button" className="form-button" onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className="form-button"
          disabled={!preview.data || submit.isPending}
          onClick={() => submit.mutate({ analysis_type: analysis })}
        >
          Submit for sign-out
        </button>
      </div>
    </ModalDialog>
  );
};

const ReturnDialog: React.FC<DialogProps> = ({ familyId, analysis, onClose }) => {
  const [reason, setReason] = useState('');
  const sendBack = useHandoverStep<SignoutReturnRequest>(
    familyId,
    apiPath`/families/${familyId}/report/submission/return`,
    onClose,
  );
  return (
    <ModalDialog
      label="Send back"
      className="modal-surface surface-card report-qc-ack-modal"
      closeOnBackdrop={false}
      discardMessage="Discard the reason you have typed?"
      onClose={onClose}
    >
      {(requestClose) => (
        <>
          <h2 className="report-paragraph">
            <strong>Send back</strong>
          </h2>
          <p className="report-paragraph">
            The analysis goes back to who submitted it, with your reason. It is recorded on the family’s audit trail.
          </p>
          <label className="report-footer-label" htmlFor="signout-return-reason">
            Reason (required)
          </label>
          <textarea
            id="signout-return-reason"
            className="variant-review-textarea"
            rows={3}
            maxLength={2000}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
          {sendBack.isError ? (
            <p className="report-signed-warning" role="alert">
              {apiErrorMessage(sendBack.error, 'The analysis could not be sent back')}
            </p>
          ) : null}
          <div className="inline-actions modal-actions">
            <button type="button" className="form-button" onClick={requestClose}>
              Cancel
            </button>
            <button
              type="button"
              className="form-button"
              disabled={!reason.trim() || sendBack.isPending}
              onClick={() => sendBack.mutate({ analysis_type: analysis, reason: reason.trim() })}
            >
              Send back
            </button>
          </div>
        </>
      )}
    </ModalDialog>
  );
};

const SubmissionState: React.FC<{ familyId: string; analysis: string | null; submission: SignoutSubmissionOut }> = ({
  familyId,
  analysis,
  submission,
}) => (
  <>
    <p className="report-signout-line">
      {submission.returned_at
        ? `Sent back by ${submission.returned_by} on ${formatUtcMinute(submission.returned_at)}: ${submission.return_reason}`
        : 'Waiting for sign-out.'}
    </p>
    <p className="report-signout-status">
      Submitted by <strong>{submission.submitted_by}</strong> on {formatUtcMinute(submission.submitted_at)}.
      {submission.changed_at ? (
        <strong> ⚠ Changed since submitted, last on {formatUtcMinute(submission.changed_at)}.</strong>
      ) : null}
    </p>
    {submission.concerns.length ? (
      <details>
        <summary>To acknowledge at sign-out, as submitted ({submission.concerns.length})</summary>
        <ConcernList familyId={familyId} analysis={analysis} concerns={submission.concerns} />
      </details>
    ) : null}
  </>
);

/**
 * The hand-over of the analysis a live report signs out: whether it waits for sign-out, was
 * changed since or sent back, and the steps the user may take. Submitting is optional: the
 * sign-out neither needs nor reads it, and evaluates its own checks again.
 */
const SignoutHandover: React.FC<{
  familyId: string;
  /** The analysis as its signed record names it; null for a family that holds none. */
  analysis: string | null;
  submission: SignoutSubmissionOut | null;
  canSubmit: boolean;
  canSignOut: boolean;
}> = ({ familyId, analysis, submission, canSubmit, canSignOut }) => {
  const [dialog, setDialog] = useState<'submit' | 'return' | null>(null);
  const close = () => setDialog(null);
  if (!submission && !canSubmit) return null;
  return (
    <section
      className={`surface-card report-signout report-signout-${submission?.changed_at || submission?.returned_at ? 'changed' : 'checking'} no-print`}
      aria-label="Sign-out hand-over"
    >
      {submission ? (
        <SubmissionState familyId={familyId} analysis={analysis} submission={submission} />
      ) : (
        <p className="report-signout-status">
          Ready for the supervisor? Submitting puts the analysis in the sign-out queue, with what the sign-out will ask
          to acknowledge.
        </p>
      )}
      <div className="inline-actions">
        {canSubmit ? (
          <button type="button" className="button-secondary" onClick={() => setDialog('submit')}>
            {submission ? 'Submit again' : 'Submit for sign-out'}
          </button>
        ) : null}
        {submission && !submission.returned_at && canSignOut ? (
          <button type="button" className="button-secondary" onClick={() => setDialog('return')}>
            Send back
          </button>
        ) : null}
      </div>
      {dialog === 'submit' ? <SubmitDialog familyId={familyId} analysis={analysis} onClose={close} /> : null}
      {dialog === 'return' ? <ReturnDialog familyId={familyId} analysis={analysis} onClose={close} /> : null}
    </section>
  );
};

export default SignoutHandover;
