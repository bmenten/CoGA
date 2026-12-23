// What a parent shows of an SV (`SvParentOut`), for the tests of the SV views.
import type { SvParentCallOut, SvParentDepthOut, SvParentOut } from '../lib/apiSchema.generated';

export const svParentOf = (role: SvParentOut['role'], fields: Partial<SvParentOut> = {}): SvParentOut => ({
  role,
  sample: role === 'mother' ? 'MOTHER' : 'FATHER1',
  call: null,
  depth: null,
  ...fields,
});

export const svParentCall = (fields: Partial<SvParentCallOut> = {}): SvParentCallOut => ({
  variant_id: '16-100-400-DEL',
  start: 100,
  end: 400,
  overlap_percent: 91,
  ...fields,
});

export const svParentDepth = (log2: number | null, bins: number): SvParentDepthOut => ({ log2, bins });
