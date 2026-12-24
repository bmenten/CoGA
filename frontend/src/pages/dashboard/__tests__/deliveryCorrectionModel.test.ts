import { describe, expect, it } from 'vitest';

import type { PregnancyFacts } from '../../../lib/apiSchema.generated';
import { deliveryPackage as pkg } from '../../../test/deliveryPackage';
import {
  changesBetween,
  newIndication,
  newMember,
  packageJson,
  toForm,
  withoutMember,
  type PackageDocument,
} from '../deliveryCorrectionModel';

type PackageIndications = NonNullable<PackageDocument['family']>['indications'];

describe('changesBetween', () => {
  it('finds nothing in a form left as it was', () => {
    expect(changesBetween(pkg, toForm(pkg))).toEqual([]);
  });

  it('turns each edited field into one change, set or removed', () => {
    const form = toForm(pkg);
    form.project = ' PGT2 ';
    form.indications[0] = { key: 0, roi: 'CFTR', inheritance_model: '', clear_donor: '', affected_parents: ['MOTHER'], indexes: [] };
    form.members[2].clinical_status = 'affected';
    form.members[2].sex = 'male';
    form.members[0].role = '';
    form.members[2].hpo_present = 'HP:0001250; HP:0004322';
    form.members[2].hpo_absent = 'HP:0000001';
    form.enabled.apcad = false;
    form.enabled.qc = true;

    expect(changesBetween(pkg, form)).toEqual([
      { path: ['project'], value: 'PGT2' },
      {
        path: ['family', 'indications'],
        value: [{ roi: 'CFTR', affected_parents: ['MOTHER'] }],
      },
      { path: ['members', 'FATHER1', 'role'], value: null },
      { path: ['members', 'EMB1', 'sex'], value: 'male' },
      { path: ['members', 'EMB1', 'clinical_status'], value: 'affected' },
      {
        path: ['members', 'EMB1', 'hpo'],
        value: {
          present: ['HP:0001250', 'HP:0004322'],
          absent: ['HP:0000001'],
        },
      },
      {
        path: ['datasets', 'apcad'],
        value: {
          per_sample: { EMB1: { file: 'apcad/EMB1.csv' } },
          enabled: false,
        },
      },
      { path: ['datasets', 'qc'], value: { report: 'qc.html' } },
    ]);
  });

  it("sets, corrects or clears a member's tissue, and adds a member with one", () => {
    const withTissue: PackageDocument = {
      ...pkg,
      members: (pkg.members ?? []).map((member) =>
        member.sample_id === 'MOTHER' ? { ...member, tissue: 'blood' } : member
      ),
    };
    const form = toForm(withTissue);
    form.members[1].tissue = '';
    form.members[2].tissue = 'trophectoderm';
    form.members.push({ ...newMember('MOTHER_M'), sex: 'female', tissue: 'muscle' });

    expect(changesBetween(withTissue, form)).toEqual([
      { path: ['members', 'MOTHER', 'tissue'], value: null },
      { path: ['members', 'EMB1', 'tissue'], value: 'trophectoderm' },
      { path: ['members', 'MOTHER_M'], value: { sex: 'female', role: 'relative', tissue: 'muscle' } },
    ]);
  });

  it('removes HPO terms all cleared, and an indication left with nothing', () => {
    const withIndexes: PackageDocument = {
      ...pkg,
      family: { family_id: 'FAM001', indications: [{ indexes: ['MOTHER'] }] },
    };
    const form = toForm(withIndexes);
    form.members[2].hpo_present = '  ';
    form.indications[0].indexes = [];

    expect(changesBetween(withIndexes, form)).toEqual([
      { path: ['family', 'indications'], value: null },
      { path: ['members', 'EMB1', 'hpo'], value: null },
    ]);
  });

  it('keeps an indication’s causal variants in their order, and its members’ carrier tests', () => {
    const indication = {
      roi: 'CFTR',
      causal_variants: [{ name: 'Z deletion' }, { chr: '7', pos: 1500, ref: 'G', alt: 'A' }],
      members: { FATHER1: { carrier_status: 'carrier', carrier_test: { variants: [2], report: 'R-1' } } },
    };
    const held: PackageDocument = { ...pkg, family: { family_id: 'FAM001', indications: [indication] } };
    const form = toForm(held);
    expect(changesBetween(held, form)).toEqual([]);
    form.indications[0].inheritance_model = 'AR';
    expect(changesBetween(held, form)).toEqual([
      { path: ['family', 'indications'], value: [{ ...indication, inheritance_model: 'AR' }] },
    ]);
  });

  it("edits any indication and keeps its label, its members' statuses and the other indications", () => {
    const indications = [
      {
        label: 'Cystic fibrosis',
        roi: 'CFTR',
        inheritance_model: 'AR',
        affected_parents: [],
        indexes: ['MOTHER', 'FATHER1'],
        members: { FATHER1: { carrier_status: 'carrier', carrier_type: 'proven' } },
      },
      { roi: 'HTT', inheritance_model: 'AD' },
    ];
    const withTwo: PackageDocument = {
      ...pkg,
      family: { family_id: 'FAM001', indications },
    };
    const form = toForm(withTwo);
    expect(form.indications).toEqual([
      { key: 0, clear_donor: '', ...indications[0] },
      { key: 1, roi: 'HTT', inheritance_model: 'AD', clear_donor: '', affected_parents: [], indexes: [] },
    ]);
    // An unset list and lists in another order are no change.
    form.indications[0].indexes = ['FATHER1', 'MOTHER'];
    expect(changesBetween(withTwo, form)).toEqual([]);

    form.indications[0].roi = ' chr7:1000-2000 ';
    form.indications[1].inheritance_model = 'AR';
    expect(changesBetween(withTwo, form)).toEqual([
      {
        path: ['family', 'indications'],
        value: [
          {
            label: 'Cystic fibrosis',
            roi: 'chr7:1000-2000',
            inheritance_model: 'AR',
            indexes: ['FATHER1', 'MOTHER'],
            members: indications[0].members,
          },
          { roi: 'HTT', inheritance_model: 'AR' },
        ],
      },
    ]);
  });

  const withIndications = (indications: PackageIndications): PackageDocument => ({
    ...pkg,
    family: { family_id: 'FAM001', indications },
  });
  const sent = (from: PackageDocument, form: ReturnType<typeof toForm>) =>
    changesBetween(from, form).find((change) => change.path[1] === 'indications')?.value;

  it('removes an indication whole, with its label and statuses, and keeps one only cleared of its label', () => {
    const first = { roi: 'CFTR', inheritance_model: 'AR' };
    const labelled = {
      label: 'Huntington',
      roi: 'HTT',
      inheritance_model: 'AD',
      members: { FATHER1: { clinical_status: 'affected' } },
    };
    const two = withIndications([first, labelled]);
    const removed = toForm(two);
    removed.indications.splice(1, 1);
    expect(sent(two, removed)).toEqual([first]);

    // Cleared of all it states, an indication is removed; one with a label still states that.
    const cleared = toForm(two);
    cleared.indications[0] = { ...cleared.indications[0], roi: ' ', inheritance_model: '' };
    expect(sent(two, cleared)).toEqual([labelled]);
  });

  it('removes an empty indication the package holds, and does not count it as a change by itself', () => {
    const second = { roi: 'HTT', inheritance_model: 'AD' };
    const emptyFirst = withIndications([{}, second]);
    const form = toForm(emptyFirst);
    expect(changesBetween(emptyFirst, form)).toEqual([]);
    form.indications.splice(0, 1);
    expect(sent(emptyFirst, form)).toEqual([second]);

    const onlyEmpty = withIndications([{}]);
    expect(changesBetween(onlyEmpty, { ...toForm(onlyEmpty), indications: [] })).toEqual([
      { path: ['family', 'indications'], value: null },
    ]);
  });

  it('adds an indication, and leaves out one added and not filled', () => {
    const form = toForm(pkg);
    form.indications.push(newIndication(form.indications));
    expect(changesBetween(pkg, form)).toEqual([]);
    form.indications[1].roi = 'HTT';
    expect(sent(pkg, form)).toEqual([{ inheritance_model: 'AR' }, { roi: 'HTT' }]);
  });

  it('removes a member with every place the package names it', () => {
    const carrier = { carrier_status: 'carrier' };
    const listed = withIndications([
      { roi: 'CFTR', affected_parents: ['MOTHER'], members: { MOTHER: carrier, FATHER1: carrier } },
      { roi: 'HTT', indexes: ['MOTHER'], members: { MOTHER: carrier } },
    ]);
    expect(changesBetween(listed, withoutMember(toForm(listed), 'MOTHER'))).toEqual([
      {
        path: ['family', 'indications'],
        value: [{ roi: 'CFTR', members: { FATHER1: carrier } }, { roi: 'HTT' }],
      },
      { path: ['members', 'MOTHER'], value: null },
      { path: ['members', 'EMB1', 'mother'], value: null },
    ]);
    // Added back, the member has its statuses for each indication again.
    const back = withoutMember(toForm(listed), 'MOTHER');
    back.members.push(newMember('MOTHER'));
    expect(sent(listed, back)).toEqual([
      { roi: 'CFTR', members: { MOTHER: carrier, FATHER1: carrier } },
      { roi: 'HTT', members: { MOTHER: carrier } },
    ]);
  });

  it('does not take the spaces around a region for a change', () => {
    const spaced = withIndications([{ roi: ' CFTR', inheritance_model: 'AR' }, { roi: ' ' }]);
    expect(changesBetween(spaced, toForm(spaced))).toEqual([]);
  });

  it('adds a member whole, removes one, and changes whom a member is related to', () => {
    const form = toForm(pkg);
    form.members = form.members.filter((member) => member.sample_id !== 'EMB1');
    form.members[1].related_to = ['FATHER1'];
    form.members.push({
      ...newMember('REL1'),
      sex: 'male',
      clinical_status: 'affected',
      related_to: ['MOTHER'],
      hpo_present: 'HP:0001250',
    });

    expect(changesBetween(pkg, form)).toEqual([
      { path: ['members', 'MOTHER', 'related_to'], value: ['FATHER1'] },
      { path: ['members', 'EMB1'], value: null },
      {
        path: ['members', 'REL1'],
        value: {
          sex: 'male',
          role: 'relative',
          clinical_status: 'affected',
          hpo: { present: ['HP:0001250'], absent: [] },
          related_to: ['MOTHER'],
        },
      },
    ]);
  });

  it('corrects the pregnancy a NIPT package names', () => {
    const nipt: PackageDocument = { project: 'NIPT', analysis_type: 'monogenic_nipt' };
    const form = toForm(nipt);
    expect(form.pregnancy_id).toBe('');
    expect(changesBetween(nipt, { ...form, pregnancy_id: ' ZW1 ' })).toEqual([{ path: ['pregnancy_id'], value: 'ZW1' }]);
    expect(changesBetween({ ...nipt, pregnancy_id: 'ZW1' }, { ...form, pregnancy_id: '' })).toEqual([
      { path: ['pregnancy_id'], value: null },
    ]);
  });

  it('corrects what a NIPT package states of its pregnancy: the facts stated, or none', () => {
    const nipt: PackageDocument = {
      project: 'NIPT',
      analysis_type: 'monogenic_nipt',
      pregnancy_id: 'ZW1',
      pregnancy_facts: { circumstances: ['egg_donation'], gestational_age: '12+3' },
    };
    const form = toForm(nipt);
    expect(form.pregnancy_facts).toEqual({ gestational_age: '12+3', circumstances: ['egg_donation'] });
    expect(changesBetween(nipt, form)).toEqual([]);
    const changed = (pregnancy_facts: PregnancyFacts) => changesBetween(nipt, { ...form, pregnancy_facts });
    // "None known" is a fact; a fact not stated is left out.
    expect(changed({ gestational_age: null, circumstances: [] })).toEqual([
      { path: ['pregnancy_facts'], value: { circumstances: [] } },
    ]);
    expect(changed({ gestational_age: null, circumstances: null })).toEqual([{ path: ['pregnancy_facts'], value: null }]);
    expect(Object.keys(JSON.parse(packageJson(nipt)))).toEqual([
      'project',
      'analysis_type',
      'pregnancy_id',
      'pregnancy_facts',
    ]);
  });

  it('corrects what the family is in CoGA for', () => {
    const eqa: PackageDocument = { project: 'WGS', family: { family_id: 'FAM001', purpose: 'eqa' } };
    const form = toForm(eqa);
    expect(form.purpose).toBe('eqa');
    expect(changesBetween(eqa, { ...form, purpose: 'control' })).toEqual([
      { path: ['family', 'purpose'], value: 'control' },
    ]);
    expect(changesBetween(eqa, { ...form, purpose: '' })).toEqual([{ path: ['family', 'purpose'], value: null }]);
  });

  it('reads a package without members, datasets or a family', () => {
    const bare: PackageDocument = { project: null };
    expect(toForm(bare)).toEqual({
      project: '',
      analysis_type: '',
      pregnancy_id: '',
      pregnancy_facts: { gestational_age: null, circumstances: null },
      purpose: '',
      indications: [],
      members: [],
      enabled: {},
    });
    expect(changesBetween(bare, toForm(bare))).toEqual([]);
  });
});

describe('packageJson', () => {
  it('writes the package in the format order, whatever order it was kept in', () => {
    const kept = {
      extra: { origin: 'manual' },
      members: [{ role: 'father', sex: 'male', sample_id: 'FATHER_1' }],
      family: { family_id: 'FAM001' },
      schema: 'coga-package/1',
    } as unknown as PackageDocument;

    expect(packageJson(kept)).toBe(
      JSON.stringify(
        {
          schema: 'coga-package/1',
          family: { family_id: 'FAM001' },
          members: [{ sample_id: 'FATHER_1', sex: 'male', role: 'father' }],
          extra: { origin: 'manual' },
        },
        null,
        2
      )
    );
  });
});
