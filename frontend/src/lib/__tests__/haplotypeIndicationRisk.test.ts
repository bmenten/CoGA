// What a haplotype track reads at the family's indications: each one's call at its own ROI, under
// its model and with its members' statuses, as the backend calls the embryos there, and the
// worst of them on the track's border, as the family page reads an embryo's calls together.
import { describe, expect, it } from 'vitest';

import type { ApiFamilyIndication, ApiFamilyMember } from '../apiTypes';
import { membersForIndication } from '../familyIndication';
import {
  describeIndicationRisks,
  readIndicationRisks,
  worstIndicationState,
  type IndicationRisk,
  type TrackIndication,
} from '../haplotypeIndicationRisk';
import { defaultDiseaseHaplotypeModel, type ClearDonor } from '../diseaseHaplotype';
import type { HaplotypePlace, HaplotypeRiskRegion, HaplotypeSampleLike } from '../haplotypeBlocks';
import type { HaplotypeRiskState } from '../haplotypeRisk';
import parityCases from './fixtures/pgtEmbryoCallCases.json';
import { placed, type TestMember } from '../../test/placedMember';
import { trackIndication } from '../../test/trackIndication';

interface IndicationCase {
  name: string;
  members: ApiFamilyMember[];
  samples: (HaplotypeSampleLike & HaplotypePlace)[];
  indications: (Pick<ApiFamilyIndication, 'position' | 'members'> & {
    inheritance_model: string | null;
    region: HaplotypeRiskRegion;
    calls: Record<string, { state: HaplotypeRiskState }>;
  })[];
}

/** A family with one indication, whose members' statuses are its own. */
interface FamilyCase {
  name: string;
  inheritance_model: string | null;
  clear_donor?: ClearDonor | null;
  region: HaplotypeRiskRegion;
  members: TestMember[];
  assessed_only?: TestMember[];
  samples: HaplotypeSampleLike[];
  calls: Record<string, { state: HaplotypeRiskState }>;
}

const { indication_cases, cases } = parityCases as unknown as {
  indication_cases: (Omit<IndicationCase, 'samples'> & { samples: HaplotypeSampleLike[] })[];
  cases: FamilyCase[];
};

/** The samples as the haplotype response serves them, each with its member's place in the pedigree. */
const withPlaces = (
  samples: HaplotypeSampleLike[],
  members: readonly TestMember[],
): (HaplotypeSampleLike & HaplotypePlace)[] =>
  samples.map((sample) => {
    const { parent_side, parent_role, parents, mothers_family, open_sides, parents_related } = placed(
      members.find(({ sample_id }) => sample_id === sample.sample) ?? { sample_id: sample.sample },
    );
    return { ...sample, parent_side, parent_role, parents, mothers_family, open_sides, parents_related };
  });

const families: IndicationCase[] = indication_cases.map((family) => ({
  ...family,
  samples: withPlaces(family.samples, family.members),
}));

// The backend's order (pgt_analysis._WORST_FIRST): the first state one of the calls is, is the
// combined call.
const WORST_FIRST: HaplotypeRiskState[] = ['affected_or_at_risk', 'uninformative', 'carrier', 'unaffected_non_carrier'];

// The family's indications as the genome views hand them to a track.
const trackIndications = (family: IndicationCase): TrackIndication[] =>
  family.indications.map((indication) =>
    trackIndication({
      position: indication.position,
      label: `Indication ${indication.position}`,
      inheritanceModel: indication.inheritance_model,
      region: indication.region,
      members: membersForIndication(family.members, {
        position: indication.position,
        label: `Indication ${indication.position}`,
        roi_query: null,
        roi: null,
        inheritance_model: indication.inheritance_model as ApiFamilyIndication['inheritance_model'],
        clear_donor: null,
        members: indication.members,
      }),
    }),
  );

const risk = (overrides: Partial<IndicationRisk>): IndicationRisk => ({
  indication: trackIndication(),
  region: { chr: '1', start: 400, end: 600 },
  model: defaultDiseaseHaplotypeModel('AD'),
  state: 'uninformative',
  uncalledWarning: null,
  ...overrides,
});

describe('readIndicationRisks', () => {
  const embryos = families.flatMap((family) =>
    Object.keys(family.indications[0].calls).map((sample) => [`${family.name}: ${sample}`, family, sample] as const),
  );

  // Parity with the backend's calls at each indication (fixtures/pgtEmbryoCallCases.json): a track
  // drawing every indication's chromosome reads each its own call, and shows their combined call.
  it.each(embryos)('%s', (_name, family, sample) => {
    const member = family.members.find((listed) => listed.sample_id === sample)!;
    const risks = readIndicationRisks({
      indications: trackIndications(family),
      chroms: family.indications.map((indication) => String(indication.region.chr)),
      samples: family.samples,
      member: { sample_id: sample, role: member.role, sex: member.sex },
      blocksOutdated: false,
    });

    const expected = family.indications.map((indication) => indication.calls[sample].state);
    expect(risks.map((read) => read.state)).toEqual(expected);
    expect(worstIndicationState(risks, trackIndications(family))).toBe(
      WORST_FIRST.find((state) => expected.includes(state)),
    );
  });

  // The haplotype response names the embryos' parents by their samples: their statuses count for
  // the homologs of their side, as in the backend's calls.
  it.each(cases.filter(({ members }) => members.some((member) => member.parent_side || member.open_sides)).map((entry) => [entry.name, entry] as const))(
    'reads the parents the samples name: %s',
    (_name, { inheritance_model, clear_donor, region, members, samples, calls }) => {
      const indication = trackIndication({
        inheritanceModel: inheritance_model,
        clearDonor: clear_donor ?? null,
        region,
        members: members.map((member) => ({
          ...member,
          parent_side: undefined,
          parent_role: undefined,
          parents: undefined,
          mothers_family: undefined,
          open_sides: undefined,
          parents_related: undefined,
        })),
      });
      const named = withPlaces(samples, members);
      Object.entries(calls).forEach(([sample, expected]) => {
        const [read] = readIndicationRisks({
          indications: [indication],
          chroms: [String(region.chr)],
          samples: named,
          member: members.find((member) => member.sample_id === sample)!,
          blocksOutdated: false,
        });
        expect(read.state, sample).toBe(expected.state);
      });
    },
  );

  it('reads only the indications whose ROI is on a chromosome the track draws', () => {
    const [family] = families;
    const risks = readIndicationRisks({
      indications: trackIndications(family),
      chroms: ['chr2'],
      samples: family.samples,
      member: { sample_id: 'E1', role: 'embryo', sex: 'female' },
      blocksOutdated: false,
    });
    expect(risks.map((read) => read.indication.position)).toEqual([2]);
  });

  // Without both a region and a model the haplotypes trace, an indication is read nowhere; from
  // outdated blocks, without blocks, or for an embryo its calls leave uncalled for mixed
  // homologs, it is read uninformative.
  it('reads an indication nowhere without an ROI and a model, and uninformative where its calls cannot be read', () => {
    const [family] = families;
    const [first, second] = trackIndications(family);
    const read = (indications: TrackIndication[], samples = family.samples, blocksOutdated = false) =>
      readIndicationRisks({
        indications,
        chroms: ['1', '2'],
        samples,
        member: { sample_id: 'E1', role: 'embryo', sex: 'female' },
        blocksOutdated,
      }).map((entry) => entry.state);

    expect(read([{ ...first, region: null }, { ...second, inheritanceModel: 'mitochondrial' }])).toEqual([]);
    const without = family.samples.map((entry) => (entry.sample === 'E1' ? { ...entry, segments: [] } : entry));
    expect(read([first, second], without)).toEqual(['uninformative', 'uninformative']);
    expect(read([first, second], family.samples, true)).toEqual(['uninformative', 'uninformative']);
    // Nor with a member whose place in the pedigree the haplotype response does not name.
    const added = { sample_id: 'ADDED', person_id: 'ADDED', clinical_status: 'unknown' };
    expect(read([{ ...first, members: [...first.members, added] }, second])).toEqual([
      'uninformative',
      read([second])[0],
    ]);
    expect(read([first, { ...second, uncalled: new Map([['E1', 'mixed']]) }])).toEqual([
      'affected_or_at_risk',
      'uninformative',
    ]);
  });

  // The analysis withheld the disease haplotype: a member it is read from fails a QC gate at the
  // ROI. The track resolves none either, so no lane carries it and every member is uninformative,
  // with the family page's warning.
  it('reads no disease haplotype at an indication that withholds it, and every member uninformative', () => {
    const [family] = families;
    const [first] = trackIndications(family);
    const read = (indication: TrackIndication, sample_id: string) =>
      readIndicationRisks({
        indications: [indication],
        chroms: ['1', '2'],
        samples: family.samples,
        member: { sample_id, role: 'embryo', sex: 'female' },
        blocksOutdated: false,
      });

    const [resolved] = read(first, 'E1');
    expect(resolved.model.signatures.length).toBeGreaterThan(0);
    const [withheld] = read({ ...first, diseaseHaplotypeWithheld: 'withheld' }, 'E1');
    expect(withheld).toMatchObject({ state: 'uninformative', uncalledWarning: 'withheld' });
    expect(withheld.model.signatures).toEqual([]);
  });
});

describe('worstIndicationState', () => {
  const states = (...list: HaplotypeRiskState[]) => list.map((state) => risk({ state }));
  const read = trackIndication({ region: { chr: '1', start: 400, end: 600 } });

  it("is the worst of the indications' states, in the backend's order, and none without any", () => {
    expect(worstIndicationState(states('unaffected_non_carrier', 'carrier'), [read])).toBe('carrier');
    expect(worstIndicationState(states('carrier', 'uninformative'), [read])).toBe('uninformative');
    expect(worstIndicationState(states('uninformative', 'affected_or_at_risk'), [read])).toBe('affected_or_at_risk');
    expect(worstIndicationState([], [read])).toBeNull();
  });

  // As combined_call: an indication the family page calls no embryo at (no ROI, or no model the
  // haplotypes trace) counts as uninformative beside those read, never as unaffected; with none
  // read, there is no state.
  it('reads an indication called nowhere as uninformative beside those read', () => {
    const noRoi = trackIndication({ position: 2, region: null });
    const noModel = trackIndication({ position: 3, inheritanceModel: 'mitochondrial' });
    expect(worstIndicationState(states('unaffected_non_carrier'), [read, noRoi])).toBe('uninformative');
    expect(worstIndicationState(states('carrier'), [read, noModel])).toBe('uninformative');
    expect(worstIndicationState(states('affected_or_at_risk'), [read, noRoi])).toBe('affected_or_at_risk');
    expect(worstIndicationState([], [noRoi])).toBeNull();
  });
});

describe('describeIndicationRisks', () => {
  it('names each indication, its ROI and its state, and none assessed without any', () => {
    expect(
      describeIndicationRisks(
        [
          risk({ state: 'carrier' }),
          risk({
            indication: trackIndication({ position: 2, label: 'Disorder B' }),
            region: { chr: 'chrX', start: 1_000, end: 2_000 },
            state: 'affected_or_at_risk',
          }),
        ],
        [
          trackIndication({ region: { chr: '1', start: 400, end: 600 } }),
          trackIndication({ position: 2, label: 'Disorder B', region: { chr: 'chrX', start: 1_000, end: 2_000 } }),
          trackIndication({ position: 3, label: 'Disorder C', region: null }),
        ],
      ),
    ).toBe(
      'risk state at Disorder A (chr1:400–600): carrier; risk state at Disorder B (chrX:1,000–2,000): affected / at risk; ' +
        'Disorder C: not called (no region of interest or inheritance model), read as uninformative',
    );
    expect(describeIndicationRisks([], [trackIndication({ region: null })])).toBe('risk state: not assessed');
  });
});
