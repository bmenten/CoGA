import type { ApiFamilyMember } from '../lib/apiTypes';

/** A family member as the API serves it: the four fields a test names, the rest at their defaults. */
export function familyMember(
  fields: Pick<ApiFamilyMember, 'sample_id' | 'role' | 'affected' | 'sex'> &
    Partial<ApiFamilyMember>
): ApiFamilyMember {
  return {
    tissue: null,
    clinical_status: fields.affected ? 'affected' : 'unaffected',
    carrier_status: 'unknown',
    carrier_type: null,
    carrier_evidence: {},
    active: true,
    sample_metadata: {},
    sequencing_qc: {},
    ...fields,
  };
}
