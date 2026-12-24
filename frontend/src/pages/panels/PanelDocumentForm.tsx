import React, { useState } from 'react';
import { useMutation } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { GenePanelUpdate } from '../../lib/apiSchema.generated';
import type { GenePanel } from '../../lib/apiTypes';
import { getErrorMessage } from '../../lib/errorMessage';
import { useUnsavedWork } from '../../lib/unsavedWork';

/** The two fields that name the quality handbook's document a local panel is laid down in. */
export const PanelDocumentFields: React.FC<{
  number: string;
  version: string;
  onNumber: (value: string) => void;
  onVersion: (value: string) => void;
}> = ({ number, version, onNumber, onVersion }) => (
  <>
    <label className="field-label">
      <span>Document number (optional)</span>
      <input value={number} maxLength={64} onChange={(event) => onNumber(event.target.value)} />
    </label>
    <label className="field-label">
      <span>Document version (optional)</span>
      <input value={version} maxLength={64} onChange={(event) => onVersion(event.target.value)} />
    </label>
  </>
);

/** The document of a local panel, saved as the panel's next version with its genes as they are. Given
 * the panel's `key`ed version, it opens on what that version holds. */
const PanelDocumentForm: React.FC<{ panel: GenePanel; onSaved: () => Promise<unknown> }> = ({ panel, onSaved }) => {
  const [number, setNumber] = useState(panel.external_id ?? '');
  const [version, setVersion] = useState(panel.external_version ?? '');
  const changed = number.trim() !== (panel.external_id ?? '') || version.trim() !== (panel.external_version ?? '');
  useUnsavedWork(() => changed);
  const save = useMutation({
    mutationFn: async () => {
      const update: GenePanelUpdate = {
        genes: panel.genes,
        external_id: number.trim() || null,
        external_version: version.trim() || null,
        expected_version: panel.version ?? 1,
      };
      await api.put(apiPath`/panels/${panel.id}`, update);
    },
    onSuccess: onSaved,
  });
  return (
    <form
      className="analysis-toolbar items-end"
      aria-label="Quality handbook document"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <PanelDocumentFields number={number} version={version} onNumber={setNumber} onVersion={setVersion} />
      <button type="submit" className="button-secondary" disabled={!changed || save.isPending}>
        Save the document as version {(panel.version ?? 1) + 1}
      </button>
      {save.isError ? (
        <p className="status-note status-note--error" role="alert">
          {getErrorMessage(save.error, 'The document could not be saved.')}
        </p>
      ) : null}
    </form>
  );
};

export default PanelDocumentForm;
