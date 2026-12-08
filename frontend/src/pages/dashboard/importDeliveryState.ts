import type { ImportDeliveryOut } from '../../lib/apiSchema.generated';

export type Delivery = ImportDeliveryOut;

export type ConflictMode = 'cancel' | 'update' | 'overwrite';

// The deliveries still waiting for someone, or for their import, and the imported ones whose
// folder changed, or went, after their import, until a delivery of the family is imported with
// overwrite, the folder's new delivery is refused, the folder is as imported again, or a gone
// folder is confirmed as archived.
export const OPEN_STATES = new Set([
  'incomplete',
  'ready',
  'needs_attention',
  'queued',
  'changed_after_import',
]);

// A delivery being copied or imported now: the list follows it at the fast interval.
export const ACTIVE_STATES = new Set(['incomplete', 'queued']);

export const REFUSABLE_STATES = new Set(['incomplete', 'ready', 'needs_attention']);

// The states whose issues stand in the way now; a decided delivery's are those of its last check,
// kept folded.
export const ISSUES_OPEN = REFUSABLE_STATES;

// The deliveries whose package is corrected before approval: open, and their package read.
export const CORRECTABLE_STATES = new Set(['ready', 'needs_attention']);

// The issues an approver resolves by choosing update or overwrite: the family exists.
const RESOLVED_BY_A_CHOICE = new Set(['existing_family', 'existing_samples']);

// The issue an approver resolves only by choosing overwrite: the package's members differ from
// the family's beyond the members it adds, and an overwrite makes them the family's pedigree.
const MEMBERS_DIFFER = 'package_members_differ_from_family';

export const STATE_LABELS: Record<string, string> = {
  incomplete: 'Still copying',
  ready: 'Ready',
  needs_attention: 'Needs attention',
  queued: 'Import queued',
  imported: 'Imported',
  failed: 'Import failed',
  refused: 'Refused',
  superseded: 'Superseded',
  changed_after_import: 'Changed after import',
  archived: 'Archived',
  gone: 'Gone',
};

/** An imported delivery whose folder is gone since its import: a superuser confirms it as
 * deliberately gone (archived), with a reason. */
export const isArchivable = (delivery: Delivery) =>
  delivery.state === 'changed_after_import' && delivery.source_change?.kind === 'gone';

export const stateClass = (state: string) =>
  state === 'ready' || state === 'imported'
    ? 'badge-chip badge-chip--success'
    : state === 'needs_attention' ||
        state === 'failed' ||
        state === 'changed_after_import'
      ? 'badge-chip badge-chip--danger'
      : 'badge-chip';

/**
 * The imported deliveries whose folder changed after their import into the folder state
 * `delivery` is (its package fingerprint): `delivery` is that folder's new delivery, whose import
 * with overwrite, or refusal, ends their family's notice. Empty for any other delivery.
 */
export const changedImportsOf = (delivery: Delivery, deliveries: Delivery[]) =>
  deliveries.filter(
    (other) =>
      other.id !== delivery.id &&
      other.state === 'changed_after_import' &&
      other.source_change?.kind === 'changed' &&
      Boolean(other.source_change.fingerprint) &&
      other.source_change.fingerprint === delivery.package_fingerprint
  );

/** A delivery whose only issue is that its family exists: approved with update or overwrite
 * (only overwrite when its package's members differ from the family's, `needsAnOverwrite`). */
export const needsAChoice = (delivery: Delivery) =>
  delivery.state === 'needs_attention' &&
  delivery.issues.some((issue) => issue.code === 'existing_family') &&
  delivery.issues.every(
    (issue) => RESOLVED_BY_A_CHOICE.has(issue.code) || issue.code === MEMBERS_DIFFER
  );

/** A delivery whose package's members differ from its family's beyond the members it adds:
 * an update changes none the family holds, so it is approved only with overwrite. */
export const needsAnOverwrite = (delivery: Delivery) =>
  needsAChoice(delivery) &&
  delivery.issues.some((issue) => issue.code === MEMBERS_DIFFER);

/** An imported delivery an administrator may approve again, with overwrite only: its family's
 * record names it as its last import, made with update, while the family's package folder still
 * warns of a change since its last import as a new family or with overwrite. */
export const approvableAgainToOverwrite = (delivery: Delivery) =>
  delivery.state === 'imported' && delivery.overwrite_approvable === true;

export const isApprovable = (delivery: Delivery) =>
  delivery.state === 'ready' ||
  needsAChoice(delivery) ||
  approvableAgainToOverwrite(delivery);
