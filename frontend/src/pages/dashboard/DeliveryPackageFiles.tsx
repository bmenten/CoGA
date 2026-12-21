import React, { useId } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type {
  ImportDeliveryOut,
  ImportDeliveryPackageOut,
  ImportDeliveryRevisionOut,
} from '../../lib/apiSchema.generated';
import { formatTimestamp } from '../../lib/format';
import ModalDialog from '../../components/ModalDialog';
import QueryFailure from '../../components/QueryFailure';
import {
  PackageDocument,
  downloadPackage,
  packageJson,
  showValue,
} from './deliveryCorrectionModel';

export const History: React.FC<{ revisions: ImportDeliveryRevisionOut[] }> = ({
  revisions,
}) => (
  <details className="text-sm">
    <summary>Corrections made ({revisions.length})</summary>
    <ol className="space-y-2">
      {revisions.map((revision) => (
        <li key={revision.revision}>
          <div>
            <strong>Revision {revision.revision}</strong> by{' '}
            {revision.created_by_name}, {formatTimestamp(revision.created_at)}:{' '}
            {revision.reason}
          </div>
          <ul className="table-subtle">
            {revision.changes.map((change) => (
              <li key={change.path.join('.')}>
                <code>{change.path.join('.')}</code>: {showValue(change.before)}{' '}
                → {showValue(change.after)}
                {change.kind === 'pipeline_used'
                  ? ' (the pipeline used it)'
                  : ''}
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ol>
  </details>
);

/** A choice among the format's values (shown with spaces for underscores, or by `name`), or
 * among sample IDs (`verbatim`: an ID is shown as it is). */
export const Select: React.FC<{
  label: string;
  value: string;
  options: readonly string[];
  blank?: string;
  verbatim?: boolean;
  name?: (option: string) => string;
  onChange: (value: string) => void;
}> = ({ label, value, options, blank, verbatim = false, name, onChange }) => (
  <select
    aria-label={label}
    value={value}
    onChange={(event) => onChange(event.target.value)}
  >
    {blank !== undefined ? <option value="">{blank}</option> : null}
    {options.map((option) => (
      <option key={option} value={option}>
        {name
          ? name(option)
          : verbatim
            ? option
            : option.replaceAll('_', ' ')}
      </option>
    ))}
  </select>
);

/** The files the import reads that the pipeline's coga-package.json does not list, which CoGA
 * listed in the package itself, with the size and SHA-256 it read. */
export const ProposedFiles: React.FC<{ paths: string[] }> = ({ paths }) =>
  paths.length ? (
    <div className="status-note">
      CoGA listed {paths.length} file(s) the import reads, which the
      pipeline&apos;s coga-package.json does not list, with the size and
      SHA-256 it read:{' '}
      {paths.map((path, index) => (
        <React.Fragment key={path}>
          {index ? ', ' : ''}
          <code>{path}</code>
        </React.Fragment>
      ))}
      . CoGA cannot check that they are what the pipeline made: check them, or
      leave their dataset out.
    </div>
  ) : null;

/** The package as the import would read it now, as coga-package.json: shown and saved. */
export const PackageJson: React.FC<{
  pkg: PackageDocument;
  open?: boolean;
  onEdit?: () => void;
}> = ({ pkg, open = false, onEdit }) => (
  <details className="text-sm" open={open}>
    <summary>The package as coga-package.json</summary>
    <div className="space-y-2">
      <div className="inline-actions">
        <button
          type="button"
          className="button-secondary"
          onClick={() => downloadPackage(pkg)}
        >
          Download coga-package.json
        </button>
        {onEdit ? (
          <button type="button" className="button-secondary" onClick={onEdit}>
            Edit as JSON
          </button>
        ) : null}
      </div>
      <pre className="delivery-package-json">{packageJson(pkg)}</pre>
    </div>
  </details>
);

/** A delivery's package, read once each time a dialog opens: a correction is what the form differs
 * in from the package it was made from, so one kept from before the last correction, or read again
 * under an open form, would undo what was corrected in between. */
export const usePackage = (deliveryId: string) =>
  useQuery<ImportDeliveryPackageOut>({
    queryKey: ['family-import-delivery-package', deliveryId],
    staleTime: Infinity,
    gcTime: 0,
    queryFn: async () =>
      (await api.get(apiPath`/family-imports/deliveries/${deliveryId}/package`))
        .data as ImportDeliveryPackageOut,
  });

/** Shows a delivery's package as coga-package.json, with the corrections made to it, for a
 * delivery no longer corrected (docs/data-import.md, "Correcting a delivery"). */
export const PackageFileDialog: React.FC<{
  delivery: ImportDeliveryOut;
  onClose: () => void;
}> = ({ delivery, onClose }) => {
  const headingId = useId();
  const packageQuery = usePackage(delivery.id);
  const pkg = (packageQuery.data?.package ?? null) as PackageDocument | null;
  return (
    <ModalDialog
      onClose={onClose}
      labelledBy={headingId}
      className="modal-surface surface-card delivery-correction-modal"
      confirmDiscard={false}
    >
      <div className="space-y-2">
        <p className="page-kicker">The package</p>
        <h2 id={headingId} className="section-title">
          Package of {delivery.folder_name}
        </h2>
        <p className="text-sm">
          The package as its import reads it
          {packageQuery.data?.revision
            ? `: revision ${packageQuery.data.revision}, corrected in CoGA`
            : ''}
          .
        </p>
      </div>
      {packageQuery.isError ? (
        <QueryFailure what="the package" error={packageQuery.error} />
      ) : null}
      {packageQuery.isLoading ? (
        <p className="table-subtle">Loading the package…</p>
      ) : null}
      {packageQuery.data && !pkg ? (
        <p className="status-note">
          CoGA could not read this delivery&apos;s package.
        </p>
      ) : null}
      <ProposedFiles paths={packageQuery.data?.proposed_files ?? []} />
      {pkg ? <PackageJson pkg={pkg} open /> : null}
      {packageQuery.data?.revisions.length ? (
        <History revisions={packageQuery.data.revisions} />
      ) : null}
      <div className="inline-actions modal-actions">
        <button type="button" className="button-secondary" onClick={onClose}>
          Close
        </button>
      </div>
    </ModalDialog>
  );
};
