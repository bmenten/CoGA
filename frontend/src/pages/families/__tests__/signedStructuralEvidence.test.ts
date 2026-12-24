import { describe, expect, it } from 'vitest';

import { structuralEvidence } from '../../../test/signedAnalysisFixture';
import { describeStructuralEvidenceVersions, describeStructuralFrozenEvidence } from '../signedStructuralEvidence';

const snapshot = (evidence: Parameters<typeof structuralEvidence>[0], versions: Record<string, string> = {}) => ({
  evidence: structuralEvidence(evidence),
  evidence_hash: 'h',
  versions,
  captured_at: '2026-09-30T09:00:00+00:00',
});

// Coordinates under 1,000 so the sentence reads the same in every locale.
const EVENT = { chrom: '18', start: 100, end: 400, sv_len: 300 };

describe('a CNV classification\u2019s frozen evidence, in the signed view', () => {
  it('says how many protein-coding genes the SV hit an exon of, beside the genes its caller named', () => {
    expect(
      describeStructuralFrozenEvidence(
        snapshot({ ...EVENT, source: 'needlr', gene_count: 12, gene_symbols: ['TCF4', 'TXNL1'], inheritance: 'de_novo' }),
      ),
    ).toBe(
      'DEL 18:100-400; 300 bp; caller needlr; 12 protein-coding genes with an exon hit (3A); ' +
        'caller\u2019s genes TCF4, TXNL1; inheritance de_novo',
    );
    // One gene reads as one, and an SV over no exon says so: a count, not an absence.
    expect(describeStructuralFrozenEvidence(snapshot({ ...EVENT, gene_count: 1 }))).toContain(
      '1 protein-coding gene with an exon hit',
    );
    expect(describeStructuralFrozenEvidence(snapshot({ ...EVENT, gene_count: 0 }))).toContain(
      '0 protein-coding genes with an exon hit',
    );
  });

  it('says the number of genes is not known where they could not be read', () => {
    // Not "0 genes": nothing was read, so the classification was made without a gene count.
    expect(
      describeStructuralFrozenEvidence(snapshot({ ...EVENT, gene_count: null, gene_count_tier: null, gene_symbols: ['TCF4'] })),
    ).toBe('DEL 18:100-400; 300 bp; protein-coding genes with an exon hit not known; caller\u2019s genes TCF4');
  });

  it('names ten of the caller\u2019s genes and says there are more', () => {
    const genes = Array.from({ length: 12 }, (_value, index) => `GENE${index + 1}`);
    const text = describeStructuralFrozenEvidence(snapshot({ ...EVENT, gene_count: 12, gene_symbols: genes }));
    expect(text).toContain('caller\u2019s genes GENE1, GENE2, GENE3, GENE4, GENE5, GENE6, GENE7, GENE8, GENE9, GENE10, \u2026');
    expect(text).not.toContain('GENE11');
  });

  it('names the versions the evidence was read from, and nothing when it holds none', () => {
    expect(describeStructuralEvidenceVersions({ assembly: 'GRCh38', gencode: '45' })).toBe('assembly GRCh38, gencode 45');
    expect(describeStructuralEvidenceVersions({})).toBeNull();
  });
});
