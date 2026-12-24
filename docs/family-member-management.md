# Family member management

What happens when an admin changes a family's members, their states or their relationships
after the family was created. Every edit below is admin-only, except a member's HPO terms, which
an analyst of the family's project may also change.

## Where a member's data lives

A family's graph is in three Postgres tables:

- `family_members`: active membership, role, clinical and carrier status;
- `samples`;
- `family_relationships`: parent-child and couple edges, links of unknown degree
  (`relative`), and links between two samples of one person (`same_individual`).
  `sample_id_a` is the parent, the first partner or the member a link of unknown degree goes
  through; `sample_id_b` is the child, the second partner or the relative. A same-individual
  link has no direction: `sample_id_a` and `sample_id_b` are the person's two samples.

After every change the family's PED text is rebuilt into `families.pedigree`, and the change
adds a row to `family_structure_versions`. The family response does not serve that stored
text. It writes the PED text the pages draw from the members and parent-child relationships it
serves (`pedigree_text.py`), so the drawing always shows the stored structure. Of the
stored text only the member order is used: the drawing places siblings and couples by it.

## What is recorded of a change

Every pedigree change is kept twice; neither record can be edited or deleted:

- **a structure version**: the family's next `family_structure_versions` row, with the whole
  pedigree as it then stood. The table is append-only and hash-chained per family, like the
  clinical audit trail ([database.md](database.md#04_traceabilitysql-provenance-audit-and-integrity));
- **a `pedigree` event on the clinical audit trail**: who changed what and when, with the
  before and after values of each changed member (sex, tissue, role, affected status, carrier status,
  type and evidence, whether it is active, its father and mother, and its sample
  ID when renamed), and of the couples, links of unknown degree and same-individual links when
  any of them changed. Its summary names at most five changes (*Pedigree changed: P1 renamed P2:
  affected status unknown → affected*, *same individual PLASMA1 = PLASMA2 added*); the event
  holds them all. Its metadata names the structure version, its hash and the change's reason.

The edits on this page record both. So do:

- the family's creation (a PED upload, a family made by hand or a package import: *Pedigree
  recorded with 3 members: …*);
- a package import into an existing family whose package gives a member another affected or
  carrier status;
- an admin's deletion of a sample with its data (Admin → Data).

An edit that leaves the pedigree as it was (a clear of the imported data alone) adds a
structure version and no event.

A family's deletion is the last event of its clinical audit trail (`family_deleted`: who
deleted it, its samples, its latest structure version, and the variants and variant reviews
that went with it). It is written in the deletion's transaction, before the family row goes,
whether an admin deletes the family with its data (Admin → Data), a PED upload or a family made
by hand replaces it with overwrite, or a package import that created it imported nothing. A
failed deletion records nothing. Both records outlive the family row, unlinked from it and
still verifiable by the family's ID. HPO terms are not part of the pedigree.

Changes to one family's pedigree run one at a time:

- Each writer holds the family's pedigree lock from before it reads the pedigree until it
  commits. A writer that also holds the family's variant-write locks (such as a rename, or a
  structure edit that clears the imported data) takes those first; the family's row comes after it
  ("The order of a family's locks" in [database.md](database.md)).
- A second change waits for the first, so its `expected_structure_version` check sees the first
  one's version, and its event records the pedigree the first one left, never the first one's
  change as its own.

These also refer to a member:

- `individual_hpo` (the person's HPO terms);
- `sample_interval_track_sources`, `sample_gene_depths`, `repeat_expansions` and
  `sample_paraphase_results`;
- the ClickHouse small-variant and structural-variant rows, which name the sample in
  `calls.sampleId`;
- family-level: `small_variant_reviews`, `structural_variant_reviews` (the reviews of every
  analysis of the family) and the derived browser tracks.

## The editor

The web interface has one editor of a family's members: the **Family members** table of the
family page (`FamilyMembersCard.tsx`), which Admin → Family & sample data shows too. An
administrator's **Edit members** turns each row into its fields (role, sex, tissue, father,
mother, partner, related to, same individual, affected status, carrier status and type) and adds
a row for a new member. The member dialog edits the same draft (`familyMembersDraft.ts`) and adds the
sample ID and the HPO terms.

**Tissue** is the tissue the sample's DNA was taken from, one of CoGA's fixed list
(`sample_tissue.py`, the same as the package's `tissue`), or none: it is always optional. It tells
apart the samples of a person sampled more than once (blood, and a muscle and a liver biopsy for a
mitochondrial disorder). Read only, the table shows the column for a family with a member whose
tissue is recorded, and the pedigree names each sample's tissue in its symbol's tooltip. A tissue
set, corrected or cleared is a pedigree change like any other (a structure version and a
`pedigree` event), and marks no analysis stale. A signed version holds each member's tissue with its
role, sex and affected status (`members`, [clinical-traceability.md](clinical-traceability.md)), so
the sign-out check names a tissue changed since as a change to the members.

**Same individual** links the member to another sample of the same person: the plasma of a
conventional NIPT under another sample ID than the monogenic NIPT's plasma of the same
pregnancy, say. It offers the other members of the member's sex or of unknown sex (for the row
that adds a member, of the sex chosen for it). A choice replaces the member's link, so a person
with three samples is linked one pair at a time. Read only, the table shows the column for a
family that holds such a link. The table keeps a row per sample. The pedigree draws the person as
one symbol labelled with all its IDs (*PLASMA1 / PLASMA2*), with the sex, clinical status, carrier
status and parents any of its samples records, and Sample QC compares the samples in every
application and expects their genotypes identical, unless one is a maternal plasma
([sample-qc.md](../frontend/src/content/docs/sample-qc.md)). *Expanded carrier
screening* reads a partner on each of their samples, and the Variant Explorer counts the person
once ([data-import.md](data-import.md), "Several analyses in one family").

**Save changes** sends the whole draft as one `PUT /families/{family_id}/structure`:

- every member as it stands, by its stored ID, with `new_sample_id` when it is renamed. The
  server writes only the members that changed. The editor never sends `carrier_evidence`, so the
  import's note of how a carrier status was derived stays;
- the members the draft removes in `remove_members`. Before it sends them, the editor reads each
  one's impact (`GET /families/{family_id}/members/{sample_id}`) and asks to confirm with it;
- `relationships` only when a link changed. Without them the family keeps its links as they are.

An analyst of the family's project changes HPO terms only, each saved on its own; the dialog
shows the member's other fields greyed out and says why.

## The edit endpoints

| Endpoint | Does |
| --- | --- |
| `PUT /families/{family_id}/structure` | adds, updates, renames and removes members and replaces relationships in one request: the editor's save |
| `PUT /families/{family_id}/members/{sample_id}` | edits one member (states, sex, tissue, role, parents, rename) |
| `DELETE /families/{family_id}/members/{sample_id}?confirm=true` | removes a member; without `confirm` it returns 409 with the impact |

The member endpoints go through the structure update, so the rules below apply to all of
them. When ClickHouse cannot be reached, the impact says the genotype linkage is unknown.

A structure update names every member by its stored ID, also in its relationships. A member
update with `new_sample_id` renames that member first, as a member edit does, and the rest of
the update is then read under the new ID (`update_family_structure_with_renames_for_admin`).
A member cannot be renamed and removed in one update, and a member cannot be added under the
old ID of one it renames (400).

## Rules checked on every change

- A request whose `expected_structure_version` no longer matches the family's is refused
  (409), so two admins cannot overwrite each other.
- A family keeps at least one active member and at most one active proband.
- Relationships must name active members. A parent-child link names the parent as the child's
  father or mother (`parent_role`, required; anything else is refused, 422). A child has at most
  one of each, and no one is a father by one link and a mother by another. A father cannot be a
  member recorded as female, and a mother cannot be one recorded as male; a member of unknown sex
  may be either. Parent-child links cannot form a cycle, and no one is their own parent. A new
  family is refused all of these too, whichever way it is made (a PED upload, the Family Builder, a
  package import). Duplicate couples are refused.
- A link of unknown degree (`relationships.relatives`: a `member` and the member it is
  `related_to`) joins two different members once, and never two the family already links as
  parent and child or as a couple. A structure update without `relatives` keeps the family's
  links of unknown degree between active members; a list replaces them.
- A same-individual link (`relationships.same_individual`: `samples`, the two sample IDs) joins
  two different members once. The links join samples into one person (A with B and B with C:
  A, B and C), and the rules read the pedigree per person:
  - no two samples of one person are also linked as parent and child, as a couple or by an
    unknown degree, directly or through another of its samples;
  - the samples of one person agree on their sex, clinical status and carrier status (a value not
    known agrees with any), and a known sex holds for every sample: none of them is a father if
    one is recorded female, or a mother if one is recorded male;
  - a parent is read as the person it is: the samples of one person have one father and one
    mother, and none is a father where another is a mother. Two samples of a child may each record
    another sample of one mother;
  - a child's two parents are two people, and parent-child links read per person form no cycle
    (no one is the mother and the daughter of one person).

  Otherwise the change is refused (400: *PLASMA1 and PLASMA2 are linked as the same individual
  but their sex differs (female, male)*), also when a member edit makes them disagree, whichever
  was recorded first. A package import is held to the same rules: its pedigree is refused as an
  edit is, and its registration refuses the import before it writes when the statuses it gives
  or keeps would leave two samples of one person with different known clinical or carrier
  statuses ([data-import.md](data-import.md#the-existing-familys-members)). A structure update
  without `same_individual` keeps the family's same-individual links between active members; a
  list replaces them. A renamed member keeps its links.
- Removing a member makes them inactive. The sample row is kept for auditability.
- A removed member's calls stay in the family's variants unless the edit clears the imported data.
  The family's lists of small variants and SVs leave out a variant that only such a member carries
  (`_shown_member_clauses`; the owner's decision of 2026-12-24), and a classification of one is
  listed at sign-out as `variant_missing` ([clinical-traceability.md](clinical-traceability.md)).
- Renaming a member is refused while imported genomic data still uses the old sample ID, and
  when ClickHouse cannot be reached, because CoGA cannot then confirm that nothing would be
  orphaned. It is refused (409) too while the family's variants are being written (an import, an
  upload, a delete, the background update of its haplotype lineage) or signed out: that write may
  store data under the old ID. The save can be tried again once it ends; a save that renames no one
  is not refused for it. An upload that read the old ID and came to its write after the rename
  stores nothing and answers 404 ("One write at a time per family" in [database.md](database.md)).
- A sample ID the request gives a member (its new ID, the father or mother a member edit
  names, the ID of a member the structure edit adds or renames) is printable text without
  spaces, and no path, as on import ([data-import.md](data-import.md#validation)). Surrounding
  whitespace is stripped. An ID is refused (400), before anything is read or written under it,
  when it holds a control character (line break, tab, escape, NUL, C1 control), whitespace, a
  text-direction, zero-width or other non-printable character, a `/` or a `\`, or when it is
  `.` or `..`. So a member edit or a structure update holding one renames no member. The message
  writes each invisible character as its escape (`\t`, `\x1b`, `\u200b`).

## What an edit changes

Edits save even when the family already has imported data, and that data is kept: small and
structural variants, interval tracks (coverage, segments, APCAD, haplotypes), repeat
expansions and Paraphase results. What depends on the edited facts is marked stale in
`families.metadata.derived_data_status.family_metadata`, with the reason, whether the
imported data was kept (`raw_datasets_preserved`) and the affected scopes:

- a new, reactivated or removed member: sample data;
- changed relationships: segregation, haplotypes and phasing;
- a changed sex or role, without relationship changes: segregation and haplotypes;
- a changed clinical or carrier status: the variant interpretation views.

The response lists these warnings and scopes. The edit does not recompute stale views. Two
background jobs follow every edit on this page (a structure save, and a member edit: single,
batch or removal) and every PED upload: they recompute the genome overview's haplotype lineage
and warm the prioritised variant ranking again. An HPO edit re-warms the ranking only.

An analyst of the family's project or an admin, not a reader, adds, changes and removes its
HPO terms. Each change is a `phenotype` event on the family's clinical audit trail, written in
the same transaction
([clinical-traceability.md](clinical-traceability.md)).

Saved variant reviews stay as they are. After a change to phenotypes, carriers or
relationships, re-check the saved interpretations before you rely on them.

### Clearing the data to reload it

`PUT /families/{family_id}/structure` with `clear_existing_genomic_data: true` deletes the
family's imported data so it can be reloaded under the new structure: small and structural
variants, interval tracks, repeat expansions, Paraphase results, and the small- and
structural-variant reviews. It is the only edit that deletes data. The web interface never
sends it.

ClickHouse has no transactions, so the variants and tracks it holds are deleted last: after
every other write of the edit (the Postgres-held data, the members, the relationships, the
pedigree, the structure version), just before the commit. An edit that fails before then rolls
back with the family's variants and tracks still stored (deleting them first would lose them
on a failure).

Before the edit locks the family row, it marks the family for each of its datasets held in
ClickHouse (`deletion-` and an id in `metadata.import_unfinished`). If a commit fails,
or a process stops, after the deletes, the family comes back without its variants and tracks
but marked, so its sign-out is gated until they are imported again with overwrite. The commit
removes the mark, and so does an edit that fails before the deletes ([data-import.md](data-import.md#the-mark-of-an-upload-that-did-not-finish)).

When the edit deleted data, the stale marker records `raw_datasets_preserved: false` and the
sample-data scope, and the response warns that the data was cleared, even if the request
changed nothing else. The new `family_structure_versions` row records how much of each kind
it deleted (`cleared_data_counts`); the pedigree event, when the pedigree changed too, does
not. A family without imported data has nothing to delete, so its marker keeps
`raw_datasets_preserved: true`.

```yaml
expected_structure_version: 3
change_reason: family_members_edit
clear_existing_genomic_data: false
add_members:
  - {sample_id: FUTURE_EMBRYO_1, sex: und, role: embryo, clinical_status: unknown}
members:
  - {sample_id: FATHER, clinical_status: unaffected, carrier_status: carrier, carrier_type: proven}
  - {sample_id: PROBAND, new_sample_id: PROBAND2}
remove_members: []
relationships:
  parent_child:
    - {parent: FATHER, child: PROBAND, parent_role: father}
    - {parent: MOTHER, child: PROBAND, parent_role: mother}
  couples:
    - {partners: [FATHER, MOTHER], context: reproductive}
```

## Limits of the pedigree model

- A child has at most one father and one mother, as in a classic PED row.
- A `couple` relationship can record a partnership without children, and in its context that the partners
  are related: *consanguineous*, or *related* (as in *related, first cousins*). They are drawn with a
  double line, and the PGT calls read the embryos' parents as related
  ([haplotype-segregation-analysis.md](haplotype-segregation-analysis.md), *An open pedigree*).
- Divorce, adoption, twins, donor gametes, deceased symbols and proband arrows are not
  modelled.
- A couple that spans generations is drawn without forcing both partners onto one row.
