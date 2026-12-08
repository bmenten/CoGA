# 4. Initiële deployment & seeding

Dit hoofdstuk beschrijft hoe CoGA van een leeg systeem tot een draaiend platform komt, in de Docker-opstelling en op Google Cloud met Terraform: hoe de databankstructuren ontstaan, hoe de eerste beheerder en de referentiedata worden *geseed* (voor het eerst gevuld), en in welke volgorde de backend dat bij het opstarten doet. De stap-voor-stapgidsen staan in het Engels: `docs/development.md` (lokaal) en `docs/deployment-gcp.md` (Google Cloud).

Een paar begrippen. Een **container** is een afgeschermd draaiend softwarepakket; **Docker Compose** start meerdere containers samen vanuit één bestand. **DDL** is SQL die tabellen aanmaakt of wijzigt.

## Van nul naar een draaiende stack

CoGA bestaat uit vijf containers: Postgres (metadata en reviewtoestand), ClickHouse (de variantopslag), de FastAPI-backend, de importworker (dezelfde backend-image, die de pakketimports uitvoert) en de React-frontend.

### De Docker-opstelling

`docker-compose.yml` beschrijft de vijf diensten. Enkele keuzes zijn belangrijk voor traceerbaarheid en robuustheid:

- **Vastgezette images.** De databank-images zijn niet alleen met een tag maar met een **digest** (`@sha256:…`) vastgelegd. Zo gebruikt elke machine exact hetzelfde image.
- **Gezondheid en volgorde.** De backend start pas als Postgres en ClickHouse gezond zijn; de frontend en de importworker pas als de backend gezond is. De backend krijgt ruim de tijd, omdat hij bij het opstarten het schema toepast en referentiedata laadt. De importworker migreert zelf niets en controleert alleen de schemarevisie.
- **Rustig afsluiten.** ClickHouse krijgt een ruime afsluittermijn: een schrijfactie die midden in het werk wordt afgebroken, kan dataonderdelen beschadigen.
- **Opnieuw starten.** Elke dienst heeft een herstartbeleid, zodat de opstelling na een herstart van de server vanzelf weer draait. Wie de opstelling eerst met `docker compose stop` stopte, start ze daarna zelf met `docker compose up -d`.
- **Build-identiteit.** De backend-image krijgt `APP_VERSION` en `GIT_SHA` mee bij het bouwen. Een lokale build is geen release: zonder `APP_VERSION` meldt de image de versie uit `VERSION` met `dev` erbij (`0.1.0-dev`). `.env.example` waarschuwt: zet die niet in `.env`, anders overschrijft de runtime de ingebakken waarde en vervalst hij de versie die in elk ondertekend rapport wordt bevroren. Buiten ontwikkeling start de backend niet zonder `GIT_SHA` (7 tot 40 hexadecimale tekens), omdat elk ondertekend rapport die commit vermeldt. Van `scripts/` bevat de image alleen wat de backend zelf draait: `clinical_cnv_knowledgebase.py` (de opbouw van de klinische CNV-kennisbank: vanuit Admin, na een assembly-import en bij de start, hieronder) en `import_dgv.py` (een import door de beheerder). De testseeders blijven erbuiten; één ervan maakt een aanmelding met een standaardwachtwoord aan.

**Waar in de code:** `docker-compose.yml`; de waarschuwing in `.env.example`.

### De ontwikkelopstelling

Voor ontwikkeling komt een tweede bestand bovenop de basis:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build -d
```

`docker-compose.dev.yml` zet `APP_ENV=development` en koppelt de broncode in de containers, zodat wijzigingen meteen doorwerken. Het start de backend met automatisch herladen en de frontend met de Vite-ontwikkelserver. `APP_ENV=development` schakelt ook de controle op zwakke geheimen uit, zodat je lokaal met de placeholders van `.env.example` kunt werken. Buiten ontwikkeling weigert de backend dan te starten; de volledige regel staat in [hoofdstuk 2](02-beveiliging-rollen-rechten.md#weigering-te-starten-met-zwakke-geheimen).

**Waar in de code:** `docker-compose.dev.yml`; de controle in `validate_security_defaults` in `backend/app/core/config.py`.

## De databankstructuren aanmaken

### Postgres

Het Postgres-schema staat in vijf SQL-bestanden (`01_access.sql` t/m `05_grants.sql`, hoofdstuk 3). De backend leest ze in naamvolgorde, splitst elk bestand in losse statements en voert alles uit in één transactie. De splitser houdt rekening met *dollar-quotes* (`$$ … $$`), zodat een puntkomma in een triggerfunctie een statement niet halverwege afbreekt. Dat gebeurt alleen op een lege databank, door revisie `0001`, die ook de digest van de baselines noteert in `schema_baselines`. Een databank die deze versie niet gemaakt heeft (tabellen zonder grootboek, een onbekende revisie, andere baselines) weigert de migratiestap. De log meldt de revisie waarop de databank staat (hoofdstuk 3).

**Waar in de code:** `init_postgres_schema` in `backend/app/core/postgres.py`; de migratiestap `apply_postgres_schema` in `backend/app/core/postgres_migrations.py`; de revisies in `backend/db/migrations/versions/`.

### ClickHouse

Het ClickHouse-bestand maakt alleen de databank aan; de databanknaam komt uit de instelling `CLICKHOUSE_DATABASE`. De variant- en track-tabellen per assembly maakt de backend pas aan wanneer ze voor het eerst nodig zijn (hoofdstuk 3).

**Waar in de code:** `init_clickhouse_schema` in `backend/app/core/clickhouse.py`.

### Twee manieren om het schema toe te passen

Wie het schema mag aanmaken, is bewust gescheiden van wie de app draait (de databankrechten uit hoofdstuk 2):

| Instelling | Wie voert de DDL uit | Wanneer |
| --- | --- | --- |
| `POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP=true` (standaard) | De app zelf, bij het opstarten, als eigenaar van de tabellen | De huidige opstelling met één databanklogin |
| `POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP=false` | Een aparte stap (`backend/app/db_migrate.py`) als eigenaar; de app draait daarna als de beperkte rol `coga_app` | Wanneer de runtime geen DDL mag uitvoeren |

Beide paden gebruiken dezelfde functies: er is één bron van waarheid voor het schema. De migratiestap weigert te draaien als `coga_app`, nog voor ze iets wijzigt. Is `POSTGRES_APP_PASSWORD` ingesteld, dan zet de migratiestap ook de login van `coga_app` aan. Het wachtwoord gaat daarbij niet in klare tekst naar de databank: de stap stuurt een SCRAM-SHA-256-afgeleide, zoals `\password` in `psql` doet, en het wachtwoord komt in geen enkele logregel. Op Google Cloud draait deze stap als de Cloud Run-job `coga-db-migrate` (`terraform/migrate.tf`), zodra `db_runtime_role = "coga_app"`.

Een app die zelf niet migreert, leest bij het opstarten alleen het migratiegrootboek en de baseline-digest. Hij start alleen als de databank precies op zijn eigen schemarevisie staat en uit zijn eigen baselines gemaakt is. Heeft ze geen revisie in het grootboek, dan meldt hij dat eerst de migratiestap moet draaien. Staat ze op een revisie die hij niet kent, of komt ze uit andere baselines, dan heeft een andere versie ze gemaakt of gemigreerd (hoofdstuk 3). ClickHouse volgt altijd het opstartpad van de app.

**Waar in de code:** `backend/app/db_migrate.py`; de instellingen in `backend/app/core/config.py`; de procedure in `docs/db-runtime-role-runbook.md`.

## Seeding: beheerder en referentiedata

### De eerste beheerder

`init_postgres_admin_user` maakt de eerste beheerder aan uit `ADMIN_USERNAME`, `ADMIN_PASSWORD` en `ADMIN_EMAIL`, met de rol `admin`. Bestaat die gebruiker al, dan vervangt de functie alleen de opgeslagen hash als die niet meer bij `ADMIN_PASSWORD` past: wie het geheim roteert, roteert zo het wachtwoord (hoofdstuk 5). Zijn rol laat ze staan; alleen met de rol `admin` is hij de noodbeheerder (hoofdstuk 5). Een account met die naam dat aan een Microsoft-account gekoppeld is, blijft ongemoeid. Het wachtwoord wordt nooit in klare tekst bewaard: de backend hasht het met bcrypt, dat hij rechtstreeks aanroept (hoofdstuk 5). De functie werkt ook onder de beperkte rol `coga_app`, die bewust `INSERT`- en `UPDATE`-recht op `users` houdt.

**Waar in de code:** `init_postgres_admin_user` in `backend/app/db_migrate.py`.

### Het referentiegenoom GRCh38

Zonder soort en assembly is er geen coördinatenstelsel voor varianten. Bij het opstarten zorgt de backend dat *Homo sapiens* met assembly **GRCh38** bestaat, met cytobanden en genen. Ontbreekt een van beide, dan haalt hij ze op: cytobanden bij UCSC, genen uit de GENCODE-annotatie (een GTF-bestand, via `REFERENCE_GENCODE_GTF_URL`). De cytobanden leest hij zoals UCSC ze die dag publiceert, en hij legt het bestand vast met naam en SHA-256. Is UCSC niet bereikbaar, dan laadt hij de reservekopie die CoGA meelevert (`data/ref-data/cytobands/`, voor hg38 en hg19), alleen met de vastgezette SHA-256 (`CYTOBAND_BACKUP_FILES`); zo laden ook de genen nog, want die komen in dezelfde import. Lukt GENCODE niet, dan valt hij terug op een UCSC-gentabel en legt hij dat vast. Mislukt de hele download, dan maakt hij alleen de soort en de assembly aan (met versie `hg38`): het platform blijft bruikbaar, en de genen kunnen later worden geïmporteerd. Een volgende start vult die assembly aan, en een import uit UCSC op de pagina *Organisms and assemblies* werkt haar bij. Beide houden dezelfde rij en nemen de versie (de GRC-patch, bv. `p14`) en de releasedatum over die UCSC dan opgeeft. Er komt nooit een tweede GRCh38, ook niet als UCSC naar een latere patch gaat: een assembly is haar naam (hoofdstuk 3). Een strikte controle op de genoomnaam voorkomt dat die in een download-URL kan worden misbruikt (*server-side request forgery*). `REFERENCE_BOOTSTRAP_ENABLED=false` zet dit alles uit.

**T2T-CHM13v2.0** komt er optioneel bij als tweede assembly (`REFERENCE_BOOTSTRAP_T2T=true`; standaard uit). Die annotatie is armer: UCSC's RefSeq-afgeleide GTF levert coördinaten, maar geen biotypes, Ensembl-id's of MANE-labels, en er is geen cytobandtabel. Mislukt die import, dan is dat nooit fataal.

De import noemt de assembly zoals UCSC's beschrijving dat doet: `T2T CHM13v2.0`, met een spatie (`hs1` als die beschrijving geen naam geeft). Haar ClickHouse-tabellen heten `T2T_CHM13v2.0`; NCBI schrijft `T2T-CHM13v2.0`. CoGA herkent T2T-CHM13v2.0 onder elk van die namen, met één regel in de backend en één in de frontend, in hoofd- of kleine letters: `T2T-CHM13`, `T2T CHM13` of `T2T_CHM13`, met of zonder `v2.0`, `CHM13v2.0` en `hs1` (`is_t2t_chm13` in `backend/app/services/sex_chromosomes.py`, naast `grc_build`; `isT2tChm13` in `frontend/src/lib/reference.ts`). Een andere CHM13-release (v1.0, v1.1) of een ander telomeer-tot-telomeergenoom telt niet: hs1 is v2.0. Die regel kiest de UCSC-link (`hs1`) en het IGV-genoom, zet T2T na GRCh38 bij de loci van een gen en de regio's van een panel, en geeft de STRchive-coördinaten waarop een repeatcall wordt geplaatst. T2T valt buiten de gevalideerde scope (alleen GRCh38).

GRCh38 en GRCh37 herkent CoGA ook met één regel, `grc_build` (`grcBuild` in de frontend): GRCh38 of hg38, GRCh37 of hg19, in hoofd- of kleine letters, met of zonder patch-achtervoegsel zoals `.p14`. De UCSC-import noemt een assembly `hg38` als UCSC's beschrijving geen naam geeft. Die regel kiest de links van de genpagina naar UCSC en gnomAD (`hg38` en gnomAD v4 voor GRCh38, `hg19` en gnomAD v2.1 voor GRCh37). De UCSC- en gnomAD-links van de variantenlijst en de hg38-locus van de genpagina lezen de assembly bij haar naam, en anders bij haar versie, telkens als geheel. Een naam die de regels niet kennen, zoals `GRCh38_no_alt`, krijgt geen UCSC-link en geen gnomAD-release, net zoals IGV er geen genoom voor opent.

Waar een project, een familie, een gen of de explorers een assembly noemen, tonen ze haar build (`GRCh38`, `GRCh37`) of, voor een andere assembly, haar naam, nooit haar versie (`assemblyDisplayName` in `lib/reference.ts`). De versie is de release van de referentiedata die CoGA laadde (UCSC's hg38 is `GRCh38.p14`), niet de referentie waarop de data van een familie gealigneerd werd. Een patch voegt scaffolds toe en laat de coördinaten van de chromosomen ongemoeid; de FASTA waarop de pipeline aligneerde (een analysis set, met of zonder ALT-contigs, decoys of gemaskeerde regio's) is die van de familie, en staat in haar annotatiemanifest als haar referentie-assembly (hoofdstuk 6). Een lijst om een assembly uit te kiezen, voegt de versie alleen toe waar twee assemblies hetzelfde zouden heten. De pagina Referentiedata toont de versie, als release van de referentiedata. De `assembly` van een pakketbestand wordt op build met die van het project vergeleken (`same_assembly` in `services/sex_chromosomes.py`).

De loci van een gen, de regio's van een panel en de groottes in de panellijst staan in één volgorde: GRCh38, T2T-CHM13, GRCh37, en dan de andere assemblies op naam (`assembly_display_rank`; `compareAssemblyNames` in de frontend). De genpagina opent op de eerste die het gen heeft.

**Waar in de code:** `backend/app/services/reference_source_service.py` (`ensure_human_grch38_reference_on_startup`, `ensure_human_t2t_reference_on_startup`); de naamregels en de volgorde in `backend/app/services/sex_chromosomes.py` (`grc_build`, `is_t2t_chm13`, `assembly_display_rank`) en `frontend/src/lib/reference.ts`.

### Ingebouwde tracks en de repeatcatalogus

- **Segmentale duplicaties** worden geladen uit een bestand (`REFERENCE_SEGMENTAL_DUPLICATIONS_PATH`), alleen als die dataset voor de assembly nog leeg is. Het bestand moet byte voor byte het meegeleverde ClinGen-bestand zijn (release V2.1 voor GRCh38; `SEGMENTAL_DUPLICATIONS_PINNED_SHA256`). Een ander bestand laadt de start niet: ze logt één fout met het bestand, beide SHA-256-waarden en de oplossing, en gaat verder zonder die track. Het bestand bevat GRCh38-coördinaten, dus de start laadt het alleen in de assembly die `REFERENCE_BOOTSTRAP_ASSEMBLY_NAME` noemt (standaard GRCh38), als `grc_build` haar als GRCh38 leest (hierboven; dezelfde regel kiest de pseudo-autosomale regio's van GRCh38 en GRCh37). Noemt de instelling een andere assembly, zoals T2T-CHM13 of GRCh37, dan laadt de start niets en logt ze één waarschuwing met die assembly en de oplossing: een beheerder laadt het eigen bestand van die assembly op via de pagina Referentiedata (hoofdstuk 15).
- **Klinische CNV's, DGV en ClinVar.** Heeft de assembly `GRCh37` of `GRCh38` nog geen klinische CNV's, geen DGV-varianten of geen ClinVar-release, dan zet de start de opbouw van de kennisbank, de load van de vastgezette DGV-release (2025-12-01) en de load van de nieuwste wekelijkse ClinVar-release in de wachtrij, zonder account (`queue_startup_reference_loads`; `REFERENCE_BOOTSTRAP_CLINICAL_CNVS`, `REFERENCE_BOOTSTRAP_DGV`, `REFERENCE_BOOTSTRAP_CLINVAR`). Dat gebeurt pas als ClickHouse klaar is, want de ClinVar-release staat in ClickHouse. Tot die release geladen is, heeft geen small variant van de assembly ClinVar: CoGA leest ClinVar alleen uit zijn eigen release (hoofdstuk 8). Een assembly-import uit UCSC doet hetzelfde, als de beheerder die importeert. Die jobs lopen op de achtergrond en houden de start nooit tegen. Zonder het bouwscript (`CLINICAL_CNV_KB_SCRIPT_PATH`) start de opbouw van de kennisbank niet. Een assembly die ze al heeft, krijgt niets nieuws: een herbouw of een andere release start een beheerder op de pagina Referentiedata (hoofdstuk 15). Met `CLINVAR_WEEKLY_LOAD` (standaard aan) kijkt CoGA daarnaast elke dag zelf of er een nieuwere ClinVar-release is (hoofdstuk 15). Met `GENE_PENETRANCE_WEEKLY_LOAD` (standaard aan) laadt CoGA tien minuten na de start, en daarna elke week, de lijst van genen met onvolledige penetrantie uit HPO en PanelApp (hoofdstuk 15).
- **De repeatcatalogus** combineert een ingebouwde lijst loci met de STRchive-loci (`data/ref-data/STRchive-loci.json`). De ingebouwde loci dragen de drempels van hun STRchive-rij, zodat de status van een call niet afhangt van welke rij zijn TRID vindt. Elke start schrijft beide opnieuw weg (bijgewerkt per `locus_id`), dus een gewijzigde drempel geldt vanaf de volgende start. Al geïmporteerde calls behouden op de genoomtracks hun opgeslagen status; de repeatpagina beoordeelt ze meteen opnieuw (hoofdstuk 8). De telcorrectie per locus van QA (`repeat_locus_count_units`, hoofdstuk 8) schrijft de seed nooit: een start behoudt ze.
- **De STRchive-release is vastgezet** (beslissing van de eigenaar, 2026-10-14). De bron is de meegeleverde release: het bestand in de repository, met SHA-256 `16301ecb0023…` (82 loci). Het is STRchive-release v2.28.0 (8 oktober 2026), byte voor byte gelijk aan het `STRchive-loci-v2.28.0.json` dat STRchive bij die release publiceerde: de SHA-256 is de digest die de release voor dat bestand vermeldt (`STRCHIVE_PINNED_RELEASE`). De drempels van STRchive zijn de cut-offs van CoGA, zoals de release ze geeft, zonder eigen validatie per locus (beslissing van de eigenaar, 2026-11-16). Het bestand noemt zelf geen release, dus de SHA-256 is zijn identiteit. `STRCHIVE_PINNED_LOCI_SHA256` legt die volledig vast; geen instelling kan ze vervangen. De start leest het bestand van `TRGT_STRCHIVE_LOCI_PATH` (op Cloud Run de referentiedata-bucket), of de kopie in de repository als dat bestand er niet is. Is het gelezen bestand niet byte voor byte de meegeleverde release, of is er geen bestand, dan start de backend niet. Hij schrijft dan niets en logt één fout met het bestand, beide SHA-256-waarden en de oplossing (`data/ref-data/STRchive-loci.json` ongewijzigd kopiëren). Een identieke kopie wordt aanvaard, waar ze ook staat. Elke start verwijdert ook de STRchive-rijen van `repeat_loci` die de release niet kent, zoals de loci van een andere release die een eerdere start schreef. Naar een andere release gaan is een gereviewde wijziging: het bestand, de pin en de drempels van de ingebouwde loci veranderen samen (`docs/data-import.md`, sectie *The STRchive release*).

**Waar in de code:** `seed_builtin_reference_tracks` in `backend/app/services/reference_metadata_service.py`, met `grc_build` in `backend/app/services/sex_chromosomes.py` (welke assembly GRCh38 is); `seed_builtin_repeat_catalog` en `read_shipped_strchive_release` in `backend/app/services/repeat_expansion_pg.py`; de pin (`STRCHIVE_PINNED_LOCI_SHA256`) in `backend/app/core/config.py`.

### De HPO-ontologie

Staan er nog geen HPO-termen in de databank, dan importeert de backend de **nieuwste HPO-release** (beslissing van de eigenaar, 2026-11-05). Hij leest bij HPO welke release het laatst verscheen (de laatste GitHub-release van HPO) en downloadt die van haar eigen PURL, een URL die niet meeschuift met nieuwe releases (`https://purl.obolibrary.org/obo/hp/releases/<date>/hp.obo`). Elke aanvraag, ook elke doorverwijzing, gaat over HTTPS. Het bestand moet een OBO-bestand zijn dat die release vermeldt, anders weigert hij het. Hij bewaart de release en de SHA-256 van het bestand bij elke term. Op een databank die al termen heeft, verandert een start niets: een nieuwere release past een beheerder toe (hoofdstuk 12).

Het bestand in de repository (`data/ref-data/hpo/hp.obo`, release 2026-02-16) is de **reserve**. De backend gebruikt het als HPO niet bereikbaar is (ook als GitHub de limiet van 60 aanvragen per uur bereikt), als hij het gedownloade bestand weigert, of als de download uit staat (`HPO_DOWNLOAD_LATEST_ON_STARTUP=false`, voor een installatie zonder internet). Hij logt dan één waarschuwing met wat er misliep en de reserverelease. De reserve importeert hij alleen als de SHA-256 die van het vastgezette bestand is:

- **Een bestand dat al klaarstaat** (`HPO_ONTOLOGY_PATH`, op Cloud Run de bucket) met een andere SHA-256 weigert hij met één fout in de log (het bestand, beide SHA-256-waarden en de oplossing). Hij importeert dan niets en downloadt ook niets in de plaats. De start gaat door; de HPO-terminologie blijft leeg tot een release geladen is.
- **Alleen als er geen bestand is** en de download aan staat, downloadt hij de reserverelease van haar eigen PURL. Een ander bestand, bv. een latere release, weigert hij voordat er iets wordt weggeschreven: hij logt een fout en importeert niets.

Twee installaties die op een ander moment starten, kunnen dus met een andere HPO-release beginnen; de beheerpagina toont welke geladen is. De release en SHA-256 van de reserve liggen vast in de code; geen instelling verandert ze. Een andere reserve komt er alleen via een nagekeken codewijziging. De release en de datum van de ontologie worden mee opgeslagen, zodat later te zien is welke versie een analyse gebruikte (hoofdstuk 12).

**Waar in de code:** `ensure_hpo_ontology_on_startup` in `backend/app/services/hpo_service.py`, met `fetch_latest_hpo_release` en `download_hpo_release` in `backend/app/services/hpo_release_download.py`; de release en SHA-256 van de reserve (`HPO_PINNED_RELEASE`, `HPO_PINNED_ONTOLOGY_SHA256`) in `backend/app/core/config.py`.

### De gen-referentie (dbNSFP)

De verrijkte geninformatie (aliassen, id's, constraint, ziekteassociaties) laadt een achtergrondjob, niet de start. Bij het opstarten zet de backend een eerste job in de wachtrij als dat aanstaat (`GENE_REFERENCE_BOOTSTRAP_ON_STARTUP`), er GRCh38-genen zijn en de cache `gene_info` nog leeg is, **ook zonder het lokale dbNSFP-genbestand** (beslissing van de eigenaar, 2026-11-05). Dat bestand zit niet in de repository. De andere bronnen (HGNC, ClinGen, GenCC, ClinVar) zijn telkens de actuele export. Zonder dbNSFP kost elk gen één aanvraag bij NCBI, dus de job duurt uren, en de velden van dbNSFP (constraint, orthologen) blijven leeg. Staat het bestand er later wel, terwijl geen enkel gen in de cache ermee gesynchroniseerd werd, dan zet de volgende start opnieuw een job in de wachtrij die het toevoegt. Daarna is een nieuwe synchronisatie de taak van een beheerder. Een aparte worker voert de job uit; hoofdstuk 13 beschrijft hoe.

**Waar in de code:** `backend/app/services/gene_info_jobs_pg.py`.

## De opstartvolgorde

FastAPI kent een *lifespan*: een functie die één keer draait bij het opstarten en één keer bij het afsluiten. In `backend/app/main.py` doet die, in deze volgorde:

1. Wachten tot Postgres bereikbaar is.
2. **Alleen als** `POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP` aanstaat: het Postgres-schema migreren (een lege databank uit de baselines, een databank die deze versie niet maakte geweigerd, dan de revisies die het grootboek mist) en de eerste beheerder aanmaken. Staat ze uit (de beperkte rol `coga_app`), dan controleert de backend alleen dat het grootboek precies zijn eigen schemarevisie noemt en de digest zijn eigen baselines. Anders start hij niet; de melding staat ook in de log.
3. De achtergrondschrijvers voor de auditlog en de UI-events starten, zodat alles daarna al gelogd wordt.
4. In één Postgres-sessie: de repeatcatalogus seeden, GRCh38 verzekeren, optioneel T2T-CHM13 importeren, de HPO-ontologie laden, de nieuwste Monarch-release laden als er nog geen Monarch-data is (hoofdstuk 12), de ingebouwde tracks seeden en zo nodig de eerste gen-referentiejob in de wachtrij zetten.
5. Wachten tot ClickHouse bereikbaar is en het ClickHouse-schema toepassen: de databank aanmaken als die ontbreekt. De tabellen per assembly volgen wanneer ze voor het eerst nodig zijn (hoofdstuk 3).
6. De back-uptabellen verwijderen van `overwrite`-imports die geen lopende import meer bezit, achtergelaten door een import waarvan het proces stopte (hoofdstuk 6). Een fout hierbij houdt de start niet tegen. Daarna de herbouw van de klinische CNV-kennisbank, de DGV-load en de ClinVar-load in de wachtrij zetten voor een GRCh37- of GRCh38-assembly die ze mist (hierboven).
7. De integriteitsbewaking van ClickHouse starten. Die controleert de varianttabellen kort na het opstarten en daarna op een vast interval, en logt een fout bij beschadiging (hoofdstuk 11).
8. De worker voor de gen-referentie en de workers voor de pakketimport starten (aantal via `FAMILY_IMPORT_WORKER_COUNT`). Met `0` start de backend geen importworkers en laat hij de jobs aan importworkerprocessen over, zoals onder Docker Compose (hieronder). Alleen met importworkers start hij ook de worker van de verkennende ancestry-PCA, de variant-carrier-worker (die de dragerssamenvatting van de Variant Explorer bijhoudt, hoofdstuk 3) en, als `FAMILY_IMPORT_WATCH_ROOTS` een map noemt, de bewaker van de importmappen (hoofdstuk 6).

Bij het afsluiten stopt de backend al deze workers netjes en sluit hij de databankverbindingen.

**Waar in de code:** de functie `lifespan` in `backend/app/main.py`; in het Engels beschreven in `docs/application-scheme.md`, sectie *Startup and background work*.

### De importworker in een eigen proces

Een Python-proces gebruikt één processorkern voor al zijn werk, hoeveel workers het ook draait. Draaiden alle importworkers in de backend, dan deelden alle imports van een grote reeks families die ene kern, met de event loop die de verzoeken van de gebruikers beantwoordt. Daarom kan `python -m app.import_worker` de importworkers in een eigen proces draaien, zonder API: het beantwoordt geen verzoeken en luistert op geen poort. Docker Compose draait het als de dienst `import-worker`, uit dezelfde image en met dezelfde instellingen en dezelfde map `/data` als de backend. De backend zelf krijgt daar geen importworker (`FAMILY_IMPORT_WORKER_COUNT=0`). Elke replica is één proces, dat `FAMILY_IMPORT_WORKER_COUNT` jobs tegelijk draait (standaard 1). `IMPORT_WORKER_REPLICAS` (standaard 1) bepaalt hoeveel replica's er draaien, en zo hoeveel families tegelijk worden geïmporteerd, elk op een eigen kern. Op Google Cloud draaien de imports in de backend: `terraform/` heeft geen aparte workerdienst.

Bij het opstarten controleert het proces wat de backend controleert voor zijn workers starten, en niets anders:

- het wacht op Postgres en start niet als de databank een andere schemarevisie heeft (het migreert nooit);
- het wacht op ClickHouse en maakt de databank aan als die ontbreekt;
- het verwijdert de back-uptabellen van `overwrite`-imports waarvan geen lopende import eigenaar is;
- dan start het zijn workers: de importworkers, die van de verkennende ancestry-PCA, de variant-carrier-worker en, als `FAMILY_IMPORT_WATCH_ROOTS` een map noemt, de bewaker van de importmappen (er kijkt er maar één tegelijk, in welk proces ook).

Op SIGTERM (`docker compose stop`) of SIGINT stopt het zijn workers zoals de backend dat bij het afsluiten doet, sluit het de databankverbindingen en eindigt het met code 0. Een import die liep, stopt waar hij is; de volgende worker neemt de job over zodra zijn heartbeat tien minuten oud is (hoofdstuk 6). Een start die mislukt, of een worker die vanzelf stopt, eindigt met code 1, en Compose start het proces opnieuw.

Wat de workers van alle processen delen, loopt via Postgres en geldt dus over processen en hosts heen: het opnemen van een job (`FOR UPDATE SKIP LOCKED`), zijn heartbeat (die de klok van de databank zet en beoordeelt), het beëindigen van een job met een verouderde heartbeat, en de schrijfsloten op de varianten van een familie (advisory locks op de eigen verbinding van de import). Een worker logt elke job die hij opneemt, met zijn worker-id, dat met het proces-id begint: het record van een job noemt zijn worker alleen zolang de job loopt. In de ontwikkelopstelling herlaadt de importworker niet bij een codewijziging, zodat een bewerking geen lopende import stopt. `docker compose restart import-worker` neemt een wijziging over.

**Waar in de code:** `backend/app/import_worker.py`; de dienst `import-worker` in `docker-compose.yml` en `docker-compose.dev.yml`; in het Engels beschreven in `docs/application-scheme.md`, sectie *Import-worker processes*.

## Google Cloud met Terraform

De map `terraform/` bouwt één CoGA-omgeving op in een Google Cloud-project. Op hoofdlijnen:

- **Netwerk en opslag.** Een privé-netwerk zonder publieke IP-adressen voor de databanken. Cloud SQL (Postgres) en een ClickHouse-VM met versleutelde schijven en dagelijkse snapshots. Opslagbuckets voor de importpakketten en de referentiedata, beide alleen-lezen voor de app en als map in de backend gemount: de map `imports/` van de PHI-bucket op `/data/imports` (`FAMILY_IMPORT_ROOTS` en `FAMILY_IMPORT_WATCH_ROOTS`, een map per project), de referentiedata op `/data/ref-data`. Geen browser leest een bucket: de backend serveert de reads, de signaaltracks en het QC-rapport zelf. Alles is versleuteld met een door de klant beheerde sleutel (CMEK). Een optionele blokkade van uitgaand verkeer voor de ClickHouse-VM (`clickhouse_restrict_egress`, standaard uit) staat in `terraform/egress.tf`. De ClickHouse-VM krijgt dezelfde geheugengrenzen per query als de Docker-opstelling, uit hetzelfde bestand (`clickhouse/users.d/memory-guards.xml`): hoogstens 4 GB per query, en GROUP BY en ORDER BY schrijven vanaf 2 GB naar schijf.
- **Toepassing.** Backend en frontend draaien op Cloud Run en zijn alleen bereikbaar via de externe load balancer. De imports draaien in een aparte Cloud Run worker pool van het backend-image (`terraform/import-worker.tf`), met een eigen serviceaccount en zonder poort; de API zelf draait er geen. Die handelt TLS af en stuurt `/api` naar de backend. Cloud Armor (standaard aan) voegt DDoS-bescherming, rate limiting per IP, een optionele lijst van toegelaten IP-bereiken en een webfirewall (OWASP CRS) toe. Die webfirewall logt standaard alleen en blokkeert pas met `cloud_armor_waf_enforce = true`. De job `coga-db-migrate` (`terraform/migrate.tf`) past het schema toe wanneer de app als `coga_app` draait. Vóór elke schemamigratie die een nieuwe backend-image meebrengt (die job, of in eigenaarsmodus de eerste start van de nieuwe revisie), neemt `terraform apply` met gcloud een on-demand back-up van de Cloud SQL-databank en wacht tot die klaar is. Dat is het herstelpunt als de migratie terug moet. Mislukt de back-up, dan stopt de uitrol vóór de migratie en blijft de draaiende versie werken. Het deploy-account heeft daarvoor een eigen rol uit de centrale infra-repo nodig (`cogaPreMigrationBackup`).
- **Wat Terraform niet doet.** De CMEK-sleutel, de serviceaccounts en het inschakelen van de Google-API's maakt deze configuratie niet zelf aan; ze verwijst er alleen naar. Bij CMGG levert de centrale infra-repo ze (sjabloon: `terraform/main-repo-reference/coga-prerequisites.tf.example`). Zo kan de CoGA-uitrol zichzelf geen extra rechten geven. Voor een losstaand project beschrijft `docs/deployment-gcp.md` die stappen (§5.2 en §5.4).
- **Geheimen.** Terraform maakt alleen de *containers* in Secret Manager aan (`coga-secret-key`, `coga-integrity-anchor-key`, `coga-admin-password`, `coga-postgres-password`, `coga-clickhouse-password`, `coga-postgres-app-password`, en voor de monitoring `coga-metrics-token`). De waarden voeg je apart toe (`docs/deployment-gcp.md` §5.5), zodat ze nooit in Terraform-variabelen staan. Geen ervan belandt in de Terraform-state of het plan. Terraform leest `coga-postgres-password` wel bij elke plan en apply, om het wachtwoord van de eigenaar in Cloud SQL in te stellen. Het geeft het door via een write-only argument: de state bewaart alleen het versienummer van het geheim, zodat een nieuwe versie het wachtwoord bij de volgende apply verandert. Houd de state-bucket toch privé: hij beschrijft de hele omgeving. De waarden moeten de regel uit hoofdstuk 2 halen: `SECRET_KEY` telt minstens 32 tekens, en de ankersleutel is de base64 van precies 32 willekeurige bytes (`openssl rand -base64 32 | tr -d '\n'`) en verschilt van `SECRET_KEY`.
- **TLS van ClickHouse.** Die maakt Terraform zelf aan: een eigen certificaatautoriteit en het servercertificaat, in `coga-clickhouse-tls-key` en `coga-clickhouse-tls-cert`. De privésleutels maakt elke run opnieuw, en geen van beide komt in de Terraform-state of het plan. De serversleutel gaat naar `coga-clickhouse-tls-key`; de sleutel van de certificaatautoriteit wordt nergens bewaard. Omdat de sleutel van de certificaatautoriteit na die run weg is, geeft Terraform de certificaatautoriteit en het servercertificaat altijd samen opnieuw uit; de ClickHouse-VM moet daarna herstarten (`docs/deployment-gcp.md` §12.4). Een nieuwe versie van die twee geheimen maakt Terraform aan vóór hij de oude vernietigt, zodat een VM die tijdens de apply opstart altijd een sleutel en een certificaat vindt. Dat vraagt Terraform 1.11 of later en de google-provider 8.x.
- **Monitoring en alarmen.** `terraform/monitoring.tf` zet naast de backend een collector die elke minuut `/metrics` leest, met een token uit `coga-metrics-token`, en de cijfers naar Google Cloud Managed Service for Prometheus stuurt. Alarmregels melden per e-mail aan `alert_notification_emails` onder meer een beschadigde variantendatabank, verloren auditregels, een vastgelopen import en een onbereikbare app. Een uptime-check haalt elke minuut `/api/health` op via de load balancer. Het deploy-account heeft daarvoor de Monitoring-rollen uit `terraform/main-repo-reference/rollout-checklist.md` nodig. Wat elke metric en elk alarm betekent, staat in `docs/monitoring.md`.
- **De weg van een verzoek.** Een gebruiker opent `https://coga.cmgg.be` → de load balancer (TLS en Cloud Armor) → Cloud Run → de backend. Die bereikt Cloud SQL via de Cloud SQL-connector (versleuteld, over het privé-netwerk) en ClickHouse over HTTPS met een eigen certificaatautoriteit. De eerste login gebruikt het e-mailadres van de eerste beheerder (`ADMIN_EMAIL`, door Terraform gezet op `admin@<app_domain>`; aanmelden gaat altijd met een e-mailadres) en het wachtwoord uit `coga-admin-password`. Met Microsoft-aanmelding kan dat alleen op `/login/emergency`, zolang `AZURE_ADMIN_OVERRIDE` aan staat (hoofdstuk 5).

Enkele IVDR-verplichtingen blijven procesmatig en vallen buiten de code, zoals change control en een bijgewerkte DPIA nu Google de gegevens host. Of Google verwerker of subverwerker is, beslist de eigenaar (`docs/deployment-gcp.md` §13).

**Waar in de code:** de `.tf`-bestanden in `terraform/`; de beknopte referentie in `terraform/README.md` en de volledige gids in `docs/deployment-gcp.md`.

## Veiligheid en traceerbaarheid bij de uitrol

- **Geheimen.** Buiten ontwikkeling start de backend niet met placeholder- of zwakke geheimen (hoofdstuk 2). Op Google Cloud komen ze uit Secret Manager en worden ze pas bij het starten in de container gezet, niet in images. De Terraform-state bevat er alleen een verwijzing naar (hierboven).
- **Versleuteling onderweg.** Postgres via de Cloud SQL-connector; ClickHouse over HTTPS, met een certificaat dat de backend controleert (`CLICKHOUSE_SECURE`, `CLICKHOUSE_VERIFY`, `CLICKHOUSE_CA_CERT`). In rust versleutelt CMEK Cloud SQL, de schijven en de buckets.
- **Beperkte databankrol.** `coga_app` heeft geen DDL-rechten en geen `UPDATE`/`DELETE` op de append-only tabellen. Standaard draait de app nog als eigenaar, tot de omschakeling uit hoofdstuk 2.
- **Reproduceerbaarheid.** De basis-, databank- en collector-images zijn op digest vastgezet. De eigen images van CoGA krijgen een tag met de release of de commit, en worden uitgerold op de digest die hun build pushte: de draaiende revisie is precies de gebouwde image. Een release wordt alleen gebouwd van een commit op `main`, en haar SBOM's worden met hun SHA-256 aan de release gehecht. `APP_VERSION` en `GIT_SHA` worden bij het bouwen ingebakken en in elk ondertekend rapport bevroren. Het dbNSFP-bestand, de ACMG SF-lijst en de GENCODE-uitgave zijn vastgezette referentieversies. Van HPO ligt alleen de reserverelease vast: een nieuwe installatie laadt de nieuwste release en slaat op welke dat is (zie *De HPO-ontologie*). Elk gecachet genrecord noteert per bron welke uitgave het leverde (hoofdstuk 13).
- **Audit vanaf de start.** De auditschrijver start vóór het seeden, en de ClickHouse-bewaking draait vanaf het opstarten.

## Belangrijkste bestanden

| Bestand | Rol |
| --- | --- |
| `backend/app/main.py` | De opstartvolgorde (`lifespan`) |
| `backend/app/import_worker.py` | De importworkers en hun achtergrondworkers in een eigen proces |
| `backend/app/db_migrate.py` | Schema-migratie als eigenaar, eerste beheerder, login van `coga_app` |
| `backend/app/core/config.py` | Alle instellingen en de controle op zwakke geheimen |
| `backend/app/core/postgres.py` · `backend/app/core/clickhouse.py` | Het schema toepassen; verbindingen (ook de Cloud SQL-connector en TLS naar ClickHouse) |
| `backend/app/core/postgres_migrations.py` · `backend/db/migrations/` | De Postgres-migratiestap en de Alembic-revisies |
| `backend/app/services/reference_source_service.py` | GRCh38 (en optioneel T2T): soort, assembly, cytobanden, genen |
| `backend/app/services/reference_metadata_service.py` | Ingebouwde tracks bij de start (segmentale duplicaties) |
| `backend/app/services/reference_auto_load.py` | De opbouw van de klinische CNV's, de DGV-load en de ClinVar-load die de start en een assembly-import in de wachtrij zetten |
| `backend/app/services/hpo_service.py` · `gene_info_jobs_pg.py` | HPO-ontologie; de gen-referentiejob |
| `docker-compose.yml` · `docker-compose.dev.yml` · `.env.example` | De Docker-opstelling en alle instellingen met hun standaardwaarde |
| `terraform/` · `docs/deployment-gcp.md` | Google Cloud-infrastructuur en de uitrolgids |
