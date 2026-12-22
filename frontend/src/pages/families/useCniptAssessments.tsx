import React, { useState } from 'react';
import { useMutation, useQueryClient, type QueryKey } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type {
  CniptAssessmentUpdate,
  CniptSampleResultOut,
  CniptTargetOut,
  FamilyCniptOut,
} from '../../lib/apiSchema.generated';
import { getErrorMessage } from '../../lib/errorMessage';
import { isReviewConflict, withReviewVersion } from '../../lib/reviewConcurrency';
import CniptAssessmentDialog from './CniptAssessmentDialog';
import { describeCniptAssessment } from './cniptResult';

/**
 * An analyst's assessment of the targets of a conventional NIPT: what each target's row shows of
 * it (`cell`), and the dialog that saves it (`dialog`). The save answers the family's results
 * with it, which replace the page's (`queryKey`); an assessment someone else saved meanwhile (409)
 * is read again, so the dialog shows the current one beside what the refusal says.
 */
export function useCniptAssessments({
  familyId,
  params,
  queryKey,
  result,
  readOnly,
}: {
  familyId: string | undefined;
  /** The query of the page's own read: the project and, of a family with several, the analysis. */
  params: Record<string, string>;
  queryKey: QueryKey;
  result: FamilyCniptOut | undefined;
  readOnly: boolean;
}) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState<{ sample: string; target: string } | null>(null);
  const save = useMutation({
    mutationFn: async (payload: CniptAssessmentUpdate) =>
      (await api.put(apiPath`/families/${familyId ?? ''}/cnipt/assessment`, payload, { params })).data as FamilyCniptOut,
    onSuccess: (saved) => {
      // The report reads the same results under a key of its own.
      void queryClient.invalidateQueries({ queryKey: ['family', familyId, 'cnipt'], refetchType: 'none' });
      queryClient.setQueryData(queryKey, saved);
      setOpen(null);
    },
    onError: (failure) => {
      if (isReviewConflict(failure)) void queryClient.invalidateQueries({ queryKey });
    },
  });

  const cell = (sample: CniptSampleResultOut, target: CniptTargetOut): React.ReactNode => (
    <>
      {describeCniptAssessment(sample, target)}{' '}
      {readOnly ? null : (
        <button
          type="button"
          className="variant-review-link"
          onClick={() => {
            save.reset();
            setOpen({ sample: sample.sample_id, target: target.target });
          }}
        >
          {target.assessment ? 'Change' : 'Assess'}
        </button>
      )}
    </>
  );

  const opened = result?.samples
    .find((sample) => sample.sample_id === open?.sample)
    ?.targets.find((target) => target.target === open?.target);
  const dialog =
    open && opened ? (
      <CniptAssessmentDialog
        sampleId={open.sample}
        target={opened}
        isPending={save.isPending}
        errorMessage={save.isError ? getErrorMessage(save.error, 'Unable to save the assessment.') : null}
        onClose={() => setOpen(null)}
        onSave={(assessment, note) =>
          save.mutate(
            withReviewVersion({ sample_id: open.sample, target: open.target, assessment, note }, opened.assessment),
          )
        }
      />
    ) : null;

  return { cell, dialog };
}
