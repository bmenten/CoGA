import { pubmedHref } from '../lib/pubmed';

/** Publications as links to PubMed; nothing for none. */
export default function PubmedLinks({ pmids }: { pmids: string[] }) {
  if (!pmids.length) return null;
  return (
    <span className="gene-compact-inline-links">
      {pmids.map((pmid) => (
        <a key={pmid} href={pubmedHref(pmid)} target="_blank" rel="noreferrer" className="gene-compact-link">
          PMID {pmid}
        </a>
      ))}
    </span>
  );
}
