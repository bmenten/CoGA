import React, { useState } from 'react';

import QueryFailure from '../../components/QueryFailure';
import { pregnancyOf } from '../../lib/familyAnalyses';
import PregnancyFactsDialog from './PregnancyFactsDialog';
import PregnancyStatement from './PregnancyStatement';
import { useAnalysisPregnancy } from './useAnalysisPregnancy';

/**
 * The line on top of a NIPT's page and of its report: whether its pregnancy lies within the
 * validated population, corrected there by an analyst. Nothing for an analysis of no pregnancy.
 */
const PregnancyLine: React.FC<{ familyId: string; analysis: string | null; readOnly: boolean }> = ({
  familyId,
  analysis,
  readOnly,
}) => {
  const { data, isError, error, refetch } = useAnalysisPregnancy(familyId, analysis);
  const [editing, setEditing] = useState(false);
  const pregnancy = pregnancyOf(analysis);
  if (pregnancy === null) return null;
  if (isError) {
    return (
      <QueryFailure
        what={`what is stated of pregnancy ${pregnancy}`}
        error={error}
        onRetry={() => void refetch()}
        consequence="It is not known whether it lies within the validated population."
      />
    );
  }
  if (!data) return <p className="status-note">Loading what is stated of pregnancy {pregnancy}…</p>;
  return (
    <>
      <PregnancyStatement pregnancy={data}>
        {readOnly ? null : (
          <>
            {' '}
            <button type="button" className="button-link no-print" onClick={() => setEditing(true)}>
              Correct the facts
            </button>
          </>
        )}
      </PregnancyStatement>
      {editing ? (
        <PregnancyFactsDialog familyId={familyId} pregnancy={data} onClose={() => setEditing(false)} />
      ) : null}
    </>
  );
};

export default PregnancyLine;
