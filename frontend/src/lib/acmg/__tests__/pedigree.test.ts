// The proband's parents for the de novo criteria (PM6/PS2) come from the pedigree's
// parent-child links, read as the backend's de novo mode reads them
// (small_variant_inheritance_pairs._parent_child_links). The member roles cannot tell a parent
// from a grandparent: a PED import stores everyone who has a child as 'father' or 'mother'.

import { describe, expect, it } from 'vitest';

import {
  biologicalParentsOf,
  parentageFromSampleQc,
  parentLinksFromRelationships,
  parentsOf,
  personOfSamples,
} from '../pedigree';

describe('personOfSamples', () => {
  it('names the person of each sample the same-individual links join by its first sample ID', () => {
    const link = (a: string, b: string) => ({ relationship_type: 'same_individual', sample_id_a: a, sample_id_b: b });
    expect(
      personOfSamples([
        link('PLASMA2', 'PLASMA1'),
        link('PLASMA3', 'PLASMA2'),
        { relationship_type: 'parent_child', sample_id_a: 'PLASMA1', sample_id_b: 'FETUS', role_a: 'mother', role_b: 'child' },
      ]),
    ).toEqual({ PLASMA1: 'PLASMA1', PLASMA2: 'PLASMA1', PLASMA3: 'PLASMA1' });
    expect(personOfSamples(null)).toEqual({});
  });
});

describe('parentLinksFromRelationships', () => {
  it('reads a parent-child link with the parent on either side', () => {
    expect(
      parentLinksFromRelationships([
        { relationship_type: 'parent_child', sample_id_a: 'F', sample_id_b: 'P', role_a: 'father', role_b: 'child' },
        { relationship_type: 'parent_child', sample_id_a: 'P', sample_id_b: 'M', role_a: 'child', role_b: 'Mother' },
      ]),
    ).toEqual([
      { childId: 'P', parentId: 'F', role: 'father' },
      { childId: 'P', parentId: 'M', role: 'mother' },
    ]);
  });

  it('keeps a generic parent with their role, as the backend does', () => {
    expect(
      parentLinksFromRelationships([
        { relationship_type: 'parent_child', sample_id_a: 'X', sample_id_b: 'P', role_a: 'parent', role_b: 'child' },
      ]),
    ).toEqual([{ childId: 'P', parentId: 'X', role: 'parent' }]);
  });

  it('skips couples, incomplete links and links without a parent role, as the backend does', () => {
    expect(
      parentLinksFromRelationships([
        { relationship_type: 'couple', sample_id_a: 'F', sample_id_b: 'M', role_a: 'partner', role_b: 'partner' },
        { relationship_type: 'parent_child', sample_id_a: '', sample_id_b: 'P', role_a: 'father', role_b: 'child' },
        { relationship_type: 'parent_child', sample_id_a: 'F', sample_id_b: 'P', role_a: 'father', role_b: null },
        { relationship_type: 'parent_child', sample_id_a: 'F', sample_id_b: 'P', role_a: null, role_b: 'child' },
      ]),
    ).toEqual([]);
  });

  it('reads no links from a family without relationships', () => {
    expect(parentLinksFromRelationships(undefined)).toEqual([]);
    expect(parentLinksFromRelationships([])).toEqual([]);
  });
});

describe('parentsOf', () => {
  const links = [
    { childId: 'P', parentId: 'F', role: 'father' as const },
    { childId: 'P', parentId: 'M', role: 'mother' as const },
    { childId: 'F', parentId: 'GF', role: 'father' as const },
  ];

  it("names a child's own father and mother, not a grandparent", () => {
    expect(parentsOf('P', links)).toEqual({ father: 'F', mother: 'M' });
    expect(parentsOf('F', links)).toEqual({ father: 'GF', mother: undefined });
    expect(parentsOf('GF', links)).toEqual({ father: undefined, mother: undefined });
  });

  it('names no father or mother from a generic parent link', () => {
    expect(parentsOf('P', [{ childId: 'P', parentId: 'X', role: 'parent' }])).toEqual({
      father: undefined,
      mother: undefined,
    });
  });

  it('names no father when the pedigree gives the child two', () => {
    expect(parentsOf('P', [...links, { childId: 'P', parentId: 'X', role: 'father' }])).toEqual({
      father: undefined,
      mother: 'M',
    });
  });
});

describe('biologicalParentsOf', () => {
  it('lists each parent person linked to the child in any role, once, across the child\'s samples', () => {
    const links = [
      { childId: 'P', parentId: 'M', role: 'mother' as const },
      { childId: 'P2', parentId: 'M2', role: 'mother' as const },
      { childId: 'P2', parentId: 'X', role: 'parent' as const },
      { childId: 'F', parentId: 'GF', role: 'father' as const },
    ];
    const personOf = { P2: 'P', P: 'P', M2: 'M', M: 'M' };
    expect(biologicalParentsOf('P', links, personOf)).toEqual(['M', 'X']);
    expect(biologicalParentsOf('P', links)).toEqual(['M']);
  });
});

// The Sample QC's parentage checks of the proband decide PS2 (confirmed) or PM6 (assumed).
describe('parentageFromSampleQc', () => {
  const pair = (a: string, b: string, status: string, inferred = 'parent-child', expected = 'parent-child') => ({
    sample_a: a,
    sample_b: b,
    expected_relationship: expected,
    inferred_relationship: inferred,
    status,
    message: `${a}-${b} ${status}`,
  });
  const mendel = (status: string) => ({ child: 'P', parents: ['F', 'M'], status, message: `Mendelian ${status}.` });

  it('confirms a parent whose parent-child check passes, with the child on either side', () => {
    expect(
      parentageFromSampleQc('P', {
        relatedness_checks: [pair('F', 'P', 'pass'), pair('P', 'M', 'pass'), pair('F', 'M', 'pass', 'unrelated', 'unrelated')],
        mendelian_checks: [mendel('pass')],
      }),
    ).toEqual({
      F: { status: 'confirmed', message: 'F-P pass' },
      M: { status: 'confirmed', message: 'P-M pass' },
    });
  });

  it('refutes a failed pair and leaves a warning unconfirmed', () => {
    expect(
      parentageFromSampleQc('P', {
        relatedness_checks: [pair('F', 'P', 'fail', 'unrelated'), pair('M', 'P', 'warn', 'indeterminate')],
      }),
    ).toEqual({
      F: { status: 'refuted', message: 'F-P fail' },
      M: { status: 'unconfirmed', message: 'M-P warn' },
    });
  });

  it('does not confirm a passing pair beside a Mendelian check that warns or fails, but does beside one that could not run', () => {
    const relatedness_checks = [pair('F', 'P', 'pass'), pair('M', 'P', 'pass')];
    for (const status of ['warn', 'fail']) {
      expect(parentageFromSampleQc('P', { relatedness_checks, mendelian_checks: [mendel(status)] }).F).toEqual({
        status: 'unconfirmed',
        message: `F-P pass Mendelian ${status}.`,
      });
    }
    expect(parentageFromSampleQc('P', { relatedness_checks, mendelian_checks: [mendel('skip')] }).F?.status).toBe('confirmed');
  });

  it("reads no parent from another member's pairs, a non-parent pair or no Sample QC", () => {
    expect(
      parentageFromSampleQc('P', {
        relatedness_checks: [pair('GF', 'F', 'pass'), pair('S', 'P', 'pass', 'sibling', 'sibling')],
      }),
    ).toEqual({});
    expect(parentageFromSampleQc('P', undefined)).toEqual({});
  });

  it('resolves parentsOf and parentageFromSampleQc across same-individual samples', () => {
    const personOf = { P1: 'P1', P2: 'P1', M1: 'M1', M2: 'M1' };
    const links = [
      { childId: 'P1', parentId: 'M1', role: 'mother' as const },
      { childId: 'P2', parentId: 'M2', role: 'mother' as const },
      { childId: 'P1', parentId: 'F', role: 'father' as const },
    ];
    expect(parentsOf('P2', links, personOf)).toEqual({ father: 'F', mother: 'M1' });

    const checks = parentageFromSampleQc(
      'P2',
      {
        relatedness_checks: [pair('M2', 'P1', 'pass'), pair('F', 'P1', 'fail', 'unrelated')],
      },
      personOf,
    );
    expect(checks.M1?.status).toBe('confirmed');
    expect(checks.M2?.status).toBe('confirmed');
    expect(checks.F?.status).toBe('refuted');
  });
});
