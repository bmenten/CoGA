// What the CNV classification dialog states beside section 2 (REQ-CLASS-006, risk H3): silence never
// reads as "nothing known".

import { describe, expect, it } from 'vitest';

import { cnvDosage, cnvDosageRegion } from '../../../test/variants';
import { cnvDosageNotes, cnvDosageStatements } from '../cnvDosageNotes';

const KNOWLEDGEBASE = 'clinical CNV knowledgebase clinical-cnv-kb, loaded 2026-11-01 09:00 UTC (release v2.1)';
const NOTHING = `No region or gene ClinGen scores 3 for a loss overlaps this SV (${KNOWLEDGEBASE}; ClinGen dosage file 2026-12-01).`;
const GENE = { gene: 'GENEA', established: ['loss' as const], part: 'whole' as const, exons: [1, 2], exon_count: 2 };

describe('the statements beside section 2', () => {
  it('says that nothing was found, with what was read, and nothing where something was', () => {
    expect(cnvDosageNotes(cnvDosage(), 'loss')).toEqual([NOTHING]);
    expect(cnvDosageNotes(cnvDosage({ regions: [cnvDosageRegion('A')] }), 'loss')).toEqual([]);
    expect(cnvDosageNotes(cnvDosage({ genes: [GENE] }), 'loss')).toEqual([]);
    // A gain that holds a gene scored for its loss alone holds none scored for a gain.
    expect(cnvDosageNotes(cnvDosage({ change: 'gain', genes: [GENE] }), 'gain')[0]).toContain(
      'No region or gene ClinGen scores 3 for a gain overlaps this SV',
    );
  });

  it('says what could not be read, and claims nothing of it', () => {
    expect(cnvDosageNotes(cnvDosage({ regions: null, knowledgebase: null }), 'loss')).toEqual([
      'No gene ClinGen scores 3 for a loss overlaps this SV (ClinGen dosage file 2026-12-01).',
      'No clinical CNV knowledgebase for this assembly: no region could be matched.',
    ]);
    expect(cnvDosageNotes(cnvDosage({ genes: null, dosage_releases: [] }), 'loss')).toEqual([
      `No region ClinGen scores 3 for a loss overlaps this SV (${KNOWLEDGEBASE}).`,
      'The genes this SV overlaps could not be read: no gene could be matched.',
    ]);
    const neither = cnvDosage({ regions: null, genes: null, knowledgebase: null, dosage_releases: [] });
    expect(cnvDosageNotes(neither, 'loss')).toEqual([
      'No clinical CNV knowledgebase for this assembly: no region could be matched.',
      'The genes this SV overlaps could not be read: no gene could be matched.',
    ]);
    // What was not read is no "nothing found": the sentence claims no more than CoGA read.
    expect(cnvDosageNotes(cnvDosage({ genes_not_read: 2 }), 'loss')).toEqual([
      `Of what CoGA could read, n${NOTHING.slice(1)}`,
      "ClinGen's dosage curation was not read for 2 genes this SV overlaps.",
    ]);
    const disputed = cnvDosage({ regions: [cnvDosageRegion('DISPUTED', { score: null, disputed: true })] });
    expect(cnvDosageNotes(disputed, 'loss')[0]).toBe(`Of what CoGA could read, n${NOTHING.slice(1)}`);
  });

  it('names the regions and genes that suggest no criterion, and why', () => {
    const notes = cnvDosageNotes(
      cnvDosage({
        regions: [
          cnvDosageRegion('RECURRENT', { score: null, covered: 0.6, complete: false }),
          cnvDosageRegion('DISPUTED', { score: null, disputed: true }),
        ],
        genes: [{ ...GENE, part: 'intron', exons: [] }],
        benign: {
          regions: [cnvDosageRegion('QUIET', { score: 40 })],
          cuts_gene: true,
          withheld: ['no_copy_left', 'established'],
        },
      }),
      'loss',
    );
    expect(notes).toEqual([
      'Covers 60 % of the region RECURRENT (chr22:1001-2000, no ClinGen HI score). Without score 3 the region suggests no criterion.',
      'Covers the whole region DISPUTED (chr22:1001-2000, ClinGen HI scores that disagree). Without score 3 the region suggests no criterion.',
      'Both ends lie in one intron of GENEA (ClinGen HI 3, no exon). No criterion reads that.',
      'Lies wholly inside QUIET (chr22:1001-2000, ClinGen HI 40): dosage sensitivity unlikely. An end lies in a ' +
        'protein-coding gene. CoGA suggests no benign criterion: a carrier has no copy left; it hits a gene or region ClinGen scores 3.',
    ]);
  });

  it('says for which change section 2 is read', () => {
    expect(cnvDosageNotes(cnvDosage(), 'gain')).toEqual([
      'CoGA reads this SV as a loss: it suggests nothing in this section for a gain.',
    ]);
    expect(cnvDosageNotes(null, 'loss')).toEqual([
      'CoGA reads neither a loss nor a gain of copies from this SV: it suggests nothing in this section.',
    ]);
  });

  it('states every frozen fact in the signed view, with what it was read from', () => {
    expect(cnvDosageStatements(cnvDosage({ regions: [cnvDosageRegion('A')], genes_not_read: 1 }))).toEqual([
      'Covers the whole region A (chr22:1001-2000, ClinGen HI 3).',
      "ClinGen's dosage curation was not read for 1 gene this SV overlaps.",
      `Read from ${KNOWLEDGEBASE}; ClinGen dosage file 2026-12-01.`,
    ]);
    // Nothing found names its sources in the statement itself.
    expect(cnvDosageStatements(cnvDosage())).toEqual([NOTHING]);
  });
});
