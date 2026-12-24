import { describe, expect, it } from 'vitest';
import {
  describeIndicationStatuses,
  indicationDraft,
  indicationNames,
  indicationsWith,
  indicationsWithout,
  membersForIndication,
  newIndicationDraft,
} from '../familyIndication';
import type { ApiFamilyIndication } from '../apiTypes';
import { causalVariantDrafts } from '../causalVariants';
import { familyMember } from '../../test/familyMember';
import { indicationsAt } from '../../test/familyIndication';

const MOTHER = familyMember({ sample_id: 'MOTHER', role: 'mother', affected: true, sex: 'female' });
const FATHER = familyMember({
  sample_id: 'FATHER',
  role: 'father',
  affected: false,
  sex: 'male',
  carrier_status: 'carrier',
  carrier_type: 'reported',
});
const EMB1 = familyMember({ sample_id: 'EMB1', role: 'embryo', affected: false, sex: 'und' });
const ROI = { chr: '1', start: 1_000_000, end: 1_001_000, label: 'GENEX', query: 'GENEX' };

// The mother is the indication's affected parent; the father is listed as not a carrier for its
// disorder, whatever he carries otherwise; the embryo is not listed.
const [INDICATION] = indicationsAt(ROI, 'AD', [
  {
    sample_id: 'MOTHER',
    clinical_status: 'affected',
    carrier_status: 'unknown',
    carrier_type: null,
    carrier_evidence: { source: 'pedigree' },
    carrier_test: null,
    pgt_role: 'affected_parent',
  },
  {
    sample_id: 'FATHER',
    clinical_status: 'unaffected',
    carrier_status: 'not_carrier',
    carrier_type: null,
    carrier_evidence: {},
    carrier_test: null,
    pgt_role: null,
  },
]);

// A second indication, at another region, with the father as its affected parent.
const [SECOND] = indicationsAt({ ...ROI, chr: 'X', label: 'GENEY', query: 'GENEY' }, 'XLR', [
  {
    sample_id: 'FATHER',
    clinical_status: 'affected',
    carrier_status: 'unknown',
    carrier_type: null,
    carrier_evidence: {},
    carrier_test: null,
    pgt_role: 'affected_parent',
  },
]).map((indication) => ({ ...indication, position: 2 }));

/** The family's indications as the family page read them, at version v1. */
const held = (...indications: (typeof INDICATION)[]) => ({ indications, indications_version: 'v1' });

/** The indication as a save keeps it, unchanged, with the position it had. */
const kept = (indication: typeof INDICATION) => ({
  position: indication.position,
  label: indication.label,
  roi_query: indication.roi_query,
  inheritance_model: indication.inheritance_model,
  clear_donor: indication.clear_donor,
  causal_variants: indication.causal_variants,
  members: indication.members.map(({ sample_id, clinical_status, carrier_status, carrier_type, carrier_test, pgt_role }) => ({
    sample_id,
    clinical_status,
    carrier_status,
    carrier_type,
    carrier_test,
    pgt_role,
  })),
});

describe('familyIndication', () => {
  it("puts the indication's statuses in place of the members' own, an unlisted member unknown", () => {
    const [mother, father, embryo] = membersForIndication([MOTHER, FATHER, EMB1], INDICATION);

    expect(mother).toMatchObject({ clinical_status: 'affected', affected: true, carrier_evidence: { source: 'pedigree' } });
    expect(father).toMatchObject({ carrier_status: 'not_carrier', carrier_type: null, affected: false });
    expect(embryo).toMatchObject({ clinical_status: 'unknown', carrier_status: 'unknown', affected: false });
    expect(embryo.role).toBe('embryo');
  });

  it("starts the only indication's form from the members' own statuses, and an indication's from its own", () => {
    expect(newIndicationDraft([MOTHER, FATHER], 0)).toEqual({
      position: null,
      label: '',
      roiQuery: '',
      inheritanceModel: '',
      clearDonor: '',
      causalVariants: causalVariantDrafts([]),
      members: {
        MOTHER: { clinical_status: 'affected', carrier_status: 'unknown', carrier_type: null, carrier_test: null, pgt_role: null },
        FATHER: { clinical_status: 'unaffected', carrier_status: 'carrier', carrier_type: 'reported', carrier_test: null, pgt_role: null },
      },
    });
    expect(indicationDraft([MOTHER, FATHER, EMB1], INDICATION)).toMatchObject({
      position: 1,
      label: '',
      roiQuery: 'GENEX',
      inheritanceModel: 'AD',
      members: {
        MOTHER: { clinical_status: 'affected', pgt_role: 'affected_parent' },
        FATHER: { carrier_status: 'not_carrier', pgt_role: null },
        EMB1: { clinical_status: 'unknown', carrier_status: 'unknown', pgt_role: null },
      },
    });
  });

  // A label the region gave the indication starts blank, so that a save after the region
  // changes names it by the new one, never by the region it had; a label of its own stays.
  it("starts the label its region gave it blank, and keeps one of its own", () => {
    const draft = indicationDraft([MOTHER, FATHER], INDICATION);
    expect(draft.label).toBe('');
    expect(indicationsWith(held(INDICATION), { ...draft, roiQuery: 'GENEZ' }, 'p1').indications).toMatchObject([
      { label: '', roi_query: 'GENEZ' },
    ]);
    expect(indicationDraft([MOTHER, FATHER], { ...INDICATION, label: 'Disorder' }).label).toBe('Disorder');
    expect(indicationDraft([MOTHER, FATHER], { ...INDICATION, roi: null, label: 'GENEX' }).label).toBe('');
    expect(indicationDraft([MOTHER, FATHER], { ...INDICATION, roi: null, roi_query: null, label: 'Indication' }).label).toBe(
      '',
    );
  });

  // With more than one indication none takes the members' own statuses (the owner's decision of
  // 2026-12-18): the father's own carrier status need not be that of the new disorder.
  it("names an indication by its label, then its region's genes, each once and none as the region is written", () => {
    const region = (label: string) =>
      ({ query: 'chr1:100-200', label, source: 'region', assembly_id: null, chr: '1', start: 100, end: 200 }) as const;
    const gene = { query: 'gene1', label: 'GENE1', source: 'gene', assembly_id: null, chr: '1', start: 1, end: 9 } as const;

    expect(indicationNames('GENE1', region('GENE1'))).toEqual({ label: 'GENE1', genes: null });
    expect(indicationNames('Disorder', region('GENE1, GENE2'))).toEqual({ label: 'Disorder', genes: 'GENE1, GENE2' });
    expect(indicationNames('chr1:100-200', region('chr1:100-200'))).toEqual({ label: null, genes: null });
    expect(indicationNames('Disorder', gene)).toEqual({ label: 'Disorder', genes: 'GENE1' });
    expect(indicationNames('GENE1', gene)).toEqual({ label: 'GENE1', genes: null });
    expect(indicationNames('Disorder', null)).toEqual({ label: 'Disorder', genes: null });
  });

  it('starts an indication beside others with every member unknown', () => {
    const unknown = { clinical_status: 'unknown', carrier_status: 'unknown', carrier_type: null, carrier_test: null, pgt_role: null };
    expect(newIndicationDraft([MOTHER, FATHER], 1).members).toEqual({ MOTHER: unknown, FATHER: unknown });
  });

  it('saves the trimmed region, leaves an unlabelled indication for the save to name, and drops the carrier type of a non-carrier', () => {
    const draft = newIndicationDraft([FATHER], 0);
    draft.roiQuery = ' GENEX ';
    draft.members.FATHER = { ...draft.members.FATHER, carrier_status: 'not_carrier' };

    expect(indicationsWith(held(), draft, 'p1')).toEqual({
      project_id: 'p1',
      indications_version: 'v1',
      indications: [
        {
          position: null,
          label: '',
          roi_query: 'GENEX',
          inheritance_model: null,
          clear_donor: null,
          causal_variants: [],
          members: [
            {
              sample_id: 'FATHER',
              clinical_status: 'unaffected',
              carrier_status: 'not_carrier',
              carrier_type: null,
              carrier_test: null,
              pgt_role: null,
            },
          ],
        },
      ],
    });
    expect(indicationsWith(held(), { ...draft, roiQuery: '' }, undefined)).toMatchObject({
      project_id: null,
      indications: [{ label: '', roi_query: null }],
    });
  });

  // Each save sends the whole list: the others as they are, each with the position it had, so the
  // backend keeps their regions and their members' evidence.
  it('saves the draft in place of the indication it edits, or after the others, and keeps the others', () => {
    const edited = { ...indicationDraft([MOTHER, FATHER], SECOND), inheritanceModel: 'XLD' as const };
    expect(indicationsWith(held(INDICATION, SECOND), edited, 'p1').indications).toEqual([
      kept(INDICATION),
      // Its label is the one its region gave it: blank, the save names it by its region again.
      expect.objectContaining({ position: 2, label: '', inheritance_model: 'XLD' }),
    ]);

    const added = { ...newIndicationDraft([MOTHER, FATHER], 2), label: 'Third' };
    expect(indicationsWith(held(INDICATION, SECOND), added, 'p1').indications).toEqual([
      kept(INDICATION),
      kept(SECOND),
      expect.objectContaining({ position: null, label: 'Third' }),
    ]);
  });

  it('saves the donor’s status under an X-linked recessive model alone, and keeps it for the others', () => {
    const stated = { ...SECOND, clear_donor: 'egg' as const };
    const draft = indicationDraft([MOTHER, FATHER], stated);
    expect(draft.clearDonor).toBe('egg');
    const saved = (changes: Partial<typeof draft>) =>
      indicationsWith(held(INDICATION, stated), { ...draft, ...changes }, 'p1').indications?.[1].clear_donor;
    expect(saved({})).toBe('egg');
    expect(saved({ clearDonor: 'sperm' })).toBe('sperm');
    expect(saved({ clearDonor: '' })).toBeNull();
    for (const inheritanceModel of ['', 'AD', 'AR', 'XLD', 'mitochondrial'] as const) {
      expect(saved({ inheritanceModel })).toBeNull();
    }
    const other = indicationDraft([MOTHER, FATHER], INDICATION);
    expect(indicationsWith(held(INDICATION, stated), other, 'p1').indications).toEqual([expect.anything(), kept(stated)]);
  });

  it('keeps the causal variants and carrier tests it holds, and numbers a test’s variants as they are saved', () => {
    const named = {
      ...INDICATION,
      causal_variants: [{ name: 'A deletion' }, { name: 'A repeat expansion' }],
      members: INDICATION.members.map((member) =>
        member.sample_id === 'FATHER' ? { ...member, carrier_test: { variants: [1, 2], report: 'R-1' } } : member,
      ),
    };
    const saved = (changes: Partial<ReturnType<typeof indicationDraft>>) => {
      const [indication] =
        indicationsWith(held(named), { ...indicationDraft([MOTHER, FATHER], named), ...changes }, 'p1').indications ?? [];
      return [
        indication.causal_variants?.map(({ name }) => name),
        indication.members?.find(({ sample_id }) => sample_id === 'FATHER')?.carrier_test,
      ];
    };
    const draft = indicationDraft([MOTHER, FATHER], named);
    expect(saved({})).toEqual([['A deletion', 'A repeat expansion'], { variants: [1, 2], report: 'R-1' }]);
    // The first cleared: the second is variant 1 now, and the test names it by that number.
    const [first, second] = draft.causalVariants;
    expect(saved({ causalVariants: [{ ...first, name: ' ' }, second] })).toEqual([
      ['A repeat expansion'],
      { variants: [1], report: 'R-1' },
    ]);
    // A member without a carrier status has no test.
    const father = { ...draft.members.FATHER, carrier_status: 'unknown' as const };
    expect(saved({ members: { ...draft.members, FATHER: father } })[1]).toBeNull();
    // Another indication's edit leaves both as they are.
    expect(indicationsWith(held(named, SECOND), indicationDraft([MOTHER, FATHER], SECOND), 'p1').indications?.[0]).toEqual(
      kept(named),
    );
  });

  it('removes an indication: the later ones move up, each with the position it had', () => {
    expect(indicationsWithout(held(INDICATION, SECOND), 1, undefined)).toEqual({
      project_id: null,
      indications_version: 'v1',
      indications: [kept(SECOND)],
    });
  });

  it('lists an indication’s members’ statuses for the confirmation of indication 1’s', () => {
    const member = (sample_id: string, statuses: Partial<ApiFamilyIndication['members'][number]>) => ({
      sample_id,
      clinical_status: 'unknown' as const,
      carrier_status: 'unknown' as const,
      carrier_type: null,
      carrier_evidence: {},
      carrier_test: null,
      pgt_role: null,
      ...statuses,
    });
    const [indication] = indicationsAt({ chr: '7', start: 1, end: 2, label: 'CFTR', query: 'CFTR' }, 'AR', [
      member('FATHER1', { clinical_status: 'affected', pgt_role: 'affected_parent' }),
      member('MOTHER', { carrier_status: 'carrier', carrier_type: 'proven' }),
      member('PROBAND', { clinical_status: 'unaffected', carrier_status: 'not_carrier', pgt_role: 'index' }),
      member('EMB1', {}),
    ]);

    expect(describeIndicationStatuses(indication)).toBe(
      'FATHER1: affected, affected parent; MOTHER: proven carrier; PROBAND: unaffected, not a carrier, index; EMB1: unknown',
    );
    expect(describeIndicationStatuses({ ...indication, members: [] })).toBe('no member listed');
    expect(describeIndicationStatuses({ ...indication, members: [member('FATHER1', {})], clear_donor: 'egg' })).toBe(
      'FATHER1: unknown; Egg donor: not a carrier',
    );
  });
});
