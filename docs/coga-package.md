# The package file `coga-package.json`

A pipeline that delivers a package to CoGA describes it in one file, `coga-package.json`, at the
top of the package folder. The file says:

- which run made the package;
- where it belongs: the project, the assembly, the analysis;
- who is in the family (the pedigree);
- which datasets the import reads;
- every file, with its size and, optionally, its checksum;
- whether the package is complete.

CoGA makes from it the manifest the import reads (kept as `manifest.yaml` among the family's
files; [data-import.md](data-import.md#a-manifest-kept-in-coga)).

This page is for the people who maintain the pipelines. It defines the format `coga-package/1`,
fixed in code in [coga_package.py](../backend/app/services/coga_package.py). Its JSON Schema is
[schemas/coga-package-1.schema.json](schemas/coga-package-1.schema.json);
[schemas/examples/](schemas/examples/) holds a synthetic example of each kind of package.

**Where the file is read.** The watched import folders read `coga-package.json`
([data-import.md](data-import.md#watched-import-folders)). What a minimal file leaves out, CoGA
proposes from the folder, as Discover does.

- **Corrections.** A delivery can be completed and corrected before it is approved, within the
  limits below, each change with its reason on the record: through the API
  ([data-import.md](data-import.md#correcting-a-delivery)) or **Correct…** in **Deliveries**. The
  family page (*Corrected at intake*) and every signed record (*Package intake*) list them.
- **A folder added by hand** makes the same package: CoGA drafts it from the folder, a PED if
  there is one, and what the person adds, and keeps it with a delivery of origin `manual`, which
  goes through Deliveries like a pipeline's ([data-import.md](data-import.md#adding-a-folder-by-hand)).
  It lists no checksums: the folder's fingerprint (each file's size and time) guards it until the
  import, which records each file's SHA-256 (the owner's decision of 2026-11-10).
- **Where the packages lie.** CoGA reads a package from a local folder only; a bucket is mounted as
  one ([deployment-gcp.md](deployment-gcp.md#11-import-packages-and-reference-data)).

## Writing the file

- **Name and place**: `coga-package.json`, in the package folder itself. JSON in UTF-8: one
  object, no key given twice in an object, no `NaN` or `Infinity`. At most 20 MB.
- **The package folder goes into the folder of its project** in the watched import folder:
  `<watched folder>/<project>/<package>`, the project folder named exactly as the `project` the
  file names. A package directly in the watched folder, or in the folder of another project,
  needs attention.
- **Whole, every time.** Write the file under a temporary name in the same folder
  (`.coga-package.json.tmp`) and rename it over `coga-package.json`. A reader then never sees half
  a file.
- **`status` is the go-ahead.** CoGA offers a package for import only when its file says
  `"status": "complete"`. The file may be there before that:
  - `running`: the run is under way. Write it when the run starts. It is optional, but a run
    into a folder delivered before then tells CoGA at once that the folder is changing: a
    delivery of that folder that no one has decided on yet is superseded, and no delivery is
    made until the file says `complete`.
  - `complete`: the last step of the run, once every output file is in place in the folder, with
    `files` listing them. In Nextflow, write it from `workflow.onComplete` or after the step that
    copies the outputs, not from a process whose outputs `publishDir` still copies in the
    background.
  - A checksum per file is optional. With one (`sha256`, or `md5` where the pipeline has only
    that), CoGA checks that the copy is what the pipeline made. Without, CoGA computes each file's
    SHA-256 itself, and the delivery warns that the copy is unchecked
    (`package_files_without_checksum`). A copy step that computes one anyway (`rsync --checksum`,
    `gcloud storage cp`, a tool's `.md5`) can write it at no extra cost.
  - `failed`: the run stopped. CoGA offers nothing, and supersedes an undecided delivery of the
    folder as for `running`.
- **Copy the outputs, do not link them** (`publishDir mode: 'copy'`): CoGA reads no file through
  a link.
- **Check the file before writing it**, against the JSON Schema: with
  `check-jsonschema --schemafile coga-package-1.schema.json coga-package.json`, or the
  pipeline's own schema plugin. CoGA checks more than the schema says (below).

A complete file whose files have not all arrived (a copy that runs on) is not lost: CoGA sees a
file missing, or of another size, and waits for the next look.

## The fields

Every file holds `schema`, `status`, `written_at` and `pipeline`. A complete one also holds
`project`, `assembly`, `analysis_type`, `family` and at least one entry in `files`, and a complete
monogenic or conventional NIPT also `pregnancy_id`. A field the
format does not know is refused: a misspelt field (`clinical_staus`) would otherwise leave a
member's status unset without a word. Information of your own goes under `extra`.

| Field | Required | What it holds | Given by |
| --- | --- | --- | --- |
| `schema` | always | `coga-package/1` | pipeline |
| `status` | always | `running`, `complete` or `failed` | pipeline |
| `written_at` | always | when the file was written, with its time zone (`2026-11-10T15:42:10+01:00`) | pipeline |
| `pipeline` | always | `name`, `version` and `run_id`: one `run_id` per run, the same in each file it writes | pipeline |
| `project` | complete | the CoGA project, by its name; it fixes the assembly | samplesheet |
| `assembly` | complete | the reference assembly (`GRCh38`); must be the project's, compared by build (`GRCh38.p14` and `hg38` are a GRCh38 project's) | pipeline |
| `analysis_type` | complete | `long_read_wgs` (LR-WGS), `long_read_adaptive_sampling` (LR-AS, long-read adaptive sampling), `short_read_wgs` (SR-WGS, short-read Illumina WGS), `pgt` (PGT), `expanded_carrier_screening` (expanded carrier screening), `monogenic_nipt` (mNIPT) or `conventional_nipt` (cNIPT, conventional NIPT) | samplesheet |
| `pregnancy_id` | a complete `monogenic_nipt` or `conventional_nipt` | the pregnancy the NIPT is of: the laboratory's ID, printable, no spaces, no `/` or `\`, not `.` or `..`, at most 64 characters. A package of any other analysis names none (below) | samplesheet |
| `pregnancy_facts` | no | what the laboratory knows of a NIPT's pregnancy at the sampling: `gestational_age` and `circumstances` (below). A package of any other analysis states none | samplesheet |
| `family` | complete | `family_id`; `purpose`, what the family is in CoGA for: `patient` (left out: a new family is one), `control`, `eqa` (external quality assessment) or `training`; `indications`, what the family is analysed for (below). Only a patient family counts in the recurrence of a variant among CoGA's families. The purpose is given to a new family; a package that gives an existing one another purpose is refused (`package_purpose_conflict`), as it is changed on the family page | samplesheet |
| `members` | no | every member of the family, the pedigree (below) | pipeline and laboratory |
| `couples` | no | each couple: `partners` (two members) and `context` (`reproductive`, `carrier screening`; `consanguineous` or `related` for partners who are related, which the PGT calls count) | pipeline |
| `datasets` | no | what the import reads (below) | pipeline |
| `pipeline_used_pedigree` | no | the datasets the pipeline computed with the pedigree or the members' sex (below) | pipeline |
| `files` | complete | every file of the package: `path` (in the folder, with `/`), `size` in bytes, and optionally `sha256` or `md5` | pipeline |
| `qc` | no | the pipeline's QC: `status` (`pass`, `warn`, `fail`) and its `report`, a file of the package | pipeline |
| `request_id` | no | the laboratory's request number the analysis answers: at most 64 characters, no spaces. The analysis takes it, the family is found by it and its signed record holds it; a package that names none leaves the number the analysis has | samplesheet |
| `reference` | no | the reference genome the run used (its FASTA's name); the annotation manifest of the package's analysis records it as its Reference assembly | pipeline |
| `notes` | no | free text, shown with the delivery | pipeline |
| `extra` | no | anything else, kept with the package and never read | pipeline |

The pipeline does not know everything the import needs. The project, the analysis and the request
come from the laboratory, through the samplesheet. The clinical status of the members, their HPO
terms and the PGT inheritance model are the laboratory's and the clinic's: a pipeline may give
them, and otherwise they are added in CoGA before the import.

### Members

`members` is the only place the file describes a member, and the pedigree the import reads: CoGA
writes each member into the manifest's `family.add_members`, its carrier fields under
`family.members` and its HPO terms under `individuals`; a PED in the folder is not read. List every
member, also one without data of their own (a fetus, role `fetus`).

| Field | Required | What it holds |
| --- | --- | --- |
| `sample_id` | yes | the sample's ID: printable, no spaces, no `/` or `\`, not `.` or `..` |
| `sex` | yes | `male`, `female` or `unknown` |
| `father`, `mother` | no | members; a father is not female and a mother not male |
| `role` | no | `proband`, `father`, `mother`, `sibling`, `embryo`, `fetus` or `relative`. A `fetus` is a pregnancy's, of a monogenic or a conventional NIPT: no proband and no PGT embryo; a twin pregnancy's package lists two. In a NIPT package a child of both parents of unknown sex that is not affected and names no role is read as the fetus |
| `clinical_status` | no | `affected`, `unaffected` or `unknown` (left out: unknown) |
| `carrier_status`, `carrier_type` | no | `carrier`, `not_carrier` or `unknown`; `obligate`, `proven`, `reported` or `inferred` |
| `tissue` | no | the tissue the sample's DNA was taken from: `blood`, `cord_blood`, `saliva`, `buccal_swab`, `hair_follicles`, `urine`, `skin_fibroblasts`, `muscle`, `liver`, `heart`, `kidney`, `brain`, `amniotic_fluid`, `chorionic_villi`, `placenta`, `fetal_tissue` or `trophectoderm`. Another value is refused. A person sampled more than once (blood, and a muscle and a liver biopsy) is one member per sample, linked by `same_individual_as`, each naming its tissue |
| `assay`, `assay_panel` | no | the sample's assay where it is not the family's (`nipt_cfdna` for a monogenic NIPT's maternal plasma, `cnipt_cfdna` for a conventional NIPT's) and its capture panel, which CoGA keeps as the package's analysis's: a conventional NIPT's panel of the same plasma leaves the monogenic NIPT's artefact list as it was |
| `hpo` | no | `present` and `absent`: HPO terms (`HP:0001250`) |
| `related_to` | no | members this one is related to by an unknown degree (a PGT index on the mother's side) |
| `same_individual_as` | no | other samples of the same person: a member of this package, or of another analysis's package the family already holds (a conventional NIPT's plasma names the monogenic NIPT's plasma of the same pregnancy; the plasma of a later pregnancy names the earlier one's: one woman, never one pregnancy) |

### The pregnancy of a NIPT

A family may hold several pregnancies of one woman, each pregnancy's NIPT an analysis of its own (the
owner's decision of 2026-11-21): a second monogenic or conventional NIPT of the same woman can be of a
later pregnancy, with another fetus and a very different result. So a complete `monogenic_nipt` or
`conventional_nipt` package names its pregnancy (`pregnancy_id`), and CoGA keys the analysis by its
type and that pregnancy (`monogenic_nipt:ZW1`). A package without one is refused
(`package_pregnancy_missing`), and so is a package of another analysis that names one
(`package_pregnancy_not_nipt`).

- A monogenic and a conventional NIPT that name the same pregnancy are one pregnancy: two analyses
  that may list the same plasma and fetus.
- A package that names a pregnancy the family holds is an import of that pregnancy's analysis again
  (with update or overwrite): it replaces that pregnancy's data, and its signed versions stay. One
  that names another pregnancy is a new analysis beside the others, which it leaves as they were.
- Each pregnancy keeps its data as its own, the father's calls among them: a pregnancy's small
  variants, coverage tables and ccnv output are stored under sources of its own, so an import of
  one pregnancy never replaces another's.
- A maternal plasma and a fetus are one pregnancy's: a package of another pregnancy that lists one
  another pregnancy's package lists is refused before anything is written. The father may be the
  same person (the same sample ID) in each pregnancy.
- A package that lists two or more fetuses is a multiple pregnancy: its results carry a note that a
  fetal result may be present in one fetus or in more than one, which does not apply to a
  monozygotic twin. CoGA is not told the zygosity.

**What is stated of the pregnancy** (`pregnancy_facts`, optional). CoGA shows with each NIPT whether
its pregnancy lies within the population the test is validated for
([clinical-traceability.md](clinical-traceability.md#the-pregnancy-of-a-nipt)):

```json
"pregnancy_facts": {"gestational_age": "12+3", "circumstances": []}
```

- `gestational_age`: at the sampling of the blood, in weeks and days (`12+3`). Never a date.
- `circumstances`: the special circumstances known, of `vanishing_twin`, `maternal_transplant` (an organ
  or bone-marrow transplant of the mother), `recent_transfusion` (a blood transfusion of the mother in
  the months before the sampling), `maternal_malignancy` and `egg_donation`. An empty list says that
  none is known.
- One left out is **not stated**. CoGA says so, and never takes it for *within the validated population*.
  So give the empty list only when the request form says that there is none.
- The number of fetuses is that of the `fetus` members: a package that lists none does not state it.
- The facts are this analysis's: the monogenic and the conventional NIPT of one pregnancy can be of
  separate blood samples, so each package states its own. A package of any other analysis that states
  them is refused (`package_pregnancy_not_nipt`).
- They are data on the mother's health. State nothing more of her, under `extra` neither.

### Indications

`family.indications` lists what the family is analysed for, in order: the first is indication 1.
A family has at most five indications. Each gives, all optional except the model of a complete
`pgt` package:

- `label`: its name on the family page; without one, its region's;
- `roi`: its region of interest, a gene (its present HGNC symbol or Ensembl gene ID) or a region
  such as `chr7:1000-2000`. A former name or an alias sets none: the package imports, and a warning
  names the symbol to enter;
- `inheritance_model`: `AD`, `AR`, `XLD`, `XLR` or `mitochondrial`. Its embryo calls read it, and
  CoGA assumes none: a complete `pgt` package without it is refused
  (`package_indication_model_missing`);
- `clear_donor`: under `XLR` only, that a donor is without the disorder: `egg`, the egg donor is not a
  carrier, or `sperm`, the sperm donor is unaffected. The embryo calls read it for the parent the
  embryos have no record of. A package that states it under another model is refused
  (`manifest_clear_donor_model`);
- `causal_variants`: the family's causal variants, at most two. Each has its `chr`, `pos`, `ref` and `alt`
  together, as in a VCF, a `name` (its HGVS name), and `carried_by`, the embryos' parent who carries it when
  known (`father`, `mother` or `both`). A variant without a single position, such as a large deletion or a
  repeat expansion, has a `name` in words alone. CoGA holds the alleles in their minimal form. A variant on
  another chromosome than the region of interest is refused (`package_causal_variant_misplaced`); one on that
  chromosome outside the region is a warning (`package_causal_variant_outside`). Leave them out while they are
  not known: CoGA then says that none is recorded, and refuses nothing for it;
- `affected_parents`: the parents whose condition the test is for, and `indexes`: the relatives
  the risk haplotype is read from (PGT);
- `members`: a member's `clinical_status`, `carrier_status` and `carrier_type` for the
  indication, and the `carrier_test` a carrier status rests on: `variants`, which of the indication's
  causal variants the test looked for, by their number (`[1]`, `[2]` or both; none where the indication names
  none), and `report`, the number of its report. A test without a carrier status, or for a variant the
  indication does not name, is refused (`manifest_carrier_test`). A member listed with none of them is left
  out: the package states nothing of it.

The import makes them the family's indications. A package's only indication starts from the
members' own statuses; beside another, none does, since a member's own statuses need not be those
of any one disorder. Each takes the statuses it states, and fills what is still unknown with those
its model derives for its affected parents and indexes (never affected for an index recorded with a carrier
status, or for a parent recorded as not a carrier), for that indication alone: the members' own
statuses stay as the package gives them ([data-import.md](data-import.md#the-manifest)). The causal
variants and carrier tests are taken only where the family's indication holds none: what a person entered
is kept, and a warning says what was not taken
([data-import.md](data-import.md#causal-variants-and-carrier-tests)).

No embryo call reads a causal variant, and CoGA gives no genotype of an embryo at one. A sign-out asks for the
carrier tests its embryo calls rest on: a package that states them saves the laboratory entering them
([clinical-traceability.md](clinical-traceability.md)).

### Datasets

`datasets` is the manifest's `datasets` block, unchanged: one entry per dataset the import reads,
keyed `snv`, `sv_needlr`, `repeats_trgt`, `wisecondorx`, `qdnaseq`, `ccnv`, `apcad`, `pcf`, `haplotypes`,
`paraphase`, `coverage`, `cnv`, `mito`, `alignments`, `qc` or `pipeline_info`. What each entry
holds, and where it lands, is in [data-import.md](data-import.md#the-manifest). Its paths are
relative to the package folder, and every file an entry names is listed in `files`.

### The datasets the pipeline computed with the pedigree

`pipeline_used_pedigree` lists the datasets the pipeline computed with the pedigree or the
members' sex: a callset phased with the PED (`whatshap --ped`), a trio filter, APCAD, the
haplotypes. The pipeline knows this; CoGA cannot tell from the files. It matters when someone
corrects the pedigree in CoGA: the correction does not change what the pipeline already computed
with the old one, so imported haplotypes would contradict the recorded pedigree. Such a change is
then refused until those datasets are left out of the import or the pipeline runs again (below).

### A minimal file and a full one

A pipeline can start with a **minimal** file: the fields every file holds, and what a complete
one needs (where the package belongs and its files)
([schemas/examples/minimum.json](schemas/examples/minimum.json)). CoGA then proposes the members
(from the pipeline's PED, if the folder has one) and the datasets (from the folder's layout), for
the family the file names, and the delivery warns that it did (`package_members_proposed`,
`package_datasets_proposed`): a person checks them before approving. A **full** file adds `members`, `couples`, `datasets` and
`pipeline_used_pedigree`: nothing is proposed, and the pipeline says what it did. Each pipeline
moves from minimal to full at its own pace.

## What CoGA checks

Reading the file ([coga_package_reader.py](../backend/app/services/coga_package_reader.py),
[coga_package_issues.py](../backend/app/services/coga_package_issues.py)):

- it is one JSON object of the format, at most 20 MB, with no key twice, no `NaN` or `Infinity`,
  and no NUL or lone surrogate, which no stored text can hold;
- every field is one the format knows, of the right kind; `written_at` has its time zone;
- an ID follows the ID rule, and a path stays in the folder (relative, `/` between its parts, no
  `..`, no leading `~`);
- a complete file says where the package belongs and lists its files, each once, each with its
  size, and not `coga-package.json` itself;
- every member the file names (a parent, a partner, a relative, an indication's affected parent,
  index or member, a dataset's per-sample entry) is one of its `members`, listed once; a parent is another member,
  of the parent's sex where it is known;
- a member's `same_individual_as` names each sample once (`package_same_individual_twice`) and
  not the member itself; a member of this file it names is not also its parent, child or
  relative, and not of another known sex (`package_same_individual_invalid`). A sample is named as
  its ID is written: one that differs from a member's ID only in case is refused
  (`package_same_individual_invalid`). A sample the file does not list is checked against the
  family below;
- every dataset in `pipeline_used_pedigree` is one of the file's datasets.

Against the folder and CoGA, when the import watcher reads the file
([data-import.md](data-import.md#watched-import-folders)):

- every listed file is there with its size and, where the file gives one, its checksum (without
  one, CoGA computes the SHA-256 and warns that the copy is unchecked;
  [coga_package_files.py](../backend/app/services/coga_package_files.py));
- the pipeline's QC, the project and its assembly;
- a PED in the folder against the members (a warning when it says otherwise: the pipeline's tools
  may have read it);
- the package's validation with the manifest made from the file, which refuses a VCF called on
  another genome build and warns of a missing annotation or chromosome
  ([data-import.md](data-import.md#validation)), and every file the import reads listed. A file the import reads that the file does not list (put into the folder after the file
  was written, such as a CRAM added later) is listed by CoGA in the package it keeps, with its size
  and no checksum, and its SHA-256 kept: the delivery warns (`package_files_proposed`), and an
  approver checks it;
- the family and samples CoGA already holds: a sample a `same_individual_as` names that the
  file does not list is an active member of the family (its ID written as the family holds it),
  or the delivery needs attention (`package_same_individual_outside`), and its import is refused.
  A link between two samples the family holds without it is a warning
  (`package_same_individual_not_made`): an update does not make it, an overwrite does. Both are
  checked again when the family changes, as when the package that lists the sample is imported.

## What can be changed in CoGA

The pipeline's file is never changed: CoGA keeps its bytes and their SHA-256.

- A change made in CoGA is a revision kept beside it (`import_delivery_revisions`, append-only),
  with its reason, who made it and when, also on the import inbox's audit chain. The import reads
  the package with the changes ([data-import.md](data-import.md#correcting-a-delivery)).
- What CoGA proposed for a minimal file is written into the package first, and corrected the same
  way; so are the files CoGA listed because the import reads them.
- The family's record keeps the file's checksum, the revision, the SHA-256 of the package imported
  and every change. The signed record (*Package intake*) and the family page (*Corrected at
  intake*) list every change made at intake, marking a change of what the pipeline used and a
  member added or removed.
- Deliveries shows the package as `coga-package.json` and saves it (**Package…**, and in
  **Correct…**); CoGA writes it into no folder.

| Kind of field | Fields | In Deliveries |
| --- | --- | --- |
| Fixed: the pipeline's | `schema`, `pipeline`, `assembly`, `family.family_id`, every `sample_id`, `files`, `qc` | Not changed. A wrong value is a refused delivery and a new run or copy. |
| Used by the pipeline | `sex`, `father`, `mother`, `couples` | Changed with a reason; refused while a dataset in `pipeline_used_pedigree` is in the import. Leave it out, or run the pipeline again. |
| The laboratory's | `project` (of the same assembly), `analysis_type`, `pregnancy_id`, `pregnancy_facts` (both facts, one change), `role`, `clinical_status`, the carrier fields, `tissue`, `hpo`, `related_to`, `same_individual_as`, `family.indications` (the whole list, one change), a dataset in or out of the import and its options (`vcf_sample`, `source_format`, `exclude_filters`, a coverage `content`, another listed file) | Changed with a reason. |
| A member added or removed | a whole member of `members` | Added with a reason when the package's files name the sample and no member is (a column of the phased family VCF: an affected relative read for segregation, a PGT index): the sample ID is the files', never typed. A member added in CoGA is removed again; a member the package delivered is not. A member added with parents, or removed, is a change of the pedigree the pipeline used (above). |

A folder added by hand has no pipeline: CoGA made its package from the folder, so any member is
added or removed there, and the package is also edited as JSON, each save a revision like any
correction. Its family ID, assembly and files stay as CoGA read them.

The owner's decisions of 2026-11-10:

- The go-ahead is the file's `status`, set to `complete` as the run's last step; the file may be
  written earlier.
- Sample IDs and the family ID are never changed in CoGA: a wrong one is a refused delivery. The
  project may be changed, with a reason, to one of the same assembly.
- A change of the pedigree or a sex that the pipeline used is refused while a dataset it computed
  with them is in the import.
- The person who changes a delivery may approve it; both are on the record, and the Sample QC at
  sign-out remains the check of the pedigree and the samples' identity.
- The file is JSON, not YAML (a YAML reader turns an ID such as `012345`, `NA` or `no` into a
  number, nothing or false without a word), and a minimal file is accepted while the pipelines
  move to a full one.

The owner's decisions of 2026-11-11:

- A sample the package's files name and no member is (an affected relative in the phased family
  VCF, read for segregation) is added as a member in Deliveries, with a reason, from the files'
  own sample ID.
- The package of a folder added by hand stays in CoGA: it is shown as `coga-package.json`, saved,
  and edited in Deliveries as a form or as JSON, members added and removed too. CoGA writes
  nothing into the folder, so a share mounted read-only serves.

## Examples

All synthetic, with checksums of nothing real:

- [running.json](schemas/examples/running.json): written as a PGT run starts.
- [minimum.json](schemas/examples/minimum.json): a long-read trio with only what a complete file
  needs; CoGA proposes the rest.
- [pgt-m.json](schemas/examples/pgt-m.json): an nf-cmgg/copgtm run: a couple, two embryos and an
  index related to the mother, with its indication (the region, the model, the affected parent, the
  index and a parent's carrier status) and the datasets the pipeline computed with the pedigree.
- [monogenic-nipt.json](schemas/examples/monogenic-nipt.json): a monogenic NIPT pair: the maternal
  plasma, the father and the fetus, with each parent's callset and coverage table.
- [conventional-nipt.json](schemas/examples/conventional-nipt.json): a conventional NIPT: the
  maternal plasma and the fetus, with the plasma's ccnv output (bins, segments, calls and QC file)
  and the run's records.
- [long-read-couple.json](schemas/examples/long-read-couple.json): a couple screened for
  carriership (expanded carrier screening) on the long-read pipeline, with each partner's own
  callsets.

A whole package folder to deliver is the synthetic demo NIPT family,
[demo/nipt_family](../demo/nipt_family/README.md): a full file for the project `Demo` on GRCh38,
with the checksums of the folder's own files (`scripts/generate_nipt_demo.py` writes it).

After a change to the format's model, write the schema again with
`python scripts/generate-json-schemas.py`; the unit test
[test_json_schemas.py](../backend/tests/test_json_schemas.py) fails while it is out of date, and
[test_coga_package.py](../backend/tests/test_coga_package.py) reads every example.
