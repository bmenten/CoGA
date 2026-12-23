import type { SnapshotOutcome } from '../../lib/apiSchema.generated';

/** A signed outcome in words: "No reportable finding", with the reason where the signer gave one. */
export const describeOutcome = ({ label, reason }: SnapshotOutcome): string =>
  reason ? `${label} — ${reason}` : label;
