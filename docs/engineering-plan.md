# Engineering plan: scale and clean-up

The engineering work that is still open to keep CoGA correct, fast and small as the database
grows to thousands of families. Defects and decisions that block a release stay ranked in
[open-issues.md](open-issues.md); this plan refers to them by ID where they overlap (OPS-9 for
scale). An item that changes behaviour, the API contract, the schema or the signed record needs
the owner (or QA) before work starts.

| Item | Where | Approach | Waits for |
|---|---|---|---|
| `sign-out-check` rebuilds the whole snapshot on every view of a signed report | `report_signout_service.py` | Keep the check per worker (`KeptComputations`) under the versions of all its inputs, which `docs/clinical-traceability.md` lists in one table ("Versions and the sign-out check"): the family's record revision, the interval, small-variant and SV data versions, the pedigree structure version, the held ClinVar and reference releases, the QC thresholds and the build; for a monogenic NIPT record also the assembly's settled small-variant version, the revision of every family's samples and members (`cohort_membership_revision`) and the NIPT artifact list's chain head (`nipt_artifact_list_version`); the Paraphase catalogue identity; and the package folders' walk (`PackageFolderWalk.version`), which the check takes at every view (a stat walk: about 0.4 ms for 60 files on local disk) and builds the record's `package_source_changes` from, never from a second walk. Read each version before the rows it guards, so a concurrent change only causes a recomputation; a test per input that changing it after a kept answer reports the drift, one of the ordering under a concurrent write, a memory bound and the timing of a second view. The sign-out and its snapshot never read the kept answer | Nothing: one pull request |
| The ClinVar re-analysis list reads every signed snapshot and review of a project | `clinvar_reanalysis.py` | An `analysis_type` column on `report_signouts` (a traceability baseline change). The list reads only the paths it uses of the latest versions' snapshots, and no unused review columns | The list proving slow on the real stack (OPS-9); the owner decides the column only then |
| One uvicorn process per container (OPS-9) | `backend/Dockerfile` | Set the number of API replicas from a measurement | Every service running on the VM with the test data |
| The upload and package paths keep near-copies of the same logic | `variant_upload_service.py`, `structural_variant_upload.py`, `variant_upload_files.py`, `family_package_variants.py`, `family_package_datasets_*.py` | One shared implementation per near-copy, no behaviour change, messages and signed text byte-identical | Nothing: one module per pull request |
