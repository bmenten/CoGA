import React, { useEffect, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { AnalysisRequestUpdate } from '../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../lib/apiTypes';
import { getErrorMessage, type ApiErrorLike } from '../../lib/errorMessage';
import { READ_ONLY_HINT } from '../../lib/familyAccess';
import { analysisName, familyAnalyses } from '../../lib/familyAnalyses';
import { familyQueryKey } from '../../lib/useFamilyRecord';

const REQUEST_HINT =
  'The laboratory’s request this analysis answers. Its signed record holds the number, and the family is found by it.';

interface RequestFieldProps {
  label: string;
  held: string | null;
  readOnly: boolean;
  busy: boolean;
  onSave: (request: string | null) => void;
}

/** One analysis's request number, saved when the field is left or Enter is pressed. */
const RequestField: React.FC<RequestFieldProps> = ({ label, held, readOnly, busy, onSave }) => {
  const [draft, setDraft] = useState(held ?? '');
  const save = () => {
    const request = draft.trim() || null;
    if (request !== held) onSave(request);
  };
  return (
    <label className="family-workspace-meta-field">
      <span className="stat-label">{label}</span>
      <input
        type="text"
        className="family-workspace-select"
        maxLength={64}
        placeholder="None"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={save}
        onKeyDown={(event) => {
          if (event.key === 'Enter') event.currentTarget.blur();
        }}
        disabled={readOnly || busy}
        title={readOnly ? READ_ONLY_HINT : REQUEST_HINT}
      />
    </label>
  );
};

/**
 * The laboratory's request number of each of the family's analyses, in the top card of every
 * family page: one field for a family of one analysis or none, one per analysis, named, for a
 * family of several. A save names the number it was made from; one made from a number a colleague
 * has changed since is refused, and the field then shows the number as it is.
 */
const FamilyRequestNumbers: React.FC<{ familyId: string; family: ApiFamilyRecord }> = ({ familyId, family }) => {
  const queryClient = useQueryClient();
  const analyses = familyAnalyses(family.metadata);
  const save = useMutation({
    mutationFn: async (update: AnalysisRequestUpdate) =>
      (await api.put(apiPath`/families/${familyId}/request`, update)).data as ApiFamilyRecord,
    onSuccess: (record) => {
      queryClient.setQueryData(familyQueryKey(familyId), record);
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: ['families'] }),
        queryClient.invalidateQueries({ queryKey: familyQueryKey(familyId, 'clinical-audit') }),
      ]);
    },
    onError: (error: ApiErrorLike) =>
      error.response?.status === 409
        ? queryClient.invalidateQueries({ queryKey: familyQueryKey(familyId), exact: true })
        : undefined,
  });
  // A message is about the family it was shown on.
  const { reset } = save;
  useEffect(() => reset(), [familyId, reset]);

  return (
    <>
      {(analyses.length ? analyses : [null]).map((analysis) => {
        const held = family.requests.find((request) => request.analysis === analysis)?.request_id ?? null;
        return (
          <RequestField
            // Another number of the analysis, whoever saved it, is a new field that shows it.
            key={`${familyId} ${analysis ?? ''} ${held ?? ''}`}
            label={analysis !== null && analyses.length > 1 ? `Request, ${analysisName(analysis)}` : 'Request'}
            held={held}
            readOnly={Boolean(family.read_only)}
            busy={save.isPending}
            onSave={(request) => save.mutate({ analysis, request_id: request, replaces: held })}
          />
        );
      })}
      {save.isError ? (
        <span className="family-workspace-metadata-status family-workspace-metadata-status--error" role="status">
          {getErrorMessage(save.error, 'The request number could not be saved.')}
        </span>
      ) : null}
    </>
  );
};

export default FamilyRequestNumbers;
