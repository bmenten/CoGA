import React, { useState } from 'react';

import type { RequestedPanelOut, RequestedPanelsUpdate } from '../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../lib/apiTypes';
import { getErrorMessage } from '../../lib/errorMessage';
import { READ_ONLY_HINT } from '../../lib/familyAccess';
import { analysisName, analysisTypeOf } from '../../lib/familyAnalyses';
import { usePanels } from '../../lib/panels';
import { panelVersionWords, requestedPanelAnalyses, requestedPanelsOf } from '../../lib/requestedPanels';
import { CARRIER_SCREENING_ANALYSIS_TYPE } from './carrierCouple';
import useFamilyRecordSave from './useFamilyRecordSave';

const PANELS_HINT =
  'The gene panel this analysis was asked to be read on. The variant pages open on it, and the signed record holds its version.';
// What else shows the panels or what was searched of them.
const SHOWN_BY = ['requested-panels', 'couple-screen', 'report-signout-check'];

/** The panels to pick from, read once someone adds one: no family page asks for the whole list. */
const PanelPicker: React.FC<{ label: string; held: string[]; onPick: (panelId: string) => void; onLeave: () => void }> = ({
  label,
  held,
  onPick,
  onLeave,
}) => {
  const { data: panels, isError } = usePanels();
  return (
    <select
      className="family-workspace-select"
      aria-label={`${label}: add one`}
      // It takes the place of the button that opened it.
      // eslint-disable-next-line jsx-a11y/no-autofocus
      autoFocus
      value=""
      onChange={(event) => onPick(event.target.value)}
      onBlur={onLeave}
      title={PANELS_HINT}
    >
      <option value="">{isError ? 'The gene panels could not be read' : panels ? 'Choose a panel' : 'Loading…'}</option>
      {panels
        ?.filter((panel) => !held.includes(panel.id))
        .map((panel) => (
          <option key={panel.id} value={panel.id}>
            {panel.name}
          </option>
        ))}
    </select>
  );
};

interface AnalysisPanelsProps {
  label: string;
  requested: RequestedPanelOut[];
  /** Whether another panel may be requested beside these. */
  takesOneMore: boolean;
  readOnly: boolean;
  busy: boolean;
  onSave: (panelIds: string[]) => void;
}

/** The panels of one analysis. */
const AnalysisPanels: React.FC<AnalysisPanelsProps> = ({ label, requested, takesOneMore, readOnly, busy, onSave }) => {
  const [adding, setAdding] = useState(false);
  const held = requested.map((panel) => panel.panel_id);
  const save = (panelIds: string[]) => {
    setAdding(false);
    onSave(panelIds);
  };
  return (
    <div
      className="family-workspace-meta-field"
      role="group"
      aria-label={label}
      title={readOnly ? READ_ONLY_HINT : PANELS_HINT}
    >
      <span className="stat-label">{label}</span>
      {requested.length ? null : <span>None</span>}
      {requested.map((panel) => (
        <span key={panel.panel_id}>
          {panelVersionWords(panel)}{' '}
          {readOnly ? null : (
            <button
              type="button"
              className="button-link no-print"
              aria-label={`Remove the requested panel ${panel.name}`}
              disabled={busy}
              onClick={() => save(held.filter((id) => id !== panel.panel_id))}
            >
              Remove
            </button>
          )}
        </span>
      ))}
      {readOnly || !takesOneMore ? null : adding ? (
        <PanelPicker
          label={label}
          held={held}
          onPick={(panelId) => save([...held, panelId])}
          onLeave={() => setAdding(false)}
        />
      ) : (
        <button
          type="button"
          className="button-link no-print"
          aria-label={`${label}: add a panel`}
          disabled={busy}
          onClick={() => setAdding(true)}
        >
          Add
        </button>
      )}
    </div>
  );
};

/**
 * The gene panels requested for each of the family's analyses, in the top card of every family page:
 * each with its version and gene count, to add and to remove (REQ-DIAG-018). A carrier screen is read
 * on one panel, so it offers no second. Nothing for a PGT or a NIPT.
 */
const FamilyRequestedPanels: React.FC<{ familyId: string; family: ApiFamilyRecord }> = ({ familyId, family }) => {
  const analyses = requestedPanelAnalyses(family);
  const save = useFamilyRecordSave<RequestedPanelsUpdate>(familyId, 'requested-panels', SHOWN_BY);
  return (
    <>
      {analyses.map((analysis) => {
        const requested = requestedPanelsOf(family, analysis);
        return (
          <AnalysisPanels
            key={`${familyId} ${analysis ?? ''}`}
            label={
              analysis !== null && analyses.length > 1 ? `Requested panels, ${analysisName(analysis)}` : 'Requested panels'
            }
            requested={requested}
            takesOneMore={!requested.length || analysisTypeOf(analysis) !== CARRIER_SCREENING_ANALYSIS_TYPE}
            readOnly={Boolean(family.read_only)}
            busy={save.isPending}
            onSave={(panelIds) =>
              save.mutate({ analysis, panel_ids: panelIds, replaces: requested.map((panel) => panel.panel_id) })
            }
          />
        );
      })}
      {save.isError ? (
        <span className="family-workspace-metadata-status family-workspace-metadata-status--error" role="status">
          {getErrorMessage(save.error, 'The requested panels could not be saved.')}
        </span>
      ) : null}
    </>
  );
};

export default FamilyRequestedPanels;
