import { parentLinksFromRelationships, personOfSamples, type AcmgFamilyContext } from '../../lib/acmg';
import type { ApiFamilyRelationship } from '../../lib/apiTypes';
import type { FamilyMember, SmallVariantGenotype } from './smallVariantTypes';

/**
 * A variant's calls in the family as the de novo and segregation rules read them (lib/acmg): each
 * member's call, who is whose parent (the member roles cannot say: a grandparent is a 'father' or
 * 'mother' too) and which samples are one person's.
 */
export const variantFamilyCalls = (
  variant: { genotypes: Pick<SmallVariantGenotype, 'sample' | 'gt' | 'dp' | 'ad'>[] },
  members: readonly FamilyMember[],
  relationships?: readonly ApiFamilyRelationship[],
) =>
  ({
    members: members.map((member) => {
      const call = variant.genotypes.find((genotype) => genotype.sample === member.sample_id);
      return {
        sampleId: member.sample_id,
        role: member.role,
        affected: Boolean(member.affected) || member.clinical_status === 'affected',
        gt: call?.gt,
        dp: call?.dp,
        ad: call?.ad,
        sex: member.sex,
      };
    }),
    parentLinks: parentLinksFromRelationships(relationships),
    personOf: personOfSamples(relationships),
  }) satisfies AcmgFamilyContext;
