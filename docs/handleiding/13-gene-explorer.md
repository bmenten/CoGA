# 13. Gene Explorer & versiecontrole

Dit hoofdstuk beschrijft het genprofiel: van een gensymbool (bv. `BRCA1`) naar een pagina met transcripten, constraint-metrieken (maten voor hoe gevoelig een gen is voor mutaties), ziekte- en fenotypeassociaties en externe links. Verder: de bronnen, waarom CoGA ze in Postgres bewaart in plaats van ze telkens live op te vragen, de verversing als achtergrondjob, en hoe elke import van referentiedata met bron, tijdstip en uitvoerder wordt vastgelegd. Engelse referentie voor de synchronisatie van genen: `docs/data-import.md`.

Een **cache** is een lokale kopie die je niet telkens opnieuw hoeft op te halen; een **worker** is een achtergrondproces dat langlopend werk doet, los van het webverzoek.

## De Gene Explorer

De Gene Explorer is de pagina `/genes` (`frontend/src/pages/genes/GeneInfoPage.tsx`). De gebruiker typt een symbool, kiest een suggestie en ziet één samengevoegd profiel. De pagina gebruikt twee endpoints, beide achter een login:

| Endpoint | Levert |
| --- | --- |
| `GET /api/genes/search?q=` | Suggesties: genen met een naam die met de invoer begint (minstens twee tekens): een symbool, een vroegere naam of een alias |
| `GET /api/genes/profile?symbol=…` | Het volledige genprofiel |

Het profiel toont onder meer:

- de plaats van het gen op GRCh38 en, waar beschikbaar, op T2T-CHM13 en GRCh37;
- de transcripten met hun badges (MANE, Canonical, CCDS, …);
- constraint-metrieken (gnomAD pLI en LOEUF, pHaplo/pTriplo, missense-Z);
- ziekte- en fenotypeassociaties (OMIM, GenCC, ClinGen, Orphanet, ClinVar, en Monarch met de fenotypes die de familie deelt);
- of het gen op de ACMG-lijst van nevenbevindingen staat (hieronder);
- de panels waarin het gen zit;
- externe links (Ensembl, NCBI, OMIM, ClinGen, gnomAD, …);
- per bron een status met het tijdstip van de laatste verversing. Zo is de herkomst op de pagina zelf zichtbaar.

**ACMG-nevenbevindingen.** De rij *ACMG secondary finding* zegt of het gen op de ACMG SF-lijst staat: de genen die de ACMG aanbeveelt te melden als nevenbevinding (*secondary finding*) bij exoom- en genoomsequencing. CoGA levert die lijst mee (ACMG SF v3.3, hieronder).

- Staat het gen erop, dan toont de rij de versie (met een link naar de publicatie), het fenotype, de categorie, de overerving, de te melden varianten en de voetnoten van de lijst voor het gen (bv. bij *TTN*: alleen truncerende varianten).
- Anders staat er *Not on ACMG SF v3.3*.
- *Not checked* betekent dat de lijst voor dit gen niet gelezen is: de geninformatie heeft geen status van de lijst, of de lijst kon niet gelezen worden.

**ClinGen-dosage.** Onder *ClinGen dosage assertions* staan twee soorten items. *ClinGen dosage curation* komt uit ClinGens eigen dosagebestand: de haploinsufficiëntie en de triplosensitiviteit in woorden, de datum van de curatie en een link naar ClinGens rapport. Het item met een *HI score* is dezelfde haploinsufficiëntiescore zoals dbNSFP ze meegeeft.

Het profiel combineert twee Postgres-tabellen: **`genes`** (referentiegenen per assembly, met chromosoom, positie, exonen en transcript) en **`gene_info`** (de bewaarde verrijking: naam, samenvatting, aliassen, id's, constraint, ziekteassociaties). Staat een gen zowel op een gewoon chromosoom als op een alternatieve sequentie, dan wint het gewone chromosoom. Heeft de gekozen assembly nog geen verrijking, dan neemt het profiel de meest recente verrijking van hetzelfde symbool op een andere menselijke assembly.

**Toegang.** Wordt een familie of project meegegeven (voor de fenotype-matching), dan controleert de backend eerst de toegang. Een familie of project buiten de projecten van de gebruiker krijgt hetzelfde antwoord als een id dat niet bestaat (`404 Family not found` of `404 Project not found`). Zo lekt het profiel geen familiecontext, en ook niet welke families of projecten er bestaan.

**Waar in de code:** `backend/app/routers/genes.py` en `build_gene_profile` in `backend/app/services/gene_metadata_service.py`.

**Ziekten op de variantkaarten.** De kaarten van de kleine varianten, van de monogene NIPT en van de structurele varianten halen de ziektekoppelingen van alle genen op de pagina in één verzoek op: `GET /api/genes/disease-links?symbol=…&symbol=…` (hoogstens 200 genen, achter een login). Per gen komen de koppelingen van Monarch (oorzakelijk eerst, dan op naam, zoals in het profiel) en de OMIM-ziekten uit `gene_info` van de eerste menselijke assembly die het gen heeft (GRCh38 eerst). Onder de kop van de kaart staan tot drie ziekten: de oorzakelijke koppelingen van Monarch, anders de OMIM-ziekten, anders de associaties van Monarch, gemarkeerd als *niet oorzakelijk*. Elke naam linkt naar de ziekte in Monarch, of in OMIM voor een OMIM-ziekte (die heeft geen MONDO-id). *More annotations & detail* toont alle koppelingen, uit hetzelfde antwoord. Mislukt het opvragen, dan zegt de kaart dat, zodat een gen niet zonder ziekte lijkt. Een structurele variant over twee genen draagt de ziekten en de regel eronder van het eerste van de genen die hij overlapt, in hun rangschikking (`gene_location`, hoofdstuk 8); een over drie of meer genen draagt die van geen gen, en de pagina vraagt alleen die eerste genen op. Een regel eronder zegt welke genen ClinGen met 3 scoort en hoeveel een ziekte hebben, en opent de gerangschikte lijst van alle genen.

**Overerving, dosisgevoeligheid en ACMG SF op de kaart.** Hetzelfde antwoord geeft per gen, uit dezelfde `gene_info`, nog drie dingen. De kaart toont ze in een regel onder de ziekten.

- **Overervingswijzen** (`inheritance`). Een wijze telt als een curatie van GenCC (`gencc_assertions`, `moi_title`) of van ClinGen gene–disease validity (`clingen_validity_assertions`, `moi`) haar noemt met de klasse Definitive, Strong, Moderate of Supportive. Limited, Disputed, Refuted, *No known disease relationship*, *Animal model only* of geen klasse tellen niet, net als een onbekende of andere wijze. De wijzen zijn AD, AR, SD, XLD, XLR, XL, MT en YL, elk met de curaties die haar noemen (bv. *GenCC Definitive*), de sterkste eerst. Dominant en recessief hebben elk een eigen kleur. Heeft het gen een ziekte maar geen getelde curatie, dan staat er *None curated in GenCC or ClinGen*. Een dominante ziekte met de klasse Limited staat apart in het antwoord (`limited_dominant`), voor het label *One of two alleles* (hoofdstuk 8).
- **De dosiscuratie van ClinGen** (`dosage`): uit het eigen bestand van ClinGen (beide scores, de pagina van de curatie), anders uit de kopie van de HI-score in dbNSFP. De scores zijn die van ClinGen: 3 voldoende, 2 opkomend, 1 weinig, 0 geen bewijs, 30 autosomaal recessief fenotype, 40 dosisgevoeligheid onwaarschijnlijk. De kaart toont ze alleen als er een curatie is.
- **De ACMG SF-lijst** (`acmg_secondary_finding`). Staat het gen erop, dan toont de regel een chip als *ACMG SF v3.3*, met fenotype, categorie, overerving en te rapporteren varianten van de lijst bij hover. De status volgt `source_status.acmg_sf`: `listed`, `not_listed` (de lijst is gelezen en noemt het gen niet), `unread` (de lijst kon niet gelezen worden) of `not_consulted`. Bij `unread` zegt de kaart *The ACMG SF list could not be read*, zodat een ontbrekende chip niet leest als "niet op de lijst"; bij de andere twee toont ze niets.

**Waar in de code:** `list_gene_disease_links`, `_inheritance_entries`, `_dosage_entry` en `_acmg_secondary_finding_entry` in `backend/app/services/gene_metadata_service.py`; `frontend/src/pages/families/geneDiseaseLinks.ts` en `VariantGeneDiseases.tsx`.

## Namen van genen

HGNC, het register van de gennamen, hernoemt genen. Artikels, aanvragen, panels en oudere annotaties houden de vroegere naam. Daarom bewaart CoGA de namen van elk gen in de tabel `gene_names`: het huidige symbool, de vroegere symbolen en de aliassen, zoals HGNC ze publiceert. Elke getypte naam leest CoGA met één regel, in welke schrijfwijze ook:

1. Een huidig symbool is altijd zijn eigen gen. `AGT` is AGT, ook al is het ook een alias van AGXT.
2. Een vroegere naam of een alias van precies één gen is dat gen. `GBA` is GBA1.
3. Een naam van meerdere genen is elk van die genen. `MLL2` is KMT2D en KMT2B.
4. Elke andere naam is van geen enkel gen. De pagina zegt dat boven de lijst, en zoekt alleen precies die naam.

| Waar de naam staat | Wat CoGA doet |
| --- | --- |
| Een genfilter (kleine varianten, SV's, Variant Explorer, monogene NIPT) | Zoekt de getypte naam, het huidige symbool, het Ensembl-gen-ID en de vroegere symbolen die geen ander gen heeft. Zo vindt het een variant onder elke naam in haar annotatie. Boven de resultaten staat wat gelezen werd, en ook in de CSV |
| Een uit te sluiten gen | Hetzelfde, maar een naam van meerdere genen sluit niets uit, en de pagina zegt dat |
| De genpagina en het zoekveld van de chromosoomweergave | Openen het gen, of tonen de genen van de naam om uit te kiezen |
| Een genpanel | Bewaart het huidige symbool (hoofdstuk 15). Het panelfilter, de gendekking en de nieuwe pathogene varianten bij getekende analyses lezen elk gen van het panel onder al zijn eigen symbolen |
| Een regio van interesse | Neemt alleen het huidige symbool, een ID van het gen of van een transcript, of coördinaten. Een andere naam wordt geweigerd, met het symbool dat ingevuld moet worden |

De namen komen mee met een volledige verversing van de genen (hieronder), in één transactie. Mislukt de download, dan blijven de vorige namen staan. Zijn er nog geen namen geladen, dan zoekt CoGA alleen de getypte naam, en zegt de pagina dat vroegere namen niet nagekeken konden worden. Dat is iets anders dan "geen gen heeft deze naam". Welke uitgave van HGNC gebruikt werd, met de SHA-256 van het bestand, staat op de pagina *Gene reference sync* en in het annotatiemanifest van elk ondertekend rapport.

De regel geldt niet voor de namen in de bestanden van de pipeline: die bewaart CoGA zoals ze zijn. De velden die alleen de rijen op een pagina filteren, vergelijken de tekst zoals ze er staat.

**Waar in de code:** `backend/app/services/gene_names.py`; `frontend/src/components/GeneNameNotes.tsx`.

## Transcriptbadges

Niet elk transcript is klinisch gelijkwaardig. **MANE Select** is het aanbevolen referentietranscript, **MANE Plus Clinical** een klinisch belangrijk extra transcript; **Ensembl Canonical** en **CCDS** zijn aanvullende referenties. De badges komen eerst uit de markeringen per transcript in de genannotatie: GENCODE labelt MANE en Canonical, en geeft het CCDS-id. Alleen als die ontbreken, vergelijkt de pagina het transcript-id met de referentietranscripten in het profiel, zonder het versienummer (`NM_007294.4` = `NM_007294`). Geannoteerde transcripten staan bovenaan, MANE eerst.

In een genoomvenster kiest de backend per gen het beste transcript op dezelfde manier: MANE Select, dan Ensembl Canonical, dan de rest.

**Waar in de code:** `GeneInfoPage.tsx`; de keuze per gen in `backend/app/services/reference_metadata_service.py`.

## Waar de gegevens vandaan komen

**Referentiegenen.** Voor GRCh38 komen de genen uit de GENCODE-annotatie, voor T2T-CHM13 uit UCSC's RefSeq-afgeleide annotatie. Lukt dat niet, dan valt CoGA terug op een UCSC-gentabel en legt het dat vast (hoofdstuk 4).

**De verrijking** komt uit twee soorten bronnen:

- **Bestanden in bulk**, per job één keer ingelezen en per symbool opgezocht: de **HGNC complete set** (het register van welke genen bestaan, met vorige symbolen, aliassen en id's), het lokale **dbNSFP**-genbestand (de rijkste bron: constraint, OMIM- en Orphanet-associaties, GO-termen, pathways, HPO-termen, expressie, orthologen), **ClinGen** gene validity en dosage, **GenCC**, **ClinVar** gene-condition en de **ACMG SF-lijst**. Elke bulkbron wordt voor elk gen geraadpleegd.
- **De ACMG SF-lijst** komt met CoGA mee in `data/ref-data/acmg-sf/`: ACMG SF v3.3 (*Genetics in Medicine*, 2025), 84 genen. De README daar noemt de publicatie, hoe de lijst overgenomen en nagekeken werd, en hoe je ze bijwerkt (een gecontroleerde wijziging). CoGA zoekt een gen op de lijst via zijn HGNC-id. Zo staat een gen dat HGNC sinds de publicatie hernoemde, er nog op.
- **Eén live bron per gen:** **NCBI Gene**, voor een samenvatting van genen die dbNSFP niet dekt. Alleen tijdens een verversing, nooit bij het openen van een pagina. Over het hele proces gaat er één vraag per 0,4 seconde naar NCBI, onder de limiet van drie per seconde die NCBI zonder API-sleutel hanteert. Geeft de HGNC complete set het NCBI Gene-id, dan volstaat één vraag in plaats van twee.

Welke genen bestaan, bepaalt **HGNC**, niet de annotatie. Een locus met een symbool dat HGNC niet kent, is geen gen en krijgt geen verrijking. Een hernoemd symbool wordt via de vorige symbolen en aliassen naar het huidige gevouwen. Een oud symbool waar twee genen aanspraak op maken, wordt weggelaten in plaats van geraden. Kon de HGNC complete set niet geladen worden, dan staat HGNC bij elk gen op `error`, en neemt de verversing de symbolen van de annotatie zoals ze zijn, zonder hernoemde symbolen te vouwen.

**Herkomst per bron.** Elke bron krijgt per gen een status:

- `success`: de bron had een record;
- `missing`: bevraagd, maar niets voor dit gen;
- `not_consulted`: nooit bevraagd, dus géén uitspraak over dekking;
- `error`: downloaden of inlezen mislukte.

Ontbreekt het lokale dbNSFP-bestand, dan staat dbNSFP bij elk gen op `missing`, zonder uitgave en met de melding dat het bestand niet gevonden werd. Een nieuwe installatie synchroniseert haar genen ook zonder het bestand; de eerste start die het bestand vindt terwijl geen enkel gen ermee gesynchroniseerd werd, zet een synchronisatie in de wachtrij die het toevoegt (hoofdstuk 4). Voor de ACMG SF-lijst betekent `missing` "niet op de lijst". Daarom weigert CoGA een lijst die ontbreekt, niet leesbaar is of niet volledig is, in haar geheel. Niet volledig is: geen versie, een gen zonder symbool, HGNC-id, fenotype of categorie, een gen dat twee keer voorkomt, of een ander aantal genen dan de lijst zelf opgeeft. Elk gen krijgt dan `error`, en de genpagina zegt dat de lijst niet gelezen kon worden, nooit dat het gen er niet op staat.

Bij elke status horen het tijdstip, de URL en, als de bron het vermeldt, de **uitgave** die het antwoord gaf, met de SHA-256 van de ingelezen bytes. Een bron die geen uitgave vermeldt (ClinVar), krijgt er bewust geen, in plaats van een verzonnen versie. De URL's van de bulkbronnen en het pad naar dbNSFP zijn instellingen (`.env.example`).

**Genpanels van PanelApp** dienen niet voor de verrijking, maar worden als panels geïmporteerd (hoofdstuk 15).

**Waar in de code:** `backend/app/services/gene_info_bulk_sources.py` (de bulkbronnen) en `gene_info_external.py` (NCBI en het samenvoegen).

## Waarom en hoe CoGA dit bewaart

De externe bronnen worden **niet** bij elk paginabezoek bevraagd. Dat zou traag, kwetsbaar en niet reproduceerbaar zijn: twee reviewers zouden verschillende data kunnen zien. De verrijking staat daarom in de Postgres-tabel **`gene_info`**, één rij per assembly en symbool, met de bronstatus en het tijdstip van de laatste verversing. De pagina leest alleen uit die tabel.

**Verversen als achtergrondjob.** Een volledige verversing omvat duizenden genen en draait daarom als job in `gene_info_refresh_jobs`, voor één gen of alle menselijke genen.

- Er kan maar **één actieve job** tegelijk zijn. De databank dwingt dat af; een tweede aanvraag krijgt `409`.
- Elke job bewaart wie hem aanvroeg: het account van de beheerder (`requested_by_id`) en het e-mailadres waaronder hij gevraagd werd (`requested_by`). De eerste job bij de installatie is van geen account en krijgt `startup-bootstrap`.
- Een worker voert de job alleen uit zolang dat account een actieve beheerder is. Is het gedeactiveerd, geen beheerder meer of bestaat het niet meer, dan eindigt de job `failed` met de reden, zonder een genrecord te schrijven. De plaats komt dan vrij voor de volgende verversing.
- Een worker neemt de job, verwerkt de genen en schrijft geregeld de voortgang weg. Een job waarvan de worker stopte, wordt na een tijd opnieuw opgepakt.

**Beheer.** Op de pagina *Gene reference sync* (`GeneReferenceAdminPage.tsx`) kan een beheerder één gen of alle genen laten verversen, de actieve job volgen, de dekking per bron bekijken (met de kolommen *Release*, *No record* en *Not consulted*) en de recente jobs zien. Alle endpoints daarvoor (`/api/admin/gene-reference/...`) zijn alleen voor beheerders.

**Waar in de code:** `backend/app/services/gene_info_jobs_pg.py`; de worker start en stopt in de `lifespan` van `backend/app/main.py`.

## Versiecontrole van referentiedata

Voor reproduceerbaarheid onder de IVDR wordt elke import van referentiedata vastgelegd. Dat geldt voor genen, cytobanden, blacklist, klinische CNV's, segmentale duplicaties en DGV, via een upload, de automatische import, een herbouw van de CNV-kennisbank, een DGV-load of het DGV-importscript (`scripts/import_dgv.py`). Elke import schrijft een rij in **`reference_dataset_imports`**: de assembly, de soort dataset, het aantal rijen, of bestaande data vervangen werd, de bron en haar URL, de uitgave die de bron over zichzelf vermeldt, wie de import deed en wanneer.

Alleen GENCODE vermeldt een uitgave: de import neemt de versie en de datum uit de kop van de GTF. Een herbouw van de CNV-kennisbank noteert als uitgave de bestanden waaruit ze gebouwd werd, zonder datum (hoofdstuk 15). Een DGV-load noteert de vastgezette release, het bestand en zijn SHA-256, met de datum van de release. Bij de andere bronnen (de UCSC-tabellen en de T2T-GTF van UCSC, uploads, de ingebouwde referentiebestanden en het DGV-script) staat `not stated`, zonder datum. De pagina *Organisms and assemblies* (`/reference-data`) toont die geschiedenis (*Recent reference activity*) en de status per assembly en dataset.

**Genpanels** krijgen een nieuwe versie telkens hun genen of regio's veranderen, ook door een nieuwe import uit PanelApp (een lokaal panel ook bij een nieuwe beschrijving). Elke versie wordt bewaard met de volledige genlijst; een panel verwijderen wist ook zijn versies (hoofdstuk 15).

Zo beantwoorden `reference_dataset_imports` (welke referentiedata actief was, sinds wanneer), de panelversies (welke genset een panel had) en de bronstatus in `gene_info` (welke bronnen en uitgaven de verrijking leverden) samen de vraag van een auditor: welke referentiedata lag onder dit resultaat? Het ondertekende rapport bevriest daarnaast de bron van de genloci en de Monarch-release (hoofdstuk 11).

**Waar in de code:** `backend/app/services/reference_metadata_service.py` (de imports en hun registratie) en `reference_source_service.py` (de automatische import); de pagina `frontend/src/pages/reference/ReferenceCatalogPage.tsx`.

## Belangrijkste bestanden

| Bestand | Rol |
| --- | --- |
| `backend/app/routers/genes.py` | Zoeken, genprofiel, genen per regio |
| `backend/app/services/gene_metadata_service.py` | Het genprofiel uit `genes` en `gene_info`, met toegangscontrole |
| `backend/app/services/gene_info_bulk_sources.py` · `gene_info_external.py` | De bulkbronnen, de ACMG SF-lijst inbegrepen; NCBI en het samenvoegen |
| `data/ref-data/acmg-sf/` | De meegeleverde ACMG SF-lijst (v3.3) en haar README |
| `backend/app/services/gene_info_jobs_pg.py` | De verversingsjobs en de worker |
| `backend/app/services/reference_metadata_service.py` | Imports van referentiedata en hun registratie; transcriptkeuze |
| `backend/app/services/reference_source_service.py` | De automatische import van GRCh38 en T2T |
| `backend/db/schema/postgres/02_reference.sql` | `genes`, `gene_info`, `gene_info_refresh_jobs`, `reference_dataset_imports` |
| `frontend/src/pages/genes/GeneInfoPage.tsx` | De Gene Explorer, met de transcriptbadges |
| `frontend/src/pages/admin/GeneReferenceAdminPage.tsx` | Beheer van de synchronisatie |
| `frontend/src/pages/reference/ReferenceCatalogPage.tsx` | Assemblies, referentiedata en hun geschiedenis |
