import { isBlankVariant, type CausalVariantDraft } from '../../lib/causalVariants';
import type { IndicationMemberStatuses } from '../../lib/familyIndication';

/**
 * The two cells of a member's carrier test in the indication's form: which of the causal variants above was tested,
 * and the report's number. Open once the member has a carrier status, which the test gave.
 */
export default function CarrierTestFields({
  sampleId,
  member,
  variants,
  busy,
  onChange,
}: {
  sampleId: string;
  member: IndicationMemberStatuses;
  variants: CausalVariantDraft[];
  busy: boolean;
  onChange: (test: IndicationMemberStatuses['carrier_test']) => void;
}) {
  const test = { variants: member.carrier_test?.variants ?? [], report: member.carrier_test?.report ?? '' };
  const set = (change: Partial<typeof test>) => {
    const next = { ...test, ...change };
    onChange(next.variants.length || next.report ? next : null);
  };
  const disabled = busy || member.carrier_status === 'unknown';
  const named = variants.flatMap((variant, row) => (isBlankVariant(variant) ? [] : [row + 1]));
  const choices = named.length > 1 ? [...named.map((number) => [number]), named] : named.map((number) => [number]);
  return (
    <>
      <td>
        <select
          value={test.variants.join(',')}
          onChange={(e) => set({ variants: e.target.value ? e.target.value.split(',').map(Number) : [] })}
          disabled={disabled || !choices.length}
          aria-label={`${sampleId} tested for causal variant`}
        >
          <option value="">—</option>
          {choices.map((numbers) => (
            <option key={numbers.join(',')} value={numbers.join(',')}>
              Variant {numbers.join(' and ')}
            </option>
          ))}
        </select>
      </td>
      <td>
        <input
          type="text"
          value={test.report}
          onChange={(e) => set({ report: e.target.value })}
          disabled={disabled}
          aria-label={`${sampleId} carrier test report number`}
        />
      </td>
    </>
  );
}
