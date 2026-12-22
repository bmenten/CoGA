import type { ReportSignoutListOut } from '../lib/apiSchema.generated';

/** The sign-out record of a family never signed out nor handed over for sign-out, as
 * `GET /families/{family_id}/report/sign-outs` answers it. */
export const NOTHING_SIGNED_OUT: ReportSignoutListOut = {
  family_id: 'F1',
  latest: null,
  latest_per_analysis: [],
  signouts: [],
  submissions: [],
};

/** A fake backend's answer to `url`, with `NOTHING_SIGNED_OUT` for the sign-out record where the
 * test serves none and its fake gives its default there. */
export const servingSignouts = async (url: unknown, answer: unknown): Promise<unknown> => {
  const response = (await answer) as { data?: object } | undefined;
  return String(url).endsWith('/report/sign-outs') && !(response?.data && 'signouts' in response.data)
    ? { data: NOTHING_SIGNED_OUT }
    : response;
};
