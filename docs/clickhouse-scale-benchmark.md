# ClickHouse scale benchmark

Can CoGA hold and search 1,000 whole genomes? This page records how the ClickHouse small-variant
storage behaves as a synthetic cohort grows, where it fails, and what hardware 1,000 genomes need.
The benchmark is
[`scripts/benchmark_clickhouse_scale.py`](../scripts/benchmark_clickhouse_scale.py); every figure
below comes from its results, measured on 2 and 3 November 2026, the Variant Explorer's on
12 and 18 November 2026, the family search's and the variant statistics' on 18 November 2026, the
callset recurrence filter's on 6 and 7 December 2026, the SV recurrence's on 7 December 2026
(its own script, below), the Explorer's gene and transcript views, a family's delete from the
SV and interval-track tables (its own script, below), the skip indexes of `entries` and the
family search's bounds on 8 December 2026.
The family search tests its
per-transcript annotation filters on each `entries` row's own transcripts (`transcripts`), and
narrows the subqueries that still read the shared annotation tables to the variants the family
carries (`_small_family_key_condition`); this page calls that *the family-key bound*.

## Summary

- **Storage: about 340 GB of small variants for 1,000 genomes** (2.4 billion `entries` rows at
  124 B each, 41 B of them the row's own transcripts; 61 M distinct variants at about 0.8 KB
  each). The GCP deployment's default ClickHouse disk (`clickhouse_data_disk_gb = 200`) fills at
  about 600 genomes, before any room for merges.
- **The family search reads the family's rows, whatever the cohort's size.** It tests its
  frequency, impact and other per-transcript filters on each row's own transcripts (a ClinVar
  filter reads the row's allele keys in one partition of CoGA's ClinVar release): a
  rare search of a trio read 12.6 M rows at 50, 100 and 250 genomes alike, where reading the
  cohort's annotation table it read 198, 248 and 359 M, about 750 M at 1,000. It held 0.2–0.5 GiB
  and took 1–3 s here at every size.
- **So do the variant summary's small-variant statistics.** They rank each variant's
  consequences on the rows' own transcripts: a trio's statistics read its 6.3 M rows, held
  385 MiB and took 2.4 s at 50 genomes, where through the cohort's `annotation_index` they read
  27.1 M rows (21.7 M at 10 genomes), held 1.12 GiB and took 4.6 s.
- **The callset recurrence filter reads the other families' rows through a projection of
  `entries` sorted by position and allele** (`callset_recurrence`). An allele searched costs a
  granule of every part there, where in the table it costs a granule of every family: at 250
  genomes a search that kept 147 alleles read 40 M of their rows in 2.3 s, where the table read
  109 M in 4.6 s, and 16 M in 1.3 s once each project's rows were one part. A broad search (rare
  over the whole genome) reads the whole table either way. The projection takes 6 % of `entries`
  at 250 genomes; ClickHouse's own inserts, merges and a family's delete take 40 to 75 % longer.
- **The SV "In CoGA" count reads a cohort-ordered table of SV sites, not every family's SVs**
  (`SV/cohort_sites`, sorted by chromosome, kind and a bin of the start). At 1,000 trio families
  of 20,000 SVs, a page's counts read 0.66 M rows in 0.07 s, where every family's `entries` and
  details cost 42.5 M rows and 0.5–0.7 s. The `max_other_families` filter reads 19.8 M rows in
  1.0–1.5 s, once per search, where its clause read 42.4 M rows in 2.3–3.3 s inside each of the
  search's queries (twice in a page's count and rows). The sites take 606 MB, 80 % of `SV/entries`.
- **The family-key bound stays where a subquery reads the shared tables:** a panel's genes, the
  rsID, a transcript or HGVS text. Without it, a 5,300-gene panel's set grew with the cohort
  (745 MiB at 250 genomes, 437 MiB with it), and the rare-only search, when it read the shared
  table, held 3 GiB at 250 genomes and passed the 110 s limit. A gene typed in the gene filter
  goes without it: 35 MiB, where the bound cost 240 MiB.
- **The Variant Explorer reads a carrier summary, not the families' rows:** per variant, what
  each family adds, kept as the families' variants are written
  ([database.md](database.md#the-variant-carrier-summary)). Counted from every `entries` row, its
  unfiltered page passed the 110 s limit from 60 M rows (100 genomes at a quarter of the variants
  each) and a one-gene page took 21 s at 150 M rows. From the summary, at 150 M rows: 1.7 s
  unfiltered, 1.3 s rare and HIGH/MODERATE, 0.6 s one gene. On a synthetic summary the size of
  1,000 genomes' (61 M variants) the unfiltered page takes about 8 s and holds under 200 MiB.
  Adding a family costs about 7 s for a quarter-size trio, so some 25 s for a whole-genome one,
  twice per write of the family (taken out, then added again).
- **A broad Explorer filter is read 50 Mb of the genome at a time.** Rare only keeps 52 M of the
  61 M variants of 1,000 genomes: gathered into one query's set, it passed the 4 GB a query may
  hold. Read window by window, its page takes 25–35 s and holds 320 MiB (6–9 s sorted by
  position), and the 5,300-gene panel's 150 MiB instead of 1.2 GiB in one query, in about the same
  time. A narrow filter stays one query.
- **The Explorer's gene and transcript views are kept** per worker once summed: at 1,000 genomes
  (a tenth of the variants) the next page and another sort read 6 rows in 0.01–0.34 s, where each
  summed the cohort again, 3–7 s and 60–100 M rows a page. The synthetic cohort's unfiltered
  transcript view (1.1 M transcripts, past the 500,000 rows a worker keeps) is still summed for
  each page ([Gene and transcript views](#gene-and-transcript-views)).
- **An overwrite of a whole-genome trio takes about a minute:** snapshot and restore of 6.3 M rows,
  20–35 s and 1.5 GiB each, whatever the family's size. The snapshot runs under the 110 s query
  limit; on the loaded test machine one passed it. The delete rewrites the family's parts, which
  merges share with the rest of its project: 7.4 GB for one trio at 100 genomes in four projects,
  about 50 GB at 1,000.
- **A family's delete from the SV and interval-track tables rewrites a 32nd of each table.** Those
  tables are partitioned by a bucket of families (`FAMILY_BUCKET_PARTITION`). At 1,000 trios
  (240 M interval rows, 22 M SV rows), deleting a family's interval tracks took 6 s and read
  0.36 GB, where partitioned by track type it took 38 s and read 29 GB: merges had put every
  family's tracks of a type in a few large parts. A family's SVs took 13 s before and 18 s after
  on this busy machine, as the cohort-ordered `SV/cohort_sites` is rewritten either way and a
  delete visits each of the ~160 parts. One partition per family made every family read 5 to 40
  times slower and passed the 110 s limit with one sample's delete
  ([A family's delete](#a-familys-delete-from-the-sv-and-interval-tables)).
- **The integrity check reads every byte of the variant tables:** 0.7–1.4 GB a second on a quiet
  machine, so 4 to 8 minutes every 6 hours at 1,000 genomes.
- **`entries` keeps the four skip indexes its readers apply.** The variant ID's narrows a variant's
  rows (a family record reads 19 granules, not 417) and the counts of other families by variant;
  the annotation set's a transcript filter; the source's one callset; the sample IDs' a read
  without the projects. No reader applies an index on the annotation version, the rsID or the
  gene symbols: without them ClickHouse's own inserts are about a sixth faster and the table 0.8 %
  smaller ([Skip indexes of `entries`](#skip-indexes-of-entries)).
- **The storage writer writes about 2,600 records a second**, the import reading each annotation
  once and inserting synchronously. Writing a
  whole-genome trio takes about 40 minutes; 1,000 genomes take about 10 days of one core's work,
  shared by the import-worker processes (`IMPORT_WORKER_REPLICAS`, one core each).

## Hardware for 1,000 genomes

| Resource | Recommendation | Why |
| --- | --- | --- |
| Disk | a 1 TB SSD for the ClickHouse volume | about 340 GB of small variants measured; a merge writes its new part before it removes the old ones; an overwrite copies the family into backup tables; the SV, coverage and other interval tables come on top and are not measured here |
| Memory | 64 GB | the Variant Explorer's filtered pages read the cohort's annotation tables (about 25 GB compressed at 1,000 genomes), which then fit in the page cache; each query may hold 4 GB |
| CPU | 16 vCPU | the scans run in parallel; these measurements had 10 cores, shared with other work |

This is the "16 vCPU and 64 GB to test at scale" of [deployment-vm.md](deployment-vm.md), with a
larger disk. The family search reads the family's own rows, whatever the cohort's size; the
Variant Explorer's broad filters read the cohort's annotation tables (see "What would scale
better").

## Where it fails

| Operation | Fails at | How |
| --- | --- | --- |
| Overwrite of a whole-genome trio | on a loaded machine | the snapshot's copy of 6.3 M rows passed the 110 s limit |
| Delete or overwrite of a family | a project of more than about 70 GB of `entries`, some 350 genomes in one project (extrapolated) | the delete rewrites its project's parts at about 0.6 GB a second, past the client's 120 s read timeout (`CLICKHOUSE_SEND_RECEIVE_TIMEOUT`) |
| GCP default disk (200 GB) | about 600 genomes | full |

## Results

### Hardware and runs

One Apple M4 (10 cores) with Docker Desktop: a Linux VM of 10 CPUs and 7.75 GiB, shared with other
projects' containers. ClickHouse capped each query at 4 GB (`memory-guards.xml`) and the whole
server at 4.3–4.8 GB, from the memory the VM had free. The machine was busy: the host's load
average was 9–12 on its 10 cores throughout, and during the 250-genome step the load inside the VM
reached 600 with its swap full. Memory and rows read are therefore the measures to trust. Times
show the order of magnitude and are inflated at the 250-genome step: a one-gene search that took
0.3 s at 100 genomes took up to 32 s there. Pass D repeated that step once the other containers had
stopped (host load about 7). Pass F ran on a quieter machine still (host load about 5).

The disk had 30 to 60 GB free, not the 340 GB of 1,000 genomes, so the benchmark ran in
passes:

| Pass | What it holds | Steps |
| --- | --- | --- |
| A | every table, every family, at a quarter of the variants per genome (`--variant-scale 0.25`) | 10, 20 and 40 genomes |
| B | the cohort's annotation tables at full size, `entries` only for the measured families (`--entries probes --skip-details`) | 50, 100 and 250 genomes |
| C | every family, at a quarter of the variants per genome, without `variants/details` | 100 genomes |
| D | as B, on a quieter machine, with the family-key bound only | 250 genomes |
| E | the annotation tables at full size and a carrier summary of their size written from the variant pools, no family's rows (`--entries probes --skip-details --summary synthetic`) | 1,000 genomes |
| F | as B, each `entries` row with its own transcripts; on 18 November 2026, at a host load of about 5, the dev stack's containers idle beside it | 50, 100 and 250 genomes |
| G | as F, for the variant statistics alone (`--operations statistics`); on 18 November 2026, at a host load of about 6 | 10 and 50 genomes |
| H | every family, at a tenth of the variants per genome, without `variants/details` (`--variant-scale 0.1 --skip-details`), twice: with the `callset_recurrence` projection of `entries`, and with the table as the code at `365bb9a6` creates it, without; on 6 and 7 December 2026, at a host load of 3 to 8 | 50, 100 and 250 genomes |
| I | as E, at a tenth of the variants per genome (`--variant-scale 0.1 --entries probes --skip-details --summary synthetic`), for the Explorer's gene and transcript views alone (`--operations explorer_views`); on 8 December 2026, the Docker VM shared with a dozen other containers (host load 6 to 20), ClickHouse in a container of 3.3 GB with a server limit of 2.4 GiB: the full-size cohort's generation was stopped twice by the memory left to it | 1,000 genomes |
| J | every family, at a quarter of the variants per genome (`--variant-scale 0.25 --operations family --keep-container`), kept for the readers of `entries` measured one by one; on 8 December 2026, the Docker VM shared with other containers (host load 8 to 16) | 100 genomes |

Pass B grows exactly what the family search's annotation filters read; passes A and C grow what the
Variant Explorer, the overwrite and the integrity check read. The family-key bound changes the
family search only. The query code measured:

- pass B: each step with the query code at `3ff4c84b`, which has the family-key bound, and again
  with the code at `64631e0e`, which does not;
- pass A: its last step with both;
- pass C: the code with the family-key bound;
- pass E: the Variant Explorer at `3c780455`, which reads every filter in one query, and with
  the code that reads a broad filter window by window.
- pass F: each step with the code that tests the family search's per-transcript filters on
  the rows' own transcripts, and again with the code at `5c6a8645`, which tests them on the
  shared `variants/annotations` table with the family-key bound. Its family searches come from
  a run of them alone (`--operations family`), with the other measurements from a full run.
- pass G: each step with the code that ranks each row's consequences on the rows' own
  transcripts, and again with the code at `f1805de9`, which ranks them through the cohort's
  `annotation_index`, for the family's keys; the 50-genome step a second time, five runs each,
  once the ranking was a `transform`.
- pass H: the family searches with the callset recurrence filter, each with the projection and
  again with projections turned off (`optimize_use_projections = 0`), and the overwrite, in the
  run with the projection; the overwrite alone in the run without. The second run's container
  was then given the projection (`ADD PROJECTION`, `MATERIALIZE PROJECTION`) and its 250-genome
  step measured again with the family searches, before and after each project's parts were
  merged into one (`OPTIMIZE TABLE … FINAL`).
- pass I: the gene and transcript views with the code at `ee7f15d5`, which sums the cohort for
  every page and sort, and with the code at `6879d900`, which keeps the sums and checks them
  current against the summary's markers and the settled data versions.
- pass J: the readers of `entries` with the code at `560068ea`, which creates the table with seven
  skip indexes, and again once three were dropped from the loaded table; the family search's bounds
  with the same code, each against its SQL with the bound taken out.

A 500-genome step of pass B was dropped: with every broad query passing the time limit on the
overloaded machine, it would have measured the machine, not the code. Pass C was cut to one step
without the annotation JSON: with 3.4 GB left to ClickHouse by then, the JSON insert ran out of
memory (that run wrote the table in larger blocks than the script does).

### Storage

At full size (pass B, and pass A for `variants/details`):

| Table | On disk per row | Rows at 1,000 genomes | At 1,000 genomes |
| --- | ---: | ---: | ---: |
| `entries` | 124 B | 2.37 billion | 294 GB |
| `variants/details` | 318 B | 61 M | 19 GB |
| `variants/annotations` | 40 B | 363 M | 15 GB |
| `variants/annotation_index` | 146 B | 61 M | 9 GB |
| `variants/gene_index` | 35 B | 60 M | 2 GB |
| **Total** | | | **about 340 GB** |

The largest columns are `annotationsJson` (85 % of `variants/details`), `hgvsc` and
`annotationHash` in `variants/annotations`, `hgvsc_values` in `variants/annotation_index`, and
`transcripts` (41 B a row, compressed with ZSTD), `rsid`, `variantId` and `calls.ad` in
`entries`. The rows' transcripts hold 1.8 distinct tuples of filtered values a row, against the
5.9 transcripts of a variant; the transcript and HGVS text, which they leave out, would add
92 B a row. The `entries` figure is pass F's (pass B measured 82 B a row without the
transcripts). The family summaries and data versions are negligible.

### Family search

Pass F, the trio (6.3 M `entries` rows) and the singleton (4.8 M). Memory is the largest of the
search's queries; rows read are the list and the count together; time is the median of three runs.
The code at `5c6a8645` tests the per-transcript filters on the shared `variants/annotations`
table, with the family-key bound; the code measured tests them on the rows' own transcripts:

| Search | Genomes (distinct variants) | On the shared table: memory, rows read, time | On the rows' own transcripts: memory, rows read, time |
| --- | --- | --- | --- |
| Rare only, trio | 50 (14.5 M) | 583 MiB, 198 M, 2.7 s | 523 MiB, 12.6 M, 2.2 s |
| | 100 (18.7 M) | 568 MiB, 248 M, 2.5 s | 526 MiB, 12.6 M, 2.4 s |
| | 250 (28.1 M) | 571 MiB, 359 M, 4.2 s | 507 MiB, 12.6 M, 3.1 s |
| Rare only, singleton | 250 | 244 MiB, 353 M, 2.5 s | 237 MiB, 9.6 M, 1.2 s |
| Rare, HIGH/MODERATE, trio | 50 | 247 MiB, 198 M, 1.1 s | 195 MiB, 12.6 M, 1.2 s |
| | 250 | 244 MiB, 359 M, 1.7 s | 166 MiB, 12.6 M, 1.7 s |
| Panel (5,300 genes), trio | 50 | 437 MiB, 52 M, 3.1 s | 458 MiB, 52 M, 2.9 s |
| | 250 | 436 MiB, 65 M, 2.6 s | 437 MiB, 65 M, 3.0 s |
| Panel, rare, HIGH/MODERATE, trio | 250 | 308 MiB, 412 M, 4.3 s | 305 MiB, 65 M, 2.9 s |
| Panel, rare, HIGH/MODERATE, singleton | 250 | 307 MiB, 400 M, 3.2 s | 305 MiB, 56 M, 2.7 s |
| One gene, trio | 50 | 244 MiB, 25 M, 0.4 s | 35 MiB, 12.7 M, 0.2 s |
| | 250 | 244 MiB, 25 M, 0.5 s | 35 MiB, 12.7 M, 0.2 s |

Every search kept the same variants and the same count both ways.

- Read on the rows' own transcripts, a search with a frequency or impact filter reads the
  family's rows and nothing else: 12.6 M rows for the trio, its 6.3 M rows in the list and again
  in the count, at every size. On the shared table it read the cohort's whole
  `variants/annotations` table twice, growing by the six transcript rows of each new distinct
  variant: about 750 M rows at 1,000 genomes, where the rows' own transcripts still read 12.6 M.
- Those filters build no set: the memory is the list's own, and it does not grow with the cohort.
- The one-gene search reads the gene index by gene (its sort key) without the family-key bound:
  35 MiB and half the rows, where the bound held a set of the family's keys, 240 MiB.
- The panel's genes keep the bound. Without it, the set of the cohort's variants in 5,300 genes
  grew with the cohort: a run of the trio's panel search held 513, 536 and 745 MiB at 50, 100 and
  250 genomes; with it, 437 to 458 MiB at every size. Its rows read grow a little with the cohort
  (52 to 65 M): the gene index's rows of the panel's genes.
- The rsID and a transcript or HGVS text still read the shared annotation index or table, with the
  bound; this benchmark does not measure them. Pass B measured why the bound is there: on the
  shared table without it, the rare-only search gathered the cohort's matching variants into one
  set, 1.0, 1.6 and 3.0 GiB at 50, 100 and 250 genomes, and passed the 110 s limit (ClickHouse
  code 159, answered as HTTP 422) at 250.

### Callset recurrence filter

Pass H, at a tenth of the variants per genome: at 250 genomes, 100 families (75 trios, 25
singletons) and 60 M `entries` rows in 4 projects. With the callset recurrence filter
(`max_callset_families = 1`), the family search reads the other families' rows at the positions
and alleles its other filters keep (`_small_callset_recurrence_clause`). The rows below are that
read alone: the rows the search read less those of the same search without the filter, for the
list and the count together, each of which reads them. Time is the median of three runs of the
whole search. Every search kept the same variants and count through the projection and from the
table (`optimize_use_projections = 0`).

| Search, trio | Alleles searched | Parts of `entries` | Through the projection: rows, time | From the table: rows, time |
| --- | ---: | --- | --- | --- |
| Rare, HIGH/MODERATE | 564 | 23, as merges left them | 77 M, 3.2 s | 120 M, 5.3 s |
| | | 4, one per project | 33 M, 1.2 s | 120 M, 5.6 s |
| Panel (5,300 genes), rare, HIGH/MODERATE | 147 | 23 | 40 M, 2.3 s | 109 M, 4.6 s |
| | | 4 | 16 M, 1.3 s | 107 M, 5.0 s |
| One gene | 13 | 23 | 1.7 M, 0.12 s | 4.2 M, 0.26 s |
| | | 4 | 1.4 M, 0.12 s | 4.2 M, 0.27 s |
| Rare only | over 10,000 | 23 | the table: 120 M, 6.2 s | 120 M, 6.2 s |
| Panel | over 10,000 | 23 | the table: 125 M, 6.9 s | 125 M, 6.9 s |

The singleton's searches read the same way: 29 M rows through the projection for the panel, rare
and HIGH/MODERATE (92 alleles), 83 M from the table, and 11 M against 80 M with one part per
project.

- **From the table an allele costs a granule of every family; through the projection, a granule
  of every part.** The table is sorted by project and family, so each family holding rows around
  an allele is read there: a search of a few hundred alleles read every row of the cohort, twice
  60 M here, twice 2.4 billion at 1,000 genomes. The projection holds every family's rows of an
  allele together, but ClickHouse keeps it per part, so the gain is the number of families per
  part: 100 families in 23 parts read a third to a half of the table's rows, in 4 parts a
  seventh to a quarter; at 50 genomes, 20 families in 20 parts read as many as the table. Merges
  join a project's parts into larger ones (up to 150 GB each) as the cohort grows, so its
  families per part, and the gain, grow with it.
- **ClickHouse reads the projection only when it reads fewer granules (marks) there than in the
  table.** A broad search (rare only, or the panel without other filters) keeps an allele in
  nearly every granule, so it reads the table, as before, and in proportion to the cohort; once
  each project was one part the panel took the projection, at the same rows.
- **The callset comes last in the projection's sort key.** A pregnancy's callset is read from its
  source (`nipt_p1a2b3c4d` is `nipt`). On 40 synthetic families of about 230,000 rows, each
  pregnancy a source of its own, a projection sorted by the source first read 0.47 M rows for a
  window of the genome, about as the table did (0.53 M); sorted by position first, 0.11 M.
- **The projection keeps the table's 8,192 rows a granule.** One of 1,024 or 256 rows
  (`WITH SETTINGS (index_granularity = …)`) read fewer rows for 25 alleles (0.6 and 0.4 M against
  1.9 M), but from 250 alleles on ClickHouse read the table instead: it counts the marks, and a
  finer projection has more of them.

What the projection costs, on the same cohort with and without it:

| At 250 genomes | Without the projection | With it |
| --- | --- | --- |
| `entries` on disk | 7,778 MiB | 8,272 MiB (+6 %): the projection 494 MiB, 8.6 B a row |
| Writing the step's 60 families' rows (`INSERT … SELECT`) | 237 s | 340 s |
| The storage writer (`insert_small_variant_records`) | 3,188 records a second | 3,522 records a second |
| Merges of `entries` in the step | 21 merges, 98 s | 21 merges, 170 s |
| A trio's delete (`ALTER TABLE … DELETE`) | 10.5 s, 42 parts and 15.0 GiB rewritten | 16.5 s, 42 parts and 16.0 GiB |
| A trio's snapshot, restore | 1.9 s, 2.2 s | 3.1 s, 3.9 s |

- The projection took 8.7 % of `entries` at 50 genomes, 7.9 % at 100 and 6.0 % at 250: the rows
  of an allele lie together there, and their position and key compress across the families. Its
  largest columns are `key`, `xpos`, `family_guid` and `calls.gt`.
- ClickHouse sorts each part's projection as it writes the part, so its own inserts, merges and
  mutations take 40 to 75 % longer. The storage writer is bound by its own work (see [Writing the
  rows](#writing-the-rows)): its check wrote as fast with the projection as without.
- Added to a table that lacks it (`ALTER TABLE … ADD PROJECTION`, then `MATERIALIZE PROJECTION`),
  the projection of the 250-genome table (60 M rows, 7.6 GiB) took 9 s to build, and the disk
  grew by its 0.5 GB, 0.8 GB at the most: the mutation links the table's columns into the new
  parts and writes the projection alone.

### SV recurrence

The "In CoGA" count of an SV (`sv_cohort_recurrence`) matches the family's SVs against every other
family's ([database.md](database.md#the-sv-cohort-sites)). The benchmark is
[`scripts/benchmark_sv_recurrence.py`](../scripts/benchmark_sv_recurrence.py), on the same
throwaway server as the small variants' (ClickHouse 26.8, 10 cores, 6.6 GB for the server, 4 GB a
query): 1,000 trio families of 20,000 SVs each, 83 % of them drawn from a pool of 50,000 SV sites
(a few in most families, most in a few) with each family's breakpoints moved, one family in ten
under a second project; 22 M `SV/entries` rows in 18 parts, 20 M `SV/variants/details` rows. For a
trio, each query is the median of three runs; the code before the cohort sites and after it
measured one after the other on the same data. Both left out the same 16,627 of the trio's 20,000
SVs at `max_other_families = 3`, and gave the page the same counts.

| At 1,000 families | Before: every family's `entries` and details | After: `SV/cohort_sites` |
| --- | --- | --- |
| A page's counts (100 SVs) | 42.5 M rows, 2.86 GB read, 0.47–0.67 s, 51 MB | 0.66 M rows, 39 MB read, 0.07–0.10 s, 34 MB |
| `max_other_families = 3` over the trio's SVs | 42.4 M rows, 2.01 GB read, 2.3–3.3 s, 750 MB, in each of the search's queries | 19.8 M rows, 0.88 GB read, 1.0–1.5 s, 540 MB, once per search |
| On disk | `entries` 745 MB, details 772 MB | the sites 606 MB besides, 19.7 M rows |

- **A page reads the bins of its SVs.** Each SV lies in one bin of a width its length sets, and
  a match of it in its own bin or one beside it, at its width, or for a span also at half or
  twice it; sorted by those, a page of 100 SVs read about 650 granules of 1,024 rows. Before, the
  count read every row of `SV/entries` and the details' mates for every page.
- **The filter reads nearly all of the sites, once.** The trio's 20,000 SVs, at three bins each
  over the whole genome, touch 19,155 of the table's 19,230 granules. It counts the families
  alone: the same read counting the samples too, as the page does, took 3.0 s and 1.65 GB. Before,
  the clause ran inside the page's count and its rows (or once in the candidate read of a search
  with a frequency filter), each time reading the cohort.
- **Writing the sites costs an `INSERT … SELECT` from the family's rows per write.** Filling them
  for all 1,000 families from their `entries`, one family at a time, took 30.5 s, about 30 ms a
  family; a family's import writes the sites of each batch it stores the same way. A family's
  delete (`ALTER TABLE … DELETE`, `mutations_sync = 1`) rewrites every part of the sites, as its
  rows lie along the whole genome: 12 parts in 0.02–0.08 s, where the same family's `SV/entries`
  delete took 0.55 s.
- **A projection of `SV/entries` would not serve it.** ClickHouse keeps a projection per part,
  so a page would cost a granule of every part for each of its SVs, about as much as reading the
  table (see "Callset recurrence filter", above); and a projection holds the table's rows, one per
  project, without the mate, which only `SV/variants/details` holds.

### Variant Explorer

The Variant Explorer counts, per variant, the families and samples of the user's projects that
carry it. It reads them from the carrier summary (`SNV_INDEL/carriers`,
[database.md](database.md#the-variant-carrier-summary)): one row per variant, set of projects and
class of rows (annotation set, rsID, gene symbols, imputed or not), summed over the families, and
a row per carrier where a family's rows of a variant fall in several classes or a sample is shown
by two families. A page groups those rows per variant in the table's order, so it holds one
variant's sums at a time, and reads what the number of distinct variants makes, not the number of
genomes.

Before, a page grouped every carrier of every `entries` row (`uniqExact` of families and samples
per key), spilling past 2 GiB. Measured with the code before the summary, on a cohort at a quarter
of the variants per genome (every family's `entries` rows, no `variants/details`), one run each:

| Genomes | `entries` rows | Unfiltered | Rare, HIGH/MODERATE | One gene |
| ---: | ---: | --- | --- | --- |
| 10 | 5.9 M | 8.1 s, 2.5 GiB | 0.9 s | 0.7 s |
| 40 | 23.9 M | 32 s, 2.5 GiB | 3.9 s | 2.6 s |
| 100 | 59.9 M | passed the 110 s limit, 3.4 GiB | 10.4 s | 7.7 s |
| 250 | 150.2 M | passed the 110 s limit | 31 s | 21 s |

The same 250-genome cohort (7.0 M distinct variants) with the summary, the median of three runs:

| Page | Summary as merges leave it (5 parts, 26 M rows, 0.9 GiB) | Right after 100 families were added at once (102 parts, 153 M rows) |
| --- | --- | --- |
| Unfiltered | 1.7 s, 224 MiB, 47 M rows read | 21 s, 527 MiB |
| Rare, HIGH/MODERATE | 1.3 s, 41 MiB | 14 s, 266 MiB |
| One gene | 0.6 s, 21 MiB | 7 s, 95 MiB |

- **Merges.** A family's contribution is attached as one part; ClickHouse's background merges then
  sum the families' rows into a few parts. Adding the 100 families at once left 102 parts, which
  merged in 218 s; until then a page read every family's part. In normal use families are added
  one at a time, and each part is merged within minutes.
- **The filtered pages** read the cohort's annotation tables for their annotation filters
  (`(key, annotationSetHash) IN (…)`), and the summary instead of `entries`: 200 M rows for the
  rare and HIGH/MODERATE page, against 405 M before. That reading still grows with the cohort
  (below, "What would scale better"), and a broad filter is read window by window (below).
- **At 1,000 genomes.** A synthetic summary of 61 M variants (9 M common ones carried in each of
  four projects, 52 M rare ones in one), 88 M rows merged into 4 parts and 2.9 GB, read by the
  app's own queries (median of three): the unfiltered page took 8.4 s sorted by carriers, 8.1 s
  ascending and 7.9 s by position, at most 186 MiB; the bounded count 0.1 s. Grouped without the
  table's order the page held 2 GiB; with `FINAL` on an unmerged summary it was far slower (152 s
  at 250 genomes), so the page reads without it.
- **Keeping it.** Adding a family reads its rows once (`FINAL`, in their order), writes its rows to
  a staging table and merges them into one part: 6.9 s for a quarter-size trio and 3.7 s for a
  singleton, at most 0.6 GiB, whatever the cohort's size. A whole-genome trio has four times the
  rows: about 25 s. A write of a family pays it twice: its contribution is taken out before the
  write (6.5 s for the trio) and added again after it (7.7 s), against some 40 minutes for the
  import of a whole-genome trio.
- **Its size.** 0.9 GiB merged for 150 M `entries` rows (11.8 GiB): about 3 GB at 1,000 genomes.

#### Broad filters

A filter read by a subquery (an annotation filter, the gene panel, the rsID, a sample's genotype)
gathers the variants it keeps, across the cohort, into a set its query holds whole. At 1,000
genomes (pass E: 61 M variants, a summary of 88 M rows in 7 parts, 3.2 GiB) rare only keeps
52 M variants, and the Mendeliome-like panel of 5,300 genes 5.05 M in each of its two sets (its
regions and its genes). A page therefore asks in one query whose sets may each hold two million
variants (`max_rows_in_set`, two million at about 75 B each); past that ClickHouse refuses the
query, within a second, and the page reads the summary one window of 50 Mb at a time
(`ExplorerWindow` in
[variant_explorer_service.py](../backend/app/services/variant_explorer_service.py)): 71 windows,
four at once, each window's set holding its own variants (860 k for rare only on chr1:50–100 Mb),
its annotation subqueries reading the window through the annotation tables' sort key. The count
stops once the windows pass its cap; a page sorted by position reads the windows in order until
it is full; a page sorted by a count keeps the first rows of every window. Two runs each, on the
shared machine:

| Page at 1,000 genomes | In one query | Window by window |
| --- | --- | --- |
| Rare only, by carriers | passed the 4 GB a query may hold after 45 s (3.6 GiB) | 25–35 s, 320 MiB, 899 M rows read; longest query 7 s |
| Rare only, by position | passed the 4 GB, as above | 6–9 s, 300 MiB, 464 M rows |
| The panel of 5,300 genes, by carriers | 20–26 s, 1.2 GiB, 492 M rows (sets allowed 6 M) | 23–35 s, 150 MiB, 891 M rows |

- **The limit.** Allowed six million variants a set, the panel stays one query, holding 1.2 GiB,
  and takes as long as window by window; rare only then fails after 2 s at 430 MiB before it is
  read window by window. Two million keeps every query of a page under about 320 MiB at this size.
- **The windows' cost** is one reading of the summary and of the annotation tables a page, as
  one query's would be; the panel's gene index is read again in each window (its 5,300 genes lie
  in half of the index's granules), and the windows' extent, a reading of the summary's `xpos` and
  `chrom`, takes about a second.
- **Narrow filters** stay one query: rare and HIGH/MODERATE 9.5–9.7 s, 152 MiB; one gene
  4.0–4.5 s, 21 MiB; unfiltered 7.5–8.0 s, 416 MiB. A page's columns (ID, rsID, gene symbols) are
  read for its variants alone, each filter's subquery bound to their keys: 1.2 billion rows read
  for the rare and HIGH/MODERATE page, against 1.4 billion with the subqueries gathering the
  cohort's variants a third time.

#### Gene and transcript views

A gene or transcript view sums every variant its filters keep, one window at a time as a broad
filter is read (71 windows at 1,000 genomes), before it sorts and pages its rows. Pass I (the
61 M variants of 1,000 genomes at a tenth: 6.1 M, a summary of 8.8 M rows) reads each view as a
user does: its first page by variants, the next page, then the first page sorted by name, each
run starting with no view kept. Median of three runs; rows read are ClickHouse's for one page:

| View at 1,000 genomes (tenth) | Rows | Summed for every page (`ee7f15d5`): first page, next page, by name | Kept (`6879d900`): first page | Kept: next page, by name |
| --- | ---: | --- | --- | --- |
| Genes, unfiltered | 40,000 | 6.8 s, 6.0 s, 5.4 s; 54 MiB, 60 M rows each | 2.7 s, 53 MiB, 60 M rows | 0.07 s, 0.03 s; 6 rows |
| Genes, rare and HIGH/MODERATE | 16,633 | 3.8 s, 3.6 s, 3.3 s; 13 MiB, 101 M rows each | 1.6 s, 11 MiB, 101 M rows | 0.01 s, 0.04 s; 6 rows |
| Transcripts, rare and HIGH/MODERATE | 224,350 | 7.2 s, 7.5 s, 5.1 s; 15 MiB, 101 M rows each | 3.7 s, 14 MiB, 101 M rows | 0.34 s, 0.34 s; 6 rows |
| Transcripts, unfiltered | 1,118,087 | 58 s, 45 s, 43 s; 340 MiB, 60 M rows each | 20 s, 342 MiB, 60 M rows | 21 s, 20 s: past the rows a worker keeps, summed again |

- **A page of a kept view** reads only what tells it the sums are current, then sorts the kept
  rows in Python and builds the page's models. At `6879d900` that was the summary's markers and
  the settled data versions, 6 rows; the carrier summary's cohort fingerprint the views read
  (`cohort_fingerprint`) is one Postgres digest and one ClickHouse digest over the families'
  data-version rows and the summary's marker rows. For 224,350 transcripts the page takes a
  third of a second, the sort.
- **The first page** reads what it read before. It builds only its own page's response models,
  where every page built one per row: 1.1 M models take about 4.4 s on this machine. The rest of
  the difference is the machine's load, which moved between the runs.
- **What a worker keeps:** about 250 B a row, so its 500,000 rows take at most about 125 MB. The
  synthetic cohort names 28 transcripts a gene, 1.1 M in all; Ensembl's GRCh38 annotation has
  about 250,000, so a real cohort's unfiltered transcript view fits.

### Overwrite of a family

An overwrite import snapshots the family's rows (`INSERT … SELECT` into backup tables), deletes them
(`ALTER TABLE … DELETE … SETTINGS mutations_sync = 1`), writes the new rows and drops the snapshot.
A failed import restores the snapshot (delete, then `INSERT … SELECT` back). The benchmark runs the
snapshot, the delete and the restore of one trio:

| Data | Trio's rows | Snapshot | Delete | Restore |
| --- | ---: | --- | --- | --- |
| Pass A, 40 genomes (quarter size) | 1.6 M | 6–7 s, 1.4–1.5 GiB | 0.5–1.9 s; rewrote the parts that held it, 2.7 M rows | 7–9 s, 1.4–1.5 GiB |
| Pass B, 50 and 100 genomes (whole genome) | 6.3 M | 20–44 s, 1.5 GiB | 0.1–0.7 s; its parts held no other family | 25–60 s, 1.5 GiB |
| Pass B, 250 genomes, loaded | 6.3 M | passed the 110 s limit after 3.7 M rows | | |
| Pass D, 250 genomes, quieter machine | 6.3 M | 19 s, 1.5 GiB | 0.05 s; its parts held no other family | 22 s, 1.5 GiB |
| Pass C, 100 genomes (quarter size, ten families per project) | 1.6 M | 5.2 s, 1.3 GiB | 12.5 s; rewrote the parts that held it: 14.3 M rows and 7.4 GB, nearly all of its project's 15 M | 7.3 s, 1.5 GiB |
| Pass F, 50, 100 and 250 genomes, the rows with their transcripts | 6.3 M | 17–20 s, 1.6 GiB | 15–16 s | 18–21 s, 1.6 GiB |

The snapshot and the restore stream the rows in insert blocks, so their memory stays at 1.5 GiB
whatever the family's size. They copy each row's transcripts with it: in pass F the code before
them took the same time and memory, within a run's spread. Their time grows with the family: 20–35 s for a whole-genome trio on
this machine, a fifth to a third of the 110 s query limit they run under.

The delete rewrites every part that holds a row of the family. A part holds one project's rows
(`PARTITION BY project_guid`), and merges join the parts of that project's families, so the
delete's cost grows with the project's size, not the family's. In pass C it rewrote 7.4 GB in
12.5 s, about 0.6 GB a second. At 1,000 genomes in four projects a project holds about 50 GB of
`entries`, so one delete may take over a minute, and the restore of a failed import deletes again.
The delete waits for its mutation (`mutations_sync = 1`) within the client's 120 s read timeout: at
that rate a project of more than about 70 GB, some 350 genomes, would pass it.

### A family's delete from the SV and interval tables

The script is [`scripts/benchmark_family_delete.py`](../scripts/benchmark_family_delete.py), on
the same throwaway server (ClickHouse 26.8, Docker Desktop with 10 CPUs and 7.75 GiB). The host's
load average was about 16 on its 10 cores throughout (other projects' containers), so the times
are inflated and spread; rows and bytes are the measures to trust. The cohort: 1,000 trio families,
each with the 20,000 SVs of the SV recurrence's benchmark (one family in ten under a second
project) and, per sample, a coverage track of 30,000 bins, an APCAD track of 50,000 markers and 100
segments: 22 M `SV/entries` rows (0.75 GB), 20 M `SV/variants/details` rows (0.77 GB), 19.7 M
`SV/cohort_sites` rows (0.61 GB) and 240 M `INTERVAL/entries` rows (2.9 GB). It was generated
once, then copied into each layout's tables (`--copy-from`) and left to merge, so the layouts were
measured on the same rows, one after the other. Deletes run as the app runs them, each with
`mutations_sync = 1`; the parts and bytes they rewrote come from `system.part_log`.

| At 1,000 trios | By project (`SV/entries`), none (details, lookup), by track type (`INTERVAL/entries`) | 32 buckets of families |
| --- | --- | --- |
| Parts: `INTERVAL/entries`, `SV/entries`, `SV/variants/details` | 18, 20, 4 | 163, 161, 156 |
| One sample's APCAD track, by the sample alone | 50.0 s; read 88 M rows, 19.9 GB; wrote 1.37 GB | 6.0 s; read 4.8 M rows, 1.0 GB; wrote 59 MB |
| A family's interval tracks | 38.4 s; read 136 M rows, 29.2 GB; wrote 1.67 GB | 6.1 s; read 1.7 M rows, 0.36 GB; wrote 18 MB |
| A family's SVs: `entries`, `details`, `cohort_sites` | 4.1, 3.3 and 4.3 s (12.6 s); read 5.7, 6.4 and 6.3 M rows | 5.3, 5.3 and 5.5 s (17.9 s); read 0.16, 0.4 and 19.0 M rows |
| SV list page (100 rows), whole callset | 0.28 s, 0.87 s; 156 K rows | 0.08 s, 0.57 s; 143 K rows |
| Coverage rows on chromosome 1, with the family and by the sample alone | 0.05 s, 0.08 s; 8 K rows | 0.04 s, 0.03 s; 8 K rows |
| Coverage windows, genome-wide (1 Mb) | 0.13 s; 41 K rows | 0.03 s; 33 K rows |
| APCAD downsample (2,000 points) | 1.1 s; 1.0 M rows | 1.1 s; 1.0 M rows |
| "In CoGA" counts of a page (100 SVs) | 0.24 s; 632 K rows | 0.07 s; 620 K rows |
| `max_other_families = 3` over the family's SVs | 4.0 s; 19.6 M rows | 1.7 s; 18.7 M rows |

- **A delete rewrites every part that holds a row it deletes.** Partitioned by track type, the
  interval tracks of every family lie in a few large parts per type, so a family's delete rewrote
  most of the table, and one sample's track a whole part: tens of GB read for a family whose
  tracks are 240,000 rows. In 32 buckets it rewrites the parts of its bucket, about 31 families. A
  first run on freshly generated data (19 interval parts) gave the same picture: 20.6 s and
  12.1 GB read for a family's tracks, 13.8 s and 5.0 GB for one sample's coverage.
- **A delete also visits every part of the table.** ClickHouse gives each part not touched a new
  version (a hard link, `MutatePart` with no rows read), and `DELETE IN PARTITION` does not spare
  them. On this machine that took 10 to 60 ms a part: about 5 s for the ~160 parts of a bucketed
  SV table, as much as rewriting a project's part of `SV/entries` cost at this size. That cost
  stays with the part count; the rewrite of the other layout grows with the project (the SVs) or
  the whole cohort (the tracks), and once merges have joined each project's or type's parts, a
  delete rewrites all of it.
- **One partition per family** was measured first, on the cohort generated afresh: 1,000
  partitions held 3,220 interval parts and 1,043 SV parts. Every family read took 5 to 40 times
  longer (the SV page 2.5 s, coverage rows 1.6–2.2 s, the `max_other_families` read 36 s), and a
  delete visiting every part passed the 110 s query limit with one sample's track.
- **`SV/cohort_sites` keeps its cohort order.** The "In CoGA" counts read it by chromosome, kind
  and bin across every family ([SV recurrence](#sv-recurrence)); in buckets each bin read would
  cost a granule of every part. Its rows lie along the genome in every part, so a family's delete
  rewrites the parts as merges left them: 4–6 s and up to all its 0.6 GB at 1,000 trios.
- After each delete, no row of the family is left in any of the five tables.

### Integrity check

The 6-hourly check (`check_clickhouse_variant_integrity`) runs `CHECK TABLE` on every variant table,
which reads and checksums every part, then counts the distinct keys of `gene_index` and
`annotation_index`:

| Data | On disk | Time | Largest memory |
| --- | ---: | --- | ---: |
| Pass A, 40 genomes | 4.6 GB | 5.3–6.9 s | 141 MiB |
| Pass B, 50 genomes | 7.6 GB | 6.5–7.6 s | 527 MiB |
| Pass B, 100 genomes | 9.4 GB | 11–14 s | 652 MiB |
| Pass B, 250 genomes, loaded | 13.2 GB | 32–59 s | 515 MiB |
| Pass D, 250 genomes, quieter machine | 13.2 GB | 9.7 s | 652 MiB |
| Pass F, 250 genomes, the rows with their transcripts | 14.4 GB | 10–13 s | 782 MiB |

It reads 0.7 to 1.4 GB a second on a quiet machine, so at 1,000 genomes (340 GB) it takes about 4
to 8 minutes, and longer under load (0.2 GB a second at the 250-genome step: about 20 minutes). The
key counts held at most 0.65 GiB at 19–28 M distinct variants, so 1 to 2 GiB at 61 M. It never
failed here, but it reads the whole data disk four times a day.

### Variant statistics

Pass G, the trio (6.3 M `entries` rows) and the singleton (4.8 M): the variant summary's
small-variant statistics, the per-variant counts, the call histograms and the trio's Mendelian
table, as a family's first visit of the page reads them (each run forgets the statistics the
worker process keeps for later visits). Rows read are the per-variant counts query's, at 10
genomes (9.1 M distinct variants) and 50 (14.5 M); memory is the largest of the queries (that
one) and time the median of five runs, at 50 genomes:

| Family | Through `annotation_index`: rows read at 10 / 50 genomes; memory, time | On the rows' own transcripts: rows read at 10 / 50 genomes; memory, time |
| --- | --- | --- |
| Trio | 21.7 M / 27.1 M; 1.12 GiB, 4.6 s | 6.3 M / 6.3 M; 385 MiB, 2.4 s |
| Singleton | 18.7 M / 24.1 M; 961 MiB, 2.0 s | 4.8 M / 4.8 M; 272 MiB, 0.8 s |

Every run gave the same counts, consequences included, both ways.

- On the rows' own transcripts the statistics read the family's rows and nothing else: 6.3 M
  rows for the trio, whatever the cohort's size. Through the index they read the family's rows
  twice (the rows, and their keys for the set that narrowed the index) and the cohort's whole
  `annotation_index`, growing with each new distinct variant.
- The memory is the per-variant grouping's own, about 60 B a variant. Through the index the
  statement also held the set of the family's keys and the joined index rows.
- Of the transcripts the statement reads the `effects` subcolumn alone: about 400 MiB
  uncompressed for the trio, beside 1.0 GiB of its rows' other columns.
- Each term is ranked through `transform`, a hash lookup: 0.2 s for the trio's rows, where a scan
  of the term list (`indexOf`) took 1–2 s.

### Writing the rows

The storage writer (`insert_small_variant_records`), on trio records with six transcripts each,
wrote 2,605 records a second (20,000 records in 7.7 s, on the loaded machine), the import reading
each annotation once and inserting synchronously. That is about 40 minutes for the 6.3 M records of a
whole-genome trio, and some 10 days of one core for the 2.4 billion of 1,000 genomes. The
[import-worker processes](application-scheme.md#import-worker-processes) share that work, each on a
core of its own ([application-scheme.md](application-scheme.md#small-variant-import) measures the
whole import).

Building and writing each row's transcripts costs the writer about 5 %: on 18 November, on a
quieter machine, the same check wrote a median of 4,490 records a second with them and 4,720
with the code before them (six runs each, alternating).

The writer writes a variant's shared rows (details, annotations and indexes) again for every family
that carries it; ReplacingMergeTree folds them together when parts merge. The tables above are the
merged size: at 1,000 genomes the shared tables take in about 40 times more rows than they keep.
This benchmark generates each shared row once and does not measure that merge load.

### Skip indexes of `entries`

Pass J: 40 families (30 trios, 10 singletons), 60 M `entries` rows (8.7 GB) in 4 projects; the
first trio also holds 60 rows of a mitochondrial callset (`source = 'mito'`). Which skip indexes
the application's readers apply was read from the end-to-end and integration suites (1,221 and
1,447 tests), run against a server that logs each index it applies (`system.text_log`): none
applies the indexes on `annotation_version`, `rsid` or `gene_symbols`; the readers apply the
four others ([database.md](database.md#the-skip-indexes-of-entries)). On pass J, each reader ran
for the first trio and its SELECTs were taken from `system.query_log`: the family search's list
and count (no filter; rare and HIGH/MODERATE; one gene; an rsID; a sample filter; X-linked; a
transcript; an HGVS text), the members with calls, a variant's family record; and, as the suites
logged them, the mitochondrial callset, a ClinVar concordance's alleles, the family's callsets,
the internal cohort counts and the cfDNA recurrence of 50 variants, and the summary refresh. Each
ran under `EXPLAIN indexes = 1` and three times with the query condition cache off
(`use_query_condition_cache = 0`; it otherwise remembers the granules an earlier run of the same
condition found empty).

| Index | Reader | Granules the index keeps | Marks read with it, without it |
| --- | --- | --- | --- |
| `variantId` | a variant's family record | 5 of 204 | 19, 417 |
| | the internal cohort counts of 50 variants over a project (10 families) | 1,323 of 1,969 | 1,323, 1,969 |
| | the cfDNA recurrence of 50 variants over 19 families | 2,280 of 3,501 | 2,280, 3,501 |
| `annotationSetHash` | a transcript filter, the family's rows | 68 of 196 | 3,669, 3,799 (with the annotation rows it reads) |
| `source` | the mitochondrial callset | 1 of 204 | 1, 204 |
| `source` and `calls.sampleId` | a ClinVar concordance's callset, read without the projects | 195 of 204 | 195, 204 |
| `calls.sampleId` | the family's callsets, read without the projects | 196 of 204 | 196, 204 |

The three other indexes were then dropped from the loaded table (`ALTER TABLE … DROP INDEX`,
2 s): each of the 32 queries read the same granules and returned the same rows. The table's disk
went from 8.72 to 8.65 GB (69 MB, 0.8 %; 63 MB of it the rsID's bloom filter, with an rsID on 88 %
of the synthetic rows). ClickHouse's own `INSERT … SELECT` of one project's 12.0 M rows into an
empty copy of the table took a median 58.1 s with the seven indexes and 47.8 s with four (206,000
and 250,000 rows a second; four runs each, alternating, at a host load of 8 to 12). The storage
writer wrote 4,019 and 4,067 records a second (three runs each): its rate is Python's, not the
inserts'.

### Bounds of the family search

Pass J's first trio, each bound of the family search against the same SQL without it, five runs
each with the query condition cache off. Every pair returned the same rows. Rows, granules and
bytes are the list's query; the count's read the same.

| Bound | Search | Rows read with, without | Granules | Bytes | Median time |
| --- | --- | --- | --- | --- | --- |
| The X-linked mode's `xpos` range of chromosome X | X-linked | 92 K, 1.58 M | 13, 196 | 12, 14 MiB | 30, 29 ms |
| The intervals filter's `xpos` range per chromosome | one interval of 1 Mb | 74 K, 1.58 M | 9, 196 | 6, 122 MiB | 14, 41 ms |
| | five intervals on five chromosomes | 170 K, 1.58 M | 21, 196 | 15, 123 MiB | 25, 49 ms |
| The filter-transcript lookup's positions (`a.pos IN`), a page of 51 | HIGH/MODERATE | 1.9 M, 10.2 M | 235, 1,240 | 12, 89 MiB | 7, 13 ms |
| | rare, HIGH/MODERATE | 7.5 M, 11.2 M | 911, 1,372 | 40, 114 MiB | 18, 21 ms |
| A sample filter's call arrays: those its conditions test, or every one | het, GQ 20 | 1.58 M, 1.58 M | 196, 196 | 230, 612 MiB | 103, 229 ms |
| | het or hom, GQ 20, DP 10, AF 0.2 | 1.58 M, 1.58 M | 196, 196 | 370, 612 MiB | 163, 280 ms |

Each bound reads less. The X-linked range reads a seventeenth of the rows, but its chromosome
condition, read first on its one LowCardinality column (`PREWHERE`), already leaves the other
columns of those rows unread, so a trio's search here takes as long without it.

## What would scale better

- **The family search's rsID, transcript and HGVS filters** still read the cohort's annotation
  index or table, narrowed to the family's keys: the row's own transcripts hold no text, and the
  rsID filter also finds the rsID another import of the variant wrote.
- **The Variant Explorer's broad filters** read the cohort's annotation tables once a page, window
  by window (363 M transcript rows for rare only at 1,000 genomes), and a large panel's gene-index
  rows once a window. Keeping the values the filters test on the summary's rows would make a
  page's cost that of the variants it keeps.
- **A Variant Explorer page's annotation display** reads its 50 variants by key through the
  annotation tables' bloom-filter index: 140 M of the 363 M transcript rows at 1,000 genomes.
  Their positions would narrow it to the granules that hold them.
- **The callset recurrence filter's broad searches** (rare over the whole genome) keep an allele
  in nearly every granule and read every family's rows, in proportion to the cohort ([Callset
  recurrence filter](#callset-recurrence-filter)). A count of the families per allele and callset,
  kept as the rows are written as the carrier summary keeps its carriers, would make their cost
  that of the family's own rows.
- **A family's delete of its small variants** rewrites the parts it shares with the rest of its
  project; partitioning `entries` finer than by project would bound what one delete rewrites, as
  the bucket of families does for the SV and interval tables
  ([A family's delete](#a-familys-delete-from-the-sv-and-interval-tables)).
- **The import** writes each variant's shared rows once per family; writing only the variants the
  shared tables lack would cut the writes and the merges.
- **The GCP deployment's ClickHouse disk** (200 GB) and VM (`e2-standard-4`) are below what 1,000
  genomes need.

## Method

### The cohort

The script builds the cohort in a throwaway ClickHouse container: the image of
`docker-compose.yml`, with
[`clickhouse/users.d/memory-guards.xml`](../clickhouse/users.d/memory-guards.xml) mounted, so every
query is capped at 4 GB as in production. It refuses a server that holds any database but its own.
The app's own DDL (`ensure_clickhouse_variant_tables`) creates the tables.

Families are added in steps, three trios for every singleton: 1,000 genomes are 300 trios and 100
singletons, 700 unrelated founders, spread over four projects. Every value is synthetic
(`FAM-0001`, `PROBAND-0001`, `MOTHER-0001`, `FATHER1-0001`); no file from `data/` and no other
server is read.

Each genome carries about 4.8 M small variants (86 % SNVs):

- **Common variants** (gnomAD AF over 1 %): a pool of 9.1 M sites, each with a population
  frequency. A founder carries each one with Hardy–Weinberg probabilities: about 4.35 M per genome.
- **Rare variants** (gnomAD AF at most 1 %, or absent from gnomAD): 450,000 per genome. The first
  *n* founders carry `450,000 · n^0.725` distinct ones between them, so each founder adds new ones
  and shares the rest with earlier founders. The curve puts about 61 M distinct variants in 700
  unrelated genomes, in line with the 1000 Genomes Project's 30x callset (about 125 M for 3,202
  genomes) and gnomAD v3 (about 760 M for 76,000).
- A trio's child takes one allele of each parent: always a homozygous parent's, a heterozygous
  parent's with probability one half. A trio stores about 6.3 M `entries` rows (every variant any
  member carries, with all three calls), a singleton about 4.8 M.

ClickHouse itself generates the rows (`INSERT … SELECT` over a numbers table), with the columns the
storage writer derives (`clickhouse_variant_rows._small_variant_entry_rows`):

| Table | Per distinct variant |
| --- | --- |
| `variants/details` | one row; `annotationsJson` holds one object per transcript with the keys the VCF annotation parser stores, about 3.8 KB |
| `variants/annotations` | one row per transcript, 5.9 on average: 5–22 for a variant in a protein-coding gene, 2–9 in a lncRNA, 1–2 between genes |
| `variants/annotation_index` | one row |
| `variants/gene_index` | two rows (symbol and gene id) for a variant in a gene, none otherwise |
| `entries` | one row per family that carries it, with the members' calls and the variant's transcripts (the filtered values of its `variants/annotations` rows, each distinct tuple once) |

Half the genome lies in one of 40,000 genes, every other one protein coding. 3 % of the positions in
a protein-coding gene are coding (missense, synonymous, stop-gained, frameshift, in-frame), with
splice and UTR variants beside them. The panel search uses a Mendeliome-like panel of 5,300
protein-coding genes with their loci, as the family page reads a panel (genes and regions). The
variant key is `sipHash64` of the writer's key text, not BLAKE2b: ClickHouse has no BLAKE2b, and a
key only has to be one 64-bit hash per variant.

The writer itself (`insert_small_variant_records`) is too slow to build a cohort (about 10 days for
1,000 genomes, see [Writing the rows](#writing-the-rows)), so it is measured once per run.

### What is measured

After each step's merges have settled, the script calls the app's own functions, each with a
`log_comment`, and reads duration, memory and rows read back from `system.query_log`:

| Operation | The app's code |
| --- | --- |
| Family search: list and count, for a trio and a singleton | `_fetch_small_variant_rows` (page of 50) and `_count_small_variant_rows_bounded`, the two queries of `_small_variants_native_page` |
| — rare and HIGH/MODERATE impact | `max_gnomad_af = 0.01`, `impact = [HIGH, MODERATE]` |
| — rare only | `max_gnomad_af = 0.01` |
| — panel | the 5,300-gene panel, no other filter |
| — panel, rare and HIGH/MODERATE impact | both together |
| — one gene | `gene = SG20000` |
| Variant Explorer, unfiltered, rare and HIGH/MODERATE impact, one gene; rare only, by carriers and by position; the 5,300-gene panel | `search_global_small_variants`, every project in scope, once the carrier summary's merges have settled; its Postgres parts (scope, members shown, families pending, panel, review filter, reviews shown) stubbed |
| Variant Explorer gene and transcript views, unfiltered and rare with HIGH/MODERATE impact: the first page, the next page and the first page sorted by name, each run starting with no view kept | `explorer_gene_view`, `explorer_transcript_view` (pages of 100); the variant search's Postgres parts, the same-individual links and the gene reference's symbols stubbed |
| The carrier summary: each family added, one trio taken out and added again | the reconciler's refresh of one family (`variant_carrier_summary._refresh_family`) and the writers' hook (`detach_family_variant_carriers`), the Postgres parts (projects, members, locks) stubbed |
| Overwrite of one trio | `snapshot_family_clickhouse_state`, `delete_family_small_variants`, `restore_family_clickhouse_state`, `discard_family_clickhouse_snapshot`, and the parts the mutations rewrote (`system.part_log`) |
| Integrity check | `check_clickhouse_variant_integrity`, as the 6-hourly monitor runs it |
| The variant summary's small-variant statistics, for a trio (with its Mendelian table) and a singleton | `get_family_small_variant_statistics`, as `GET /families/{id}/small-variant-statistics` runs it: the per-variant counts, the call histograms and the Mendelian table at once |
| Family search with the callset recurrence filter | the same five searches with `max_callset_families = 1`, each again with projections turned off (`optimize_use_projections = 0`) |
| Storage | rows, parts and bytes on disk per table and per projection (`system.parts`, `system.projection_parts`) |
| Merges | per table, the merges of the step, with the rows, bytes and seconds they wrote (`system.part_log`) |

The searches run three times; the tables give the median time and the largest memory of any of
their queries. The query settings are the app's (110 s time limit, spill to disk past 2 GiB).

## Running it

On a machine with Docker and the backend's environment
(`pip install -r backend/requirements-dev.txt`):

```bash
python scripts/benchmark_clickhouse_scale.py --genomes 50,250,500,1000 --results /tmp/coga-scale.json
```

It writes the JSON results and a Markdown summary beside them, and removes the container when it
ends. Options:

- `--variant-scale` shrinks every variant pool by one factor, to fit a small disk.
- `--entries probes` stores `entries` rows only for the three families it measures, and
  `--skip-details` leaves `variants/details` empty, to test the cohort-wide annotation tables alone.
- The script stops before a step that would leave less than `--min-free-gb` free.
- `--operations` runs some of the measurements alone: `family`, `recurrence` (the family
  searches with the callset recurrence filter), `explorer` (with the carrier summary),
  `explorer_views` (the gene and transcript views),
  `overwrite`, `integrity` and `statistics`.
- `--summary synthetic` writes the carrier summary straight from the variant pools (each common
  variant in every project, each rare one in one, with made-up counts) instead of from the
  families' rows: a summary the size of the cohort's, with `--entries probes`.
- To compare two versions of the query code on one dataset,
  `--compare-backend-dir <other checkout>/backend` measures every step a second time with the other
  checkout's code, as pass B did. Or keep the container (`--keep-container`) and measure later with
  `--reuse-container --measure-only --backend-dir <other checkout>/backend`.

The SV recurrence has its own script. It starts its own server, or uses one of yours with
`--host`, and measures another checkout's code on the cohort a run left there (with
`--keep-container`, or on your server) with `--measure-only --backend-dir <other checkout>/backend`:

```bash
python scripts/benchmark_sv_recurrence.py --families 250,1000 --results /tmp/sv-recurrence.json
```

A family's delete from the SV and interval tables has its own script too. It generates the cohort
in the measured backend's tables, or with `--copy-from <database>` copies a cohort a run left on
the same server into another `--database`, so that two layouts (`--backend-dir <other
checkout>/backend`) are measured on the same rows:

```bash
python scripts/benchmark_family_delete.py --families 1000 --results /tmp/family-delete.json
```
