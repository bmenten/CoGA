import { describe, expect, it } from 'vitest';

import { pubmedHref, readPmids } from '../pubmed';

describe('readPmids', () => {
  it('reads the numbers however they were pasted, each once', () => {
    expect(readPmids('PMID: 23757202, 19843651;pmid:25741868\nhttps://pubmed.ncbi.nlm.nih.gov/23757202/')).toEqual({
      pmids: ['23757202', '19843651', '25741868'],
      unread: [],
    });
    expect(readPmids('  ')).toEqual({ pmids: [], unread: [] });
  });

  it('names what is no PubMed number, which is not kept', () => {
    expect(readPmids('23757202 doi:10.1000/1 0123 PMC123')).toEqual({
      pmids: ['23757202'],
      unread: ['doi:10.1000/1', '0123', 'PMC123'],
    });
  });

  it('links a number to its article', () => {
    expect(pubmedHref('23757202')).toBe('https://pubmed.ncbi.nlm.nih.gov/23757202/');
  });
});
