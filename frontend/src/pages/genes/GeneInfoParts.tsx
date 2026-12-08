import React from 'react';
import { compactStrings } from './geneInfoFormat';
import { DetailRow, GeneAcmgSecondaryFinding, GeneClingenDosageAssertion, GeneSourceStatus, NamedStringGroup } from './geneInfoTypes';

export const DetailList: React.FC<{ rows: DetailRow[] }> = ({ rows }) => (
  <dl className="gene-compact-detail-list">
    {rows.map((row) => (
      <div key={row.label} className="gene-compact-detail-row">
        <dt>{row.label}</dt>
        <dd>{row.value}</dd>
      </div>
    ))}
  </dl>
);

export const PubmedLinks: React.FC<{ pmids?: string[] }> = ({ pmids }) => {
  const visiblePmids = compactStrings(pmids, 4);
  if (!visiblePmids.length) return null;

  return (
    <span className="gene-compact-inline-links">
      {visiblePmids.map((pmid) => (
        <a
          key={pmid}
          href={`https://pubmed.ncbi.nlm.nih.gov/${encodeURIComponent(pmid)}/`}
          target="_blank"
          rel="noreferrer"
          className="gene-compact-link"
        >
          PMID {pmid}
        </a>
      ))}
    </span>
  );
};

// Links taken from reference files: only a web address becomes one.
export const webUrl = (value?: string | null) => {
  const trimmed = value?.trim() || '';
  return /^https?:\/\//i.test(trimmed) ? trimmed : null;
};

export const labelled = (label: string, value?: string | null) =>
  value?.trim() ? `${label}: ${value.trim()}` : null;

// A dosage entry from ClinGen's own file rather than dbNSFP's copy of its HI score.
export const isClingenFileDosage = (entry: GeneClingenDosageAssertion) =>
  [entry.hgnc_id, entry.triplosensitivity, entry.online_report, entry.date].some(
    (value) => value !== undefined,
  );

// ClinGen dates its curations with a time and zone (2021-09-23T08:27:44-04:00); the day,
// as written, is what the page needs.
export const curationDay = (value?: string | null) => {
  const trimmed = value?.trim() || '';
  return /^\d{4}-\d{2}-\d{2}/.exec(trimmed)?.[0] || trimmed;
};

/**
 * Whether the gene is on the ACMG secondary-findings list the gene reference sync read, and
 * with which phenotype and category. "Not on" is said only when the list was read for this
 * gene: a list that could not be read, or a gene no sync has read yet, says so instead.
 */
export const AcmgSecondaryFindingValue: React.FC<{
  entry?: GeneAcmgSecondaryFinding;
  status?: GeneSourceStatus;
}> = ({ entry, status }) => {
  const version = entry?.version ? `v${entry.version}` : status?.release;
  const listName = version ? `ACMG SF ${version}` : 'the ACMG SF list';
  if (entry) {
    const listUrl = webUrl(entry.source_url);
    const meta = [entry.phenotype, entry.category, entry.inheritance, entry.variants_to_report]
      .map((value) => value?.trim())
      .filter(Boolean)
      .join(' · ');
    const notes = (entry.notes || [])
      .map((note) => note.text?.trim())
      .filter((text): text is string => Boolean(text));
    return (
      <span className="gene-compact-detail-stack">
        <span>
          On{' '}
          {listUrl ? (
            <a href={listUrl} target="_blank" rel="noreferrer" className="gene-compact-link">
              {listName}
            </a>
          ) : (
            listName
          )}
        </span>
        {meta ? <span className="gene-compact-list-meta">{meta}</span> : null}
        {notes.map((note) => (
          <span key={note} className="gene-compact-list-meta">
            {note}
          </span>
        ))}
      </span>
    );
  }
  if (status?.status === 'missing') return <>Not on {listName}</>;
  if (status?.status === 'error') {
    return (
      <span title={status.message || undefined}>
        Not checked: the ACMG SF list could not be read
      </span>
    );
  }
  return <>Not checked against the ACMG SF list</>;
};

export const CompactStringGroup: React.FC<{
  group: NamedStringGroup;
  expanded: boolean;
}> = ({ group, expanded }) => {
  const visibleItems = expanded ? group.items : group.items.slice(0, 4);
  if (!visibleItems.length) return null;

  return (
    <div className="gene-compact-subsection">
      <p className="gene-compact-subtitle-label">{group.label}</p>
      <div className="gene-compact-chip-grid">
        {visibleItems.map((item) => (
          <span key={`${group.label}-${item}`} className="gene-compact-term-chip">
            {item}
          </span>
        ))}
      </div>
    </div>
  );
};
