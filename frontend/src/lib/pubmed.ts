/** A PubMed number as CoGA keeps it: digits alone, no leading zero (CriterionPmids). */
const PMID = /^[1-9]\d{0,8}$/;
// What an analyst pastes around the number: "PMID: 123", or the article's address.
const AROUND_PMID = /^(?:PMID:?|https?:\/\/pubmed\.ncbi\.nlm\.nih\.gov\/)|\/$/gi;

export const pubmedHref = (pmid: string): string => `https://pubmed.ncbi.nlm.nih.gov/${encodeURIComponent(pmid)}/`;

/** The PubMed numbers a text lists, each once, and the words in it that are none. */
export const readPmids = (text: string): { pmids: string[]; unread: string[] } => {
  const words = [...new Set(text.split(/[\s,;]+/).map((word) => word.replace(AROUND_PMID, '')).filter(Boolean))];
  return {
    pmids: words.filter((word) => PMID.test(word)),
    unread: words.filter((word) => !PMID.test(word)),
  };
};
