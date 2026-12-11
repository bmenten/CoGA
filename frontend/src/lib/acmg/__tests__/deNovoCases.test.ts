// The de novo criteria PS2/PM6 (REQ-DIAG-002) on the cases the backend's ranking flag reads too
// (backend/tests/test_de_novo_cases.py). Each case of fixtures/deNovoCases.json says whether
// PS2/PM6 are assessed (offered, with any disposition) or not applicable. The ranking flag is
// stricter: a shallow parental reference call or a homozygous proband is left out of the
// ranking, but offered here for the analyst's review with its caveat (the case's note says so).
import { describe, expect, it } from 'vitest';

import cases from '../../__tests__/fixtures/deNovoCases.json';
import { evaluateAcmg } from '../evaluate';
import { parentLinksFromRelationships, personOfSamples, type PedigreeRelationshipLike } from '../pedigree';
import type { AcmgFamilyMemberCall, AcmgPhenotypeContext, AcmgSuggestion } from '../types';

interface DeNovoCase {
  id: string;
  chrom: string;
  hemizygous_in_males: boolean;
  members: string[][]; // [sample, sex, clinical status, role]
  parent_child: string[][]; // [parent, child, role]
  same_individual: string[][];
  calls: Partial<Record<string, (string | number | null)[]>>; // sample: [GT, DP]
  acmg: string;
  acmg_evidence?: string;
}

const CASES: DeNovoCase[] = cases.cases;
const SPECIFIC: AcmgPhenotypeContext = { probandHpoIds: ['HP:0001250'], phenotypeScore: 0.72 };

const deNovoSuggestions = (testCase: DeNovoCase, reverse: boolean): AcmgSuggestion[] => {
  const order = <T>(items: T[]): T[] => (reverse ? [...items].reverse() : [...items]);
  const relationships: PedigreeRelationshipLike[] = [
    ...testCase.parent_child.map(([parent, child, role]) => ({
      relationship_type: 'parent_child',
      sample_id_a: parent,
      sample_id_b: child,
      role_a: role,
      role_b: 'child',
    })),
    ...testCase.same_individual.map(([first, second]) => ({
      relationship_type: 'same_individual',
      sample_id_a: reverse ? second : first,
      sample_id_b: reverse ? first : second,
    })),
  ];
  const members: AcmgFamilyMemberCall[] = order(testCase.members).map(([sampleId, sex, status, role]) => {
    const call = testCase.calls[sampleId];
    return {
      sampleId,
      role,
      affected: status === 'affected',
      sex,
      gt: call ? String(call[0]) : undefined,
      dp: typeof call?.[1] === 'number' ? call[1] : undefined,
    };
  });
  const ordered = order(relationships);
  const suggestions = evaluateAcmg(
    { effect: 'missense_variant', chr: testCase.chrom, hemizygous_in_males: testCase.hemizygous_in_males },
    undefined,
    SPECIFIC,
    { members, parentLinks: parentLinksFromRelationships(ordered), personOf: personOfSamples(ordered) },
  );
  return suggestions.filter((suggestion) => suggestion.code === 'PS2' || suggestion.code === 'PM6');
};

const outcome = (suggestions: AcmgSuggestion[]): string =>
  suggestions.every((suggestion) => suggestion.disposition === 'not_applicable') ? 'not_assessed' : 'assessed';

describe('PS2/PM6 on the shared de novo cases (fixtures/deNovoCases.json)', () => {
  it.each(CASES.map((testCase) => [testCase.id, testCase] as const))('%s', (_id, testCase) => {
    const suggestions = deNovoSuggestions(testCase, false);
    expect(suggestions.map((suggestion) => suggestion.code).sort()).toEqual(['PM6', 'PS2']);
    expect(outcome(suggestions)).toBe(testCase.acmg);
    if (testCase.acmg_evidence) {
      expect(suggestions.every((suggestion) => suggestion.evidence.includes(testCase.acmg_evidence!))).toBe(true);
    }
  });

  it.each(CASES.map((testCase) => [testCase.id, testCase] as const))(
    '%s does not depend on the order of members and links',
    (_id, testCase) => {
      expect(deNovoSuggestions(testCase, true)).toEqual(deNovoSuggestions(testCase, false));
    },
  );
});
