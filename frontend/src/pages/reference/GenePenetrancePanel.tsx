import React, { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import api from '../../lib/api';
import AdminModal from '../../components/AdminModal';
import { getErrorMessage } from '../../lib/errorMessage';
import { formatDate, formatDateTime } from '../../lib/format';
import type {
  GenePenetranceGeneOut,
  GenePenetranceLoadJobOut,
  GenePenetranceStatusOut,
} from '../../lib/apiSchema.generated';

const STATUS_QUERY_KEY = ['admin', 'gene-penetrance', 'status'];

// How far a load has come: HPO's newest release looked up, then PanelApp's pages read.
const loadProgress = (job: GenePenetranceLoadJobOut) => {
  if (job.status === 'queued') return 'queued';
  if (!job.hpo_release) return "looking up HPO's newest release";
  const total = job.panelapp_entries_total ?? 0;
  return total > 0
    ? `HPO ${job.hpo_release} read, ${job.panelapp_entries_read.toLocaleString()} of ${total.toLocaleString()} PanelApp entries read`
    : `reading HPO ${job.hpo_release} and PanelApp`;
};

const hpoCell = (gene: GenePenetranceGeneOut) =>
  gene.hpo_diseases.length
    ? gene.hpo_diseases.map((disease) => `${disease.name} (${disease.id})`).join('; ')
    : '—';

const panelAppCell = (gene: GenePenetranceGeneOut) =>
  gene.panelapp_panels.length
    ? gene.panelapp_panels.map((panel) => `${panel.name} v${panel.version}`).join('; ')
    : '—';

// The list of genes known for incomplete penetrance CoGA loaded from HPO and PanelApp: the current
// list with its genes and what each source said, and a load of it. For administrators.
const GenePenetrancePanel: React.FC = () => {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<{ text: string; failed: boolean } | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const { data: status } = useQuery<GenePenetranceStatusOut>({
    queryKey: STATUS_QUERY_KEY,
    queryFn: async () => (await api.get('/admin/gene-penetrance/status')).data as GenePenetranceStatusOut,
    refetchInterval: (query) => (query.state.data?.active_job ? 3000 : false),
    retry: false,
  });
  if (!status) return null;

  const load = async () => {
    setBusy(true);
    setNotice(null);
    try {
      await api.post('/admin/gene-penetrance/load');
      setNotice({ text: 'Started the load of the gene penetrance list.', failed: false });
      await queryClient.invalidateQueries({ queryKey: STATUS_QUERY_KEY });
    } catch (err: unknown) {
      setNotice({ text: getErrorMessage(err, 'Could not start the load.'), failed: true });
    } finally {
      setBusy(false);
      setConfirming(false);
    }
  };

  const active = status.active_job;
  const current = status.current;
  const newest = status.recent_jobs[0];
  const unsuccessful = newest && (newest.status === 'refused' || newest.status === 'failed') ? newest : null;
  return (
    <section className="surface-card space-y-4" aria-label="Genes with incomplete penetrance">
      <h2 className="section-title">Genes with incomplete penetrance</h2>
      <p className="section-copy">
        The genes HPO and PanelApp name for incomplete penetrance: every gene HPO&apos;s genes_to_disease links to a
        disease HPO annotates with Incomplete penetrance (HP:0003829), and every gene a PanelApp (Genomics England)
        panel rates green with penetrance Incomplete. Neither source is complete: a gene on neither is not known to
        be fully penetrant. Each list is kept as it was loaded; the newest is the current one.
      </p>
      <p className="section-copy">
        {status.weekly_load
          ? "CoGA loads the list once a week from HPO's newest release and PanelApp, and stores it as a new list only when its genes differ from the current list's. A load whose checks refuse what a source served, or that could not be completed, stores nothing and is tried again the next day."
          : 'The list is loaded only when an administrator loads it here (the weekly load, GENE_PENETRANCE_WEEKLY_LOAD, is off).'}
      </p>
      {notice ? (
        <p
          className="section-copy"
          style={{ color: notice.failed ? 'var(--color-signature-red-dark)' : 'var(--color-secondary)' }}
        >
          {notice.text}
        </p>
      ) : null}
      {active ? (
        <p className="section-copy" aria-live="polite" aria-label="Gene penetrance load in progress">
          Loading the gene penetrance list: {loadProgress(active)}. The current list stays until the load has read
          both sources and checked them.
        </p>
      ) : null}
      {unsuccessful ? (
        <p
          className="section-copy"
          style={{ color: 'var(--color-signature-red-dark)' }}
          aria-label="Unsuccessful gene penetrance load"
        >
          The newest load {unsuccessful.status === 'refused' ? 'was refused' : 'failed'}
          {unsuccessful.completed_at ? ` (${formatDateTime(unsuccessful.completed_at)})` : ''}:{' '}
          {unsuccessful.error || 'no reason was recorded'}
        </p>
      ) : null}
      <div className="data-table-shell">
        <table className="analysis-table">
          <thead>
            <tr>
              <th>Current list</th>
              <th>HPO</th>
              <th>PanelApp</th>
              <th>Genes</th>
              <th aria-label="Actions" />
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>{current ? `loaded ${formatDateTime(current.loaded_at)} by ${current.loaded_by}` : 'none loaded yet'}</td>
              <td>
                {current ? (
                  <span title={`phenotype.hpoa SHA-256 ${current.hpo_phenotype_sha256}`}>
                    release {current.hpo_release} (annotations {current.hpo_annotation_version}) ·{' '}
                    {current.hpo_genes.toLocaleString()} genes
                  </span>
                ) : (
                  '—'
                )}
              </td>
              <td>
                {current
                  ? `read ${formatDate(current.panelapp_read_at)} · ${current.panelapp_entries.toLocaleString()} entries · ${current.panelapp_genes.toLocaleString()} genes`
                  : '—'}
              </td>
              <td>{current ? current.genes.length.toLocaleString() : '—'}</td>
              <td>
                <button
                  type="button"
                  className="button-secondary"
                  aria-label="Load the gene penetrance list"
                  disabled={Boolean(active)}
                  onClick={() => setConfirming(true)}
                >
                  Load now
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      {current && current.genes.length ? (
        <details>
          <summary className="section-copy">The {current.genes.length.toLocaleString()} genes of the current list</summary>
          <div className="data-table-shell">
            <table className="analysis-table" aria-label="Genes of the current gene penetrance list">
              <thead>
                <tr>
                  <th>Gene</th>
                  <th>HPO diseases with incomplete penetrance</th>
                  <th>PanelApp panels (green, Incomplete)</th>
                </tr>
              </thead>
              <tbody>
                {current.genes.map((gene) => (
                  <tr key={gene.gene_symbol}>
                    <td>{gene.gene_symbol}</td>
                    <td>{hpoCell(gene)}</td>
                    <td>{panelAppCell(gene)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
      {confirming ? (
        <AdminModal title="Load the gene penetrance list" onClose={() => (busy ? undefined : setConfirming(false))}>
          <div className="space-y-4">
            <p className="section-copy">
              Load the gene penetrance list now? This reads HPO&apos;s newest release (about 40 MB) and every PanelApp
              gene entry, at PanelApp&apos;s pace (about ten minutes). It stores a new list only when its genes differ
              from the current list&apos;s and each source names at least half the genes it named in the current list.
              It runs in the background.
            </p>
            <div className="analysis-toolbar items-center" style={{ justifyContent: 'flex-end', gap: '0.5rem' }}>
              <button
                type="button"
                className="button-ghost"
                onClick={() => setConfirming(false)}
                disabled={busy}
                // The confirmation opens on its safe choice.
                // eslint-disable-next-line jsx-a11y/no-autofocus
                autoFocus
              >
                Cancel
              </button>
              <button type="button" className="form-button" onClick={load} disabled={busy}>
                {busy ? 'Working…' : 'Load'}
              </button>
            </div>
          </div>
        </AdminModal>
      ) : null}
    </section>
  );
};

export default GenePenetrancePanel;
