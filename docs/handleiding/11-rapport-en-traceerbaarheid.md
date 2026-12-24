# 11. Rapport & volledige traceerbaarheid

In dit hoofdstuk komt alles samen. Een casus wordt *ondertekend* (sign-out) tot een **bevroren, geversioneerd en gehasht snapshot** van het rapport, gebonden aan de software-, annotatie- en referentieversies die het maakten. Dat is de **analytische ondertekening**, door een gebruiker met de rol `supervisor` of hoger: ze sluit de analyse af en bevriest ze. De medische ondertekening gebeurt niet in CoGA: het klinische verslag wordt opgesteld en medisch ondertekend in het EPD (het elektronisch patiëntendossier van het ziekenhuis) en verwijst 1-op-1 naar de bevroren analyse.

Aan bod komen de **poorten** die eerst vervuld moeten zijn, het **append-only, hash-geketende** auditspoor en de externe **integriteitsankers**. De rode draad is de volledige keten: van het ruwe bestand met zijn hash, via het annotatiemanifest en de variant, tot de ondertekende analyse waarnaar het klinische verslag in het EPD verwijst.

Wat de gebruiker op de rapportpagina ziet (de kleuren van het ondertekeningsrecord, de meldingen bij een mislukte vraag), staat in de app: *Docs → Report traceability & sign-out* (`frontend/src/content/docs/clinical-traceability.md`). Het ontwerp staat in `docs/clinical-traceability.md`, de risico's en eisen in de technical file (`TF-06`, `TF-09b`).

Enkele begrippen:

- **Snapshot:** een bevroren JSON-object dat vastlegt wat op dat moment gold.
- **Hash:** een korte, vaste vingerafdruk (SHA-256) van data. Verandert er één teken, dan verandert de hash volledig; zo wordt manipulatie *zichtbaar*.
- **Append-only:** alleen toevoegen, nooit wijzigen of wissen. De databank dwingt dat af met een *trigger* (databankcode die vóór elke wijziging draait en ze kan weigeren).

## Het rapport

Er zijn twee rapportpagina's:

- **`FamilyReportPage.tsx`** — het familierapport: de laatste ondertekende versie, of het live rapport (`LiveFamilyReport.tsx`). Het live rapport toont de varianten met de reviewtag **`report`** (small en structurele varianten), met per gerapporteerd gen het genprofiel en de HPO-termen van de familie. Repeatloci en Paraphase-regio's met **`report`** staan in de sectie *Reported repeat expansions and Paraphase findings* (`ReportedFindings.tsx`, uit de tabellen van de repeat- en Paraphase-pagina). Het rapport vraagt per soort tot 10.000 gerapporteerde varianten, het maximum van de API. Is een lijst onvolledig (meer gerapporteerde varianten dan die pagina, of een begrensde zoekopdracht), dan zegt het dat op het scherm en op de afdruk (`reportedListCompleteness.ts`). Het ondertekende snapshot leest de gerapporteerde reviews rechtstreeks uit Postgres en kent die grens niet. De zinnen van het rapport bouwt `reportNarrative.ts`, apart getest. Een ondertekende versie tekent `SignedFamilyReport.tsx` uit het bevroren snapshot (zie verder).
- **`FamilyNiptReportPage.tsx`** — het rapport voor de monogene NIPT van één zwangerschap: de foetale fractie, de kwaliteitscontroles (foetaal geslacht, vaderschap, het plasmasample), de dekking, de kandidaatvarianten en bij een meerling de noot daarover (hoofdstuk 8).

**De familie wordt ondertekend, een PGT-familie met haar embryo-indeling en een NIPT-familie met haar NIPT-resultaten** (beslissingen van de eigenaar van 2026-10-14). Bij een PGT-familie bevriest de ondertekening van het familierapport de embryo-indeling (`pgt_analysis`): hetzelfde object dat de backend uit de opgeslagen haplotypeblokken afleidt en de familiepagina toont (hoofdstuk 8; zie *De embryo-indeling* verder).

Een monogene NIPT-familie gebruikt dezelfde ondertekening:

- Ze wordt ondertekend vanaf het NIPT-rapport (**Sign out NIPT analysis**) of het familierapport, niet vanaf de NIPT-pagina zelf; houdt de familie ook andere analyses, dan alleen vanaf het NIPT-rapport, dat de monogene NIPT van zijn zwangerschap ondertekent (zie *Eén ondertekening per analyse*). Er is één ondertekend record per analyse, met dezelfde poorten, versie en rapportcode.
- Haar record bevat ook de sectie `nipt` (`signed_record_nipt.py`, zie verder): de NIPT-analyse van haar zwangerschap zoals de NIPT-pagina ze toonde, door de backend berekend.
- De controles van de sample-QC blijven in `sample_qc`: het vaderschap, het foetale geslacht uit de X-allelen van de vader, het categoriepatroon van het cfDNA en het geslacht van de ouders.
- Een gerapporteerde NIPT-variant staat in `reported_variants` en `variant_descriptions`, zoals elke gerapporteerde small variant, en in `nipt` met zijn categorie, reads en kansen.
- Het NIPT-rapport noemt de laatste ondertekende versie met haar rapportcode, en zegt of de data er nog mee overeenkomen.
- De knop, de poortdialogen (`reportSignOut.tsx`) en de regel die zegt wanneer de knop niet aangeboden wordt (`signOutRefusal`), deelt het met het familierapport. Wie niet mag ondertekenen, ziet op beide pagina's de knop uitgeschakeld met de reden (zie *Wie mag ondertekenen*).

Een familie met ccnv-output (conventionele NIPT) gebruikt dezelfde ondertekening:

- Ze wordt ondertekend vanaf het familierapport, dat boven de gerapporteerde bevindingen het live cNIPT-resultaat toont (*Conventional NIPT result*).
- Haar record bevat ook de sectie `cnipt` (`signed_record_cnipt.py`): het resultaat per maternaal plasma zoals de cNIPT-pagina het toont (bij elk doel of de gevalideerde claim het dekt, `claimed`), met de grenzen die het toepaste en de invoer die het las.

Wat elke variantsectie bevat, beschrijft `docs/report-template.md`. Exporteren gebeurt via de printfunctie van de browser.

**Beide pagina's dragen een disclaimer:** het rapport is beslissingsondersteuning die een gekwalificeerd klinisch wetenschapper moet bevestigen. Het NIPT-rapport vraagt ook bevestiging met een invasieve diagnostische test.

**Beide pagina's dragen in hun kop de waarschuwingen van elke familiepagina**, ook op de afdruk:

- *Not validated for clinical use* voor een familie buiten de gevalideerde scope (poort 0);
- *Import incomplete* zolang een import of een losse upload de familie deels geladen achterliet of niet afrondde (poort 3);
- *Package folder changed after import* (of *Package folder gone*), één per analyse, zolang de pakketmap waaruit de data van die analyse geïmporteerd werden, sinds de import wijzigde of weg is (poort 3b); *Source files archived* als een superuser die verdwenen map bevestigde als bewust gearchiveerd.

Het NIPT-rapport is een live rapport dat zonder poort afgedrukt wordt; bij onvolledige data zegt de afdruk dat zelf. Net als het live familierapport zegt het dat het niet de ondertekende versie is: op het scherm naast de laatste ondertekende versie, en bovenaan elke afdruk (*Draft …*, *Not the signed report …*, *Not verified …*; `liveReportSignedState` en `liveReportSignedNotice` in `liveReportSignedState.ts`, voor beide pagina's).

**Beide pagina's eindigen met een voettekst:** wanneer het rapport gemaakt werd en met welke build (*Software: CoGA x.y.z (commit)*, uit `GET /api/version`). Een build die geen release is, krijgt `dev` bij haar versie, bv. *CoGA 0.1.0-dev (commit)*. Daarna volgt het label: in-house IVD volgens IVDR Artikel 5(5), niet CE-gemarkeerd, alleen voor intern gebruik bij CMGG, en de fabrikant.

- Het rapport vraagt de build bij elke opening op en toont geen bewaarde waarde: na een update noemt de voettekst nooit de vorige build.
- Lukt het opvragen niet, dan zegt de voettekst dat, en begint een afdruk met de melding dat ze onvolledig is.
- Een ondertekende versie noemt twee builds: *Signed with*, de build die ze bevroor, en *Rendered by*, de build die de pagina uit het record tekende.
- Dezelfde versie en hetzelfde label staan in de voettekst van elke pagina van de app.

**Waar in de code:** `useReportBuild` in `frontend/src/lib/appVersion.ts`, `frontend/src/pages/families/ReportSoftwareIdentity.tsx`, en de tekst van het label in `frontend/src/lib/deviceLabel.ts`.

Naast de varianten toont het familierapport vier herkomstelementen, elk met een eigen endpoint in `backend/app/routers/families_reports.py`:

| Element | Toont | Endpoint |
| --- | --- | --- |
| Herkomstvoettekst | De versies van annotatie en referentie (de assembly met het referentie-FASTA dat het pakket noemt, VEP, ClinVar, gnomAD, GENCODE, Monarch, HPO, …), met afwijkingen per modaliteit | `GET /families/{id}/annotation-manifest` |
| Driftmelding | Classificaties (small variants, SV's en CNV's) waarvan het bewijs veranderde sinds ze gemaakt werden | `GET /families/{id}/classification-drift` |
| Beoordeelde varianten die een `overwrite` wijzigde | De small variants en SV's met een review waarvan een pakketimport de data wijzigde, of kan gewijzigd hebben, sinds de review bewaard werd (hoofdstuk 10) | `GET /families/{id}/reviewed-variant-changes` |
| Klinisch auditspoor | Wie wanneer wat deed, met de waarde ervoor en erna: classificeren of taggen, een compound-heterozygoot paar beoordelen, de stamboom, de familieleden of een fenotype wijzigen, het doel van de familie, de status, de toegewezene of de nakijker van de casus wijzigen, het annotatiemanifest vervangen | `GET /families/{id}/clinical-audit` (niet voor een viewer of een lezer, hoofdstuk 2) |

Onder de bevindingen staan de zoekopdrachten die voor de analyse gemarkeerd werden (*Marked searches*, `GET /families/{id}/marked-searches`; hoofdstuk 8): de filters in woorden, wat de zoekopdracht opleverde, en of de familie sindsdien wijzigde.

De versies, de driftstatus en de gemarkeerde zoekopdrachten worden bij het ondertekenen bevroren. De lijst van gewijzigde beoordeelde varianten en het auditspoor zitten niet in het snapshot; het auditspoor is zelf append-only.

**Het auditspoor komt per pagina.** `GET /families/{id}/clinical-audit` geeft de recentste regels eerst, in één vaste volgorde: `created_at`, dan `id` (de volgorde van de hash-keten, omgekeerd).

- Standaard 200 regels per pagina, ten hoogste 500 (`limit`).
- `before` is het id van de laatste regel van de vorige pagina; dan komen de regels die daarvoor geschreven werden. Een regel die intussen bijkomt, verschuift niets: geen regel komt twee keer of valt weg.
- Een `before` dat geen regel van het spoor van die familie noemt, krijgt `404`.
- Het antwoord zegt hoeveel regels het spoor telt (`total`, in dezelfde query gelezen als de pagina) en of er oudere zijn (`has_more`).

Het rapport toont het spoor onder *Clinical audit trail*. Toont het maar een deel, dan zegt het dat bij het spoor (*Showing the 200 most recent of 450 events …*) en bovenaan elke afgedrukte pagina (*Incomplete — the audit trail lists …*). **Show older events** leest de volgende pagina.

**Waar in de code:** `list_clinical_audit` in `backend/app/services/clinical_audit_service.py`; de pagina's van het spoor in `frontend/src/pages/families/clinicalAuditTrail.ts` en `useClinicalAuditTrail.ts`.

## Ondertekenen

**Wat ondertekenen betekent.** *Sign out* sluit de analyse af en bevriest ze tot een ondertekende versie. Het klinische verslag in het EPD verwijst 1-op-1 naar één ondertekende versie, met haar **rapportcode** (zie *De rapportcode*). CoGA ziet dat verslag niet en controleert die verwijzing niet (`TF-02` §3). In de app heet het *Sign out report*, *signed version* en *signed report*. Het record zegt zelf wat het is, in één zin die mee bevroren wordt (`record_statement`); het live rapport zegt het ook.

Ondertekenen gaat via **`POST /api/families/{id}/report/sign-out`**. De service `sign_out_report` laadt eerst de familie via haar checkpoint: een familie buiten de projecten van de gebruiker antwoordt `404`, een viewer of lezer krijgt `403` omdat hij alleen leest (hoofdstuk 2). Dan eist ze de rol `supervisor` of hoger (`require_sign_out_authority`): een analyst krijgt `403`, vóór elke poort, en er wordt niets geschreven. Daarna, in volgorde:

0. **Poort 0 — de referentie is gevalideerd.** Staat de assembly van de familie niet in `VALIDATED_ASSEMBLIES` (standaard alleen `GRCh38`), of is er geen, dan weigert de backend (`409`, `gate = "assembly_scope"`). Die weigering is niet te erkennen of te omzeilen. De pagina's tonen zo'n familie als *Not validated for clinical use*, en het rapport biedt geen ondertekenknop aan (`TF-06`, gevaar H12).
1. **Poort 0b — er wordt niet naar de familie geschreven** (hieronder). Ook niet te erkennen.
2. **Het snapshot samenstellen:** de familiecontext, het annotatiemanifest, de driftcontrole, de sample-QC, de sequencing-QC met de gebruikte grenzen, de importstatus, alle gerapporteerde reviews met hun bevroren bewijs, en wat de analyse bekeek (`signed_record_sections.py`; elke sectie in *Het bevroren snapshot*). Daarna worden de importjobs nog eens nagekeken (poort 0b).
3. **Poort 0c — de PGT-indicaties** (hieronder). Niet te erkennen; de ondertekenaar bevestigt de indicaties.
4. **Poort 1 — drift** (hieronder).
5. **Poort 2 — sample-QC** (hieronder).
6. **Poort 3 — onvolledige import** en **poort 3b — een pakketmap die na de import wijzigde** (hieronder).
7. **Poort 4 — onafgewerkte reviews** (hieronder).
8. **De uitkomst** van de analyse, en voor een analyse met een ondertekende versie de reden voor een nieuwe versie (hieronder).
9. **Versie en keten vastleggen** onder een slot per familie, zodat twee gelijktijdige ondertekeningen elkaar niet storen.
10. **De hashes en de rapportcode berekenen** onder één slot voor alle ondertekeningen (`report-code`). Heeft een ander record die code al, dan wordt opnieuw ondertekend, een microseconde later; dat verandert de inhoudshash en dus de code. Dan wordt de nieuwe rij **toegevoegd** aan `report_signouts` als volgende versie.
11. **Een klinisch auditevent schrijven** (`sign_out`), met de rapportcode en de uitkomst, in dezelfde transactie.

**Erkennen.** De bevindingen van poort 1, 2, 3, 3b en 4 erkent de ondertekenaar met een reden (zonder reden `422`). Erkenning en reden worden in het snapshot, en dus in de hash, bevroren en in het auditevent opgenomen.

**Wie mag ondertekenen.** Een gebruiker met de rol `supervisor`, `superuser` of `admin` (beslissing van de eigenaar van 2026-11-04). Een supervisor ondertekent in de projecten waarin hij analist is, een superuser en een beheerder in elk project. Een viewer, een lezer in het project en een analyst krijgen `403`, een analyst met *Signing out needs the supervisor role: ask a supervisor of this family's project to sign out the analysis.* (`SIGN_OUT_ROLE_DETAIL`, hoofdstuk 2). De familie die de API teruggeeft, zegt het vooraf (`can_sign_out`), en beide rapportpagina's schakelen *Sign out* dan uit met die reden. Zo is gevaar H15 (`TF-06`: een analyse ondertekend door iemand zonder ondertekeningsbevoegdheid) een controle in de software. Wie de rol `supervisor` krijgt, beslist het labo: een beheerder geeft ze alleen wie het labo machtigt om een analyse af te sluiten. De medische ondertekening valt onder de ondertekeningsrechten van het EPD. De ondertekenaar wordt vastgelegd als verwijzing naar het account én als tekst, zodat hij herkenbaar blijft als het account verdwijnt.

**De uitkomst** (REQ-TRACE-031; beslissing van de eigenaar). Zodra elke poort hieronder de ondertekening doorlaat, vraagt CoGA wat de analyse besluit (`409`, `gate = "outcome"`). Het is de analytische uitkomst; het medische besluit valt in het EPD. De ondertekenaar kiest er één van vier, in de woorden van de toepassing:

| Code | Diagnostische analyse | Dragerschapsscreening | Monogene NIPT |
| --- | --- | --- | --- |
| `finding` | *Reportable finding* | *Increased risk for the couple* | *Reportable finding in the fetus* |
| `uncertain` | *Only uncertain findings* | *Uncertain risk for the couple* | *Only uncertain findings in the fetus* |
| `no_finding` | *No reportable finding* | *No increased risk found for the couple* | *No reportable finding in the fetus* |
| `inconclusive` | *Inconclusive* | *Inconclusive* | *Inconclusive* |

- **Niet gevraagd** bij een PGT en een conventionele NIPT: hun record bevat een resultaat per embryo en per doel. `outcome` is er `null`.
- **Nooit voorgesteld.** De dialoog toont wat op het rapport staat (`reported`: de small variants, SV's, repeatloci en Paraphase-regio's met *Report*, met hun klasse) en de vier keuzes, zonder dat er één aangeduid is.
- **Een keuze die niet past, wordt nooit geweigerd.** De dialoog noemt wat er niet bij past (`contradicted_by`) en vraagt een reden: een bevinding, of alleen onzekere bevindingen, terwijl er niets op het rapport staat; geen bevinding terwijl er wel iets op staat; alleen onzekere bevindingen terwijl er een variant van klasse 4 of 5, een repeatlocus met *Pathogenic expansion* of een Paraphase-regio met *Affected* op staat (niet bij een dragerschapsscreening); geen bevinding of alleen onzekere bevindingen terwijl een variant van klasse 4 of 5, een repeatlocus met *Pathogenic expansion* of een Paraphase-regio met *Affected* er niet op staat, of terwijl die varianten niet gelezen konden worden. Bij een dragerschapsscreening telt ook een repeatlocus met *Premutation* of een Paraphase-regio met *Carrier*: de review van een regio zegt niet of één partner ze draagt of allebei.
- **De reden.** *Inconclusive* vraagt er altijd een. Een keuze die past, krijgt er geen: het record bevat geen besluit in vrije tekst.
- **Dragerschapsscreening.** Een variant van klasse 4 of 5 die maar één partner draagt, vraagt geen reden, tenzij ze X-gebonden is; dat geldt ook in een dominant gen (`unreported_pathogenic` in *Het bevroren snapshot*). Geen bevinding en alleen onzekere bevindingen passen er niet zolang de pagina *Carrier couple* een gen onder *At risk* toont, of als het koppel niet gelezen kon worden (`carrier_couple`): de dialoog noemt de genen. Een gen onder *To assess* vraagt geen reden; de ondertekende versie toont het.

Het verzoek draagt de vingerafdruk van wat de dialoog toonde (`concerns_fingerprint`). Veranderde het rapport intussen, dan wordt er niets geschreven en begint de dialoog opnieuw met het rapport zoals het nu is. De uitkomst wordt met haar reden bevroren in het record en in het auditevent. Ze wordt nooit bewerkt: een andere uitkomst is een nieuwe ondertekende versie.

**Waar in de code:** `confirm_outcome` in `backend/app/services/signout_outcome.py`; `unreported_pathogenic` in `signed_record_unreported.py`; de dialoog in `frontend/src/pages/families/OutcomeDialog.tsx`.

**Wijzigingen.** Elke ondertekening is een nieuwe versie; een ondertekende versie wordt nooit gewijzigd. In het live rapport heet de knop dan *Amend sign-out*. Een klinisch verslag dat op de gewijzigde analyse steunt, verwijst naar de nieuwe versie.

**Reden voor een nieuwe versie** (REQ-TRACE-028; beslissing van de eigenaar van 2026-12-22). Wie een analyse met een ondertekende versie opnieuw ondertekent, zegt waarom. Zodra de uitkomst gekozen is, volgt `409` (`gate = "amendment"`) met de versie die ze wijzigt (`amends`: de versie, de rapportcode, de ondertekenaar en het tijdstip). De dialoog vraagt een categorie en een reden, allebei verplicht:

- **Correctie** (`correction`): de ondertekende versie bevat een fout.
- **Herclassificatie** (`reclassification`): een bevinding is anders geclassificeerd.
- **Nieuwe data** (`new_data`): er kwamen data bij, of ze werden opnieuw geïmporteerd.
- **Gewijzigde vraag** (`changed_question`): de aanvraag, het fenotype of een indicatie veranderde.
- **Andere** (`other`): de reden zegt het.

Het verzoek draagt de versie die de dialoog noemde. Ondertekende iemand intussen een andere versie van de analyse, dan wordt er niets geschreven en komt de dialoog terug met die versie. De wijziging wordt bevroren in het record en in het auditevent. De eerste versie van een analyse vraagt niets.

**Waar in de code:** `confirm_amendment` in `backend/app/services/signout_amendment.py`; `latest_signout` in `signout_queries.py`; de dialoog in `frontend/src/pages/families/AmendmentDialog.tsx`.

**Waar in de code:** `backend/app/services/report_signout_service.py` (`sign_out_report`, `build_report_snapshot`); de rol in `require_sign_out_authority` en `user_can_sign_out_metadata_projects` (`backend/app/services/access_control.py`).

### Eén ondertekening per analyse

Een familie kan meerdere analyses houden (`families.metadata.analyses`), elk uit een eigen pakket geïmporteerd: de monogene en de conventionele NIPT van elke zwangerschap van een vrouw, of eerst short-read en dan long-read WGS van hetzelfde DNA. Elke analyse heeft een sleutel: haar type, en voor een NIPT ook de zwangerschap (`monogenic_nipt:ZW1`, hoofdstuk 6). Elke analyse wordt apart ondertekend (beslissingen van de eigenaar van 2026-11-19 en 2026-11-21): haar record bevriest en controleert alleen de data van die analyse.

- **Het verzoek noemt de analyse** (`analysis_type` in `ReportSignoutRequest`, met de sleutel van de analyse). Een familie met twee of meer analyses moet er een noemen: zonder `422`, en `422` voor een analyse die de familie niet houdt. Een familie met één analyse of geen hoeft er geen te noemen: haar record noemt haar enige analyse, of geen, en dekt de hele familie.
- **Eén reeks versies per familie**, welke analyse een versie ook afsluit; de rapportcode wordt op dezelfde manier gemaakt. Elk snapshot noemt zijn analyse (`analysis_type`), en de inhoudshash dekt ze.
- **Wat bij een analyse hoort.** Elk pakketrecord (`families.metadata.package_imports`, hoofdstuk 6) somt de opslagbronnen op die zijn import schreef, per soort data (`sources`: `small_variants`, `structural_variants`, `tracks`, `repeats`, `paraphase`), en zijn datasets. Een item hoort bij analyse X als een van zijn bronnen van X zelf is of door geen andere analyse van de familie geclaimd wordt. Data uit een upload, uit een toevoeging van een analist of uit een pakket dat geen analyse noemde, horen dus bij elke analyse. Een pakketrecord dat niet in de vorm is die de import schrijft, stopt de ondertekening (`PackageRecordShapeError`): CoGA raadt niet welke data van de analyse zijn.
- **Wat de ondertekening van X bevriest en controleert:**
    - de gerapporteerde small variants en SV's, hun drift en hun beschrijvingen: de varianten die de reviews van X voor het rapport taggen, per variant de eigen review van X, anders de gedeelde (hoofdstuk 10); een review van een andere analyse hoort niet bij X;
    - de dekkingssporen: op dezelfde manier volgens de bron van het spoor;
    - de genpanels die de zoekopdrachten van X toepasten, met de gendekking over hun genen, en die uit een zoekopdracht van geen analyse die de familie houdt; nooit een panel dat alleen een andere analyse toepaste;
    - de repeatcalls en de Paraphase-resultaten, met hun reviews, hun drift en poort 4: als de bronnen waaronder ze opgeslagen zijn (`repeat_expansions.source`; de ene bron van Paraphase) van X zijn, of van geen andere analyse. Anders houden beide secties geen call, zoals in het record van een familie zonder zulke calls, en de ondertekende weergave zegt dat van de analyse (*The short-read WGS had no repeat-expansion calls.*);
    - de sectie van een toepassing: `nipt` alleen voor de monogene NIPT, `cnipt` alleen voor de conventionele NIPT, elk van de eigen zwangerschap van X, `pgt_analysis` voor PGT of de monogene NIPT, `carrier_couple` voor de dragerschapsscreening. Een sectie van een toepassing waarvan de familie geen enkele analyse houdt, gaat naar elke analyse;
    - de sample-QC: die van de eigen toepassing van X (de conventionele NIPT voert geen controle uit), op genotypes uit een eigen callset;
    - `sequencing_qc`: de sequencing-QC die de import van X vastlegde, en die van een pakket dat geen analyse noemde, elk beoordeeld tegen de grenzen van haar analyse;
    - `package_intake` en `package_source_changes`: het eigen record van X, en dat van een pakket dat geen analyse noemde;
    - `import_incomplete` en `import_unfinished`: de merktekens van de imports van X en die van geen analyse (elk merkteken noemt de analyse van de import die het zette, `analysis_type`); een niet afgeraakte terugzetting van een `overwrite` blijft geheel, welke analyse ze ook importeerde.
- **De modules:** het annotatiemanifest van X (hoofdstuk 6): haar eigen versies, nooit die van een andere analyse.
- **Geheel:** de referentiedata (voor de genen die het record beschrijft).
- **De poorten en de controle.** De poorten lezen dit snapshot, dus elke poort is die van de analyse zelf. De controle (`sign-out-check?analysis_type=…`) vergelijkt het laatste record van X met het snapshot van X zoals het nu bevroren zou worden, en slaat een sectie over die geen van beide heeft: een wijziging aan de data van een andere analyse laat de controle van X overeenkomen. Wie X ondertekent als enige analyse van de familie en daarna een andere analyse importeert, ziet de controle van X dus overeenkomen: haar versies en haar repeat- en Paraphase-secties blijven de hare.
- **Waar ze ondertekend wordt.** Het NIPT-rapport ondertekent de monogene NIPT van de zwangerschap die het toont, het familierapport elke andere analyse (ook de conventionele NIPT van elke zwangerschap), met een keuze (*Analysis to sign out*) als er meerdere overblijven. De knop noemt de analyse (*Sign out the conventional NIPT of pregnancy ZW1*, *Amend sign-out of the conventional NIPT of pregnancy ZW1*). Het familierapport somt elke analyse op (*Sign-out of each analysis*): de laatste ondertekende versie met haar rapportcode, ondertekenaar en datum, en of de data van de familie er nog mee overeenkomen. De live pagina's tonen de huidige data van de familie geheel; de ondertekening bevriest het deel van de analyse. Komt de inhoud overeen, dan zegt het familierapport welk deel (*The short-read WGS data on this page still match signed version 2, which holds the short-read WGS data only: …*), en de klinische auditgebeurtenis van een ondertekening noemt haar analyse (*Report of the short-read WGS signed out (v3, …)*).

**Waar in de code:** `backend/app/services/signout_scope.py`; `backend/app/services/analysis_reviews.py`; `resolve_signout_analysis` en `family_signout_scope` in `report_signout_service.py`; `package_sources` in `family_package_records.py`; `AnalysisSignouts.tsx` en `familyAnalyses.ts` in de frontend.

### Poort 0b — er wordt niet naar de familie geschreven

Een pakketimport schrijft een familie over enkele minuten: eerst de stamboom en de samples, dan dataset na dataset, met een commit na elke stap (hoofdstuk 6). De vlag `import_incomplete` komt pas als de import mislukt. Een snapshot dat tijdens de import gelezen wordt, kan dus een half geïmporteerde familie als volledig bevriezen (`TF-06`, gevaar H16). Daarom weigert de backend meteen (`409`, niet te erkennen):

- zolang voor de familie een importjob (geen dry run) `queued` (met de familie in de aanvraag), `validating` of `running` is: `gate = "import_in_progress"`, met het id en de status van de job.
    - Een job waarvan de worker stopte, blijft weigeren tot een worker hem overneemt. Was de import al begonnen te schrijven, dan beëindigt die worker de job als onderbroken, en blijft de familie gemarkeerd (poort 3).
    - Leefde de import nog en kon alleen zijn heartbeat (zijn periodieke levensteken) niet geschreven worden, dan stopt die heartbeat de import zodra hij de databank weer bereikt (hoofdstuk 6). Tot dan weigeren de schrijfsloten van de import de ondertekening (volgend punt), zolang hun verbinding ze houdt;
- zolang een schrijver de schrijfsloten van de varianten van de familie houdt (een import, een upload, een verwijdering door een admin, of de lezing van de haplotypes van een verwant op de achtergrond, poort 0c; `family_variant_write_lock.py`, hoofdstuk 6): `gate = "variant_writes_in_progress"`.

Wie de poort passeert, deelt die sloten tot het einde van de transactie (`pg_try_advisory_xact_lock_shared`): ondertekeningen houden elkaar niet tegen, maar een schrijver van de varianten wacht tot de ondertekening klaar is. De sloten worden genomen vóór het slot van de sign-outketen, zoals elke schrijver ze als eerste neemt.

Na het snapshot kijkt de ondertekening de importjobs opnieuw na. Een import die intussen werd opgepakt, zet zijn job op `running`, met de familie, vóór hij iets van die familie schrijft; die job weigert dan de ondertekening. Lukt dat vastleggen niet (een databankfout, of een andere worker nam de job over), dan stopt de import zonder iets van de familie te schrijven. De job eindigt dan op `failed` met de reden, zolang hij nog van deze worker is en bij te werken valt.

De rapportpagina toont beide weigeringen als *Not signed out.*, zonder dialoog.

**Waar in de code:** `refuse_while_family_is_written` en `refuse_if_import_started` in `signout_import_state.py`; `try_share_family_variant_writes` in `family_variant_write_lock.py`.

### Poort 0c — de PGT-indicaties zijn volledig en bevestigd

Alleen een record dat de PGT-embryocalls bevat (`pgt_analysis`), gaat langs deze poort; elk ander passeert ze zonder vraag (REQ-PGT-014; beslissingen van de eigenaar van 2026-12-17, 2026-12-18 en 2026-12-24).

- `409` (`gate = "pgt_relatives_unread"`), niet te erkennen, zolang een verwant van onbekende graad nog niet gelezen is op de haplotypeblokken van de familie. Een embryo kan dan *Unaffected* tonen en na die lezing *Uninformative*. De weigering start de lezing (`precompute_family_lineage_safe`) zodra haar transactie de schrijfsloten heeft vrijgegeven, want de lezing die een import of een bewerking startte, kan overgeslagen of mislukt zijn. De ondertekenaar probeert het even later opnieuw. Zodra de lezing gelopen heeft, houdt geen verwant de ondertekening nog tegen: wie nergens past, blijft grijs.
- `409` (`gate = "pgt_indications_incomplete"`), niet te erkennen, zolang de familie geen indicatie heeft, zolang een indicatie geen regio of interest heeft (geen ingesteld, of haar zoekterm niet gevonden op de assembly) of geen overervingsmodel dat de haplotypes volgen (geen vastgelegd, of mitochondriaal), of zolang de PGT-analyse niet kon worden opgebouwd. De melding noemt elke onvolledige indicatie; de ondertekenaar vult ze eerst aan op de familiepagina.
- Anders `409` (`gate = "pgt_indications_confirmation"`) met elke indicatie zoals de embryocalls ze lezen (`indications`: de positie, de naam, de regio of interest, het overervingsmodel, wat ze over een donor zegt (`clear_donor`) en de leden met hun statussen voor die aandoening) en `concerns_fingerprint`. De dialoog *Confirm the indications* somt ze op; *Confirm and sign out* stuurt de vingerafdruk terug (`indications_confirmation_fingerprint`), zoals een erkenning dat doet (*Wat een erkenning dekt*).

CoGA kan niet weten of een indicatie van de aanvraag ontbreekt, of een status voor de verkeerde aandoening werd ingevuld: de ondertekenaar bevestigt dat dit precies de indicaties van de aanvraag zijn. Het record bevriest dat ze bevestigd werden (`indications_confirmed`) en het auditevent de vingerafdruk; de ondertekende weergave zegt het (`TF-06`, gevaar H5).

**Waar in de code:** `refuse_unread_relatives` en `confirm_pgt_indications` in `signout_indications.py`; `haplotype_blocks_state` in `haplotype_view_service.py`; `indication_lacks` in `pgt_analysis.py`; de dialoog in `frontend/src/pages/families/IndicationsConfirmationDialog.tsx`.

### Poort 1 — geen onverklaarde drift

Drift betekent dat het bewijs achter een classificatie veranderde sinds ze gemaakt werd. De controle vergelijkt met de huidige data en noemt telkens wat verschoof (hoofdstuk 10):

- elke ACMG-classificatie van een small variant in de familie met bevroren bewijs (gerapporteerd of niet): de bevroren hash van de annotatieset, de ClinVar-classificatie per ALT in CoGA's release, de consequentie en LoF-oproep, de frequenties en in-silicoscores en, bij een missense-variant, de missense-Z van het gen en zijn bron (het genprofiel of de VCF);
- elke CNV-classificatie van een SV of CNV: het bevroren bewijs (de genen, de pLI, de overerving, wat de ouders tonen, het type en de positie), tegenover de rij van dezelfde caller zoals die nu in de data staat.

Een ontbrekende hash of onleesbaar bewijs telt als `unknown`; een gerapporteerde classificatie zonder bevroren bewijs, van een small variant of een SV, als `no_snapshot`. Beide tellen als drift.

**ClinVar.** De controle leest de huidige ClinVar-release van CoGA voor de assembly (hoofdstuk 15), de enige ClinVar die CoGA voor een small variant toont en gebruikt; de ClinVar van de annotatie wordt niet vergeleken. Een andere classificatie van een ALT is drift (`clinvar_coga`). Krijgt dezelfde classificatie alleen een andere reviewstatus of andere sterren, dan is dat `noted`: het rapport en het record tonen het apart (*Noted, not counted*), maar de poort telt het niet (beslissing B5 van de eigenaar). Het opbouwen van een record houdt het slot van de huidige release gedeeld tot het einde van zijn transactie, en een load maakt een nieuwere release huidig onder hetzelfde slot, exclusief (`hold_current_clinvar_release`): het manifest, de driftcontrole, een NIPT-analyse en de referentiedata van één record lezen zo één release.

Is er drift en heeft de ondertekenaar die niet erkend, dan volgt `409` (`gate = "evidence_drift"`); de melding zegt hoeveel ervan SV's of CNV's zijn. De `409` somt elke getelde classificatie op zoals het snapshot ze bevriest: die van de small variants in `drifted`, die van de SV's en CNV's in `structural_drifted`. `classified_by` en `classified_at` zitten er niet in, want een aandoening die bij de klasse genoteerd wordt, verandert ze, terwijl de drift blijft. De dialoog toont ze zoals de ondertekende versie. Eén erkenning geldt voor beide soorten.

**Repeat- en Paraphase-reviews.** Een review van een repeatlocus of een Paraphase-regio met een classificatie of de tag *Report* bevriest de calls waarop ze steunt (`finding_review_pg.py`):

- bij een repeatlocus: de vermelding van het locus zoals het record ze bevriest (de call van elk lid met wat haar allelen zeggen bij de overerving en bij welke ouder die van een kind passen, de allelen, de waarschuwingen dicht bij een grens, de drempels en de telcorrectie van QA);
- bij een Paraphase-regio: de resultaten, zonder hun laadtijd.

Een opslag die de classificatie zet of wijzigt, of *Report* toevoegt, bevriest de calls opnieuw. Een opslag van alleen tags of een notitie laat ze staan, zodat ze een wijziging niet ongemerkt wegneemt. Wijken de bevroren calls bij de ondertekening af van die van dat moment (een nieuwe import, een andere drempel in de catalogus, een telcorrectie van QA, een gewijzigde stamboom op de repeatloci waar de allelen van een kind dan anders bij de ouders passen), of zijn ze er niet meer, dan telt de review mee in deze poort, met wat er veranderde (`finding_drifted`, REQ-TRACE-015; `TF-06`, gevaar H17). De repeat- en Paraphase-tabellen tonen die drift ook bij elke review.

**Waar in de code:** `sign_out_report` en `backend/app/services/classification_drift_service.py`; voor de repeat- en Paraphase-reviews `backend/app/services/finding_review_pg.py`.

### Poort 2 — geen onverklaarde sample-QC-fout

De sample-QC spoort verwisselde samples of een foute stamboom op (`TF-06`, gevaar H4, ernst S5). De poort blokkeert in twee gevallen:

1. een **gevonden fout** (de totaalstatus is `fail`);
2. een **controle die niet kon draaien** voor een relatie die de stamboom beweert (ouder-kind, broer-zus, een tweede- of derdegraads verwant, een verwant van onbekende graad, twee samples van dezelfde persoon, de NIPT-lijn, of het geslacht van een sample zonder verwantschapsanker: een derdegraads verwant of een verwant van onbekende graad is geen anker). Een verwisseling kan zich voordoen als *ontbrekende* data, en die mag niet stil worden ondertekend.

Blokkeert de poort en is ze niet erkend, dan volgt `409` met de bevindingen. De rapportpagina vraagt de reden in een aparte dialoog; ze wordt bevroren naast het QC-oordeel.

Bij een monogene NIPT-familie telt ook een gefaalde NIPT-kwaliteitscontrole uit de sectie `nipt`, onder dezelfde erkenning:

- geen schatting van de foetale fractie;
- te weinig verwachte foetale reads, of een QC-gate op de voorlopige grens die QA nog niet zette (REQ-NIPT-021);
- een foetaal geslacht waarover de X-allelen van de vader en de chrY-dekking elkaar tegenspreken;
- mannelijk DNA als plasma van de moeder (REQ-NIPT-015);
- geen diagnostisch genpanel voor de analyse (REQ-NIPT-019);
- een lijst van diagnostische kandidaten die mogelijk onvolledig is: de scope hield meer varianten dan de analyse in één keer classificeert (REQ-NIPT-020);
- NIPT-resultaten die niet gelezen konden worden: het record bevat dan geen enkele NIPT-controle.

De `409` noemt ze in `nipt_failed_checks` en in `qc_summary.messages` (dat van het plasma met zijn sample); het auditevent legt ze vast (`nipt_failed_checks`). Het vaderschap hoort er niet bij: de sample-QC leest het uit dezelfde analyse en blokkeert er al op. NIPT-resultaten die niet gelezen konden worden, staan ook in `not_captured`.

Bij een familie met ccnv-output telt, onder dezelfde erkenning, uit de sectie `cnipt`:

- een maternaal plasma zonder resultaat, met de redenen;
- een resultaat dat op voorlopige grenzen steunt, die QA nog niet zette, met die grenzen;
- bij de ondertekening van een conventionele NIPT: een record dat geen resultaat bevroor (een sectie die niet gelezen kon worden, geen sectie, of een zonder plasma van de analyse).

De `409` noemt ze in `cnipt_concerns` en in `qc_summary.messages`; het auditevent legt ze vast (`cnipt_concerns`). De sample-QC van een conventionele NIPT draait geen controle (toepassing `cnipt`, oordeel *skip*), dus niets anders houdt de ondertekening tegen: de output van ccnv heeft geen genotypes, en het foetale geslacht is, zoals bij een PGT-embryo, alleen uit de analyse bekend.

Elke bevinding noemt vooraan het sample, het paar, het kind met zijn ouders of de NIPT-vader van haar controle, bv. *Sample X: no chrX genotypes available for sex inference.* Zo leest de melding voor twee samples zonder chrX-calls niet twee keer dezelfde zin. Dat geldt in de `409` (`qc_summary.messages` en elke groep hieronder) en in de groepen van het auditevent. Het foetale geslacht en de NIPT-moederlijn worden uit het cfDNA als geheel gelezen en noemen geen sample. De controles in het snapshot (`sample_qc`) houden hun eigen melding, naast hun samplevelden.

**Elke groep bevindingen apart.** De `409` zet elke bevinding in haar groep:

- `failed_checks`: de controles die faalden;
- `unverifiable_checks`: de controles die niet konden draaien;
- `nipt_failed_checks`: de NIPT-kwaliteitscontroles die faalden;
- `cnipt_concerns`: wat van de conventionele NIPT de ondertekening tegenhoudt;
- `warning_checks`: de controles die waarschuwen; die blokkeren op zich niet.

Een controle die waarschuwt omdat ze niet kon draaien, staat alleen bij `unverifiable_checks`: elke bevinding staat er één keer. De melding noemt elke soort bevinding die de poort tegenhoudt, zodat een fout geen controle verbergt die niet kon draaien. De dialoog van het familie- en het NIPT-rapport (`reportSignOut.tsx`) toont elke groep onder een eigen kop, vóór het veld voor de reden. Het auditevent van de erkende ondertekening legt dezelfde groepen vast (`qc_failed`, `qc_unverifiable`, `nipt_failed_checks`, `cnipt_concerns`, `qc_warnings`): wat de erkenning dekte.

**Waar in de code:** `sign_out_report`, `_qc_failure_summary`, `_failed_qc_checks`, `_warning_qc_checks`, `_unverifiable_swap_checks` en `_named` in `report_signout_service.py`; de dialoog in `frontend/src/pages/families/reportSignOut.tsx`.

### Poort 3 — geen onverklaarde onvolledige import

Faalt een pakketimport voor een deel van de datasets, dan zet hij de vlag `import_incomplete` in de familiemetadata (hoofdstuk 6). De vlag noemt de mislukte en de gelukte datasets, het tijdstip en de importjob met de fout per dataset. Zo'n familie kan hele datasets missen, bv. alle structurele varianten (`TF-06`, gevaar H16). Een losse upload van small variants die mislukt nadat hij de callset die hij vervangt al wiste, zet dezelfde vlag voor die callset, zonder importjob (hoofdstuk 6).

Een import waarvan het proces halverwege stopte (een herstart, een crash, geen geheugen meer), zet die vlag niet. Wel blijft zijn item in `import_unfinished` (in de familiemetadata) staan, dat hij vóór zijn eerste schrijfactie zette (hoofdstuk 6). Het item noemt de importjob, het begin, de geplande en de afgeronde datasets; de andere kunnen half geschreven zijn of ontbreken. Zo'n item telt als de vlag. Ook deze schrijvers zetten zo'n item, zonder job, vóór hun eerste schrijfactie in ClickHouse:

- een losse upload die naar ClickHouse schrijft: sleutel `upload-…`;
- een verwijdering van data van de familie die daar rijen wist of herschrijft: sleutel `deletion-…`. Dat is het verwijderen van een sample, van zijn SV's of van de familie, een PED-upload of Family Builder die de familie vervangt, en een structuurwijziging die haar data wist (hoofdstuk 6).

Ook die items tellen als de vlag. De melding bij `409` noemt dan „a single-file upload” of „a deletion of this family's data” die „did not finish”, en wat half geschreven kan zijn of ontbreken. Het ondertekende record noemt de upload of de verwijdering, uit de sleutel die het mee bevriest.

Staat er een vlag of een item dat de ondertekenaar niet erkende, dan volgt `409` (`gate = "import_incomplete"`) met de mislukte datasets, de importjob en elk item (`import_unfinished`). Eén erkenning geldt voor beide; de rapportpagina vraagt de reden in een aparte dialoog. Vlag en items worden mee bevroren. Zolang er een staat, toont elke familiepagina *Import incomplete*. Houdt de familie meerdere analyses, dan houdt een ondertekening van één analyse alleen haar eigen merktekens tegen en die van geen analyse: elke mislukking in de vlag en elk item noemt de analyse van zijn import (`analysis_type`; een losse upload of een verwijdering noemt er geen). Een mislukte `snv` van de long-read-import houdt de short-read-ondertekening dus niet tegen, hoewel ook dat pakket een `snv`-dataset heeft. Alleen een import van dezelfde analyse, of een upload, brengt zo'n merkteken opnieuw binnen.

Vlag en items hebben elk één vorm, en CoGA leest ze alleen in die vorm (hoofdstuk 6). Een vlag of item in een andere vorm leest het nooit als geen vlag, en ook niet als iets wat het niet zegt. De ondertekening faalt erop, zodat de poort dicht blijft. Elke familiepagina toont dan *Import incomplete* en noemt niets: de merktekens hebben niet de vorm die CoGA schrijft, de data van de familie kunnen ontbreken of half geschreven zijn, en ondertekenen faalt tot ze rechtgezet zijn. De frontend leest alleen de sleutels die hij toont (`importMarksFromMetadata` in `ImportIncompleteBanner.tsx`). Komen een weigering of een ondertekend record met merktekens in een andere vorm, dan zeggen de dialoog en de ondertekende versie dat ook, in plaats van iets te noemen.

Zo verdwijnen ze weer:

- De vlag verdwijnt pas als een import elke mislukte dataset opnieuw heeft geïmporteerd, of een losse upload ze opnieuw binnenbracht. Een latere mislukking houdt de vorige bij, elk met zijn importjob.
- Het item van een gestopte import wist alleen een import met `overwrite` die de datasets opnieuw importeert die de gestopte import niet afrondde, voor dezelfde samples en (bij de small variants) dezelfde bron.
- Het verwijderen van een sample in **Admin** haalt dat sample uit de vlag en uit het item van een gestopte import. Wat alleen dat sample noemde, valt weg: geen import of upload kan zijn data nog binnenbrengen (hoofdstuk 6).

**Een `overwrite` waarvan ook het terugzetten mislukte.** Mislukte een `overwrite` en daarna ook het terugzetten van de familie (anders dan door te weigeren zonder volledige back-up), dan kan elke dataset van de familie rijen verloren hebben, welke import of upload ze ook schreef. Daarom:

- noemt de vlag elke dataset van die import als mislukt, ook de gelukte;
- blijft het item van die import staan, met elke dataset die de familie in ClickHouse bevat (wat haar imports en losse uploads bijhielden in `imported_scopes`) en elke dataset van de import. Een dataset van een andere import of upload die alleen in Postgres staat (repeats, Paraphase, QC, fenotypes), noemt het niet: het terugzetten zet Postgres in één transactie terug en kan zo'n dataset dus niet half geschreven achterlaten;
- bevriest het snapshot zo'n item met `whole_family: true`, zodat de `409`, de dialoog en het ondertekende record het een terugzetting noemen die niet afraakte, niet een import die stopte.

De poort blijft dan dicht tot de hele familie opnieuw geïmporteerd is met `overwrite` (niet alleen wat mislukte), en wat een losse upload binnenbracht opnieuw geüpload is met `overwrite`; beide doet een beheerder (hoofdstuk 2). Elke import die met `overwrite` slaagt, en elke upload met `overwrite`, haalt uit het item wat hij opnieuw binnenbracht, voor dezelfde samples en bron. Een `update` haalt er niets uit (hoofdstuk 6).

**Waar in de code:** `sign_out_report` in `report_signout_service.py`; `import_incomplete_state` en `import_unfinished_state` in `signout_import_state.py`, die met `frozen_import_flag` en `frozen_unfinished_entries` de merktekens van de ondertekende analyse houden (`holds_mark` in `signout_scope.py`); in `family_package_registration.py` de vlag in `_flag_family_import_incomplete`, in `family_package_flags.py` het item in `ImportMark` (na een mislukt terugzetten in `whole_family_entry`), in `family_package_marks.py` wat een losse upload bijhoudt in `record_family_upload` en zijn merkteken in `FamilyWriteMark`; de melding in `frontend/src/components/ImportIncompleteBanner.tsx`, die `FamilyPageBanners.tsx` op elke familiepagina toont: in `FamilyPageHeader.tsx`, of in de eigen kop van de NIPT-pagina's, de viewers en de ROI-markerpagina. `frontend/src/__tests__/familyRouteBanners.test.tsx` loopt elke familieroute af en eist de waarschuwingen van poort 0, 3 en 3b.

### Poort 3b — een pakketmap die na de import wijzigde

Een familie heeft één pakketrecord per analyse waarvoor ze ingeladen werd (de monogene en de conventionele NIPT van elke zwangerschap hebben elk het hare). CoGA toont de reads (IGV), de signaalsporen en het QC-rapport van een analyse uit de pakketmap die haar record noemt, waar die map ligt. Elke zo'n map moet zijn zoals de referentielevering van haar analyse geïmporteerd werd: de levering waaruit de data van die analyse het laatst volledig ingeladen werden, als nieuwe familie of met overwrite (een update slaat de datasets over die de familie heeft, en behoudt de referentie); elke map wordt aan haar eigen referentie getoetst, nooit aan die van een andere analyse. Na de import volgt de importbewaker elke map (hoofdstuk 6; beslissingen van de eigenaar van 2026-11-11). Bij het ondertekenen neemt CoGA ook zelf de vingerafdruk van de map, alleen met stat en buiten de event loop.

- **Wat telt als wijziging:** een map die gewijzigd is (een bestand erbij, weg, of met een andere grootte of tijd), weg is, niet te lezen is (binnen 30 seconden, `SIGN_OUT_FOLDER_CHECK_SECONDS`, of helemaal niet), of een map waaruit CoGA niets toont (buiten elke importmap; ze wordt niet gelezen; in ontwikkeling zonder ingestelde importmappen telt elke lokale map, zoals voor de bewaker). Een map met meer bestanden dan een lijst bewaart, krijgt toch een vingerafdruk; een map te groot voor een vingerafdruk telt als gewijzigd. Een fout bij het lezen van de map is nooit een doorgang: ze telt als een map die niet te lezen is.
- **De weigering:** `409` (`gate = "package_source_change"`) met `package_source_changes`, één item per analyse waarvan de map wijzigde (de boodschap noemt elke analyse bij naam), elk met de analyse (`analysis_type`), de referentielevering, de naam van de map, de vingerafdruk waarmee ze geïmporteerd werd en die van nu, en wat er gevonden werd: `changed`, met de paden die erbij kwamen, verdwenen of wijzigden (elk lijstje tot 50 paden, met het aantal), of `gone`, de bronbestanden zijn niet meer beschikbaar; `found_at_sign_out` als de eigen controle van de ondertekening het vond vóór de bewaker.
- **Een waarschuwing, geen blokkade:** de ondertekenaar erkent ze met een reden (`acknowledge_package_source_change`), en ondertekenen blijft mogelijk. De wijziging wordt mee bevroren (REQ-TRACE-018; `TF-06`, gevaar H16).
- De wijziging wordt gelezen buiten elk savepoint: lukt dat lezen niet, dan stopt de ondertekening; de poort gaat nooit stilzwijgend open.
- **Wanneer ze verdwijnt:** als de map weer is zoals de referentie geïmporteerd werd, als een levering van dezelfde analyse met overwrite geïmporteerd wordt, of als de nieuwe levering van de map met een reden geweigerd wordt.
- **Een gearchiveerde map:** een verdwenen map die een superuser bevestigde als bewust gearchiveerd (`archived`) houdt de ondertekening niet tegen. Het snapshot bevriest ze, met wie, wanneer en waarom, en de familiepagina zegt dat de bronbestanden gearchiveerd zijn. Vindt een controle die map anders terug, dan waarschuwt de poort opnieuw.

**Waar in de code:** `sign_out_report` (`PACKAGE_SOURCE_GATE`) in `report_signout_service.py`; `package_source_changes_state` in `signout_import_state.py`; `package_changed_after_import.py` en `package_folder_sign_out.py`; de melding in `frontend/src/components/PackageSourceChangedBanner.tsx`, die `FamilyPageBanners.tsx` op elke familiepagina toont, één per gewijzigde map, met de analyse erbij.

### Poort 4 — geen onafgewerkte reviews

Een analist reviewt een repeatlocus en een Paraphase-regio per familie en assembly: tags (ook *Review*, *Exclude* en *Report*), een notitie en een classificatie op de eigen schaal van het type. Die staat naast de automatische status; de review wijzigt die status nooit (REQ-DIAG-009, beslissingen van de eigenaar van 2026-10-28 in `docs/repeat-paraphase-review-design.md`).

Is de review van een bevinding niet af, dan volgt `409` (`gate = "unreviewed_findings"`) met elke zo'n bevinding (`unreviewed_findings`: de soort, de variant, het locus of de regio, de redenen, en bij een repeat of Paraphase elk afwijkend lid met zijn status). De redenen:

- **Geen review** (`no_review`): een repeatlocus of een Paraphase-regio met een afwijkende call, of een diagnostische NIPT-kandidaat, zonder classificatie, tag of notitie; bij een dragerschapsscreening ook een small variant die onder *At risk* staat op de pagina *Carrier couple*, één keer, ook als beide partners ze dragen; of een doel van een conventionele NIPT met hoog risico, een onbesliste uitslag of geen uitslag, zonder beoordeling (hoofdstuk 8).
- **Beoordeeld op een andere uitslag** (`result_changed`): de beoordeling van een doel van een conventionele NIPT steunt op een andere uitslag dan die van nu.
- **Nog te bekijken** (`to_review`): een small variant, SV/CNV, repeatlocus of Paraphase-regio draagt nog de tag *Review*.
- **Wacht op validatie** (`awaiting_validation`): de tag *Send for validation* staat er zonder *Validated* of *Validation not confirmed*.
- **Niet bevestigd, toch gerapporteerd** (`validation_not_confirmed`): de bevinding draagt *Report* en *Validation not confirmed*.
- **Pathogeen volgens ClinVar, zonder review** (`clinvar_pathogenic`): een small variant van een analyse voor zeldzame ziekten, zonder classificatie, tag of notitie (hieronder).
- **Niet nagekeken in ClinVar** (`clinvar_not_checked`): die controle mislukte, of CoGA heeft geen ClinVar-release voor de assembly. De poort leest dat nooit als "geen".

Een uitgesloten bevinding (*Excluded*) is af: *Review* en *Send for validation* tellen er niet meer. Bij een small variant tellen de tags van zijn eigen review en die van zijn compound-het-paar. De regels:

- Afwijkend bij een repeat: de status *pathogenic*, *premutation*, *review* of *not assessed*, of een telling dicht bij een grens. Een grijze zone alleen telt niet.
- Afwijkend bij Paraphase: *pathogenic*, *carrier* of *review*.
- Van de NIPT-kandidaten tellen die van de de-novo-, de paternale en de recessieve view. De maternale view toont elk kwalificerend allel van de moeder, overgeërfd of niet; daarvan tellen alleen die die ClinVar pathogeen noemt.
- Kon de repeat- of Paraphase-sectie niet gelezen worden, dan staat dat in de lijst (`unreadable`).

**Pathogene ClinVar-varianten zonder review** (beslissingen van de eigenaar van 2026-12-23). Alleen bij een analyse voor zeldzame ziekten, de mitochondriale test inbegrepen; niet bij een dragerschapsscreening, een NIPT of een PGT. CoGA leest elk allel dat een aangedaan lid draagt (elk lid, als niemand aangedaan is) en dat de huidige ClinVar-release (waarschijnlijk) pathogeen noemt. Frequentie, kwaliteit, diepte of niveau sluit er geen uit: de regel noemt de dragers met genotype, reads en de filters die de call niet haalde. Een aangedaan lid zonder één small-variantcall staat vermeld als niet gecontroleerd; heeft niemand die gelezen wordt er een, dan is de controle niet gebeurd.

- **Genoemd:** met twee sterren of meer, in de genen van de gemarkeerde zoekopdrachten (hoofdstuk 8) of op het mtDNA. Zonder gemarkeerde zoekopdracht telt elk gen, en ook als CoGA de genen van een gemarkeerde panelversie niet meer heeft of de markeringen niet kon lezen; de melding zegt welk van de drie.
- **Alleen geteld, met de reden:** minder dan twee sterren; buiten de gemarkeerde zoekopdrachten; en één kopie in een gen dat alleen voor recessieve aandoeningen gekend is, zonder mogelijke tweede hit.
- **Een mogelijke tweede hit** in hetzelfde gen: een andere pathogene ClinVar-variant, een small variant volgens de grenzen van de preset *Compound het*, een beoordeelde variant die niet klasse 1 of 2 is, of een SV die het gen beschadigt en niet aantoonbaar op dezelfde kopie ligt. Eén aangedaan lid dat ze draagt, volstaat. Een ontbrekende call of een ontbrekende kwaliteit sluit niets uit. Konden de SV's niet gelezen worden, dan blijft de variant genoemd, met die reden.
- **Mogelijke nevenbevinding** (*possible secondary finding*): het gen staat op de ACMG SF-lijst (hoofdstuk 13), met haar versie en welke varianten ze vraagt te melden.

De melding zegt op één regel welke release gelezen werd, vanaf hoeveel sterren en in welke genen, en hoeveel varianten niet genoemd zijn. Een klasse, een tag (ook *Excluded*) of een notitie werkt een variant af; een variant die al om haar eigen tag in de lijst staat, staat er geen tweede keer.

De dialoog somt de bevindingen op met hun redenen; elke regel opent de review in een nieuw tabblad. De ondertekenaar werkt de reviews af, of erkent ze met een reden (`acknowledge_unreviewed_findings`). De lijst wordt bevroren in het record en het auditevent (REQ-TRACE-016; `TF-06`, gevaar H1). Het record bevat ook de reviews met een classificatie of *Report*, met hun bevroren calls en hun drift (`repeat_expansion_reviews`, `paraphase_reviews`, REQ-TRACE-017), naast alle calls van de secties `repeat_expansions` en `paraphase`: een review markeert een bevinding, ze neemt er geen weg.

**Waar in de code:** `sign_out_report` (`UNREVIEWED_GATE`) in `report_signout_service.py`; `unfinished_reviews.py`; `finding_reviews_for_record` in `finding_review_pg.py`; `known_pathogenic_variants` in `signed_record_known_pathogenic.py`, met de genen van de gemarkeerde zoekopdrachten in `marked_search_genes.py`, de recessieve genen in `gene_inheritance_fit.py` en de grenzen van een tweede small variant in `second_hit_small_variants.py`; de lijst in `frontend/src/pages/families/UnfinishedReviewList.tsx`.

### Wat een erkenning dekt

Een erkenning dekt precies de bevindingen die haar dialoog toonde. Elke `409` van poort 1, 2, 3, 3b en 4, en de bevestiging van poort 0c, geeft daarvoor `concerns_fingerprint` mee: een SHA-256 over de canonieke JSON (gesorteerde sleutels) van de poort en haar bevindingen zoals de `409` ze opsomt, elke lijst gesorteerd. De bevindingen per poort:

- drift: `drifted`, `structural_drifted` en `finding_drifted`;
- sample-QC: de vijf groepen (`failed_checks`, `unverifiable_checks`, `nipt_failed_checks`, `cnipt_concerns`, `warning_checks`);
- onvolledige import: `import_incomplete` en `import_unfinished`, elk zonder zijn `at` (de melding noemt het tijdstip; de jobs en de datasets zeggen welke mislukking het is);
- een pakketmap die na de import wijzigde: `package_source_changes`, elke wijziging die de poort doet waarschuwen (één per analyse), zonder `detected_at` (dezelfde wijziging later opnieuw gevonden is dezelfde bevinding);
- onafgewerkte reviews: `unreviewed_findings`;
- de PGT-indicaties: `indications`.

Er zit geen tijdstip in, en niets dat verandert terwijl de bevindingen gelijk blijven: dezelfde bevindingen geven dezelfde vingerafdruk. De dialoog stuurt de vingerafdruk terug met de erkenning (`drift_concerns_fingerprint`, `qc_concerns_fingerprint`, `import_incomplete_concerns_fingerprint`, `package_source_change_concerns_fingerprint`, `unreviewed_findings_concerns_fingerprint`, en met de bevestiging `indications_confirmation_fingerprint`). De ondertekening leest de poort opnieuw en vergelijkt. Ze krijgt:

- de vingerafdruk van de bevindingen van nu: de erkenning dekt ze;
- een andere (een bevinding kwam erbij, verdween of veranderde nadat de dialoog ze toonde): opnieuw `409`, met de bevindingen zoals ze nu zijn, hun vingerafdruk en `concerns_changed: true`. Er wordt niets geschreven (geen ondertekende versie, geen auditevent). De dialoog toont de bevindingen opnieuw, zegt waarom (*Nothing was signed out: the concerns changed after this dialog listed them …*), maakt het veld voor de reden leeg en vraagt een nieuwe reden, die hij met de nieuwe vingerafdruk stuurt;
- geen: `422`. De SPA (de webapp in de browser), de enige client, stuurt altijd de vingerafdruk die haar dialoog kreeg. Een waarde die geen SHA-256 in kleine hexadecimale letters is, weigert de validatie van het verzoek zelf (`422`).

Zo wordt een bevinding die opdook nadat de dialoog ze toonde, nooit ongezien mee erkend.

- Een poort zonder bevindingen vraagt geen vingerafdruk. Een erkenning van bevindingen die intussen verdwenen, erkent niets.
- De poorten worden in volgorde gelezen. Een wijziging bij een eerdere poort wordt daar eerst geweigerd; de erkenningen die al gegeven waren, gaan mee naar de volgende poging.
- Het auditevent van de ondertekening legt dezelfde vingerafdrukvelden vast, `null` voor een poort zonder bevindingen.
- Het snapshot bevriest de bevindingen zelf (de driftsecties, `sample_qc`, de importstatus, `package_source_changes`, de lijst van poort 4, de indicaties in `pgt_analysis`), en het auditevent de groepen van de sample-QC. Zo is elke vingerafdruk uit het record na te rekenen. Het snapshot bevat zelf geen vingerafdruk: de bevindingen die het bevriest, zijn die waartegen de ondertekening de vingerafdruk controleerde.

**Waar in de code:** `concerns_fingerprint`, `gate_refusal` en `refuse_unless_shown` in `signout_gates.py`; `ReportSignoutRequest` in `backend/app/schemas/traceability.py`; de dialogen in `frontend/src/pages/families/reportSignOut.tsx`.

### Een analyse ter ondertekening indienen

Een analist wiens analyse klaar is, dient ze in op haar live rapport (of op het NIPT-rapport): **Submit for sign-out**. Een supervisor ondertekent ze daar of stuurt ze terug met een reden (**Send back**). Indienen is niet verplicht (beslissing van de eigenaar van 2026-12-22): de ondertekening heeft geen indiening nodig, leest er geen en evalueert elke poort opnieuw.

- **De voorvertoning.** Vóór het indienen toont CoGA elke poort die de ondertekenaar nu zou moeten erkennen, met de controles erachter en elke bevinding waarvan de review niet af is. Het zijn de eigen poorten van de ondertekening over hetzelfde rapport (`read_signable_report`, `build_signout_gate_context`); wat geen erkenning doorlaat (poorten 0, 0b, een ongelezen verwant en een onvolledige PGT-indicatie), weigert dus ook de indiening. De voorvertoning erkent niets: ze draagt geen vingerafdruk.
- **Gewijzigd sinds de indiening.** De analyse blijft in de wachtrij als ze daarna wijzigt, met het tijdstip van de laatste wijziging: de laatste regel op het klinische auditspoor van de familie sinds de indiening, van die analyse of van geen analyse; van elke analyse, als de familie bij de indiening geen analyse had. Een wijziging van de status, de toegewezene of de nakijker telt niet mee; een ander doel van de familie wel, want het ondertekende dossier vermeldt het.
- **Op het spoor en per mail.** Elke indiening (`signout_submitted`, met de getoonde bezwaren) en elke terugzending (`signout_returned`, met de reden) is een regel op het klinische auditspoor, in dezelfde transactie. De nakijker van de familie krijgt een mail bij een indiening, de indiener bij een terugzending, behalve wie het zelf deed; de reden staat nooit in de mail.

De tabel `signout_submissions` houdt één rij per ingediende analyse; opnieuw indienen vervangt ze en de ondertekening van de analyse wist ze. De wachtrij (`GET /api/sign-out-queue`, **Sign-out queue** in het hoofdmenu) toont wat wacht en wat teruggestuurd werd in de projecten van de gebruiker, het langst wachtende eerst, zonder een poort te evalueren.

**Waar in de code:** `backend/app/services/signout_submissions.py`, `signout_submission_pg.py`, `signout_submission_mail.py`; `backend/app/routers/families_submissions.py`, `signout_queue.py`; `frontend/src/pages/families/SignoutHandover.tsx`, `frontend/src/pages/reports/SignoutQueuePage.tsx`.

## Het bevroren snapshot

| Veld | Inhoud |
| --- | --- |
| `record_format` | Het formaat waarin het record geschreven is: `coga-signed-record/1` |
| `family_id`, `assembly` | De familie en de referentie-assembly |
| `family_purpose` | Waarvoor de familie in CoGA staat (hoofdstuk 8, *Alleen patiënten*): `patient`, `control`, `eqa` of `training`. De ondertekende weergave van een dossier dat niet van een patiënt is, zegt dat bovenaan |
| `analysis_type` | De analyse die het record afsluit; `null` voor een familie die er geen houdt, waarvan het record de hele familie dekt (zie *Eén ondertekening per analyse*) |
| `request_id` | Het aanvraagnummer van het labo waarop de analyse antwoordt (tabel `family_analysis_requests`); `null` als CoGA er geen had. Het hoort bij de analyse, niet bij de familie: een short-read- en een latere long-read-analyse zijn twee aanvragen. Het pakket geeft het (`request_id`), of een analist vult het in op een familiepagina (`PUT /api/families/{family_id}/request`). De ondertekende weergave vermeldt het, en het dashboard vindt de familie erop (REQ-TRACE-026) |
| `modules` | Het volledige annotatie- en referentiemanifest, per modaliteit |
| `software` | De build die het snapshot maakte (`app_version` en `git_sha`) |
| `drift` | Het aantal gecontroleerde classificaties van small variants en de lijst met drift (ook `no_snapshot`), met per drift wat verschoof |
| `structural_drift` | Hetzelfde voor de classificaties van SV's en CNV's |
| `sample_qc` | De volledige sample-QC, met de eigen kinship van de PGT-pipeline voor elk paar en de contaminatieschatting van elk sample, met haar aantal sites en haar zin (hoofdstuk 8) |
| `sequencing_qc` | De sequencing-QC per analyse die het record houdt (`analyses`): de profielen waaruit de grenzen gelezen werden, in volgorde (`profiles`), per metriek de grens met het profiel waaruit ze kwam (`thresholds`: `warn_value`, `error_value`, `profile_key`), en per sample de waarden en oordelen (`samples`). Het record van een analyse houdt haar eigen QC en die van een pakket dat geen analyse noemde; dat van een familie met één analyse of geen houdt die van elke analyse. Konden de grenzen niet gelezen worden, dan is `analyses` leeg en geeft `unavailable` de reden |
| `import_incomplete` | Leeg (`null`) als de data volledig geïmporteerd is; anders de mislukte en de gelukte datasets, het tijdstip, de importjob, per mislukte dataset zijn job (`failed_jobs`) en de analyses van zijn mislukkingen (`failed_analysis_types`) |
| `import_unfinished` | Leeg (`{}`) als geen import halverwege stopte; anders de items van poort 3: per import de job, het begin, de analyse (`analysis_type`), de datasets en welke afgerond waren; na een niet afgeraakte terugzetting van een `overwrite` elke dataset die opnieuw geïmporteerd moet worden, geen afgerond; voor een losse upload of een verwijdering geen job, onder `upload-…` of `deletion-…` |
| `package_source_changes` | Een lijst, één item per analyse van de familie (één pakketrecord per analyse) waarvan de pakketmap waaruit CoGA haar bronbestanden toont, niet meer is zoals haar referentielevering geïmporteerd werd, in de volgorde van de analyses; leeg (`[]`) als elke map nog zo is (of de familie niet uit een levering kwam). Elk item noemt de analyse (`analysis_type`, de sleutel van haar pakketrecord) en de wijziging zoals poort 3b ze opsomt, met wanneer de bewaker ze vond (of `found_at_sign_out`), en bij een als bewust gearchiveerd bevestigde map `archived` (wanneer, door wie en waarom). De controle na het ondertekenen vergelijkt de lijst zonder `detected_at` en `found_at_sign_out` (REQ-TRACE-018) |
| `reported_variants` | Elke gerapporteerde small variant met klasse, de aandoening waarvoor ze geldt (`classified_for`, hoofdstuk 10), criteria met hun notities en publicaties, tags, notitie en bevroren bewijs. Gerapporteerd is een variant waarvan de eigen review of die van haar compound-heterozygoot paar de tag `report` draagt: de regel van de reviewtagfilter, waarmee ook het live rapport en *Show reported* in de kop van de NIPT-pagina ze tonen. Rapporteert een variant haar paar, dan staat ook die paarreview erbij (`compound_het`: de partner, het gen, de classificatie, de tags en de notitie van het paar, en de fase) |
| `reported_structural_variants` | Elke gerapporteerde SV of CNV met classificatie en aandoening, CNV-criteria, tags, notitie en bevroren bewijs |
| `class_shown` (in elke variant van de twee secties hierboven) | De klasse die de review van de variant toont, volgens de ene regel van de familiepagina (`review_pg_utils.review_class_label`: een kaal klassewoord in de tekst, anders de zwaarste ACMG-klassetag, anders de tekst); `null` als ze er geen toont. De backend berekent ze bij het ondertekenen uit de bewaarde review, nooit uit het verzoek. Een small variant bevriest ook haar classificatietekst zoals bewaard (`classification`), net als een SV. Het ACMG-record en de CNV-score blijven ernaast staan, zodat een klasse die de analist boven de ACMG-score koos, die score in het record houdt |
| `classified_by`, `classified_at` (in elke variant van de twee secties hierboven) | Wie de variant het laatst classificeerde, en wanneer (hoofdstuk 10); `null` als de review geen klasse en geen scoring heeft. De ondertekende weergave zegt het ook als de ondertekenaar zelf classificeerde; CoGA weigert er geen ondertekening voor (REQ-TRACE-027) |
| `record_statement` | De zin die zegt wat het record is: de analytische ondertekening, waarnaar het EPD verwijst via de rapportcode |
| `members` | Elk lid waarvan de analyse het sample las (niet een lid dat alleen het pakket van een andere analyse noemt), in de volgorde van de familie: het sample-ID, de rol, het geslacht, de status (`clinical_status`), het weefsel waaruit het DNA genomen werd (`tissue`, uit de vaste lijst van `sample_tissue.py`; leeg als er geen genoteerd is) en de andere samples van dezelfde persoon die de analyse las (`same_individual_as`). Wie in meer weefsels bemonsterd werd, is meer leden, zodat het record zegt van welk sample, van welk weefsel, elk genotype en elke call is. Elke familie heeft deze sleutel, zodat een weefsel, rol, geslacht of status die na het ondertekenen gewijzigd werd, of een koppeling als hetzelfde individu die erbij kwam of verdween, als wijziging telt (REQ-TRACE-007) |
| `clinical_question` | Wat de analyse gevraagd werd (`signed_record_question.py`): in `phenotypes` de HPO-termen van elk lid dat de analyse las, met nummer, naam en status (`present`, `absent` of `unknown`), waarop de rangschikking, PP4 en PS2 steunen; in `indications` elke indicatie van de familie met haar regio (`roi_query` zoals ingegeven, `roi` zoals gevonden op de assembly), het overervingsmodel, wat ze van de donor van de embryo's stelt (`clear_donor`) en de status van elk lid. Beide lijsten zijn leeg als er niets genoteerd is, en de ondertekende weergave zegt dat. De vrije tekst bij een HPO-term staat er niet in (REQ-TRACE-027) |
| `variant_descriptions` | Elke gerapporteerde variant zoals de analist ze zag (`signed_record_variants.py`), één per callset of caller. Small variant: de positie, het gen, het transcript (en of het MANE Select is), HGVS g. (VEP's HGVSg, `null` als de annotatie er geen heeft), c. en p., de consequentie, en per sample het genotype met diepte, GQ, allel-dieptes en allelfractie. SV of CNV: het type, de kopiewijziging (verlies of winst), de positie, de lengte, de genen die de annotatie noemt (`annotated_genes`), waar ze ligt tegenover de transcripten van de assembly en de genen die ze daarop overlapt, in de volgorde waarin haar kaart ze rangschikte, elk met de exonen of het intron op het transcript waarop het gelezen werd (`gene_location` met `location` en `genes`, `null` zonder transcripten), de cytoband, de caller, en per sample het genotype en het kopieaantal. Wat haar kaart ernaast toonde: de ISCN-code (`iscn`), de gekende CNV-regio's die haar verlies of winst raakt (`known_cnv_regions`, `null` zonder klinische CNV-kennisbank), en bij een segment-call van WisecondorX of QDNAseq wat haar draagt: per sample de log2-ratio (`log2_ratio`), het segment tegen het niveau waartegen het gelezen werd, met het geslacht op chrX of chrY (`segment_calls`), en de grenzen die de call maakten, elk met zijn profiel, van een beheerder of voorlopig (`segment_call_bounds`) (REQ-TRACE-007) |
| `second_hits` | De paren van gerapporteerde varianten die de twee kopieën van één gen raken, of kunnen raken, waarvan er één een SV is (`signed_record_second_hits.py`; hoofdstuk 8): per paar het gen, de twee varianten (`variant`, de SV, en `partner`), de fase (`trans` of `unknown`) en waarop die steunt (`phase_evidence`). `cut_offs` geeft de grenzen die beide haalden, en is leeg (`null`) als er geen paar te zoeken was: geen SV naast een andere gerapporteerde variant, of geen aangedaan lid. Een frequente SV van klasse 4 of 5 telt hier alleen door de review van deze analyse, zodat het record voor elke lezer hetzelfde is (REQ-DIAG-003) |
| `unreported_pathogenic` | De varianten van klasse 4 en 5 zonder *Report* (`signed_record_unreported.py`), small variants en SV's: elk met zijn naam (gen en HGVS, of type, positie en genen) en zijn klasse. Bij een dragerschapsscreening alleen die welke de koppelregel houdt (in een gen waarin beide partners er een dragen, of X-gebonden; REQ-CARR-002) of niet kan beoordelen, met het aantal dat maar één partner draagt (`one_partner_only`) (REQ-TRACE-031) |
| `marked_searches` | De zoekopdrachten die voor de analyse gemarkeerd werden (hoofdstuk 8), de vroegst gemarkeerde eerst, zoals ze bij de ondertekening luiden: de naam, de filters en de volgorde, wat ze lazen (assembly, genpanel met versie, ClinVar-release, CNV-kennisbank, fenotype, leden zonder calls, labels van de tags), het aantal varianten van toen, wie ze markeerde en wanneer, en of de varianten of de stamboom van de familie sindsdien wijzigden. Een lege lijst als er geen is. Er wordt niets opnieuw gezocht (REQ-TRACE-032) |
| `gene_panels` | Elke genpanelversie die de zoekopdrachten van de analyse toepasten: naam, id, lokale versie, aantal genen, bron en de release van de bron (PanelApp's versie van het panel, of de Monarch-release van het Mendeliome), wanneer CoGA die release importeerde, en wanneer, door wie en in een zoekopdracht van welke analyse ze het eerst werd toegepast (REQ-CARR-003) |
| `known_pathogenic` | Alleen bij een analyse voor zeldzame ziekten (`signed_record_known_pathogenic.py`): de controle op pathogene ClinVar-varianten van poort 4. De release, de sterren, wie geen small-variantcall heeft en dus niet gecontroleerd is (`without_calls`), waarom elk gen telde als dat zo is (`every_gene`), elke genoemde variant met haar dragers, ClinVar, mogelijke tweede hit, plaats op de ACMG SF-lijst en of ze beoordeeld werd, en hoeveel er niet genoemd zijn, per reden (`left_out`). Zo toont ook een negatieve analyse dat de controle gebeurde (REQ-TRACE-016) |
| `reference_data` | Naast de modules: per bron van de genreferentie de release en checksum die antwoordden voor de genen van de gerapporteerde varianten (van een SV: de genen die de annotatie noemt en de genen die ze overlapt), de klinische CNV-kennisbank (bron, de release die de bron vermeldt, en wanneer ze geladen werd), en de ClinVar-release die CoGA laadde (de release, het bestand met zijn SHA-256, de bron, wanneer ze geladen werd en het aantal rijen) |
| `repeat_expansions` | Elke TRGT-call van de samples (`signed_record_findings.py`), met de status die CoGA er bij het ondertekenen aan geeft, naast een pathogene status wat de allelen zeggen bij de overerving van het locus (`inheritance_reading`, hoofdstuk 8), bij een kind of de allelen bij de ouders passen (`parental_fit`) en bij welke ouder elk allel past (`parents`), de allelen, de drempels erachter en de catalogus (aantal loci, bronnen en een digest van de drempels). Per allel de geclassificeerde telling (`repeat_count`: die van TRGT met de telcorrectie van QA) en die van TRGT (`trgt_repeat_count`), met de waarschuwing dicht bij een grens zoals de repeatpagina ze toont (`count_unit_warning`: de telling, per kant de dichtstbijzijnde telling binnen de marge met een andere status, en de marge; leeg zonder waarschuwing). Per allel ook waarop de telling rust, zoals TRGT het geeft: de lengte met haar spreiding (`bp_length`, `length_range`), de overspannende reads (`support_reads`), de zuiverheid en de methylatie (`purity`, `methylation`). Per locus de telcorrectie van QA zoals `repeat_locus_count_units` ze hield (`count_units`: de correctie `count_offset`, de reden, wie en wanneer; zonder register `count_offset: 0` en de rest leeg). En de marge die gold (`count_unit_margin`), en de loci die geen antwoord gaven, met bij wie en waarom (`unanswered`, hoofdstuk 8; leeg zonder een call) |
| `paraphase` | Elk Paraphase-resultaat van de samples (`signed_record_findings.py`), met de status die CoGA er bij het ondertekenen aan geeft, de kopieaantallen, de statusregel en kopie-norm van de regio en de catalogus (aantal regio's en een digest). Daarnaast de regio's die geen antwoord gaven (`unanswered`) |
| `mitochondrial` | De mtDNA-analyse zoals de mtDNA-pagina ze toont (`signed_record_mito.py`; hoofdstuk 8). Per lid dat de analyse las: het weefsel, de haplogroep, de chrM-diepte waarop de QC oordeelde met haar bron (`depth_source`), het gelezen deel van chrM, de contaminatie en het QC-oordeel met zijn notities, met de grenzen waarop het steunt (`limits`). Van elke gerapporteerde mtDNA-variant het niveau in elk sample met zijn 95%-interval en de reads, de maternale overerving, en of ze tussen weefsels verschilt of van moeder op kind stijgt. Daarnaast de structurele varianten van chrM, gerapporteerd of niet. Elke familie heeft deze sleutel; zonder mtDNA-data is `samples` leeg. Het is geen gate |
| `carrier_couple` | Alleen bij een dragerschapsscreening: wat de twee partners samen dragen, zoals de pagina *Carrier couple* het toont (`couple_screen.py`; hoofdstuk 8). De naam en de versie van het panel, de vaste criteria, wat er bij elke partner niet gelezen is, de genen onder *At risk*, *To assess* en buiten het panel, elk met de bevindingen per partner en waarom ze tellen of niet, en de genen die een review eruit haalde. Weigert de pagina het koppel, dan staat haar zin in het record. Het aantal andere families met een SV wordt niet vergeleken (REQ-CARR-005) |
| `pgt_analysis` | Alleen bij een PGT-familie (een familie met een embryo): de PGT-analyse bij elke indicatie van de familie, zoals de familiepagina ze toont (`pgt_analysis.py`, `GET /families/{id}/pgt-analysis`). Per indicatie bevat het de ROI en het venster van gelezen haplotypeblokken (de ROI en 1 Mb aan elke kant), het overervingsmodel, de donor die ze zonder de aandoening noemt, als de indelingen die lezen (`clear_donor`), de rol, het geslacht en de status van elk lid voor die indicatie, met van welke persoon het een staal is (`person_id`), of het de vader of de moeder van de embryo's is (`parent_side`), de stalen van zijn ingevulde ouders (`parents`), of het ook een verwant van hun andere ouder kan zijn (`open_sides`) en of de twee ouders verwant zijn (`parents_related`), het ziekte-haplotype bij de ROI (of dat er geen gevonden werd), de leden waarop het steunt en die een poort niet halen (`gated_members`: die waaruit het gelezen wordt, en bij X-gebonden recessieve overerving die van wie de X toont dat de andere X van de moeder, of die van de vader, vrij is), de kinderen en andere verwanten die niet gebruikt werden omdat hun markers hun blok niet bevestigen, met de reden (`unused_relatives`), en de fasecorrecties van de ouders vlak bij de ROI. Per embryo: het geslacht; de indeling (geen bij een indicatie zonder ROI of zonder overervingsmodel dat de haplotypes volgen); of een *Uninformative* aan de eigen ontbrekende data ligt; de ouderkanten waarop de statussen niet zeggen dat zijn homoloog vrij is van de aandoening (`undecided_sides`); beide indelingen als een X-gebonden recessieve indeling van een niet ingevuld geslacht afhangt; de homologen die het embryo bij de ROI draagt, met hun blokken; de blokgrenzen binnen 250 kb van de ROI (recombinaties); de faserings-QC bij de ROI zoals de ROI marker review ze telt over hetzelfde venster (informatieve sites, Mendel-fouten en hun graad, de sites per ouderkant, in totaal en links en rechts van de ROI apart); het oordeel over die QC tegenover de drempels van `pgt_embryo_qc.py` (`qc_verdict`: gehaald; niet gehaald, met elke maat, haar waarde en de drempel; of niet geteld, wat geen geslaagde QC is), met de ouderkanten waarvan de markers getoetst werden; de ouderkanten waarop een poort de indeling tegenhoudt (`mixed_homologs`, `markers_off_block`, `sides_without_markers`); en het aantal gelezen blokken met een SHA-256-digest ervan. Per embryo daarna de gecombineerde indeling (`combined`): de indelingen bij de indicaties samen gelezen, de slechtste wint, met de indicaties waarvan het de indeling is. En per embryo de winsten en verliezen van meer dan 10 Mb (`copy_number`, REQ-PGT-015): elke wijziging met de call van elke caller, het aantal kortere calls, de grenzen waarmee ze gemaakt werden met hun profiel en het deel van de cellen dat daaruit volgt, en de chromosomen die niet gelezen werden; of de zin dat ze niet gelezen konden worden. Dan de eigen lezing van de PGT-pipeline van de haplotypes van de aangedane ouder (`pipeline_reading`), als bewijs dat geen indeling leest. Daarbij de invoer: het haplotypebestand van elk lid en wanneer het geladen werd, de afstanden die de waarschuwingen gebruiken en de QC-drempels die golden (`rules.qc_thresholds`) (REQ-PGT-005). Een familie zonder embryo heeft deze sleutel niet; een monogene NIPT-familie alleen als een van haar embryo's eigen haplotypeblokken heeft (`embryo_has_haplotype_blocks`). De import leest een kind van onbekend geslacht met een onbekende of niet-aangedane status als embryo (zoals een NIPT-PED de foetus meestal geeft), en de NIPT-trio neemt dat embryo als foetus. De foetus heeft geen sequencingkolom en dus geen blokken |
| `nipt` | Alleen bij een monogene NIPT-familie (`signed_record_nipt.py`), van de monogene NIPT van één zwangerschap: de analyse (`analysis`); de trio, met de foetussen van de zwangerschap (`samples.fetuses`); bij een meerling de noot daarover (`multiple_pregnancy_note`, anders leeg); de foetale fractie met interval, aantal sites, mediaan per site en oordeel; het de-novovenster; de categorieën; de filtertrechter en waarom cfDNA-calls de kwaliteitsfilter niet haalden; de kwaliteitscontroles met hun oordeel en de zin die het uitlegt (de QC-gate op de verwachte foetale reads met de grens die ze toepaste, vaderschap, het foetale geslacht uit beide signalen, het plasmasample; `nipt_quality_checks.py`, dezelfde oordelen als op de NIPT-pagina); de dekking van elke capture-target en elk gen met een zwak target; zonder dekkingstabel per target de notities van de dekkingscontrole (`coverage_notes`, zie *De notities van de NIPT-dekkingscontrole*); elke variant met de tag `report` (op haar eigen review of op die van haar paar) zoals de NIPT-variantlijst hem classificeert (categorie, reads, kansen, vlaggen, zijn terugkeer in de andere cfDNA-samples van de assay, en voor een de-novokandidaat in het foetale venster zijn triage); elke gerapporteerde variant die de analyse niet classificeert, met de reden; de recessieve foetale status van hun genen met haar kansen, zoals de recessieve weergave ze over *Show reported* berekent; en waarmee de analyse liep (de dekkingstabellen, de artefactenlijst met een digest van haar allelen, en het model) |
| `cnipt` | Alleen bij een familie met ccnv-output (`signed_record_cnipt.py`), van de conventionele NIPT van één zwangerschap: de analyse (`analysis`), de foetussen van de zwangerschap (`fetuses`), bij een meerling de noot daarover (`multiple_pregnancy_note`), en per maternaal plasma dat haar pakket noemt het resultaat zoals de cNIPT-pagina het toont. Het bevat de status (zonder resultaat met de redenen), het oordeel per doel met de redenen, of de claim het doel dekt (`claimed`) en de beoordeling door de analist (`assessment`), de bevindingen met de waarden van ccnv en hun namen (banden, genen met de release van het dosisbestand van ClinGen, bekende CNV-regio's; hoofdstuk 8), de foetale fracties, het foetale geslacht, de call van de geslachtschromosomen, de detectiegrenzen en de waarschuwingen. Daarnaast de grenzen die de regel toepaste, elk van QA of voorlopig, en de invoer: een digest van het QC-object zoals de import het bewaarde, het aantal gelezen segmenten met hun digest, en de segmentbestanden met hun rijen en laadtijd |
| `coverage_tracks` | Elk dekkingsspoor van de leden, per sample en caller (`web` voor een dekkings-BED, uit een upload of een pakket; `wisecondorx`, `qdnaseq`, `hificnv`), met wat het bevat: `read_depth`, `log2_ratio` of `unknown`, volgens de ene regel van de dieptelezers (`coverage_read_depth.coverage_track_content`): bij een dekkings-BED wat ze bij het laden verklaarde, bij een andere caller wat de transformatie van zijn import ervan maakte. Per bestand de naam, het aantal rijen, wanneer en waarvandaan het geladen werd (`upload` voor een losse upload, `package` voor een pakketimport; leeg als het record het niet zegt), met die verklaring of transformatie (beslissing van de eigenaar van 2026-10-20). Alleen een spoor met leesdiepte wordt als diepte gelezen (de mtDNA-dekking en haar oordeel `mtdna.mean_depth`, de NIPT-dekkingscontrole zonder tabel per target); het record zegt dus op welk soort dekking een dieptecontrole steunde. Elke familie heeft deze sleutel, zonder dekkingsspoor als `{"tracks": []}`, zodat een spoor dat na het ondertekenen geladen wordt als wijziging telt. De dekkingstabellen per target van een NIPT-familie zijn een ander spoortype en staan in `nipt`, net als de notities van de NIPT-dekkingscontrole over deze sporen (`nipt.coverage_notes`) |
| `gene_coverage` | Hoe diep elk lid gelezen is over de genen van de toegepaste panels, zoals de pagina *Gene coverage* het toont (hoofdstuk 8; beslissing van de eigenaar van 2026-12-22): de grenzen met hun QC-profiel, het aantal genen, en per lid met een diepte per gen het bestand, hoeveel genen beoordeeld zijn, elk deels beoordeeld gen met zijn diepte en de niet beoordeelde genen. Leden zonder zo'n diepte (`without_depth`) en panelversies waarvan CoGA de genen niet meer heeft (`missing_panels`) staan erbij. Elke familie heeft deze sleutel. Het is geen gate |
| `package_intake` | Per analyse waarvoor de familie ingeladen werd, in `deliveries` en in de volgorde van de analyses: het geleverde pakket waaruit de laatste pakketimport van die analyse kwam, zoals haar pakketrecord het noemt (`delivery` in `families.metadata.package_imports`): de analyse (`analysis_type`), het id, de run van de pipeline, de SHA-256 van het pakketbestand van de pipeline, de vingerafdruk van de pakketmap, de geïmporteerde revisie en de SHA-256 van het geïmporteerde pakket. Daarbij elke correctie die vóór de import in CoGA aan dat pakket gemaakt werd (`import_delivery_revisions`), in volgorde van revisie: elk gewijzigd veld met zijn pad (`members.PROBAND.sex`), zijn soort (`pipeline_used` voor geslacht, ouders en koppels, waarmee de pipeline rekende; anders `laboratory`) en zijn waarde ervoor en erna, met de reden, wie en wanneer (beslissing van de eigenaar van 2026-11-10). Elke familie heeft deze sleutel, als `{"deliveries": []}` voor een familie waarvan geen analyse het laatst uit een levering ingeladen werd, zodat een import na het ondertekenen als wijziging telt. De familiepagina toont dezelfde correcties, één melding *Corrected at intake* per gecorrigeerde levering, met de analyse erbij |
| `repeat_expansion_reviews`, `paraphase_reviews` | Elke review van een repeatlocus of een Paraphase-regio in de assembly van de familie die een classificatie of de tag *Report* draagt: de sleutel, de classificatie met haar label, de tags, of ze gerapporteerd is, de notitie, wie ze het laatst bewaarde en wanneer, de calls die ze bevroor, en of die nog de calls van de familie zijn (`drift`) (REQ-TRACE-017) |
| `finding_review_drift` | Hoeveel van die reviews getoetst werden, en elke review waarvan de calls veranderden, er niet meer zijn of niet te vergelijken zijn; poort 1 telt ze mee (REQ-TRACE-015) |
| `unreviewed_findings` | De lijst van poort 4: elke bevinding waarvan de review niet af was, met de redenen, bij een repeat of Paraphase elk afwijkend lid en zijn status, en een sectie die niet gelezen kon worden (REQ-TRACE-016) |
| `version`, `generated_at`, `signed_out_by` | De versie, het tijdstip en de ondertekenaar |
| `outcome` | Wat de ondertekenaar besloot (`signout_outcome.py`): de code (`code`), de woorden die de dialoog toonde (`label`), wat er niet bij paste (`contradicted_by`) en de reden (`reason`); `null` voor een PGT en een conventionele NIPT (REQ-TRACE-031) |
| `amendment` | Welke ondertekende versie van de analyse deze wijzigt (`version`, `report_code`) en waarom (`category`, `reason`); `null` voor de eerste versie van een analyse |
| `acknowledged_drift`, `acknowledged_qc`, `acknowledged_import_incomplete`, `acknowledged_package_source_change`, `acknowledged_unreviewed_findings` | Of de ondertekenaar de bevindingen van poort 1, 2, 3, 3b en 4 erkende. Alleen `true` als die poort zonder erkenning zou weigeren |
| `indications_confirmed` | Of de ondertekenaar de PGT-indicaties bevestigde (poort 0c); `false` voor een record zonder de PGT-embryocalls |
| `drift_acknowledgement_reason`, `qc_acknowledgement_reason`, `import_incomplete_acknowledgement_reason`, `package_source_change_acknowledgement_reason`, `unreviewed_findings_acknowledgement_reason` | De reden van elke erkenning; leeg (`null`) zonder erkenning |

De secties van `members` tot `package_intake` leest `signed_record_sections.py`, elk in een eigen savepoint (een deel van de transactie dat apart kan mislukken).

- Een sectie van één toepassing (`carrier_couple` bij een dragerschapsscreening, `pgt_analysis` bij een PGT-familie, `nipt` bij een monogene NIPT-familie, `cnipt` bij een familie met ccnv-output) noemt die toepassing in haar `RecordSection` (`application="couple"`, `application="pgt"`, `application="nipt"`, `application="cnipt"`). Ze wordt alleen voor zo'n familie gebouwd: een andere familie heeft die sleutel niet.
- De controle (`sign-out-check`) vergelijkt zo'n sectie als het record of de huidige data van de familie ze heeft (heeft maar één van beide ze, dan is dat een wijziging); hebben geen van beide ze, dan niet.
- Een sectie die niet gelezen kan worden, wordt bevroren als `{"unavailable": "…"}` met een vaste zin, nooit als lege sectie, en staat in `not_captured`. De tekst van de fout zelf, die waarden kan citeren, wordt niet bevroren.

**De genpanels.** Zonder eigen registratie zou niets bijhouden welk panel een zoekopdracht toepaste: de HTTP-toegangslog bewaart standaard alleen de sleutels van de query (`AUDIT_LOG_QUERY_STRING_MODE=keys`), schrijft in batches na het antwoord en kan uitgeschakeld worden. Daarom schrijft een zoekopdracht van de familie die een panel toepast, vóór ze draait, een klinisch auditevent `panel_applied`, de eerste keer dat een zoekopdracht van die analyse die versie van het panel toepast. Dat geldt voor de lijsten van small variants, SV's en NIPT-varianten en hun CSV-exports, de diagnostische kandidaten van het NIPT-rapport, de NIPT-dekking en een panel dat op de pagina *Gene coverage* gekozen wordt. Het event bevat het id, de naam, de lokale versie, het aantal genen en de release van de bron, en in `metadata` de analyse waarvan de zoekopdracht de data leest.

- Dezelfde versie opnieuw in dezelfde analyse schrijft niets; een nieuwe versie (elke versie wordt gearchiveerd) of een nieuwe PanelApp-versie met dezelfde genen wel.
- Het record en de pagina *Gene coverage* van een analyse lezen de panels van haar eigen zoekopdrachten, nooit die van een andere analyse. Een zoekopdracht die een van meerdere analyses moet noemen en er geen noemt, wordt geweigerd en legt niets vast.
- Een panel uit een zoekopdracht van geen enkele analyse (de familie hield er nog geen, of geen van haar analyses houdt data van die soort) staat in het record van elke analyse, en de ondertekende weergave zegt dat (*in a search not tied to one analysis*). Zo verdwijnt geen toegepast panel.
- De controle loopt een tweede keer onder het slot van de auditketen van de familie, zodat twee gelijktijdige zoekopdrachten het panel één keer vastleggen.
- Lukt het schrijven niet, dan faalt de zoekopdracht.
- Een panel in de variant explorer, die over families heen zoekt, wordt voor geen familie vastgelegd (`panel_use_audit.py`).

**De embryo-indeling.** De backend maakt ze (`pgt_embryo_calls.py`), en alleen de backend: de haplotypesporen tekenen de risicobaan en de risicostatus per lid uit hetzelfde antwoord (`haplotypeIndicationRisk.ts`). De gevallen van `backend/tests/fixtures/pgt_embryo_call_cases.json` leggen de regels vast (`test_pgt_embryo_calls.py`). De familiepagina en het live rapport tonen de indeling die de backend geeft, met de winsten en verliezen van elk embryo ernaast, en de ondertekening bevriest datzelfde object: het record bevat de indeling die de analist zag, gemaakt door één implementatie uit opgeslagen data. De controle vergelijkt de sectie helemaal: een QC-oordeel of drempel die sindsdien veranderde, telt als een wijziging.

**De klasse die elke gerapporteerde variant toont** (`class_shown`, met de classificatietekst ernaast; beslissing van de eigenaar van 2026-11-10). Het live rapport en de ondertekende versie tonen die klasse, *Not classified* als er geen is, en ernaast de ACMG- of CNV-score als die een andere klasse geeft (*VUS - class 3 (ACMG score: Likely pathogenic - class 4 · 8 pts)*); beide gebruiken `ReportClassification.tsx`. De motivatie noemt dan de klasse van de criteria apart van de getoonde klasse. De controle vergelijkt de getoonde klasse: een klasse die sinds de ondertekening veranderde, telt als een wijziging, ook als alleen de tekst van een small variant veranderde (*VUS* naast de tag van klasse 4 herschreven als *Likely benign*).

**De repeat-expansies en de telcorrectie.** Tellingen, statussen, waarschuwingen en het register van QA met zijn telcorrectie (hoofdstuk 8) spreken elkaar in het record nooit tegen: de familietabel leest het register in dezelfde query als de calls, en `signed_record_findings.py` bevriest precies dat register. Een correctie die na het ondertekenen vastgelegd of gewijzigd wordt, telt als een wijziging van `repeat_expansions`.

**De notities van de NIPT-dekkingscontrole.** Zonder dekkingstabel per target leest de dekkingscontrole van de NIPT-pagina de dekkingssporen van het plasma, en noemt ze elk spoor dat ze niet als diepte leest, met de reden (hoofdstuk 8). De sectie `nipt` bevriest die notities woord voor woord (beslissing van de eigenaar van 2026-10-28), zoals de NIPT-pagina ze toont, met waarvoor de controle liep (`coverage_notes`: `gene` en `panel`, beide leeg, de `regions` en de `notes`). De ondertekende versie toont zo de notities die de analist zag, geen later herberekende.

- De controle hangt af van het gen of panel van de zoekopdracht op de NIPT-pagina, dat de ondertekening niet meekrijgt. Ze draait dus met de code van de pagina (`nipt_service.nipt_coverage_notes`) zonder gen of panel, over de ROI van de familie, zoals `target_coverage` de controle van elke capture-target bevat. Zonder ROI loopt de controle over geen regio en noemt ze niets. Met een dekkingstabel per target is `coverage_notes` `null`, want dan leest de controle de targets.
- De ondertekende weergave toont de notities onder *Coverage tracks not read as depth*, met waarvoor de controle liep (*The coverage check ran without a gene or panel, over the family’s region of interest …*).
- De controle vergelijkt de sectie helemaal, de notities (ook als `null`) inbegrepen. Een spoor dat sindsdien geladen, verklaard of verwijderd werd, of een gewijzigde ROI, die de notities of de regio veranderen, telt als een wijziging.

**Een sectie toevoegen** vraagt vier stukken: een builder in `signed_record_sections.py` (deterministisch, JSON-veilig, in `RECORD_SECTIONS` en `build_record_sections`); het lezen in `signedReportRecord.ts` (`recordSection`, via het gegenereerde type) met een label in `REPORT_SECTION_LABELS` (`reportContentSections.ts`); het tonen in `SignedFamilyReport.tsx` (een component in `SignedAnalysisSections.tsx`, met `RecordSectionBlock` uit `SignedRecordSectionBlock.tsx`); en de beschrijving in `docs/clinical-traceability.md`. Zonder het tweede en derde stuk ontbreekt de sectie zonder spoor in de ondertekende weergave.

Bij het ondertekenen komen er de versie, het tijdstip, de ondertekenaar en de erkenningen met hun redenen bij. Zo is het snapshot aan **drie versie-assen** gebonden:

- **Software:** `app_version` en `git_sha`, bij het bouwen van de image vastgelegd.
- **Annotatie en pipeline:** het bevroren manifest en, per classificatie, het bevroren bewijs met de hash van de annotatieset (poort 1); bij een SV of CNV de hash van het bevroren bewijs, met de versies van de SV-callset erachter.
- **Referentie:** de assembly, de bron van de genloci die CoGA zelf laadde (GENCODE, of de UCSC-tabel als GENCODE niet lukte), de Monarch-release en de HPO-release (de release van de laatste import van de ontologie).

**De hash.** De inhoudshash is een SHA-256 over een vaste, op sleutel gesorteerde JSON-codering; lijsten worden vooraf op een stabiele sleutel gesorteerd. De klinische secties zijn deterministisch: dezelfde inhoud geeft dezelfde vingerafdruk. Daarop steunt de controle hieronder. De inhoudshash omvat ook de versie, het tijdstip en de ondertekenaar, en is dus per ondertekening uniek. Een opgeslagen hash wordt altijd herberekend over het snapshot zoals het opgeslagen werd.

**Los van ClickHouse.** Het snapshot bevat zelf de waarden die het nodig heeft. Een latere herbouw van ClickHouse of een nieuwe annotatieversie verandert het ondertekende record niet.

**Waar in de code:** `build_report_snapshot`; de codering in `backend/app/services/hash_chain.py`; de tabel `report_signouts` in `04_traceability.sql`.

### De rapportcode

Het klinische verslag in het EPD citeert het ondertekende record via zijn **rapportcode** (`backend/app/services/report_code.py`), bv. `7KQM2X-2-4PHT`. De code wordt berekend uit velden van het record die nooit veranderen; geen kolom bewaart ze. Ze bestaat uit:

- zes tekens uit de SHA-256 van de familie-ID, gelijk in elke versie van het record van de familie;
- de versie, in cijfers;
- drie tekens uit de eerste 15 bits van de inhoudshash, die de code aan de ondertekende inhoud binden;
- een controleteken over alle andere (het Damm-algoritme over GF(32)). Het vangt elk verkeerd getypt teken en elke verwisseling van twee naburige tekens: een fout overgenomen code wordt geweigerd en vindt nooit een ander record.

De tekens zijn Crockfords base 32 (cijfers en hoofdletters zonder I, L, O en U). Hoofd- of kleine letters, koppeltekens en spaties maken niet uit; een I of L leest als 1, een O als 0. Een code telt 13 tekens voor de versies 1 tot 9, en hoogstens 16 tot versie 9999.

**Opzoeken.** `GET /api/report-codes/{code}` geeft de familie, de versie, de uitkomst, de ondertekenaar, het tijdstip en de inhoudshash van het record, en in `superseded_by` de laatste ondertekende versie van dezelfde analyse als die later is. De pagina zegt dat dan boven de uitkomst. Een tekst die geen rapportcode is, krijgt `422` (`report_code_invalid`) met de reden; dat volgt uit de tekst alleen. Een geldige code zonder record, een code van een familie buiten de projecten van de gebruiker en een code van een verwijderde familie krijgen allemaal dezelfde `404`; alleen de auditrij noemt de verborgen familie (REQ-SEC-001). In de app staat het opzoeken onder **Report codes** in het hoofdmenu (`/report-codes`, en `/report-codes/<code>` als link vanuit het EPD).

**Waar in de code:** `report_code.py`; `find_report_signout_by_code` en de uniciteit in `sign_out_report` (`report_signout_service.py`); `backend/app/routers/report_codes.py`; `frontend/src/pages/reports/ReportCodeLookupPage.tsx`.

### Signalen voor heranalyse na de sign-out

Een ondertekende versie verandert nooit; CoGA's ClinVar-release wel (hoofdstuk 15). `GET /api/projects/{project_id}/clinvar-reanalysis` geeft per project de ondertekende analyses met een small variant die de huidige release anders classificeert dan de ondertekende versie zag (beslissing B10 van de eigenaar). Elke analyse van een patiëntenfamilie van het project (hoofdstuk 8, *Alleen patiënten*) wordt gelezen in haar laatste ondertekende versie (de nieuwste versie van elke `analysis_type`), en daarin:

- elke gerapporteerde variant, met de ClinVar-waarde die de ondertekende versie zag: die welke haar driftsectie noemt als de classificatie bij de sign-out gedrift of genoteerd was (`clinvar_coga_to`), anders die bevroren met haar classificatie. Een gerapporteerde variant zonder bevroren bewijs heeft niets om te vergelijken en valt weg;
- elke variant die de review van de analyse classificeert en het record niet rapporteert, met de waarde die de ondertekende versie zag, op dezelfde manier gelezen. De review is die welke de analyse leest: haar eigen, anders de gedeelde (`effective_reviews`), gekozen uit alle reviews van de variant zoals de driftcontrole ze kiest. Een eigen review zonder ACMG-classificatie verbergt de gedeelde. Een review waarvan de classificatie na de sign-out bevroren werd (`captured_at`), hoort niet bij de ondertekende versie en valt weg: de volgende sign-out controleert ze.

Een variant staat op de lijst als de huidige release van de assembly een ALT een andere classificatie geeft, gelezen op haar termen zoals de driftcontrole ze leest (`clinvar_coga_move`). Een andere reviewstatus of andere sterren van dezelfde classificatie staat er niet op (B5). Een assembly zonder release geeft niets; het antwoord noemt de release van elke assembly. Elk item noemt de familie, de analyse, de ondertekende versie met haar tijdstip en rapportcode, de variant, of het record ze rapporteert, haar klasse, en per ALT de waarde bevroren en nu.

De lijst leest alleen: CoGA verandert niets aan de analyse, en een heranalyse is een nieuwe sign-out. Wie de lijst opvolgt en hoe, bepaalt de labo-procedure; er gaat geen mail uit. Een project buiten die van de gebruiker krijgt dezelfde `404` als een onbekend project. In de app staat de lijst onder **Re-analysis signals** in het hoofdmenu (`/reanalysis?project=<id>`), elk item met een link naar zijn ondertekende versie.

Dezelfde pagina toont daaronder de varianten die niemand beoordeelde (**Newly pathogenic, not reviewed**; `GET /api/projects/{project_id}/clinvar-new-pathogenic`; beslissing van de eigenaar van 2026-12-22). Een allel staat op die lijst als:

- de huidige release het (likely) pathogenic noemt met minstens twee sterren, en dat pas sinds een release na die waarmee de versie ondertekend werd (`pathogenic_since`, hoofdstuk 15);
- een aangetast lid van het ondertekende record het draagt, in een callset van de analyse die niet geïmputeerd is. Is geen lid aangetast, dan telt elk lid;
- het record de variant niet rapporteert en de review van de analyse ze niet classificeert. Wie ze classificeert, ook na de sign-out, haalt ze van de lijst.

Ligt het gen buiten de genpanels die de versie bevroor, dan telt CoGA het allel alleen, per analyse. Zonder bevroren panel, of als CoGA een panelversie niet meer heeft, telt elk gen. Dragers van één heterozygote variant in een gen dat alleen voor recessieve ziekte bekend is, staan apart (`recessive_carrier`), behalve waar geen lid aangedaan is en twee personen de variant dragen: een kind van een koppel kan ze van beide partners erven. Een tweede variant die niemand beoordeelde, wordt niet gezocht. Een filter waarvoor de call faalde, wordt genoemd en niet toegepast.

De derde lijst van de pagina toont de varianten in genen die pas sinds de sign-out aan een aandoening gekoppeld zijn (**In genes linked to a disease since**; `GET /api/projects/{project_id}/new-gene-candidates`; beslissingen van de eigenaar van 2026-12-22). CoGA vergelijkt het huidige Mendeliome (hoofdstuk 15) met de versie die gold bij de sign-out, met welk panel de analyse ook ondertekend werd. Een gen dat de vroegere versie al had, onder zijn Ensembl-gen-ID of zijn symbool, is niet nieuw. In de nieuwe genen zoekt de zoekfunctie van de familie zelf, in de stamboom zoals die nu is. Een variant staat op die lijst als:

- ze de grenzen van de preset *Phenotype priority* haalt op een transcript van het nieuwe gen, niet op dat van een gen dat ermee overlapt;
- ze past bij een overervingswijze waarmee het gen gecureerd is: één kopie die geen niet-aangetast lid draagt voor een dominant gen, beide kopieën of een compound-heterozygoot paar voor een recessief gen, ook met een SV als partner. Een gen zonder gecureerde overerving aanvaardt beide;
- het record ze niet rapporteert, en de review van de variant of van haar paar in de analyse geen klasse of tag heeft. Wie een kandidaat verwerpt, geeft ze de tag *Excluded*, met een notitie.

Een NIPT, een PGT-analyse en een familie zonder aangetast lid worden niet doorzocht. Eén request doorzoekt 20 analyses; de pagina vraagt de volgende tot ze er alle heeft en zegt hoever ze is. Ze noemt ook de families waarvan CoGA de SV's niet kon lezen (`svs_not_read`): daar ontbreekt een paar met een SV.

**Waar in de code:** `backend/app/services/clinvar_reanalysis.py`, `clinvar_new_pathogenic.py`, `new_gene_candidates.py` en `signed_analyses.py`; `clinvar_coga_move` (`classification_drift_service.py`); `backend/app/routers/projects.py`; `frontend/src/pages/reports/ReanalysisPage.tsx`.

### Toont de rapportpagina het ondertekende rapport?

Alleen de ondertekende versie is het ondertekende rapport. De rapportpagina heeft twee weergaven:

- **Een ondertekende versie** (`?version=N`). Een ondertekende casus opent op de laatste (bij een familie met meerdere analyses de laatste van de analyses die het familierapport ondertekent). `SignedFamilyReport.tsx` tekent ze uitsluitend uit het bevroren snapshot dat `GET /families/{id}/report/sign-outs/{version}` teruggeeft; `signedReportRecord.ts` leest het sectie per sectie. De pagina toont:
    - bovenaan de uitkomst, met wat er niet bij paste en de reden;
    - de versie, de ondertekenaar, het tijdstip, de **rapportcode**, de zin die zegt wat het record is, de inhoudshash en of die nog klopt (`verified`), en de build die ondertekende;
    - voor een versie die een eerdere wijzigt: welke, met haar rapportcode, de categorie en de reden;
    - de analyse die het record afsluit, in de titel (*Clinical report — signed version 2 of the conventional NIPT of pregnancy ZW1*) en, als de versies van de familie meer dan één analyse afsluiten, naast elke versie in de lijst van versies; de *latest* en de controle zijn die van die analyse;
    - per gerapporteerde variant de beschrijving zoals de analist ze zag, de klasse, de aanvaarde criteria, het bevroren bewijs (ook de gnomAD-datasets waarmee de callset geannoteerd werd), de tags en de notitie; bij een variant die haar compound-het-paar rapporteert ook die paarreview, onder *Compound-het pair*. De klasse is die het record als getoond bevroor (`class_shown`), met de ACMG-score ernaast als die een andere klasse geeft (zie *De klasse die elke gerapporteerde variant toont*);
    - de SV's met hun beschrijving en ClinGen-CNV-criteria, de klasse zoals de SV-pagina ze toont en de CNV-score ernaast als die een andere klasse geeft, nooit als klasse;
    - de paren van gerapporteerde varianten met een SV in één gen (*Second hits*), elk met zijn fase, en de grenzen die beide haalden;
    - bij een PGT-familie de embryo-indeling (*PGT embryo results*): per indicatie en per embryo de indeling, de homologen bij de ROI zoals het spoor ze noemt (P1, P2, M1 en M2), de waarschuwingen, de QC, het oordeel over die QC en de drempels die golden, en per embryo de gecombineerde indeling (*Combined (indications only)*) en zijn winsten en verliezen van meer dan 10 Mb, met de grenzen waarmee ze gemaakt werden (*Copy number*);
    - de varianten van klasse 4 en 5 die niet op het rapport staan (*Class 4 and 5 variants not on the report*);
    - de gemarkeerde zoekopdrachten (*Marked searches*), of dat er geen gemarkeerd werd;
    - bij een analyse voor zeldzame ziekten de controle op pathogene ClinVar-varianten (*ClinVar pathogenic variants*): wat gelezen werd, elke genoemde variant met of ze beoordeeld werd, en hoeveel er niet genoemd zijn;
    - de toegepaste genpanels;
    - de repeat-expansies, met naast een pathogene call wat haar allelen zeggen bij de overerving, in de woorden en kleuren van de repeatpagina, bij een kind van welke ouder een geëxpandeerd allel komt en wat niet bij de ouders past, met één zin over het aantal loci dat past, en naast de call elke telling dicht bij een grens (*⚠ Near a boundary: 53 is within 3 repeats of 55 (Premutation)*), een door QA gecorrigeerde telling met die van TRGT tussen haakjes (*18 (TRGT 19)*), en per locus de telcorrectie zoals QA ze vastlegde (*Count correction: none (no QA record)*, of *TRGT’s count −1*, met de reden, wie en wanneer) en onder *Alleles* waarop elke telling rust, en eronder de loci zonder antwoord (*No answer at 4 repeat loci. This is not a normal result.*);
    - de Paraphase-resultaten, met de regio's zonder antwoord;
    - de dekkingssporen (*Coverage tracks*): per sample en caller leesdiepte, een log2-ratio of onbekend, met het bestand, waarvandaan het kwam (een losse upload of een pakket) en wanneer het geladen werd;
    - de gendekking (*Gene coverage*): per lid de genen van de toegepaste panels die deels of niet beoordeeld zijn, met de diepten waartegen;
    - per analyse het geleverde pakket en zijn correcties bij de intake (*Package intake*): de analyse, de run, het pakketbestand en de geïmporteerde revisie, en elke correctie met wat ze veranderde, waarom, door wie en wanneer; een wijziging die de pipeline gebruikte en een lid dat bij de intake toegevoegd of verwijderd werd, zijn gemarkeerd;
    - de releases van de referentiedata;
    - de gerapporteerde repeat-expansies en Paraphase-bevindingen (*Reported repeat expansions and Paraphase findings*): per bevinding het gen en de ziekte, de call van elk lid zoals de review ze bevroor met de status van CoGA, bij een pathogene repeat wat de allelen zeggen bij de overerving, bij een kind van welke ouder een geëxpandeerd allel komt, en wat dat openlaat, de classificatie en de notitie van de analist, en de markeringen *differs from CoGA's status* en *Changed since review*;
    - de drift, ook die van de SV- en CNV-classificaties en van de repeat- en Paraphase-reviews;
    - de sample-QC, de sequencing-QC, de onafgewerkte reviews, en de importstatus met de erkenningen;
    - in de voettekst de bevroren versies met de referentiedata, de dekkingssporen op één regel (*Coverage tracks as signed: S1 coverage BED (package) — read depth; …*) en de rapportcode.

    Meteen na het ondertekenen zegt de pagina, alleen op het scherm, *Signed out as version N. Report code …*.

- **Het live rapport** (`?view=live`) toont de **huidige** data, met per variant de klasse die haar review op de familiepagina toont en de ACMG- of CNV-score ernaast, zoals de ondertekende versie. Bij de gerapporteerde repeat- en Paraphase-bevindingen noemt het ook de loci en regio's zonder antwoord. Bij een PGT-familie toont het de embryoresultaten zoals de familiepagina (*Embryo results*, alleen te lezen), waar het record ze ook bevriest. Hier wordt de casus ondertekend; daarna toont de pagina de nieuwe versie. Het is nooit het ondertekende rapport, ook niet als de inhoud overeenkomt ("This is the live report, not signed version N"), en elke afdruk ervan krijgt bovenaan een melding. Zolang het ondertekeningsrecord laadt of niet geladen kon worden, biedt het geen ondertekening aan.

Verder:

- Wat geen snapshot bevat, zegt de ondertekende versie, voor het rapport en per variant: de populatiefrequenties en in-silicovoorspellingen, de segregatie, de gen- en fenotypecontext, het auditspoor en de pipelinesettings. Ze vult het nooit aan met huidige data. Een sectie die bij het ondertekenen niet gelezen kon worden, staat er als *Not captured*, met de reden, nooit als leeg.
- Een ondertekende versie met eerdere versies van dezelfde analyse toont op het scherm *What changed since signed version N* (`SignedVersionChanges.tsx`, `signedRecordComparison.ts`; REQ-TRACE-028): eerst de uitkomst als ze verschilt, dan elke gerapporteerde variant en elke repeat- of Paraphase-review die erbij kwam, niet meer in het record staat of veranderde, met elk gewijzigd onderdeel voor en na, en de andere secties die verschillen. De pagina vergelijkt alleen de twee bevroren records, nooit de huidige data. De lezer kiest met welke eerdere versie hij vergelijkt. Klopt het eerdere record niet met zijn inhoudshash, dan zegt de lijst dat. De lijst hoort niet bij het record en wordt niet afgedrukt.
- De printknop drukt de ondertekende versie af. Bovenaan de afdruk staat een melding bij een record dat niet meer bij zijn inhoudshash past, bij een versie die door een latere vervangen is, en bij een versie waarvan niet vaststaat dat ze de laatste is.
- Een controle (`GET /families/{id}/report/sign-out-check`) bouwt het snapshot van een analyse zoals het nu zou worden bevroren, en vergelijkt het sectie per sectie, elke sectie helemaal op wat `_NOT_COMPARED` noemt na (wanneer een wijziging in een pakketmap gevonden werd, de release van het ClinGen-doseringsbestand, of de familie wijzigde sinds een zoekopdracht gemarkeerd werd, en wat ClinVar en de genreferentie van een genoemde pathogene variant zeggen), met de laatste ondertekende versie van die analyse. Zo zegt het live rapport of het nog overeenkomt, welke delen wijzigden, of dat de controle niet kon draaien. Op de laatste ondertekende versie zegt dezelfde controle, alleen op het scherm, of de data van de familie sindsdien veranderde.
- Elk proces van de server houdt het snapshot dat de controle bouwde bij, zolang niets wat het leest veranderde: elke invoer heeft een versie die bij elke wijziging verspringt, en de controle leest ze alle opnieuw vóór wat ze dekken. Een wijziging, ook een tijdens het bouwen, doet de controle opnieuw bouwen. De pakketmappen leest de controle bij elke weergave zelf. Een snapshot dat naar tweede hits zocht, houdt ze niet bij: ook hoeveel andere families een variant hebben, bepaalt of ze telt. Het ondertekenen en het record dat het bevriest, worden altijd volledig gebouwd (`signout_check.py`).
- Het bevroren record zelf is in beide weergaven als JSON te downloaden. Het record noemt zijn formaat (`record_format`), en `docs/schemas/coga-signed-record-1.schema.json` beschrijft dat formaat als JSON Schema (REQ-TRACE-029), gemaakt uit de modellen die het record schrijven (`scripts/generate-json-schemas.py`). Zo kan een ander programma een record lezen en controleren zonder CoGA. Het nummer in het formaat verandert wanneer het record een andere vorm krijgt.
- Mislukt tijdens het ondertekenen een opzoeking (bv. de QC-grenzen of de versie van de assembly, de genloci, Monarch of HPO), dan gaat de ondertekening door, maar bevriest het snapshot dat deel expliciet als *niet beschikbaar*, met de reden. Het auditevent en de ondertekende versie noemen die delen (`not_captured`, ook in het antwoord van `GET …/sign-outs/{version}`).
- Ook een sectie die CoGA sindsdien anders berekent, leest als gewijzigd. De ondertekende versie toont wat er ondertekend werd; wie de nieuwe beoordeling wil vastleggen, ondertekent opnieuw.
- CoGA leest één snapshotformaat: het formaat dat het zelf schrijft. Elk record bevat elke sectie en elk veld (een sectie van één toepassing alleen bij de families van die toepassing; de repeat- en Paraphase-secties alleen in het record van een analyse die zulke data houdt). De verificatie hasht het record zoals het bewaard is.
- Wat het snapshot bevriest, besliste de eigenaar: de variantbeschrijving, de toegepaste genpanels, de releases van de referentiedata en de repeat- en Paraphase-resultaten op 2026-10-14; wat elk dekkingsspoor bevat en, bij een PGT-familie, de embryo-indeling op 2026-10-20. De gen- en fenotypecontext bevriest het niet.
- Geen van de QC-drempels houdt een embryo-indeling tegen. Haalt de faserings-QC bij de ROI haar drempels niet (minstens 50 informatieve sites, een Mendel-foutgraad van hoogstens 2 %, minstens 6 markers aan elke kant van de ROI voor elke ouderkant die de indeling leest), dan staat er een waarschuwing naast de indeling, op de familiepagina en in de ondertekende versie. De indeling blijft staan, de ondertekening wordt niet tegengehouden en de analist beslist (beslissing van de eigenaar van 2026-10-20); het record bevriest het oordeel met de drempels. Die drempels zijn voorlopig: de labodirecteur en QA moeten ze nog bevestigen (CLIN-61). Andere maten wijzigen de indeling wel: een embryo dat bij de ROI beide homologen van een ouder draagt, waarvan de markers dicht bij de ROI van zijn blok afwijken, dat aan een kant die de indeling leest geen marker heeft, of waarvan de QC niet geteld werd, wordt *Uninformative* (hoofdstuk 8).

## Append-only, hash-geketend auditspoor

CoGA houdt twee auditlogs bij:

- **De HTTP-toegangslog** `audit_log_events`: elk verzoek, met methode, pad, status en gebruiker (hoofdstuk 7). Ernaast staat de log van de UI-events `ui_events` (klikken en navigatie in de browser).
- **Het klinische auditspoor** `clinical_audit_events`: betekenisvolle klinische handelingen, met per veld de waarde ervoor en erna. Het spoor wordt in dezelfde transactie geschreven als de wijziging zelf, zodat het nooit uit de pas loopt met de data. Het legt vast:
    - **Reviews** van small variants, SV's, CNV's, repeatloci en Paraphase-regio's: classificeren, een tag zetten of weghalen, een notitie wijzigen, een review leegmaken of wissen. De regel voor de klasse van een small variant, SV of CNV legt het hele bewaarde record vast: per criterium de sterkte of, bij een CNV, de punten, of het aanvaard is, het bewijs en of het een suggestie was, met het puntentotaal (en bij een CNV de ClinGen-soort). Zo staat ook een gewijzigd criterium in het spoor als de klasse gelijk blijft. De regel voor de klasse van een repeatlocus of Paraphase-regio legt de klasse ervoor en erna vast, met in `metadata` de modaliteit, de assembly en de digest van de calls waarop ze steunt. Regels van SV's en CNV's dragen `metadata.modality = "sv"`, zodat hun id nooit voor dat van een small variant wordt gehouden.
    - **Een compound-heterozygoot paar** (actie `compound_het_pair`): een opslag die een paar vastlegt, wijzigt of opbreekt, schrijft per gewijzigd paar één regel, met het paar ervoor en erna (partner, gen, classificatie, tags, notitie en fase). De regel staat bij de variant waarvan de review het paar droeg en noemt de partner.
    - **Het annotatiemanifest vervangen**, en **ondertekenen**.
    - **Een genpanelversie** die voor het eerst wordt toegepast in een zoekopdracht van een analyse (`panel_applied`), met de analyse in `metadata`.
    - **De lijst van NIPT-artefacten:** elke wijziging (een artefact toevoegen, wijzigen of verwijderen, de lijst automatisch aanvullen of een lijst importeren), want ze verandert welke varianten elke NIPT-analyse van die assay wegfiltert (hoofdstuk 15).
    - **De fenotypes van een familie:** per HPO-term die een analist, superuser of beheerder toevoegt, wijzigt of verwijdert een regel `phenotype`, met het lid, de term en zijn label, de status, het begin, het bewijs, de bron en de notitie ervoor en erna, en een samenvatting. Een import die fenotypes verandert, schrijft als handeling van wie ze startte één regel `phenotype` per lid wiens fenotypes ze toevoegde of wijzigde, met het pakket, het manifest waaruit de termen gelezen werden en de importjob; zonder fenotypewijziging schrijft ze niets. Net zo: het herstel na een mislukte overschrijving dat de fenotypes terugzet, een mislukte import die de familie die ze aanmaakte weer verwijdert, en een PED-upload of de Family Builder die een familie vervangt. Die laatste noteren de fenotypes die met de familie verdwijnen, net vóór haar regel `family_deleted`.
    - **De stamboom en de familieleden** (actie `pedigree`): het aanmaken van de familie; een bewerking van de structuur of van leden (geslacht, rol, aangedaan-status, dragerschap, ouders, een nieuwe naam, een lid inactief maken); een pakketimport die een lid een andere aangedaan- of dragerstatus geeft; het wissen van een sample met zijn data door een beheerder. De regel bevat elk gewijzigd lid en, als die wijzigden, de koppels, de verwanten van onbekende graad en de verbanden tussen twee samples van één persoon (*same individual PLASMA1 = PLASMA2 added*), ervoor en erna. Hij noemt de structuurversie die de wijziging bewaarde.
    - **De indicaties van een familie** (actie `family_indications_set`): elke wijziging door de indicatie-editor, een import of een PED-upload, met de hele lijst ervoor en erna en wat ze maakte (`metadata.source`). Een opslag die de lijst laat zoals ze was, legt niets vast.
    - **Het diagnostische genpanel van een analyse** (actie `diagnostic_panel_set`): elke keuze, wijziging of wissing, met het panel ervoor en erna (hoofdstuk 8).
    - **Het doel, de status, de toegewezene en de nakijker van een familie** (actie `family_case_set`): elke bewaring die er een van wijzigt, met de casus ervoor en erna (het doel en de status met hun sleutel en label, elke persoon met id en gebruikersnaam) en een samenvatting van wat wijzigde. Een bewaring die de vier laat zoals ze waren, legt niets vast; een geweigerde evenmin (hoofdstuk 2).
    - **Het aanvraagnummer van een analyse** (actie `request_number_set`): elke wijziging, door de import van een pakket of op een familiepagina, met het nummer ervoor en erna en de analyse. Een bewaring vanaf een nummer dat intussen gewijzigd is, wordt geweigerd (409).
    - **Een gemarkeerde zoekopdracht** (acties `search_marked` en `marked_search_removed`): elke markering, met de zoekopdracht en de markering van dezelfde zoekopdracht die ze vervangt, en elke verwijdering, met de analyse (hoofdstuk 8).
    - **Het verwijderen van een familie** (actie `family_deleted`): door een beheerder met haar data, door een PED-upload of handmatige familie die haar met overwrite vervangt, of door een pakketimport die haar aanmaakte en niets importeerde. Het is de laatste regel van haar spoor: wie ze verwijderde, haar samples, haar laatste structuurversie en wat met haar verdween (de varianten, de reviews, de repeats, de tracks en de bestanden). De regel wordt in de transactie van de verwijdering geschreven, vóór de familierij verdwijnt; een verwijdering die mislukt, legt dus niets vast. Het spoor, de ondertekeningen en de structuurversies blijven daarna bestaan, losgemaakt van de familie en controleerbaar onder haar familienaam.

Beide zijn in de databank **append-only**: een trigger blokkeert wissen en wijzigen. De enige uitzondering is het op `NULL` zetten van een verwijzing naar een account of familie die verwijderd wordt; de gedenormaliseerde velden (kopieën als tekst) bewaren dan wie het was. Dezelfde bescherming geldt voor `ui_events`, `report_signouts`, `integrity_anchors`, `qc_threshold_changes` en `family_structure_versions`. Die laatste is de geschiedenis van de stamboom: één versie per wijziging, met de hele stamboom zoals hij toen was.

**Waar in de code:** de triggers in `backend/db/schema/postgres/04_traceability.sql`; het schrijven in `backend/app/services/clinical_audit_service.py`.

### De hash-keten

Een trigger houdt de normale applicatie tegen, maar een databankgebruiker met genoeg rechten kan een trigger uitschakelen. Daarom ligt over `clinical_audit_events`, `report_signouts` en `family_structure_versions` een **hash-keten**. Elke rij krijgt een `row_hash`: een SHA-256 over haar eigen onveranderlijke inhoud **plus** de `row_hash` van de vorige rij (de eerste rij gebruikt de tekst `GENESIS`). Wijzig je een rij, dan klopt haar hash niet meer; wis of verplaats je er een, dan wijst de volgende rij niet meer naar de juiste voorganger.

- De keten loopt **per familie**, op de onveranderlijke familienaam (`family_identifier`), niet op de UUID die bij verwijderen op `NULL` gaat. Zo blijft de ondertekende geschiedenis van een verwijderde familie controleerbaar.
- Een familie die daarna opnieuw onder dezelfde naam wordt aangemaakt (bv. door haar met overwrite te vervangen), schrijft verder op dezelfde ketens.
    - Haar ondertekeningen nummeren door: na de versies 1 en 2 van de verwijderde familie is haar eerste ondertekening versie 3. De keten volgt de versienummers; begon de nieuwe familie opnieuw bij versie 1, dan faalde de controle van de keten alsof eraan geknoeid was.
    - Per familienaam is elke versie uniek (`uq_report_signouts_family_identifier_version`). Een familienaam met een versie, en dus een rapportcode, wijst zo altijd één ondertekend record aan.
    - Haar structuurversies nummeren per familierij wel opnieuw vanaf 1. Het auditspoor houdt ze uit elkaar: elke `pedigree`-regel van de nieuwe familie, en haar `family_deleted`-regel, noemt hoeveel structuurversies de verwijderde families vóór haar op de keten zetten (`deleted_family_versions`). Haar eerste regel zegt het ook in de samenvatting (*Made again under this family ID, after 2 structure versions of a deleted family: its own start again at 1.*).
- De wijzigingen aan de NIPT-artefactenlijst horen bij geen familie en vormen een eigen keten, onder de naam `system:nipt-artifacts`; de telcorrecties per repeatlocus (hoofdstuk 8) staan onder `system:repeat-loci`.
- De gehashte inhoud **laat de verwijzingen weg** die op `NULL` mogen gaan, zodat een toegelaten verwijdering de keten niet breekt.
- Bij elke lezing van een ondertekening wordt de inhoudshash opnieuw berekend. Een verschil wordt als fout gelogd ("possible tampering"), met de familie, de versie van de bewaarde rij en beide hashes. Een beheerder kan de keten van een familie ook volledig laten nalopen (`GET /api/admin/integrity/verify`, met `table` gelijk aan `clinical_audit_events`, `report_signouts` of `family_structure_versions`).
- De structuurversies hashen hun inhoud (versie, structuurhash, de hele stamboom en de metadata), maar niet wie de wijziging maakte: dat staat in de `pedigree`-regel van het klinische auditspoor, die zelf geketend is. Over `ui_events` en `audit_log_events` ligt geen keten: een UI-event is wat de browser over zichzelf meldt, geen klinische handeling.

**Eerlijke reikwijdte.** De keten is **tamper-evident, niet tamper-proof**: ze maakt manipulatie zichtbaar, niet onmogelijk. Ze betrapt iedereen die de keten niet kan herberekenen. De eigenaar van de tabellen kan echter een trigger uitschakelen, een rij wijzigen en de hashes van die rij en alle volgende opnieuw berekenen. Zolang de app als eigenaar draait (hoofdstuk 2), is dat de app zelf. Daarvoor dienen de ankers hieronder. Formuleer het tegenover een regulator dus als "tamper-evident tegen een tegenstander die alleen de databank heeft, tussen bewaarde ankers", nooit als "tamper-proof" of "onveranderlijk".

**Waar in de code:** `backend/app/services/hash_chain.py`; de kolommen `row_hash` en `prev_hash` in `04_traceability.sql`.

## Integriteitsankers

Een anker maakt ook een herberekende keten zichtbaar. `create_integrity_anchor` doet drie dingen:

1. de **kop van elke keten** vastleggen (per familie, voor `report_signouts`, `clinical_audit_events` en `family_structure_versions`: de lengte en de laatste `row_hash`);
2. die koppen samenvatten in één hash, die aan het vorige anker ketenen, en het geheel **ondertekenen** met een Ed25519-sleutel die in de configuratie staat, **nooit in de databank**;
3. het anker append-only opslaan in `integrity_anchors`.

Wie de sleutel niet heeft, kan een keten herberekenen, maar geen geldig ondertekend anker vervalsen. Een controle vergelijkt de huidige ketens met het laatste anker, of loopt de hele ankerketen en alle handtekeningen na. Ze meldt `ok`, `diverged`, `chain_broken`, `signature_invalid`, `unknown_key` of `unverifiable_unsigned`, en `no_anchor` zolang er nog geen anker is.

**Wanneer ontstaat een anker?** Een beheerder roept `POST /api/admin/integrity/anchor` aan; de controles zijn `GET /api/admin/integrity/anchor/verify` en `…/verify-chain`. De code plant dit niet in en er is geen scherm voor: hoe vaak een anker wordt gemaakt, is een procedureafspraak (OPS-7).

**Grenzen.** Een ankersleutel die in verkeerde handen valt (bv. bij een gecompromitteerde server), doorbreekt de bescherming; daartegen zou een hardwaresleutel (HSM) nodig zijn. Het wissen van de *laatste* ankers is alleen te zien met een kopie buiten de databank. Die export naar een externe opslag is voorzien maar niet gebouwd (`export_anchor` doet niets).

**Waar in de code:** `backend/app/services/integrity_anchor_service.py`; de tabel en trigger in `04_traceability.sql`; de rechten in `05_grants.sql`.

### De variantopslag in ClickHouse

De ankers dekken de Postgres-ketens. De variantopslag in ClickHouse bewaakt een aparte monitor. Kort na het opstarten, en daarna op een vast interval, controleert hij de varianttabellen van elke assembly. Bij een beschadigde of ontbrekende tabel schrijft hij een fout naar de log, zodat een waarschuwing kan afgaan vóór gebruikers er last van hebben.

- De server bewaart het laatste resultaat per assembly, met het tijdstip van de controle, in het geheugen. Na een herstart is er geen resultaat tot de eerste controle.
- `GET /api/admin/clickhouse/variants/integrity-monitor` toont het aan beheerders; de pagina voor ClickHouse-onderhoud toont het per assembly (hoofdstuk 15).
- Kon een controle niet lopen, dan staat dat er, in plaats van het vorige resultaat; de fout zelf staat in de log.
- Een beheerder start zelf een controle via `GET /api/admin/clickhouse/variants/{assembly}/integrity`.

**Wat de controle beoordeelt.** Per varianttabel geeft ClickHouse zelf zijn oordeel over de hele tabel, over elk actief onderdeel. Alleen van een tabel die niet in orde is, leest CoGA de onderdelen één voor één, om de kapotte te noemen. Een tabel zonder rijen is in orde; een resultaat dat niet te lezen is, nooit. Dezelfde controle bewaakt het herbouwen van de gen-index van de small variants: de nieuwe index komt pas in gebruik als al zijn onderdelen in orde zijn.

**Waar in de code:** `backend/app/services/clickhouse_integrity_monitor.py`; de controle zelf in `check_clickhouse_variant_integrity` en `_check_table` (`backend/app/services/clickhouse_variant_storage.py`).

## De volledige traceerbaarheidsketen

1. **Ruw bestand → hash.** Elk bronbestand staat in `raw_import_files`, met zijn SHA-256 (hoofdstuk 6).
2. **Annotatiemanifest.** De tool- en databankversies staan per analyse in `family_annotation_manifest` (hoofdstuk 6): uit de VCF-headers of het run-manifest van het pakket, met het referentie-FASTA dat het pakketbestand noemt. Een ondertekening bevriest die van haar analyse. Een vervanging door een beheerder komt in het klinische auditspoor.
3. **Variant in ClickHouse.** Elke variant draagt de hash van de annotatieset waarmee hij werd geannoteerd (hoofdstuk 3).
4. **Classificatie en bewijs.** Elke ACMG-classificatie van een small variant bevriest de annotatieversie, de hash van de annotatieset, het bewijs van het primaire transcript (consequentie, frequenties, in-silicoscores, bij missense de missense-Z met zijn bron), de ClinVar-waarde per ALT in CoGA's release, met die release, en het tijdstip. Elke CNV-classificatie bevriest het bewijs van de SV, een hash van zijn annotatie en de versies erachter (hoofdstuk 10).
5. **Poorten.** Vóór het ondertekenen worden de assembly, lopende schrijfacties, de drift, de sample-QC, een onvolledige import, een pakketmap die na de import wijzigde en onafgewerkte reviews gecontroleerd. De assembly en lopende schrijfacties zijn een harde weigering; de andere bevindingen moeten met een reden erkend worden.
6. **Bevroren rapport.** Het snapshot (manifest, softwareversie, drift, QC, gerapporteerde varianten en wat de analyse bekeek; zie *Het bevroren snapshot*) wordt gehasht en append-only opgeslagen als nieuwe versie, met een rapportcode die uit het record berekend wordt.
7. **Keten en anker.** De ondertekening komt in de hash-keten van de familie, er komt een `sign_out`-regel in het klinische auditspoor, en een ondertekend anker kan de ketenkoppen extern vastleggen.
8. **Klinisch verslag (buiten CoGA).** Opgesteld en medisch ondertekend in het EPD; het verwijst 1-op-1 naar de ondertekende versie, met haar rapportcode. Dat deel valt buiten het hulpmiddel en CoGA controleert het niet; met de rapportcode vindt men de versie terug.

Zo loopt een auditor van de hash van het ruwe bestand, via de versies en het bewijs achter elke classificatie, tot een ondertekende analyse waarvan de integriteit extern te controleren is, en waarnaar het klinische verslag in het EPD verwijst.

## IVDR-koppeling

Deze keten is de technische invulling van de eis tot traceerbaarheid onder de IVDR (in-house IVD, Artikel 5(5); device boundary "geannoteerde VCF → afgesloten, bevroren analyse in CoGA; het klinische verslag wordt opgesteld en medisch ondertekend in het EPD en verwijst 1-op-1 naar die analyse"; het EPD valt buiten het hulpmiddel). Het ontwerp staat in `docs/clinical-traceability.md`, de herkomst van annotaties in `docs/annotation-provenance.md`. Voor het regelgevende dossier: `docs/regulatory/`, met name TF-06 (risicobeheer, o.a. de gevaren H4, H12 en H15) en TF-09 (verificatie en validatie).

## Belangrijkste bestanden

| Bestand | Rol |
| --- | --- |
| `backend/app/routers/families_reports.py` | Manifest, drift, klinische audit, sample-QC, ondertekenen |
| `backend/app/services/report_signout_service.py` | Ondertekenen, snapshot, poorten, hashes en keten |
| `backend/app/services/signout_import_state.py` | Wat het ondertekenen van de imports en de pakketmappen van een familie leest (poort 0b, 3 en 3b) |
| `backend/app/services/signout_audit_event.py` | De regel van een ondertekening in het klinische auditspoor |
| `backend/app/services/signout_outcome.py` · `signed_record_unreported.py` | De uitkomst van de analyse, en de varianten van klasse 4 en 5 die niet op het rapport staan |
| `backend/app/services/marked_searches.py` | De gemarkeerde zoekopdrachten van een analyse, en hun sectie in het record |
| `backend/app/services/signed_record_known_pathogenic.py` · `marked_search_genes.py` | De controle op pathogene ClinVar-varianten, en de genen van de gemarkeerde zoekopdrachten |
| `backend/app/services/signout_submissions.py` · `signout_submission_pg.py` · `signout_submission_mail.py` | Een analyse ter ondertekening indienen en terugsturen, de wachtrij en haar mails |
| `backend/app/services/signout_check.py` | De controle tegen de laatste ondertekende versie, per proces bijgehouden onder de versies van wat ze leest |
| `backend/app/services/signed_record_sections.py` · `signed_record_variants.py` · `signed_record_second_hits.py` · `signed_record_findings.py` · `signed_record_mito.py` · `signed_record_nipt.py` · `signed_record_cnipt.py` | De secties van het record (leden, beschrijvingen, tweede hits, panels, referentiedata, repeats, Paraphase, mtDNA, dekking, intake, PGT, NIPT, conventionele NIPT) |
| `backend/app/services/package_changed_after_import.py` · `package_folder_sign_out.py` | De pakketmap na de import (poort 3b), en de eigen controle van de map bij het ondertekenen |
| `backend/app/services/report_code.py` · `backend/app/routers/report_codes.py` | De rapportcode en het opzoeken |
| `backend/app/services/hash_chain.py` | Vaste JSON-codering, SHA-256, de keten en haar controle |
| `backend/app/services/clinical_audit_service.py` | Het klinische auditspoor |
| `backend/app/services/family_structure_audit.py` | De structuurversies van de stamboom, hun keten en de `pedigree`-regels |
| `backend/app/services/integrity_anchor_service.py` | Ondertekende ankers en hun controle |
| `backend/app/services/classification_drift_service.py` | Drift |
| `backend/app/services/clinvar_reanalysis.py` | De ClinVar-herclassificaties na de sign-out |
| `backend/app/services/clinvar_new_pathogenic.py` | De varianten die sinds de sign-out pathogenic werden en die niemand beoordeelde |
| `backend/app/services/new_gene_candidates.py` | De varianten in genen die sinds de sign-out aan een aandoening gekoppeld zijn |
| `backend/app/services/structural_variant_evidence.py` | Het bewijs van een CNV-classificatie en zijn drift |
| `backend/app/services/annotation_manifest_service.py` | Het annotatie- en referentiemanifest |
| `backend/app/services/clickhouse_integrity_monitor.py` | Bewaking van de variantopslag |
| `backend/db/schema/postgres/04_traceability.sql` · `05_grants.sql` | De tabellen, triggers en rechten |
| `frontend/src/pages/families/FamilyReportPage.tsx` · `LiveFamilyReport.tsx` · `FamilyNiptReportPage.tsx` | De rapportpagina's |
| `frontend/src/pages/families/reportSignOut.tsx` | De ondertekenknop en de poortdialogen |
| `frontend/src/pages/families/SignedFamilyReport.tsx` · `signedReportRecord.ts` · `signedSmallVariantEvidence.ts` · `signedVariantDescriptions.ts` · `signedDriftWording.ts` · `signedQcWording.ts` · `signedReferenceWording.ts` · `signedCoverageWording.ts` · `signedRepeatWording.ts` · `signedParaphaseWording.ts` · `signedFindingWording.ts` · `signedNiptWording.ts` · `signedPgtWording.ts` | Een ondertekende versie, getekend uit haar bevroren snapshot |
| `frontend/src/pages/families/ReportClassification.tsx` · `reportNarrative.ts` | De klasse van een gerapporteerde variant met de score ernaast, live en ondertekend |
| `frontend/src/lib/appVersion.ts` · `frontend/src/lib/deviceLabel.ts` | De draaiende build en het label in de voetteksten |
