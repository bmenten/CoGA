import { useEffect } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { ApiFamilyRecord } from '../../lib/apiTypes';
import type { ApiErrorLike } from '../../lib/errorMessage';
import { familyQueryKey } from '../../lib/useFamilyRecord';

/**
 * A save of one part of the family's record (`PUT /families/{id}/{part}`), answered with the record,
 * which is then shown; the family lists, the clinical audit trail and `alsoRead`, the family's queries
 * that part changes, are read again. A save made from a record a colleague has changed since is
 * refused, and the record is then read again. Its message is about the family it was shown on.
 */
const useFamilyRecordSave = <Update,>(familyId: string, part: string, alsoRead: readonly string[] = []) => {
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: async (update: Update) =>
      (await api.put(apiPath`/families/${familyId}/${part}`, update)).data as ApiFamilyRecord,
    onSuccess: (record) => {
      queryClient.setQueryData(familyQueryKey(familyId), record);
      return Promise.all(
        [['families'], ...['clinical-audit', ...alsoRead].map((query) => familyQueryKey(familyId, query))].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      );
    },
    onError: (error: ApiErrorLike) =>
      error.response?.status === 409
        ? queryClient.invalidateQueries({ queryKey: familyQueryKey(familyId), exact: true })
        : undefined,
  });
  const { reset } = save;
  useEffect(() => reset(), [familyId, reset]);
  return save;
};

export default useFamilyRecordSave;
