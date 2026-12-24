import React, { useId, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import ModalDialog from '../../components/ModalDialog';
import PregnancyFactsFields from '../../components/PregnancyFactsFields';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { PregnancyFactsUpdate, PregnancyOut } from '../../lib/apiSchema.generated';
import { getErrorMessage, type ApiErrorLike } from '../../lib/errorMessage';
import { analysisName } from '../../lib/familyAnalyses';
import { isGestationalAge, samePregnancyFacts } from '../../lib/pregnancyFacts';
import { familyQueryKey } from '../../lib/useFamilyRecord';
import { analysisPregnancyKey } from './useAnalysisPregnancy';

/**
 * An analyst's correction of what is stated of a NIPT's pregnancy. A save names the facts the
 * dialog opened with: one made from facts a colleague has changed since is refused, and the page
 * behind it then shows them as they are.
 */
const PregnancyFactsDialog: React.FC<{ familyId: string; pregnancy: PregnancyOut; onClose: () => void }> = ({
  familyId,
  pregnancy,
  onClose,
}) => {
  const headingId = useId();
  const queryClient = useQueryClient();
  const { analysis } = pregnancy;
  const [replaces] = useState(pregnancy.facts);
  const [facts, setFacts] = useState(pregnancy.facts);
  const changed = !samePregnancyFacts(facts, replaces);
  const save = useMutation({
    mutationFn: async (update: PregnancyFactsUpdate) =>
      (await api.put<PregnancyOut>(apiPath`/families/${familyId}/pregnancy`, update)).data,
    onSuccess: (saved) => {
      queryClient.setQueryData(analysisPregnancyKey(familyId, analysis), saved);
      onClose();
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: familyQueryKey(familyId, 'clinical-audit') }),
        // Whether the live content is still what was signed.
        queryClient.invalidateQueries({ queryKey: familyQueryKey(familyId, 'report-signout-check') }),
      ]);
    },
    onError: (error: ApiErrorLike) =>
      error.response?.status === 409
        ? queryClient.invalidateQueries({ queryKey: analysisPregnancyKey(familyId, analysis) })
        : undefined,
  });

  return (
    <ModalDialog labelledBy={headingId} onClose={onClose} closeOnBackdrop={false} isDirty={() => changed}>
      {(requestClose) => (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            save.mutate({ analysis, facts, replaces });
          }}
        >
          <div>
            <p className="page-kicker">Facts of the pregnancy</p>
            <h2 id={headingId} className="section-title">
              {analysisName(analysis)}
            </h2>
          </div>
          <PregnancyFactsFields facts={facts} onChange={setFacts} />
          <p className="table-subtle">
            The number of fetuses is the package&apos;s. What you save stays when the analysis is imported again.
          </p>
          {save.isError ? (
            <p className="status-note status-note--error" role="alert">
              {getErrorMessage(save.error, 'The facts of the pregnancy could not be saved.')}
            </p>
          ) : null}
          <div className="inline-actions modal-actions">
            <button type="button" className="button-secondary" onClick={requestClose}>
              Cancel
            </button>
            <button
              type="submit"
              className="form-button"
              disabled={!changed || !isGestationalAge(facts.gestational_age) || save.isPending}
            >
              {save.isPending ? 'Saving…' : 'Save'}
            </button>
          </div>
        </form>
      )}
    </ModalDialog>
  );
};

export default PregnancyFactsDialog;
