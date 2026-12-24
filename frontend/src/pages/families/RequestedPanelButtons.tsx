import React from 'react';

import type { RequestedPanelOut } from '../../lib/apiSchema.generated';
import { panelVersionWords } from '../../lib/requestedPanels';

/**
 * The line above a variant page's filters that searches one of the panels requested for the analysis,
 * or the Mendeliome, with the other filters as they are (REQ-DIAG-018). The panel the list applies is
 * pressed: none, when it searches another one or the whole genome. Nothing without a requested panel.
 */
const RequestedPanelButtons: React.FC<{
  requested: RequestedPanelOut[];
  mendeliomePanelId: string | undefined;
  applied: string;
  onApply: (panelId: string) => void;
}> = ({ requested, mendeliomePanelId, applied, onApply }) => {
  if (!requested.length) return null;
  const choices = requested.map((panel) => ({ id: panel.panel_id, label: panel.name, title: panelVersionWords(panel) }));
  if (mendeliomePanelId && !choices.some((choice) => choice.id === mendeliomePanelId)) {
    choices.push({ id: mendeliomePanelId, label: 'Mendeliome', title: 'Every gene of the Mendeliome panel' });
  }
  return (
    <div className="compact-toolbar" role="group" aria-label="Requested panels to search">
      <span className="stat-label">Requested panels</span>
      {choices.map(({ id, label, title }) => (
        <button
          key={id}
          type="button"
          className={`variant-quick-toggle${applied === id ? ' variant-quick-toggle--active' : ''}`}
          aria-pressed={applied === id}
          title={title}
          onClick={() => onApply(id)}
        >
          {label}
        </button>
      ))}
    </div>
  );
};

export default RequestedPanelButtons;
