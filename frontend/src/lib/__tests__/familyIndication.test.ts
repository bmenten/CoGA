import { describe, expect, it } from 'vitest';
import { firstIndication, indicationDraft, indicationUpdate, membersForIndication } from '../familyIndication';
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
    pgt_role: 'affected_parent',
  },
  {
    sample_id: 'FATHER',
    clinical_status: 'unaffected',
    carrier_status: 'not_carrier',
    carrier_type: null,
    carrier_evidence: {},
    pgt_role: null,
  },
]);

describe('familyIndication', () => {
  it('reads the first indication, none without one', () => {
    expect(firstIndication({ indications: [INDICATION] })).toBe(INDICATION);
    expect(firstIndication({ indications: [] })).toBeNull();
    expect(firstIndication(undefined)).toBeNull();
  });

  it("puts the indication's statuses in place of the members' own, an unlisted member unknown", () => {
    const [mother, father, embryo] = membersForIndication([MOTHER, FATHER, EMB1], INDICATION);

    expect(mother).toMatchObject({ clinical_status: 'affected', affected: true, carrier_evidence: { source: 'pedigree' } });
    expect(father).toMatchObject({ carrier_status: 'not_carrier', carrier_type: null, affected: false });
    expect(embryo).toMatchObject({ clinical_status: 'unknown', carrier_status: 'unknown', affected: false });
    expect(embryo.role).toBe('embryo');
  });

  it("keeps the members' own statuses without an indication", () => {
    const members = [MOTHER, FATHER];
    expect(membersForIndication(members, null)).toBe(members);
  });

  it("starts a new indication's form from the members' own statuses, and an indication's from its own", () => {
    expect(indicationDraft([MOTHER, FATHER], null)).toEqual({
      label: '',
      roiQuery: '',
      inheritanceModel: '',
      members: {
        MOTHER: { clinical_status: 'affected', carrier_status: 'unknown', carrier_type: null, pgt_role: null },
        FATHER: { clinical_status: 'unaffected', carrier_status: 'carrier', carrier_type: 'reported', pgt_role: null },
      },
    });
    expect(indicationDraft([MOTHER, FATHER, EMB1], INDICATION)).toMatchObject({
      label: 'GENEX',
      roiQuery: 'GENEX',
      inheritanceModel: 'AD',
      members: {
        MOTHER: { clinical_status: 'affected', pgt_role: 'affected_parent' },
        FATHER: { carrier_status: 'not_carrier', pgt_role: null },
        EMB1: { clinical_status: 'unknown', carrier_status: 'unknown', pgt_role: null },
      },
    });
  });

  it('saves the trimmed region, names an unlabelled indication by it, and drops the carrier type of a non-carrier', () => {
    const draft = indicationDraft([FATHER], null);
    draft.roiQuery = ' GENEX ';
    draft.members.FATHER = { ...draft.members.FATHER, carrier_status: 'not_carrier' };

    expect(indicationUpdate(draft, 'p1')).toEqual({
      project_id: 'p1',
      indications: [
        {
          label: 'GENEX',
          roi_query: 'GENEX',
          inheritance_model: null,
          members: [
            {
              sample_id: 'FATHER',
              clinical_status: 'unaffected',
              carrier_status: 'not_carrier',
              carrier_type: null,
              pgt_role: null,
            },
          ],
        },
      ],
    });
    expect(indicationUpdate({ ...draft, roiQuery: '' }, undefined)).toMatchObject({
      project_id: null,
      indications: [{ label: 'Indication', roi_query: null }],
    });
  });
});
