import React, { useMemo, useState } from 'react';
import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import api from '../../lib/api';
import { pollInterval, VISIBLE_TAB_POLLING } from '../../lib/polling';
import { apiPath } from '../../lib/apiPath';
import { getErrorMessage } from '../../lib/errorMessage';
import { formatTimestamp } from '../../lib/format';
import {
  PackageSourceChangePaths,
  describeArchiving,
  describePackageSourceChange,
} from '../../components/PackageSourceChangedBanner';
import QueryFailure from '../../components/QueryFailure';
import AddDeliveryForm from './AddDeliveryForm';
import { analysisTypeLabel } from './analysisTypes';
import DeliveryCorrectionDialog from './DeliveryCorrectionDialog';
import { PackageFileDialog } from './DeliveryPackageFiles';
import {
  ApproveDialog,
  ArchiveDialog,
  Decision,
  IssueList,
  RefuseDialog,
} from './ImportDeliveryDialogs';
import {
  ACTIVE_STATES,
  CORRECTABLE_STATES,
  ConflictMode,
  Delivery,
  ISSUES_OPEN,
  OPEN_STATES,
  REFUSABLE_STATES,
  STATE_LABELS,
  approvableAgainToOverwrite,
  changedImportsOf,
  isApprovable,
  isArchivable,
  stateClass,
} from './importDeliveryState';

/**
 * What changed of an imported delivery's folder after its import, as its row says it: what the
 * watcher found, the paths it named, and what ends it; for a gone folder confirmed as archived,
 * who confirmed it, when and why.
 */
const SourceChange: React.FC<{ delivery: Delivery }> = ({ delivery }) => {
  const change = delivery.source_change;
  if (!change) return null;
  if (change.kind === 'gone' && change.archived) {
    return (
      <div className="text-xs text-(--color-text-muted)">
        <div>
          Its folder is gone since its import, confirmed as archived{' '}
          {describeArchiving(change.archived)}. The family&rsquo;s source files
          are no longer available.
        </div>
        {change.archived.reason ? (
          <div>Reason: {change.archived.reason}</div>
        ) : null}
      </div>
    );
  }
  return (
    <div className="text-xs text-(--color-variant-del)">
      <div>
        {change.kind === 'gone'
          ? 'Its folder is gone, or cannot be read, since its import'
          : `Its folder has ${describePackageSourceChange(change)} since its import`}
        {change.detected_at
          ? ` (found ${formatTimestamp(change.detected_at)})`
          : ''}
        .{' '}
        {change.kind === 'gone'
          ? 'The source files are no longer available: put the folder back as it was imported, or confirm it as archived if it was archived on purpose.'
          : delivery.origin === 'manual'
            ? 'Add the folder again by hand, and import that delivery with overwrite, or refuse it; an update keeps this.'
            : 'Import the folder’s new delivery with overwrite, or refuse it with a reason; an update keeps this.'}
      </div>
      <PackageSourceChangePaths change={change} />
    </div>
  );
};

/** What the new delivery of a folder that changed after its import says of that change: what
 * changed since the import, and what ends the family's notice. Its imported delivery is not listed
 * apart. */
const ChangedAfterImport: React.FC<{ delivery: Delivery; imported: Delivery[] }> = ({
  delivery,
  imported,
}) => (
  <>
    {imported.map((reference) => {
      const change = reference.source_change;
      if (!change) return null;
      return (
        <div
          key={reference.id}
          className="text-xs text-(--color-variant-del)"
        >
          <div>
            This is the new state of a package folder imported before
            {reference.family_id ? ` for family ${reference.family_id}` : ''}: it
            has {describePackageSourceChange(change)} since that import
            {change.detected_at
              ? ` (found ${formatTimestamp(change.detected_at)})`
              : ''}
            .{' '}
            {delivery.state === 'imported'
              ? 'This delivery was imported with update, which keeps the family’s notice: approve it again with overwrite to end it.'
              : delivery.state === 'queued'
                ? 'Its import is queued: only an overwrite ends the family’s notice.'
                : 'Import it with overwrite, or refuse it with a reason, to end the family’s notice; an update keeps it.'}
          </div>
          <PackageSourceChangePaths change={change} />
        </div>
      );
    })}
  </>
);

/** A delivery whose last import failed: CoGA offers it again, checked again, once the watcher has
 * looked (`failed` until then). */
const FailedImport: React.FC<{ delivery: Delivery }> = ({ delivery }) => {
  if (delivery.state === 'failed') {
    return (
      <div className="text-xs text-(--color-text-muted)">
        CoGA checks it again and offers it again at its next look at the
        folders, while its folder is as it was checked.
      </div>
    );
  }
  if (
    !ISSUES_OPEN.has(delivery.state) ||
    delivery.job_status !== 'failed' ||
    delivery.job_dry_run
  ) {
    return null;
  }
  return (
    <div className="text-xs text-(--color-variant-del)">
      Its import failed
      {delivery.job_id ? ` (job ${delivery.job_id.slice(0, 8)})` : ''}: its job
      under Recent family imports says why. CoGA checked it again and offers it
      again: approve it once the cause is fixed, or refuse it.
    </div>
  );
};

const DELIVERIES_PAGE_SIZE = 50;

/** The packages pipelines delivered into the watched import folders, waiting for a decision. */
const ImportDeliveriesPanel: React.FC = () => {
  const queryClient = useQueryClient();
  const [showClosed, setShowClosed] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [decision, setDecision] = useState<Decision | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [statusTone, setStatusTone] = useState<'success' | 'error'>('success');

  const deliveriesQuery = useInfiniteQuery<Delivery[]>({
    queryKey: ['family-import-deliveries'],
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }) => {
      const response = await api.get('/family-imports/deliveries', {
        params: { limit: DELIVERIES_PAGE_SIZE, offset: pageParam as number },
        signal,
      });
      return (response.data as Delivery[]) || [];
    },
    getNextPageParam: (lastPage, allPages) =>
      lastPage.length >= DELIVERIES_PAGE_SIZE ? allPages.length * DELIVERIES_PAGE_SIZE : undefined,
    refetchInterval: (query) =>
      pollInterval(
        Boolean(query.state.data?.pages.some((page) => page.some((d) => ACTIVE_STATES.has(d.state)))),
        30_000
      ),
    ...VISIBLE_TAB_POLLING,
  });
  const deliveries = useMemo(
    () => deliveriesQuery.data?.pages.flat() ?? [],
    [deliveriesQuery.data]
  );
  const open = deliveries.filter(
    (delivery) =>
      OPEN_STATES.has(delivery.state) || approvableAgainToOverwrite(delivery)
  );
  const closedCount = deliveries.length - open.length;
  const listed = showClosed ? deliveries : open;
  // A folder that changed after its import is one row, its new delivery's, which tells of the
  // change: the imported delivery whose change it is is not listed apart.
  const changedImports = new Map(
    listed.map((delivery) => [delivery.id, changedImportsOf(delivery, deliveries)])
  );
  const folded = new Set(
    [...changedImports.values()].flat().map((delivery) => delivery.id)
  );
  const shown = listed.filter((delivery) => !folded.has(delivery.id));
  const waiting = deliveries.filter(
    (delivery) =>
      delivery.state === 'ready' || delivery.state === 'needs_attention'
  ).length;
  const selectable = shown.filter((delivery) => delivery.state === 'ready');
  const chosen = selectable.filter((delivery) => selected.has(delivery.id));
  // The folder states an imported delivery's change was found in: a delivery of that state is
  // the new state of a folder that changed after its import.
  const changedFolderStates = useMemo(
    () =>
      new Set(
        deliveries
          .filter((delivery) => delivery.state === 'changed_after_import')
          .map((delivery) => delivery.source_change?.fingerprint)
          .filter((fingerprint): fingerprint is string => Boolean(fingerprint))
      ),
    [deliveries]
  );

  const refresh = () => {
    setSelected(new Set());
    queryClient.invalidateQueries({ queryKey: ['family-import-deliveries'] });
    queryClient.invalidateQueries({ queryKey: ['family-import-jobs'] });
    queryClient.invalidateQueries({ queryKey: ['family-import-packages'] });
  };

  const approveMutation = useMutation({
    mutationFn: async (input: {
      deliveries: Delivery[];
      dryRun: boolean;
      conflictMode: ConflictMode;
      acknowledged: boolean;
    }) => {
      const results: { delivery: Delivery; jobId?: string; error?: string }[] =
        [];
      for (const delivery of input.deliveries) {
        try {
          const response = await api.post(
            apiPath`/family-imports/deliveries/${delivery.id}/approve`,
            {
              // The revision of the package shown: one corrected since is refused.
              revision: delivery.revision ?? 0,
              dry_run: input.dryRun,
              conflict_mode: input.conflictMode,
              acknowledge_warnings: input.acknowledged,
              // The warnings shown, by their SHA-256: ones a check again changed since are refused.
              warnings_sha256: delivery.warnings_sha256,
            }
          );
          results.push({
            delivery,
            jobId: (response.data as { job: { id: string } }).job.id,
          });
        } catch (error) {
          results.push({
            delivery,
            error: getErrorMessage(error, 'It could not be approved.'),
          });
        }
      }
      return { results, dryRun: input.dryRun };
    },
    onSuccess: ({ results, dryRun }) => {
      const failed = results.filter((result) => result.error);
      setStatusTone(failed.length ? 'error' : 'success');
      setStatusMessage(
        [
          ...results
            .filter((result) => result.jobId)
            .map(
              (result) =>
                `${dryRun ? 'Dry run' : 'Import'} job ${result.jobId} started for ${result.delivery.folder_name}.`
            ),
          ...failed.map(
            (result) => `${result.delivery.folder_name}: ${result.error}`
          ),
        ].join(' ')
      );
      setDecision(null);
      refresh();
    },
  });

  const refuseMutation = useMutation({
    mutationFn: async (input: { delivery: Delivery; reason: string }) => {
      await api.post(
        apiPath`/family-imports/deliveries/${input.delivery.id}/refuse`,
        { reason: input.reason }
      );
      return input.delivery;
    },
    onSuccess: (delivery) => {
      setStatusTone('success');
      setStatusMessage(`Refused ${delivery.folder_name}.`);
      setDecision(null);
      refresh();
    },
    onError: (error) => {
      setStatusTone('error');
      setStatusMessage(
        getErrorMessage(error, 'The delivery could not be refused.')
      );
      setDecision(null);
    },
  });

  const archiveMutation = useMutation({
    mutationFn: async (input: { delivery: Delivery; reason: string }) => {
      await api.post(
        apiPath`/family-imports/deliveries/${input.delivery.id}/archive`,
        { reason: input.reason }
      );
      return input.delivery;
    },
    onSuccess: (delivery) => {
      setStatusTone('success');
      setStatusMessage(`Confirmed the folder of ${delivery.folder_name} as archived.`);
      setDecision(null);
      refresh();
    },
    onError: (error) => {
      setStatusTone('error');
      setStatusMessage(
        getErrorMessage(error, 'The folder could not be confirmed as archived.')
      );
      setDecision(null);
    },
  });

  const toggle = (id: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <section className="surface-card space-y-4 import-deliveries-panel">
      <div className="catalog-card-header">
        <div>
          <p className="page-kicker">Watched import folders</p>
          <h2 className="catalog-card-title">Deliveries</h2>
        </div>
        <span
          className={
            waiting ? 'badge-chip badge-chip--signature' : 'badge-chip'
          }
        >
          {waiting} waiting
        </span>
        <button
          type="button"
          className="button-secondary"
          disabled={deliveriesQuery.isFetching}
          onClick={() => void deliveriesQuery.refetch()}
        >
          Refresh
        </button>
      </div>
      <p className="table-subtle">
        Packages pipelines delivered with their package file
        (coga-package.json), checked by CoGA. Nothing is imported until you
        approve it. A delivery is listed once its check is done: CoGA reads the
        package&apos;s files whole, which takes up to an hour for a genome, and
        checks the smaller packages first.
      </p>

      <AddDeliveryForm
        onAdded={(delivery) => {
          setStatusTone('success');
          setStatusMessage(
            `Added ${delivery.folder_name}: ${(STATE_LABELS[delivery.state] ?? delivery.state).toLowerCase()}. Check and correct its package with Correct…, then approve it.`
          );
          refresh();
        }}
      />

      {deliveriesQuery.isError ? (
        <QueryFailure what="the deliveries" error={deliveriesQuery.error} />
      ) : null}

      <div className="action-row">
        {closedCount > 0 ? (
          <label className="inline-flex items-center gap-2 text-sm text-(--color-text-muted)">
            <input
              type="checkbox"
              checked={showClosed}
              onChange={(event) => setShowClosed(event.target.checked)}
            />
            Show decided and superseded deliveries ({closedCount})
          </label>
        ) : null}
        <button
          type="button"
          className="form-button"
          disabled={chosen.length === 0 || approveMutation.isPending}
          onClick={() =>
            setDecision({ kind: 'approve', deliveries: chosen, dryRun: false })
          }
        >
          Approve selected ({chosen.length})
        </button>
      </div>

      {statusMessage ? (
        <p
          className={`status-note ${statusTone === 'success' ? 'status-note--success' : 'status-note--error'}`}
        >
          {statusMessage}
        </p>
      ) : null}

      {shown.length > 0 ? (
        <div className="data-table-shell overflow-x-auto">
          <table className="analysis-table">
            <thead>
              <tr>
                <th>
                  <span className="sr-only">Select</span>
                </th>
                <th>Folder</th>
                <th>Project</th>
                <th>Pipeline</th>
                <th>State</th>
                <th>Seen</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((delivery) => (
                <tr key={delivery.id}>
                  <td>
                    {delivery.state === 'ready' ? (
                      <input
                        type="checkbox"
                        aria-label={`Select ${delivery.folder_name}`}
                        checked={selected.has(delivery.id)}
                        onChange={() => toggle(delivery.id)}
                      />
                    ) : null}
                  </td>
                  <td>
                    <div>{delivery.folder_name}</div>
                    <div className="table-subtle">
                      {delivery.family_id
                        ? `Family ${delivery.family_id}`
                        : 'No family named'}
                      {delivery.analysis_type
                        ? ` · ${analysisTypeLabel(delivery.analysis_type)}`
                        : ''}
                      {delivery.pregnancy_id
                        ? ` · pregnancy ${delivery.pregnancy_id}`
                        : ''}
                      {delivery.request_id
                        ? ` · request ${delivery.request_id}`
                        : ''}
                    </div>
                  </td>
                  <td>{delivery.project || '—'}</td>
                  <td>
                    <div>
                      {delivery.origin === 'manual'
                        ? 'Added by hand'
                        : `${delivery.pipeline_name || '—'}${delivery.pipeline_version ? ` ${delivery.pipeline_version}` : ''}`}
                    </div>
                    <div className="table-subtle">
                      {delivery.run_id
                        ? `run ${delivery.run_id}`
                        : 'no run named'}
                    </div>
                  </td>
                  <td>
                    <span className={stateClass(delivery.state)}>
                      {STATE_LABELS[delivery.state] ?? delivery.state}
                    </span>
                    {changedImports.get(delivery.id)?.length ? (
                      <span className="badge-chip badge-chip--danger ml-1">
                        {STATE_LABELS.changed_after_import}
                      </span>
                    ) : null}
                    {delivery.job_id ? (
                      <div className="table-subtle">
                        {delivery.job_dry_run ? 'Dry run' : 'Import'}{' '}
                        {delivery.job_status ?? ''}
                      </div>
                    ) : null}
                    <FailedImport delivery={delivery} />
                    {delivery.issues.length > 0 &&
                    ISSUES_OPEN.has(delivery.state) ? (
                      <IssueList issues={delivery.issues} tone="issue" />
                    ) : null}
                    <ChangedAfterImport
                      delivery={delivery}
                      imported={changedImports.get(delivery.id) ?? []}
                    />
                    <SourceChange delivery={delivery} />
                    {delivery.warnings.length > 0 ? (
                      <details className="text-xs">
                        <summary>{delivery.warnings.length} warning(s)</summary>
                        <IssueList issues={delivery.warnings} tone="warning" />
                      </details>
                    ) : null}
                    {delivery.issues.length > 0 &&
                    !ISSUES_OPEN.has(delivery.state) ? (
                      <details className="text-xs">
                        <summary>
                          {delivery.issues.length} issue(s) at its last check
                        </summary>
                        <IssueList issues={delivery.issues} tone="warning" />
                      </details>
                    ) : null}
                  </td>
                  <td>
                    <div>{formatTimestamp(delivery.first_seen_at)}</div>
                    {delivery.revision ? (
                      <div className="table-subtle">
                        Corrected (revision {delivery.revision})
                      </div>
                    ) : null}
                    <div className="table-subtle font-mono">
                      {delivery.package_fingerprint.slice(0, 12)}
                    </div>
                  </td>
                  <td>
                    <div className="inline-actions">
                      {isApprovable(delivery) ? (
                        <>
                          <button
                            type="button"
                            className="button-secondary"
                            onClick={() =>
                              setDecision({
                                kind: 'approve',
                                deliveries: [delivery],
                                dryRun: true,
                              })
                            }
                          >
                            Dry run
                          </button>
                          <button
                            type="button"
                            className="form-button"
                            onClick={() =>
                              setDecision({
                                kind: 'approve',
                                deliveries: [delivery],
                                dryRun: false,
                              })
                            }
                          >
                            Approve…
                          </button>
                        </>
                      ) : null}
                      {CORRECTABLE_STATES.has(delivery.state) ? (
                        <button
                          type="button"
                          className="button-secondary"
                          onClick={() =>
                            setDecision({ kind: 'correct', delivery })
                          }
                        >
                          Correct…
                        </button>
                      ) : null}
                      {!CORRECTABLE_STATES.has(delivery.state) &&
                      delivery.state !== 'incomplete' ? (
                        <button
                          type="button"
                          className="button-secondary"
                          onClick={() =>
                            setDecision({ kind: 'package', delivery })
                          }
                        >
                          Package…
                        </button>
                      ) : null}
                      {REFUSABLE_STATES.has(delivery.state) ? (
                        <button
                          type="button"
                          className="button-secondary"
                          onClick={() =>
                            setDecision({ kind: 'refuse', delivery })
                          }
                        >
                          Refuse…
                        </button>
                      ) : null}
                      {isArchivable(delivery) ? (
                        <button
                          type="button"
                          className="button-secondary"
                          onClick={() =>
                            setDecision({ kind: 'archive', delivery })
                          }
                        >
                          Confirm archived…
                        </button>
                      ) : null}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {deliveriesQuery.hasNextPage ? (
            <div className="compact-toolbar dashboard-toolbar">
              <button
                type="button"
                className="button-secondary"
                disabled={deliveriesQuery.isFetchingNextPage}
                onClick={() => void deliveriesQuery.fetchNextPage()}
              >
                {deliveriesQuery.isFetchingNextPage ? 'Loading older deliveries…' : 'Load older deliveries'}
              </button>
            </div>
          ) : null}
        </div>
      ) : deliveriesQuery.isLoading ? (
        <p className="table-subtle">Loading the deliveries…</p>
      ) : (
        <p className="table-subtle">
          No delivery is waiting. A pipeline delivers a package by writing it
          into a folder FAMILY_IMPORT_WATCH_ROOTS names, with its package file
          coga-package.json, which says when the package is complete.
        </p>
      )}

      {decision?.kind === 'approve' ? (
        <ApproveDialog
          deliveries={decision.deliveries}
          dryRun={decision.dryRun}
          changedFolder={decision.deliveries.some((delivery) =>
            changedFolderStates.has(delivery.package_fingerprint)
          )}
          busy={approveMutation.isPending}
          onCancel={() => setDecision(null)}
          onConfirm={({ conflictMode, acknowledged }) =>
            approveMutation.mutate({
              deliveries: decision.deliveries,
              dryRun: decision.dryRun,
              conflictMode,
              acknowledged,
            })
          }
        />
      ) : null}
      {decision?.kind === 'correct' ? (
        <DeliveryCorrectionDialog
          delivery={decision.delivery}
          onCancel={() => setDecision(null)}
          onSaved={(result) => {
            setStatusTone('success');
            setStatusMessage(
              `Corrected ${result.delivery.folder_name} (revision ${result.package.revision}): ${(STATE_LABELS[result.delivery.state] ?? result.delivery.state).toLowerCase()}.`
            );
            setDecision(null);
            refresh();
          }}
        />
      ) : null}
      {decision?.kind === 'package' ? (
        <PackageFileDialog
          delivery={decision.delivery}
          onClose={() => setDecision(null)}
        />
      ) : null}
      {decision?.kind === 'refuse' ? (
        <RefuseDialog
          delivery={decision.delivery}
          busy={refuseMutation.isPending}
          onCancel={() => setDecision(null)}
          onConfirm={(reason) =>
            refuseMutation.mutate({ delivery: decision.delivery, reason })
          }
        />
      ) : null}
      {decision?.kind === 'archive' ? (
        <ArchiveDialog
          delivery={decision.delivery}
          busy={archiveMutation.isPending}
          onCancel={() => setDecision(null)}
          onConfirm={(reason) =>
            archiveMutation.mutate({ delivery: decision.delivery, reason })
          }
        />
      ) : null}
    </section>
  );
};

export default ImportDeliveriesPanel;
