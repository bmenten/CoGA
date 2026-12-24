# 10. Variant-tagging & semi-automatische ACMG-classificatie

Dit hoofdstuk beschrijft hoe een analist varianten *labelt* (taggen) en *classificeert*, met hulp van een **semi-automatische ACMG/AMP-classificator**. CoGA classificeert niet zelf. De software beoordeelt elk criterium vooraf uit de variant-, familie- en gendata en zet het op een puntenschaal; de reviewer kan *elk* criterium aanpassen. De server **herberekent** altijd de klasse en het puntentotaal, en het gebruikte bewijs wordt **bevroren**. Verandert dat bewijs later, dan meldt CoGA **drift**, en dat houdt het ondertekenen tegen (hoofdstuk 11). De regels per criterium staan in de app: *Docs → Semi-automatic ACMG classification* (`frontend/src/content/docs/acmg-classification.md`).

Enkele begrippen:

- **ACMG/AMP-criteria:** een gestandaardiseerde set bewijsregels (Richards et al., 2015) met codes als `PVS1`, `PM2` of `BA1`. Een `P` wijst op pathogeen bewijs, een `B` op benigne bewijs.
- **Tag:** een label aan een variant (bv. "Report" of "Send for validation").
- **Snapshot:** een bevroren kopie van de gegevens zoals ze op een bepaald moment waren.

## Twee aparte eigenschappen: fenotype en dragerschap

CoGA houdt per familielid twee losse eigenschappen bij:

- **Klinische status** (`clinical_status`): `unknown`, `unaffected` of `affected`: heeft de persoon de aandoening?
- **Dragerschap** (`carrier_status`): `unknown`, `not_carrier` of `carrier`: draagt de persoon het risicoallel, ziek of niet?

Die scheiding is klinisch belangrijk: bij een recessieve aandoening is een ouder vaak drager maar niet aangedaan. De segregatieregels van de ACMG-evaluator lezen alleen de klinische status en de genotypes. Het dragerschap dient voor de haplotypesegregatie van PGT (hoofdstuk 8).

## Deel 1 — Taggen

### Wat wordt vastgelegd

Een review legt per variant en per familie vast: de **klasse** (bv. "VUS - class 3"), een lijst **tags** en een **notitie**. Per tag bewaart CoGA ook *wie* hem zette en *wanneer*, en zo ook voor de notitie (`note_updated_by`, `note_updated_at`). Een opslag die de notitie schrijft of wijzigt, legt zichzelf vast; een opslag die ze laat zoals ze is (er komt een tag of een klasse bij), houdt haar schrijver, ook al is de review zelf (`updated_by`) van wie het laatst opsloeg. Hetzelfde geldt voor de klasse: `classified_by` en `classified_at` zijn van de opslag die de getoonde klasse, de scoring met haar bevroren bewijs of de aandoening wijzigde (`classification_authorship` in `backend/app/services/review_pg_utils.py`), niet van wie er later een notitie, een tag of een paar aan toevoegde. De kaart, het rapport en het ondertekende record noemen die persoon. Elke variantkaart toont de tags, de klasse met haar aandoening en de notitie bovenaan, net onder de kop, elk met wie en wanneer (`ReviewAnnotations.tsx`), ook *Review* en *Report*; wie een variant uitsloot, staat op de balk *Excluded* van de kaart (`ExcludedCardBar.tsx`).

**Een review per analyse.** Houdt een familie meerdere analyses (eerst short-read en dan long-read WGS van hetzelfde DNA, of de monogene NIPT van meerdere zwangerschappen), dan hoort een review bij één analyse (beslissing van de eigenaar van 2026-11-20): een variant die in de short-read-analyse een review kreeg, staat niet in het record van de long-read-analyse, tenzij ook daar. Elke rij noemt haar analyse (`analysis`, leeg voor een review van een familie zonder analyse). Een lezing voor analyse X leest per variant de eigen review van X, anders de gedeelde (opgeslagen onder geen analyse die de familie houdt), nooit die van een andere analyse. Een opslag in X schrijft altijd de eigen review van X, gemaakt uit de gelezen review en de waarden van de opslag; de gedeelde review blijft zoals ze is. Een opslag die de review van X leegmaakt, houdt ze leeg bij zolang een gedeelde review van de variant iets bevat, zodat X de variant als niet beoordeeld leest. Een familie met meerdere analyses met eigen small variants noemt de analyse bij elke opslag (`analysis`), anders `422`. Elke auditgebeurtenis van een review noemt de analyse (`metadata.analysis`). De Variant Explorer toont per familie de tags en klassen van de review van elke analyse.

**Waar in de code:** `backend/app/services/analysis_reviews.py`; `upsert_small_variant_review` in `small_variant_review_pg.py`.

**Klasselabels in zinshoofdletters.** De klassetags en de VUS-niveaus staan in zinshoofdletters: "Likely pathogenic - class 4", "VUS — hot" (beslissing van de eigenaar). Een tag staat op een review als sleutel. De klassetekst van een review is vrije tekst: een opslag bewaart ze zoals verstuurd, zonder witruimte vooraan en achteraan (`_stored_classification` in `review_pg_utils.py`). De filters en de Variant Explorer lezen een klasselabel ongeacht hoofdletters.

**Welke klasse een review toont.** Eén regel bepaalt de klasse die een review toont (`review_class_label` in `review_pg_utils.py`; in de frontend `normalizeReviewClassification`):

1. een kaal klassewoord in de tekst ("VUS") geeft het label van die klasse;
2. anders de ernstigste klassetag (`acmg_class_5` … `acmg_class_1`);
3. anders de tekst zoals opgeslagen.

Beide kanten lezen de gevallen van de gedeelde tabel `review-class-cases.json`. Elke plaats die een klasse toont of erop filtert, volgt deze regel (beslissingen van de eigenaar van 10 november 2026):

- **Weergave.** De tabel, de kaarten, de compound-het-paren, de mtDNA-kaarten en de lichte reviewdialoog van de familiepagina, en de tabel en de kaarten van de SV-pagina; de tabellen en kaarten via `reviewClassChips` in `smallVariantResultUtils.ts`. Een review toont één klasse: een klassetag van een andere klasse verschijnt er niet naast. De VUS-niveaus en *Secondary finding* blijven tags, nooit de klasse.
- **Filters.** De classificatiefilter van de familiepagina, van de SV-zoekopdracht en van de Variant Explorer houdt een variant over op de klasse die zijn review toont, of bij een small variant de review van zijn compound-het-paar, ongeacht hoofdletters. Zo vindt *Likely pathogenic - class 4* ook een review met alleen de klassetag `acmg_class_4`, en niet een review met de tekst "VUS - class 3" naast de klassetag `acmg_class_5`: die toont klasse 5. Een filterwaarde wordt gelezen zoals de tekst van een review: "VUS" vraagt klasse 3, vrije tekst de reviews die die tekst tonen (dus zonder klassetag). De familiepagina en de SV-zoekopdracht filteren in Python (`review_shows_class`), de Explorer in SQL (`review_class_label_sql`, dat de klassewoorden, de klassetags en de labels uit de Python-tabellen bindt). Een integratietest op Postgres legt de SQL naast de Python-regel voor elk geval van `review-class-cases.json`.
- **Exports.** De CSV-exports van small variants, van SV's en van de Variant Explorer schrijven in de kolom *Classification* de klasse die de review toont (`review_class_label`), en in *Classification text* ernaast de classificatie zoals de reviewer ze schreef en ze opgeslagen is. Zo blijft "VUS - class 3" naast de tag `acmg_class_4` in het bestand staan, al toont de review klasse 4. Een review met alleen een klassetag heeft een lege *Classification text*. De Explorer schrijft de tekst van de review waarvan hij de klasse toont: de eigen review of die van het compound-het-paar, in de familie die die klasse geeft, en in *More severe classification* de ernstigere klasse die een andere review onder een classificatiefilter toont (hoofdstuk 14).
- **CNV's.** Een CNV-classificatie telt mee via het klasselabel dat de CNV-dialoog als tekst bewaart; de dialoog haalt daarbij elke ACMG-klassetag van de review weg. Haar klasse in `cnv_class` alleen toont de pagina niet, en de filter leest ze dus niet.

**Een snelle tag verandert de classificatie niet.** *Review*, *Exclude* en *Report* sturen de classificatietekst terug zoals ze bewaard is (`quickTagTogglePayload` in `smallVariantReview.ts`, ook op de SV-pagina). Zo'n opslag schrijft alleen de tag in het spoor. De lichte reviewdialoog opent op de getoonde klasse. Blijft de klasse ongemoeid, dan bewaart de dialoog de tekst en de klassetags zoals ze waren. Kiest de gebruiker een andere klasse, of geen, dan vervangt hij de tekst en elke klassetag; anders zou een strengere klassetag ernaast de gekozen klasse blijven verbergen. Het rapport en een getekende versie tonen dezelfde klasse als de familiepagina: het rapport leest ze met deze regel, een getekende versie uit het bevroren record (`class_shown`, hoofdstuk 11), met de ACMG- of CNV-score ernaast als die een andere klasse geeft.

**Waar in de code:** de labels in `acmg_points.py`, `cnv_acmg_points.py` en `small_variant_review_tags.py`; de filters in `small_variant_review_pg.py`, `structural_variant_review_pg.py` en `variant_explorer_service.py`.

**Gelijktijdig bewerken.** Werd een review (van een small variant of een structurele variant) intussen door iemand anders gewijzigd, dan weigert de server de opslag (`409`) en stuurt hij de actuele versie mee. Zo overschrijft niemand ongemerkt andermans werk.

Wie een compound-heterozygoot paar opslaat, schrijft ook de review van de partnervariant. Valt een paar daarbij uiteen, dan herschrijft CoGA de review van elk van zijn varianten. CoGA vergrendelt al die reviews eerst, in één vaste volgorde, zoals bij een gewone opslag, en leest ze pas daarna. Een partnerreview die intussen werd opgeslagen (bv. als klasse 5 met een nieuwe notitie), blijft dus behouden en wordt nooit teruggezet naar een eerder gelezen kopie. De server controleert de versie van de partner zoals die van de variant zelf (`compound_het.partner_expected_updated_at`). Werd de partner intussen gewijzigd, dan volgt dezelfde `409`, die de partner noemt. `updated_at` gaat nooit terug in de tijd.

**Waar in de code:** `backend/app/services/small_variant_review_pg.py` (het paar in `_lock_pair_save_reviews`); de controle op gelijktijdige wijzigingen in `_raise_on_stale_review` (`backend/app/services/review_pg_utils.py`).

### Welke tags bestaan

- **Systeemtags** zijn ingebouwd en niet te wijzigen: samenwerkingstags (bv. `review`, `send_for_validation`, `validated`, `report`, `excluded`) en de klassetags (`acmg_class_1` tot `acmg_class_5`, de VUS-niveaus `acmg_vus_hot`, `acmg_vus_warm`, `acmg_vus_tepid`, `acmg_vus_cool`, `acmg_vus_cold` en `acmg_vus_ice_cold`, en `secondary_finding`).
- **Eigen tags** maakt een superuser of een beheerder aan. Ze gelden overal (`global`) of voor één project (`project`); een projecttag kan met extra projecten gedeeld worden.

Bij het opslaan controleert de backend of elke tag die de review *toevoegt* bestaat en in deze familie gebruikt mag worden; een onbekende tag geeft `400`. Een tag die de review al draagt, blijft staan, ook als hij intussen verwijderd is. De snelknoppen en de reviewdialoog sturen de opgeslagen tags immers mee terug; anders zou elke volgende opslag van die variant mislukken, ook die welke de tag weghaalt.

Reviews, bewaarde filterpresets en de audit trail noemen een tag bij zijn **sleutel** (`key`). Die wordt bij het aanmaken afgeleid van het label en ligt dan vast. Hernoemen wijzigt alleen het label; de tag blijft dus op elke review en in elke filter staan. Een label dat leest als dat van een andere actieve tag of van een systeemtag, wordt geweigerd (`409`). Krijgt een nieuwe tag het label van een hernoemde of verwijderde tag, dan krijgt hij een genummerde sleutel (bv. `probe_x_2`). Hij neemt geen reviews van de oude tag over.

Alleen een superuser of een beheerder (`get_current_superuser`, hoofdstuk 2) maakt eigen tags aan, wijzigt of verwijdert ze, op de beheerpagina en op de routes van een familie; een ander krijgt `403 Superuser access required`. Verwijderen wist een tag niet, maar zet hem op inactief. Reviews die hem dragen, tonen hem nog met zijn label, gemarkeerd als *(deleted)*. Hij kan er weggehaald worden, maar aan geen enkele review meer toegevoegd. Het beheerscherm staat onder Administratie (`frontend/src/pages/admin/AdminVariantTagsPage.tsx`).

Wordt een project verwijderd, dan gaat het met zijn tags net zo. `delete_project_record` zet ze eerst op inactief en verwijdert het project in dezelfde transactie; de tags blijven bestaan, zonder project (`project_id` wordt `NULL`). Ze blijven projecttags, dus geen lijst toont ze als globale tag, en ze houden hun sleutel: een nieuwe tag met hetzelfde label krijgt een genummerde sleutel en neemt geen reviews, ondertekende records of auditregels over. De taglijst van een familie toont bovendien, als inactief, elke tag die haar eigen reviews dragen maar die haar projecten niet (meer) kennen, zoals een tag van een verwijderd project of van een project dat de familie verliet. Een tag van een ander project die geen van haar reviews draagt, blijft onzichtbaar.

**Waar in de code:** `backend/app/services/small_variant_review_tags.py`; de tabellen `small_variant_tag_definitions` en `small_variant_tag_definition_project_links` in `03_assay.sql`.

### Filterpresets en de lichte reviewdialoog

Een analist kan zijn filterinstellingen bewaren als **preset**; ook een viewer of een lezer kan dat, want het zijn zijn eigen gegevens (hoofdstuk 2). Alleen wie de preset bewaarde, krijgt hem aangeboden en kan hem verwijderen; een superuser of beheerder ziet de presets voor small variants van iedereen (hoofdstuk 15). De eigenaar is het account (`owner_id`), niet de gebruikersnaam: verandert die bij een aanmelding met Microsoft, dan blijft de preset van hem. De preset toont de gebruikersnaam waaronder hij laatst bewaard werd (`owner`). Een preset voor small variants geldt in elke familie die de eigenaar kan openen. Een preset voor structurele varianten geldt voor één familie, of herbruikbaar voor al zijn families.

Naast de volledige ACMG-classificator is er een **lichte reviewdialoog**: een klasse kiezen, tags aan- of uitzetten en een notitie schrijven, met de prioriteitsscore (hoofdstuk 12) als hulp.

**Waar in de code:** `backend/app/services/small_variant_review_presets.py` en, voor de SV-presets, `structural_variant_review_pg.py`; `frontend/src/pages/families/SmallVariantReviewDialog.tsx`.

### Repeatloci en Paraphase-regio's

Een repeatlocus en een Paraphase-regio krijgen een eigen review, per familie en assembly. Die gebruikt dezelfde tagcatalogus, maar classificeert op de eigen schaal van het type in plaats van met een ACMG-klasse (REQ-DIAG-009; `docs/repeat-paraphase-review-design.md`).

- De kaart op de repeat- en de Paraphase-pagina heeft de knoppen van elke variantkaart. *Review*, *Exclude* en *Report* zetten hun tag aan of uit; *Tags & notes* opent de dialoog (`FindingReviewDialog.tsx`).
- De dialoog biedt de klassetags met sleutel `acmg_*` (de ACMG-klassen en de VUS-niveaus) niet aan. Draagt een review er toch een, dan toont hij die gemarkeerd, zodat ze weggehaald kan worden (beslissing B14). *Secondary finding* blijft beschikbaar.
- De kaart toont de classificatie (*Review: …*), de tags en de notitie bovenaan, onder de kop, met wie en wanneer. *Differs from CoGA's status* verschijnt als de classificatie bij geen enkele call van de leden past. *Changed since review* meldt drift; de tooltip zegt wat veranderde. *Exclude* klapt de kaart dicht tot haar kop.
- Een opslag schrijft de review meteen in de geladen tabel. Het antwoord van de server, met de drift, vervangt ze; een mislukte opslag zet de kaart terug (`useFindingReviewSave` in `findingReview.ts`).
- De familiepagina telt de reviews per type (`GET /families/{id}/finding-review-summary`).

## Deel 2 — De ACMG-classificator voor small variants

### Beslissingssteun, geen automaat

Vanuit een variant opent **ACMG classify** een dialoog die:

1. de criteria vooraf beoordeelt uit de gegevens die CoGA al heeft, en die gegevens naast de criteria toont: een kaart per soort (consequentie en transcript, populatiefrequenties, in-silicoscores, het gen, ClinVar, het fenotype van de proband en de genotypes van de familie), elk met de criteria die ze onderbouwt; een waarde die de annotatie niet heeft, staat er als — (`AcmgEvidencePanel.tsx`);
2. elk criterium in één van vier toestanden zet;
3. de analist elk criterium laat bevestigen, aanpassen of verwerpen;
4. de aanvaarde criteria op een puntenschaal zet;
5. bij het opslaan alles **op de server** herberekent.

### De vier toestanden

| Toestand | Weergave | Betekenis |
| --- | --- | --- |
| **Applies** | aangevinkt, groen (pathogeen) of grijsblauw (benigne) | De data steunt het criterium duidelijk; het telt mee |
| **Consider** | oranje stip, niet aangevinkt | Relevant signaal, niet doorslaggevend |
| **Argues against** | rood kruis, niet aangevinkt | De data wijst de andere kant op (bv. een benigne voorspelling bij PP3) |
| **Not applicable** | grijs, doorgestreept | Kan voor dit varianttype niet gelden, maar blijft aanklikbaar |

Alle vier zijn aan te passen: een klik op een criterium zet het altijd aan of uit. Een niet aangevinkt criterium waarvan een criterium aangevinkt is waarmee het nooit samen geldt, krijgt **⊘** en een gestippelde rand; aanvinken wisselt de twee om (zie *Criteria die nooit samen gelden*).

**Een geclassificeerde variant opnieuw openen.** De dialoog toont elk opgeslagen criterium aan- of uitgevinkt zoals de analist het achterliet, met zijn sterkte en bewijs. De evaluator vinkt er niets aan of uit: opnieuw opslaan zonder wijziging laat de criteria, en de klasse die ze geven, zoals ze waren. Hij vult alleen ontbrekend bewijs aan, en markeert elk criterium volgens wat CoGA **nu** voorstelt, niet volgens wat het bij het opslaan voorstelde. Een criterium dat sindsdien geldt, krijgt dus de oranje stip en blijft uitgevinkt tot de analist het aanvinkt. De opslag bewaart de markering van nu (`auto_suggested`); een markering die verschoof, komt in het klinische auditspoor. Zolang het genprofiel, de HPO-termen, de Sample QC of de fenotypescore nog laadt, blijven de markeringen zoals ze opgeslagen waren. Elke lijst van small variants (de tabel en de kaarten, het rapport, de NIPT-kandidaten, de mtDNA-analyse) levert de review met hetzelfde ACMG-record als het lezen van die ene review (`_fetch_review_rows_for_variants` in `small_variant_review_repository.py`).

### Wat de evaluator vooraf beoordeelt

De evaluator leest de variant en, waar beschikbaar, het genprofiel (ClinGen-dosage, overervingswijze uit GenCC, fenotypes van het gen), de HPO-termen van de proband, de genotypes in de familie en de verwantschapscontroles van de Sample QC. Hij stelt alleen voor en verandert niets. De belangrijkste regels:

| Criterium | Bron | Regel (samengevat) |
| --- | --- | --- |
| **PVS1** | gevolg, LOFTEE, ClinGen-dosage | Voorspeld verlies van functie (stopcodon, frameshift, canonieke splicing, …). Het verliesmechanisme geldt als bewezen bij een ClinGen-score van 3 voor haploinsufficiëntie, uit ClinGens eigen bestand of anders uit de kopie in dbNSFP. *Very strong* als LOFTEE `HC` zegt én het mechanisme bewezen is; anders *strong*, of *consider* als het mechanisme niet bevestigd is. Met een LOFTEE-oproep `LC` (lage betrouwbaarheid), een LOFTEE-flag (bv. `SINGLE_EXON`, `NAGNAG_SITE`) of een variant die volgens de NMD-plugin van VEP aan nonsense-mediated decay ontsnapt: *consider* (*strong*), met de reden in het bewijs. Een verloren startcodon: *consider* op *moderate*, het hoogste waarvoor het telt |
| **PM2**, **BA1**, **BS1**, **BS2** | gnomAD | Zeer zeldzaam → PM2 (*supporting*); zonder gnomAD-frequentie, zie *Afwezig uit gnomAD* hieronder. BA1 en BS1 lezen gnomAD's *filtering allele frequency* (FAF95, het hoogste over de genetische herkomstgroepen) waar de annotatie die heeft, zoals ClinGen SVI aanraadt, anders de allelfrequentie. Zeer frequent → BA1, dat de variant op zichzelf benigne maakt. Frequent → BS1. Homozygoten aanwezig → BS2: *strong* bij een gen met recessieve overervingswijze, anders *consider* op *supporting*. Staat het gen op de lijst van genen met onvolledige penetrantie (hoofdstuk 15) of noemt ClinVar de variant *low penetrance*, dan is een homozygoot zonder de aandoening niet onverwacht: BS2 is dan altijd *consider* op *supporting*, met de reden erbij. Zonder homozygotenaantal in de annotatie blijft BS2 ongemarkeerd: kijk gnomAD zelf na |
| **PP2** | gnomAD missense-Z: van het genprofiel, anders de eigen `MISSENSE_Z` van de VCF | Missense in een gen met een missense-Z van 3,09 of meer (de drempel die de Sequence Variant Interpretation-werkgroep van ClinGen voor PP2 bespreekt) → *consider* (*supporting*), nooit toegepast: de analist oordeelt of missense in dat gen een gewoon ziektemechanisme is. Het bewijs zegt welke missense-Z PP2 las. Een genprofiel onder 3,09 beslist, ook als de VCF een hogere waarde heeft (beslissing van de eigenaar van 2026-10-28) |
| **PP3** / **BP4** | REVEL, SpliceAI, AlphaMissense | REVEL beslist eerst, dan SpliceAI, dan AlphaMissense. Waar REVEL beslist, bepaalt REVEL de sterkte: een SpliceAI-score van 0,2 of meer staat ernaast in het bewijs en voegt niets toe. SpliceAI en AlphaMissense geven *supporting*. SpliceAI leest op de grenzen van de splicing-aanbevelingen van ClinGen (Walker et al. 2023): 0,2 of meer voorspelt een splice-effect (PP3, *supporting* ongeacht de score), 0,1 of minder voorspelt er geen, een score daartussen zegt geen van beide. Die grenzen zijn gekalibreerd op de ruwe maximale delta-score van SpliceAI over het breedste venster (10.000 basen); CoGA leest de score uit de annotatie, zoals de pipeline ze berekende (CLIN-83). Alleen een oordeel op REVEL markeert het andere criterium als tegenargument. BP4 vraagt dat SpliceAI geen splice-impact voorspelt (0,1 of minder): zonder SpliceAI-score wordt BP4 *consider*. Een SpliceAI-score van 0,1 of minder geeft zelf geen BP4. Zonder enige voorspelling zijn beide niet van toepassing. Een REVEL tussen de drempels of een *ambiguous* AlphaMissense-klasse laat beide open |
| **BP7** | gevolg, HGVS c. en SpliceAI | Synoniem, of intronisch op of voorbij +7 / −21 van de splice-sites, zonder voorspelde splice-impact (SpliceAI 0,1 of minder), zoals de splicing-aanbevelingen van ClinGen het toepassen; conservatie wordt niet gelezen. De intronische positie komt uit de HGVS c.-beschrijving van het primaire transcript (`c.100+7A>G`), bij een bereik uit beide uiteinden (één uiteinde dichter bij een splice-site volstaat voor niet van toepassing), niet uit de splice-regiotermen van VEP. *Consider*, nooit toegepast: zonder SpliceAI-score (kijk de splice-impact zelf na), bij een synonieme variant binnen 3 basen van een exonrand (BP7 geldt niet op de eerste base of de laatste 3 basen van een exon) en bij een intronische variant zonder leesbare HGVS c.-positie. Een SpliceAI-score boven 0,1 is een tegenargument; een intronische variant dichter bij een splice-site is niet van toepassing |
| **PP5** / **BP6** | ClinVar | ClinVar zegt pathogeen → PP5; benigne → BP6, allebei *consider*, nooit toegepast: ClinGen SVI raadt af de classificatie van een ander labo als bewijs te tellen. Het bewijs noemt de reviewstatus van ClinVar, de sterren en de aandoening(en). *Conflicting classifications of pathogenicity* geeft geen van beide, en evenmin een waarde die classificaties opsomt die elkaar tegenspreken (`uncertain_significance&likely_pathogenic`). ClinVar is de classificatie van het getoonde allel in CoGA's eigen ClinVar-release, nooit die van de annotatie (het ClinVar-bestand of de VEP-cache; beslissing B13 van de eigenaar); ook voor een mtDNA-variant leest de status naast MITOMAP zijn ClinVar in die release. Een allel dat de release niet bevat, heeft geen ClinVar en krijgt PP5 noch BP6. De link op de kaart opent het ClinVar-record van het allel (zijn VariationID) |
| **PP4** | Monarch-fenotypescore of HPO-overlap | Hoe specifiek het fenotype bij het gen past. De score komt van de fenotype-rangschikking; is de variant niet gerangschikt, dan vraagt de dialoog de score van het gen in de familie aan de server (`GET /families/{id}/gene-phenotype-score`), hetzelfde getal |
| **PS2**, **PM6**, **PP1**, **BS4** | genotypes in de familie, Sample QC, fenotypescore | De novo (beide ouders als referentie gecalld) → PS2 of PM6, op een sterkte uit de de-novopunten van ClinGen SVI (zie *De novo: PS2 of PM6* hieronder). Meerdere aangedane dragers → PP1 (*consider*); een aangedaan familielid zonder de variant → BS4 (*consider*). Twee samples van één persoon tellen als één familielid |

De REVEL-drempels volgen de ClinGen-kalibratie van 2022; alle drempels staan als benoemde constanten in de evaluator. Kon het genprofiel of de HPO-lijst niet geladen worden, dan zegt het bewijs dat het criterium *niet beoordeeld* is, niet dat het niet geldt. Criteria die een menselijk oordeel vragen dat CoGA niet uit de annotatie kan afleiden (o.a. PS1, PS3, PS4, PM1, PM3, PM5 en BP2), stelt de evaluator nooit als van toepassing voor.

**Afwezig uit gnomAD (PM2).** Een variant zonder gnomAD-frequentie geldt als afwezig uit gnomAD als alle drie gelden (beslissing van de eigenaar van 2026-11-13):

- haar callset werd geannoteerd met gnomAD-genomen of de joint-set, uit de VEP-cache of uit een gnomAD-bestand (`gnomad_annotated`);
- ze ligt op chromosoom 1–22, X of Y;
- de annotatie heeft geen FAF95 of popmax van gnomAD, en geen gnomAD-allelfrequentie met meerdere waarden.

Dan wordt PM2 toegepast en vallen BA1 en BS1 weg. Anders (gnomAD niet geannoteerd, alleen gnomAD-exomen, een chrM-variant, een contig die gnomAD niet heeft, een gnomAD-veld met meerdere verschillende waarden) wordt PM2 *consider* en blijven BA1 en BS1 open: kijk gnomAD zelf na. De dekking van gnomAD op de positie leest CoGA niet (`gnomadAbsence` in `population.ts`).

Geeft een gnomAD-veld meerdere verschillende allelfrequenties, dan kent gnomAD de positie, maar weet CoGA niet welke waarde bij de variant hoort: het leest er geen, en het bewijs toont ze (`gnomad_af_unread`; beslissing van de eigenaar van 2026-12-24). PM2 is dan ook *consider* als de frequentie uit de andere gnomAD-dataset wel gelezen is en zeldzaam is.

**De novo: PS2 of PM6.**

- **De ouders** zijn de vader en moeder die de stamboom aan de proband koppelt, niet de leden met die rol: ook een grootouder heeft de rol vader of moeder. Bij een zoon op X of Y buiten de pseudo-autosomale regio's beslist alleen de ouder die dat chromosoom doorgeeft.
- **PS2 of PM6.** Bevestigt de Sample QC de ouders (KING-kinship en IBS0 als ouder en kind, en geen Mendel-controle van de proband die waarschuwt of faalt), dan **PS2**; anders **PM6**, met de reden. Faalt de controle van een ouder (de genotypes zijn niet die van ouder en kind), dan pleiten de gegevens tegen beide.
- ***Consider* in plaats van toegepast:** een ouder met minder dan 8 reads, een ouder met reads van de variant, een homozygote proband (buiten de X of Y van een zoon), een proband die niet als aangedaan geregistreerd is, een ouder die als aangedaan geregistreerd is, geen fenotypescore, of minder dan 0,5 punt.
- **Reads van de variant bij een ouder.** Een ouder die als referentie gecalld is, kan toch enkele reads hebben van het ALT dat de proband draagt. CoGA waarschuwt vanaf 2 zulke reads die ook minstens 2% van de reads van de ouder zijn (`parentAltReads` in `segregation.ts`). Beide grenzen zijn voorlopig, tot ze op de eigen trio's van het labo gecontroleerd zijn (CLIN-88). Zulke reads kunnen een gemiste call (de ouder draagt de variant en het kind erfde ze), mosaïcisme, contaminatie of een leesfout zijn: het bewijs geeft het aantal en vraagt ze in IGV en naast de contaminatieschatting van de Sample QC te bekijken, en ze met een diepere test van de ouder te bevestigen. De waarschuwing verandert geen filter, rangschikking of de-novolabel.
- **Zonder waarschuwing is een ouder niet bewezen vrij van de variant.** Een aantal van 0 of — kan ook betekenen dat de reads niet geteld zijn, en bloed toont geen mosaïcisme dat alleen in de kiembaan zit. De bewijskaart *Family* zegt dat, naast de reads van het ALT en de diepte van elk lid (*ALT/DP*).

De sterkte volgt de de-novopunten van ClinGen SVI, naargelang hoe goed het fenotype bij het gen past (de fenotypescore, hoofdstuk 12):

| Het fenotype | Fenotypescore | Bevestigd (PS2) | Verondersteld (PM6) |
| --- | --- | ---: | ---: |
| zeer specifiek voor het gen | 0,6 of meer | 2 | 1 |
| past, maar niet zeer specifiek | 0,3 of meer | 1 | 0,5 |
| past alleen in algemene termen | boven 0 | 0,5 | 0,25 |

0,5 punt is *supporting*, 1 *moderate*, 2 *strong*. Eén proband haalt hooguit *strong*; extra de-novogevallen uit de literatuur voegt de analist zelf toe.

**De kleurpunten bij de voorspellers op de kaart.** Op een variantkaart staat bij elke voorspelling een gekleurd punt (in de kolom *In silico*, en voor CADD, SIFT en PolyPhen onder *Other predictions*), in de zes stappen van seqr: groen en olijf benigne, grijs onbeslist, geel, rood en donkerrood pathogeen (*supporting*, *moderate*, *strong*).

- **CADD, REVEL, AlphaMissense, SIFT en PolyPhen** kleuren op de grenzen van seqr, die rusten op de kalibratie van ClinGen voor PP3/BP4; een waarde op een grens hoort bij de stap erboven. Die van REVEL vallen op drie decimalen samen met de REVEL-drempels van de evaluator. AlphaMissense zonder score kleurt naar zijn klasse, zoals de evaluator die leest.
- **SpliceAI** kleurt volgens de constanten van de evaluator (0,1 of minder benigne, vanaf 0,2 *supporting* ongeacht de score, daartussen onbepaald), zodat het punt en het voorgestelde PP3/BP4/BP7 nooit tegenspreken; seqr leest 0,5 en 0,8.
- **pLI en missense-Z** beschrijven het gen en krijgen geen punt.

Het punt is een weergave: de evaluator rekent er niet mee. De dialoog **ACMG classify** toont dezelfde punten bij de in-silicoscores op zijn bewijskaart. Code: `frontend/src/pages/families/inSilicoTones.ts` en `PredictorMark.tsx`.

**Criteria die nooit samen gelden.** Sommige criteria zouden samen één bewijs twee keer tellen of het in twee richtingen lezen. Vinkt de analist er één aan, dan zet de dialoog de andere uit; de server weigert een classificatie die beide toepast. De paren, met hun reden in de tooltip:

- PS2/PM6: één de-novowaarneming is bevestigd óf verondersteld (ClinGen SVI);
- PVS1/PP3: in-silicovoorspellingen voegen niets toe aan een voorspeld nulallel;
- PVS1/PM4: de lengteverandering van een nulallel telt al in PVS1;
- PS1/PM5, PS3/BS3, BA1/BS1, BA1/PM2, BS1/PM2, PM4/BP3, PP2/BP1, PP3/BP4 en PP5/BP6.

Zou de evaluator beide aanvinken, dan houdt hij het eerstgenoemde, tenzij het andere meer punten geeft. PP1 en BS4 mogen samen (ze kunnen van verschillende familieleden komen), net als PP4 en een de-novocriterium, al lezen de de-novopunten hetzelfde fenotype.

**PM1 en PP3 samen tellen hooguit *strong*** (4 punten; ClinGen SVI, Pejaver et al. 2022), want een hotspot of kritisch domein en de in-silicovoorspellers lezen overlappend bewijs. Wie er één aanvinkt of sterker zet, verlaagt het andere tot de sterkste sterkte die nog past, of vinkt het uit (⊘) als er geen past: PM1 *moderate* brengt PP3 *strong* naar *moderate*, PM1 *strong* laat geen ruimte voor PP3. Elk afzonderlijk houdt zijn sterkte. De server weigert een opslag boven de grens.

Code: `EXCLUSIVE_CRITERIA` en `CAPPED_CRITERIA` in `frontend/src/lib/acmg/criteria.ts` en `backend/app/services/acmg_points.py`.

**Waar in de code:** `frontend/src/lib/acmg/evaluate.ts` (de evaluator), `segregation.ts` (de novo, met de de-novopunten en de reads bij een ouder, en segregatie), `pedigree.ts` (de ouders uit de stamboom, hun verwantschap uit de Sample QC) en `criteria.ts` (de catalogus van de 28 criteria en de paren die nooit samen gelden); de ClinVar-lezing in `frontend/src/lib/clinvar.ts`; het ophalen van de context in `frontend/src/pages/families/AcmgClassificationModal.tsx`.

### De puntenschaal en de vijf klassen

CoGA gebruikt het Bayesiaanse puntensysteem van Tavtigian en ClinGen. Elk aanvaard criterium telt punten volgens zijn sterkte; benigne criteria tellen negatief.

| Sterkte | Pathogeen | Benigne |
| --- | ---: | ---: |
| Supporting | +1 | −1 |
| Moderate | +2 | −2 |
| Strong | +4 | −4 |
| Very strong | +8 | — |

Het totaal geeft de klasse: **≥ 10** pathogeen (klasse 5), **6 tot 9** waarschijnlijk pathogeen (4), **0 tot 5** VUS (3), **−1 tot −6** waarschijnlijk benigne (2), **≤ −7** benigne (1). Een aanvaarde **BA1** maakt de variant benigne, ongeacht de rest. Een VUS krijgt nog een niveau naar de afstand tot de grens van klasse 4, één per punt, op de VUS-temperatuurschaal van GeNotes: **5 hot**, **4 warm**, **3 tepid**, **2 cool**, **1 cold**, **0 ice cold** (`vus_tier_for_points`).

De dialoog toont het totaal op een balk volgens de Bayesiaanse lezing van de schaal (voorafkans 10%, odds op pathogeniciteit 350^(punten/8)). Elk VUS-punt heeft een eigen vak, de streepjes dragen de posterieure kans (0,1%, 10%, 18,8%, 32,5%, 50%, 67,5%, 81,2%, 90% en 99%), en de klassegrenzen zijn sterker aangeduid. De balk is alleen een weergave; de klasse volgt uit de drempels hierboven (`frontend/src/pages/families/AcmgScaleBar.tsx`).

**Server herberekent altijd.** De frontend stuurt zijn eigen totaal mee, maar de backend negeert dat. Hij controleert elk criterium en weigert (`400`):

- een onbekende code of sterkte;
- een criterium dat twee keer voorkomt;
- een sterkte die het criterium niet toelaat;
- twee aanvaarde criteria die nooit samen gelden (`EXCLUSIVE_CRITERIA`);
- PM1 en PP3 samen boven 4 punten (`CAPPED_CRITERIA`).

Elk criterium telt dus één keer, op een sterkte die de dialoog ervoor aanbiedt. Anders zou een twee keer gestuurde PVS1 +16 tellen (pathogeen), en BS1 op *very strong* −8. Daarna berekent de backend klasse, totaal en VUS-niveau opnieuw. Een opgeslagen classificatie hangt dus nooit af van de browser. Alleen het opslaan wordt gecontroleerd: een eerder bewaarde classificatie wordt gelezen zoals ze geschreven werd. Frontend en backend gebruiken dezelfde drempels, en beide kanten worden tegen die drempels getest. De klasse staat ook als tag op de review (`acmg_class_N`, en voor een VUS `acmg_vus_<level>`), zodat kaarten en samenvattingen ze tonen. Die tags en de klassetekst zet de backend zelf, uit zijn eigen berekening, wat de browser ook stuurt: een opgeslagen ACMG-classificatie zet ze voor de klasse van haar aanvaarde criteria, en zonder aanvaard criterium heeft de review geen klasse. Het VUS-niveau is altijd dat van de opgeslagen classificatie: een andere opslag van de review behoudt het, en de reviewdialoog biedt de VUS-niveaus niet als tag aan.

**Toegelaten sterktes.** De pathogene criteria laten *very strong* tot *supporting* toe, behalve PM2 (*moderate* of *supporting*). BA1 is alleen *stand-alone*, en *stand-alone* is alleen voor BA1. BS1 tot BS4 en BP4 laten *strong* tot *supporting* toe, de andere BP-criteria *moderate* of *supporting*. De lijst staat twee keer: als `allowedStrengths` in `frontend/src/lib/acmg/criteria.ts` (de keuzes in de dialoog) en als `ALLOWED_STRENGTHS` in `acmg_points.py` (de controle op de server). `backend/tests/test_acmg_frontend_parity.py` leest `criteria.ts` en faalt als de twee verschillen.

**Waar in de code:** `frontend/src/lib/acmg/score.ts` en `backend/app/services/acmg_points.py`; de controle en de herberekening in `backend/app/services/small_variant_review_acmg.py`.

### Eerdere classificaties in CoGA

Een review is van één familie, in één van haar analyses. Twee families kunnen dus twee klassen van dezelfde variant bevatten. Daarom toont CoGA bij elke small variant, ook op mtDNA, en bij elke SV hoe de andere reviews hem classificeren: op de kaart, in de reviewdialoog en in de ACMG- of CNV-dialoog.

- **Welke reviews.** Die van andere families, en die van deze familie in haar andere analyses, op dezelfde assembly. Alleen patiëntenfamilies (hoofdstuk 8, *Alleen patiënten*) in de projecten van de lezer tellen mee; over andere zegt CoGA niets, ook niet dat ze bestaan.
- **Dezelfde small variant.** CoGA vergelijkt de allelen in hun minimale vorm (`alleles` op `small_variant_reviews`), zodat ook een variant die een andere VCF anders schrijft, gevonden wordt.
- **Dezelfde SV.** De regel van de telling *In CoGA*: dezelfde soort en minstens 80 % overlap, of voor een insertie of breakend hoogstens 1 kb uit elkaar (`reviewed_structural_variants` in `sv_cohort_recurrence.py`). Een SV die alleen een embryo draagt, telt niet mee. Elke review toont waar de call van haar eigen familie ligt, want de twee dekken niet altijd dezelfde genen.
- **Wat er staat.** Het aantal reviews per klasse en, van de nieuwste, de familie, de datum, de punten, de aanvaarde criteria, de notitie en of de laatste getekende versie van die analyse dezelfde klasse bevat.
- **Criteria hergebruiken.** De dialoog biedt de criteria aan die over de variant zelf gaan en die een analist met de hand beoordeelde (PS1, PS3, PS4, PM1, PM5, BS3, BP1, BP3), met **↺**, de sterkte en het bewijs van toen, maar **niet aangevinkt**: de analist bevestigt ze. Criteria die op de familie steunen (de novo, segregatie, in trans, fenotype) worden nooit aangeboden; criteria uit de data van de variant worden opnieuw berekend. Van een SV wordt geen criterium aangeboden: de ClinGen-score hangt af van wat de SV zelf dekt.
- **Een andere klasse.** Wijkt de nieuwe klasse af van een andere review, dan vraagt de dialoog een korte reden. Die komt met de wijziging in het klinische auditspoor. Zonder reden opslaan kan ook: de klasse is de keuze van de analist.

**Waar in de code:** `backend/app/services/earlier_classifications.py` en `earlier_sv_classifications.py`; `EarlierClassifications.tsx` en `ClassDifferenceReason.tsx` in `frontend/src/pages/families/`; `frontend/src/lib/acmg/earlierCriteria.ts`.

### De aandoening en de bronnen van een klasse

Een klasse geldt voor een aandoening: dezelfde variant kan pathogeen zijn voor de ene en een VUS voor de andere. *Classified for*, in de ACMG- en de CNV-dialoog en in de reviewdialoog, legt die vast met de overerving.

- **De aandoening.** De lijst biedt de aandoeningen van het gen in Monarch en OMIM (`/genes/disease-links`) en die van eerdere reviews aan; kiezen vult het MONDO- of OMIM-nummer in. Een eigen naam mag ook, dan zonder nummer. Ze staat in `classified_for` op `small_variant_reviews` en `structural_variant_reviews`. Een opslag die het veld niet stuurt, behoudt het; een review zonder klasse heeft er geen.
- **De bronnen per criterium.** Elk aangevinkt ACMG-criterium krijgt een notitie (`note`) en PubMed-nummers (`pmids`); een CNV-criterium heeft de nummers naast zijn bewijstekst. De server weigert een waarde die geen PubMed-nummer is.
- **In het rapport.** Beide staan in het live rapport en in het bevroren record, en elke wijziging in het klinische auditspoor. Bij een klasse 4 of 5 zonder aandoening staat een waarschuwing. Er wordt niets voor geweigerd: de velden zijn facultatief en veranderen geen punt en geen klasse.

**Waar in de code:** `saved_classified_for` in `backend/app/services/review_pg_utils.py`; `ClassifiedForFields.tsx`, `CriterionSources.tsx` en `ReportClassification.tsx` in `frontend/src/pages/families/`.

### Mitochondriale varianten

Een variant uit de mtDNA-analyse gaat naar een **aparte evaluator** volgens de ClinGen-specificaties voor mtDNA (McCormick 2020). mtDNA erft via de moeder en is haploïd. Daarom: geen de-novoregels, strengere frequentiedrempels, PVS1 alleen in eiwitcoderende loci, geen in-silicovoorspellers, en segregatie via de moederlijn en de heteroplasmie. Met gnomAD-MT of HelixMTdb in de annotatie lezen BA1 en BS1 de hoogste homoplasmische populatiefrequentie; PM2 wordt alleen toegepast als ook de heteroplasmische onder 0,002% ligt, anders *consider*. Waar twee mtDNA-genen overlappen (MT-ATP8/MT-ATP6, MT-ND4L/MT-ND4), toont de kaart de consequentie per gen. De moederlijn begint bij de moeder die de stamboom aan de proband koppelt; PP1 vraagt dat zij de variant draagt. De puntenschaal en de klassen zijn gelijk.

**Waar in de code:** `frontend/src/lib/acmg/evaluateMito.ts`.

## Deel 3 — ACMG voor CNV's

Kopieaantalvarianten worden geclassificeerd volgens de **ClinGen-CNV-standaard van 2019** (Riggs et al., 2020), een ander puntensysteem:

- De bewijssecties en gewichten verschillen tussen **verlies** (deletie) en **winst** (duplicatie): er zijn twee catalogi.
- Punten zijn **decimaal**, tot op twee decimalen (bv. +0,90 of −0,60). Veel criteria hebben een toegestaan bereik waarbinnen de reviewer een waarde kiest.
- De klassen: **≥ 0,99** pathogeen, **0,90 tot 0,98** waarschijnlijk pathogeen, **−0,89 tot 0,89** VUS, **−0,98 tot −0,90** waarschijnlijk benigne, **≤ −0,99** benigne.

De evaluator is voorzichtig en scoort zelf niets. Hij stelt alleen voor op basis van wat de SV betrouwbaar meedraagt: de genen die hij overlapt op de transcripten van de assembly, de dosiscuratie van ClinGen voor de regio's en genen die hij bedekt of doorsnijdt, genconstraint, de overerving uit de calls van de ouders en het aantal genen waarvan hij een exon raakt (`exon_hit_gene_count`, hoofdstuk 8). De genenlijst van de caller telt daar niet voor mee: die noemt ook niet-coderende genen en genen naast de SV. Kon CoGA de genen niet over de hele SV lezen (de assembly of het chromosoom heeft geen transcripten, of de call noemt de andere kant van een breakend niet), dan stelt hij noch de geninhoud (1A, 1B) noch het aantal genen (sectie 3) voor en zegt hij dat bovenaan de dialoog. **Geen enkele rij met punten vinkt hij aan**: elke nieuwe classificatie opent op 0,00 (beslissing van de eigenaar, 23 december 2026). Alleen een voorstel zonder punten dat niets méér vraagt, opent aangevinkt (1A over een exon, en de 3A van een klein aantal genen); elk ander voorstel staat bovenaan de dialoog in één lijst, *Suggested by CoGA, not scored until you tick it*, met wat CoGA las: 1A voor een SV die alleen in een intron ligt (of hij het gen raakt, gaat de evaluator na; zo niet geldt 1B), 1B (−0,60) buiten elk eiwitcoderend gen, de trap 3B of 3C, de rijen van sectie 2 (hieronder), en 5A bij een SV die volgens de calls van de ouders de novo is (de punten zijn die van de rij van 4A tot 4D die bij het fenotype past, bevestigd of aangenomen). De notitie van zo'n criterium bevat wat CoGA las; wat het criterium daarbovenop vraagt, staat onder de rij en wordt niet opgeslagen, zodat wie het criterium aanvinkt geen voorbehoud van CoGA als bewijs ondertekent. Voor een overgeërfde SV stelt hij in sectie 5 niets voor: de rij hangt af van het fenotype van de dragende ouder.

**Sectie 2 uit de dosiscuratie van ClinGen.** De server leest de feiten (`cnv_dosage.py`, geserveerd als `cnv_dosage`), en `lib/cnvAcmg/dosage.ts` maakt er de voorstellen van. Een verlies leest de score voor haploinsufficiëntie (HI), een winst die voor triplosensitiviteit (TS) en, voor de genen die ze bevat of breekt, de HI. Alleen score 3 geldt als vastgesteld; de score van een gen komt uit het eigen dosisbestand van ClinGen.

- **Een regio of een heel gen:** 2A vanaf 90 % van een regio met score 3, of een heel gen met score 3; bij een kleiner deel van de regio 2B. De notitie geeft altijd het bedekte deel. Een winst over een heel HI 3-gen geeft 2H.
- **Een deel van een HI 3-gen:** een verlies geeft 2C-1 (het 5'-uiteinde), 2D-4 (het 3'-uiteinde), 2D-3 (alleen het laatste exon) of 2E (beide uiteinden in het gen, over een exon); een winst 2J (één uiteinde in het gen) of 2I (beide uiteinden). De server telt hoeveel uiteinden van de SV in het gen liggen (`ends_inside`); de exonlijst alleen zegt dat niet.
- **Benigne:** voor een SV die volledig in een regio met score 40 ligt (dosisgevoeligheid onwaarschijnlijk), geeft een verlies 2F en een winst 2D, of 2E als een uiteinde in een eiwitcoderend gen ligt. Nooit op chrX of chrY, nooit voor een verlies dat een drager geen kopie laat of waarvan de call dat niet zegt, en nooit als een gen of regio met score 3 voor de wijziging geraakt is of CoGA niet kon lezen of dat zo is.
- **2H bij een verlies** leest de pLI (0,9 of meer) van elk gen waarvan de SV een exon raakt, en alleen als geen gen of regio met score 3 geraakt is. Dat is één voorspeller, waar 2H er twee of meer vraagt.

De 90 % is één voorlopige grens (`COMPLETE_REGION_SHARE`, open punt CLIN-99): gekende syndroom-CNV's hebben hun uiteinden in repeats, zodat een caller ze vaak iets binnen de regio plaatst. *Keep known CNV syndromes* in de SV-zoekopdracht vraagt een halve regio (hoofdstuk 8), omdat dat alleen een rij in de lijst houdt, waar 2A de punten van Pathogenic draagt. Zo'n klasse is geen voorspelling voor deze patiënt: sommige regio's met score 3 hebben een verminderde penetrantie.

Wat geen voorstel geeft, zegt de dialoog naast sectie 2 (`cnvDosageNotes.ts`): dat geen regio of gen met score 3 geraakt is, met de kennisbank en het dosisbestand en hun datums; dat de assembly geen kennisbank heeft; dat de genen niet gelezen zijn, of voor hoeveel genen het dosisbestand niet; een terugkerende regio zonder score 3; en een regio waarvan de samengevoegde records elkaar tegenspreken.

**Eén catalogus.** De codes, labels, punten en bereiken zijn die van de gepubliceerde tabellen, met de correctie van 2021 voor 5H bij verlies, en staan één keer, in `cnv_acmg_points.py`. `scripts/generate-cnv-criteria.py` schrijft daaruit `frontend/src/lib/cnvAcmg/criteria.generated.ts`, de tabellen die de dialoog en de ondertekende weergave lezen; `test_acmg_frontend_parity.py` faalt als dat bestand niet met de catalogus overeenkomt. Van sommige rijen geldt er maar één (`ONE_OF_GROUPS`): 1A of 1B, de twee antwoorden op één vraag; één van 3A–3C, de trappen van één aantal genen; en één van de segregatierijen 4F–4H, de trappen van één aantal segregaties. Eén groep rijen deelt een maximum (`GROUP_MAXIMA`): de de-novorijen 4A–4C tellen samen hoogstens 0,90. De 0,45 die de tabellen voor de segregatierijen samen afdrukken, is het puntenaantal van hun hoogste trap, 4H: met één van die rijen aanvaard komt geen classificatie erboven. Een maximum voor een hele sectie geven de tabellen niet. Een rij waarvoor de tabellen meerdere waarden noemen (4A–4C per bevestigd of aangenomen de-novogeval, 2E bij verlies en 2I bij winst volgens de PVS1-sterkte) of naar een andere rij verwijzen (5A, 5D, 5E) opent op 0: aanvinken scoort niets tot de reviewer de punten invult. Een rij die de tabellen per proband, per familie of per studie scoren (4A–4E, 4I–4N) bevat de som over alle gevallen, tot het maximum van dat bewijs.

Net als bij small variants **begrenst en herberekent** de server: hij houdt elke waarde binnen het bereik van haar criterium, op twee decimalen, voordat hij optelt. Het puntenveld van de dialoog doet hetzelfde (`CnvPointsInput.tsx`): het toont de tekst zoals getypt en legt het getal vast binnen het bereik. Een criterium dat twee keer voorkomt, weigert hij (`400`). Anders zou het twee keer tellen, voorbij zijn bereik: 4A op 0,90 twee keer zou 1,80 geven, pathogeen in plaats van waarschijnlijk pathogeen. Twee aanvaarde rijen waarvan er maar één geldt, en aanvaarde criteria die samen het maximum overschrijden dat ze delen, weigert hij ook (`400`): een 3B die naast een 3C aangevinkt blijft, zou 1,35 geven, waar de tabellen 0,90 geven voor één aantal genen. De dialoog noemt elke regel in haar sectie; zolang er één geschonden is, waarschuwt ze naast Save en bewaart ze niet, en zelf vinkt ze geen rij uit. Een bewaard totaal is zo altijd de som van zijn criteria, met één rij van elke zulke groep. Anders dan bij small variants bestaat er geen analoog van BA1.

**Eigen voorstellen per soort.** De dialoog houdt een eigen formulier bij voor verlies en voor winst. Hij opent op de soort van de kopiewijziging van de SV zoals de backend die leest (`copy_change`, `sv_copy_change.py`): bij een `CNV` uit de kopie-aantallen van de dragers, verlies als één van hen minder kopieën heeft dan gewoonlijk (ook als een andere er meer heeft) en als er geen bewaard is. Een SV die geen kopie-aantal wijzigt, opent op winst als het een insertie is en anders op verlies; een bewaarde classificatie opent op haar eigen soort. Elk krijgt de voorstellen die de evaluator voor die soort berekent: de trap van sectie 3 volgens de drempels van die soort, en sectie 2 alleen voor de soort van de eigen kopiewijziging van de SV. Wie van soort wisselt, krijgt dus nooit de criteria, punten of notities van de andere soort. Een wijziging met de hand blijft bij de soort waarin ze gemaakt werd, en staat er nog na terugwisselen. Alleen de getoonde soort wordt bewaard.

**Waar in de code:** `frontend/src/lib/cnvAcmg/` (de gegenereerde tabellen, evaluator, score) en `frontend/src/pages/families/CnvAcmgClassificationModal.tsx`; `backend/app/services/cnv_acmg_points.py` (de catalogus), `cnv_dosage.py` (de feiten van sectie 2) en `structural_variant_review_pg.py`; `scripts/generate-cnv-criteria.py`.

## Deel 4 — Opslag en het bevroren bewijs

De volledige beoordeling per criterium wordt als JSON bewaard. Het herberekende totaal en de klasse staan ernaast, voor filters en samenvattingen: `acmg`, `acmg_point_total` en `acmg_class` op `small_variant_reviews`, en `cnv_acmg`, `cnv_point_total` en `cnv_class` op `structural_variant_reviews`. Zo is achteraf te zien welke criteria met welke sterkte en welk bewijs werden toegepast.

**Het bewijssnapshot.** Bij het classificeren van een small variant bevriest CoGA het bewijs in `acmg_evidence_snapshot`: de annotatieversie, de **hash van de annotatieset** (die verandert zodra enige annotatie verandert), de ClinVar van elk ALT in CoGA's release (`clinvar_coga`; de ClinVar van de annotatie wordt niet bevroren) en het tijdstip. Daarnaast de consequentie, populatiefrequenties en in-silicoscores waarop de classificatie steunt, zoals de ACMG-dialoog ze leest: van het primaire transcript van de variant (MANE Select, dan canoniek, dan de zwaarste impact; zijn id staat in `transcript_id`), via dezelfde hulpfuncties als de variantenlijst (`small_variant_evidence`). Per groep:

- `consequence`: de consequentieterm(en) (`effect`) die de criteria voor een null-, missense-, synonieme of lengteveranderende variant lezen (PVS1, PM4, PP2, BP7 en de criteria die een consequentie uitsluit); de HGVS c.-beschrijving (`hgvsc`), waaruit BP7 de afstand van een intronische variant tot de splice-sites leest; de `impact`; de loss-of-functionoproep van LOFTEE (`lof`), waarvan de sterkte van PVS1 afhangt en die PVS1 bij `LC` *consider* maakt, met de flags van LOFTEE (`lof_flags`) en de NMD-voorspelling van VEP (`nmd`), die PVS1 ook *consider* maken. Alleen bij een multiallelisch record (ALT `G,T`) ook het ALT-allel waarvan deze waarden zijn (`alt_allele`).
- `frequencies`: de gnomAD-allelfrequentie die de frequentiecriteria lezen; de gnomAD-datasets waarmee de callset geannoteerd werd (`gnomad_annotated`), die zeggen of een variant zonder frequentie afwezig is uit gnomAD (PM2); de exoom-, genoom-, gnomAD-popmax-, VEP-`MAX_AF`- (`max_af`) en TOPMed-frequenties en de gnomAD-tellingen (allelen, homozygoten, hemizygoten) die de filters lezen; gnomAD's FAF95 (`gnomad_faf95_af`) die BA1 en BS1 lezen; alleen waar ze er zijn, de gnomAD-velden met meerdere waarden (`gnomad_af_unread`); alleen voor een chrM-variant de homo- en heteroplasmische frequenties van gnomAD-MT en HelixMTdb. Naast de ClinVar-classificatie ook de reviewstatus van dat ClinVar-record (`clinvar_review_status`).
- `in_silico`: CADD, REVEL, SpliceAI, SIFT, PolyPhen en de AlphaMissense-klasse en -score.
- `gene_constraint`, alleen voor een missense-variant: de gnomAD-missense-Z van het gen (`gene_missense_z`) die PP2 leest, en waar die vandaan kwam (`gene_missense_z_source`).

Een missense-variant heeft `missense_variant` in haar consequentie; zo herkent de dialoog er een voor PP2 (`reads_gene_missense_z`). Bij elke andere variant leest PP2 geen missense-Z: de groep ontbreekt en het genprofiel wordt niet gelezen (beslissing van de eigenaar, 2026-10-20). De missense-Z komt uit:

1. **Het genprofiel** (`gene_info`), niet de annotatie van de variant. PP2 leest dit eerst, met de opzoeking van de variantenlijst (`fetch_gene_constraint_metrics`): in de genprofielen van de assembly van de familie, voor het gen waarmee de variant getoond wordt. Dat is het gen-id van het primaire transcript, anders zijn symbool (in hoofd- of kleine letters), anders het eerste gen van de variant.
2. **De VCF**, als het genprofiel geen missense-Z heeft: de eigen `MISSENSE_Z` van de VCF (`pp2_gene_missense_z`, beslissing van de eigenaar van 2026-10-28). De import bewaart die als `gene_missense_z` in de annotatie van het primaire transcript. De variantkaart toont dan die waarde als *Missense Z* en zegt bij het aanwijzen dat ze uit de VCF komt; heeft het genprofiel een waarde, dan staat die van de VCF onder *Other scores & annotations* als *Missense Z (gnomAD, from the VCF)*.

De bron is `gene_profile` of `vcf`. Heeft geen van beide een waarde, dan zijn bron en waarde `null`.

Elk veld wordt bevroren, ook zonder waarde (`null`), zodat een later verschenen waarde als wijziging telt. Een waarde die JSONB niet kan bevatten (NaN, oneindig), wordt `null`.

Elke wijziging van een review, van een small variant, een SV of een CNV, schrijft in dezelfde transactie een voor-en-na-regel in het append-only, hash-geketende **klinische auditspoor** (hoofdstuk 11): wie, wanneer en wat veranderde (klasse, criteria, tags, notitie). De regel voor de klasse bevat het hele bewaarde record: per criterium de sterkte (bij een CNV de punten), of het aanvaard is, het bewijs en of het een automatische suggestie was, met het puntentotaal (en bij een CNV de soort). Elke wijziging daaraan komt in het spoor, ook als de klasse gelijk blijft; een ongewijzigde herbewaring schrijft niets. Ook het leegmaken of wissen van een review wordt vastgelegd, en de review van een compound-heterozygoot paar krijgt een eigen regel (actie `compound_het_pair`, hoofdstuk 11).

**Het bewijssnapshot van een CNV.** Een SV heeft in ClickHouse geen hash van de annotatieset. Bij het opslaan van een CNV-classificatie bevriest CoGA daarom in `cnv_evidence_snapshot` (op `structural_variant_reviews`):

- de waarden die de CNV-evaluator leest: het type, de genen die de annotatie van de caller noemt, het aantal genen waarvan de SV een exon raakt volgens de transcripten van de assembly (`gene_count`, `null` als CoGA de genen niet kon lezen) met de rij van sectie 3 die dat is (`gene_count_tier`), de dosiscuratie van ClinGen voor de regio's en genen die hij bedekt of doorsnijdt (`dosage`) en de overerving uit de calls van de ouders, met wat elke ouder toont (zijn eigen call of zijn diepte, hoofdstuk 8);
- de gebeurtenis zelf: de caller, het chromosoom, het begin, het einde, de lengte en de breukpuntpartner;
- een hash van de volledige annotatie van de SV, en het tijdstip;
- de versies waar het bewijs vandaan komt: die van de SV-callset in het annotatiemanifest van de analyse waarvan de call is, de referentie-assembly en de genloci, en in `dosage` de kennisbank van klinische CNV's en het dosisbestand van ClinGen.

De evaluator leest geen CNV's uit populatiedatabanken (DGV, gnomAD-SV); die criteria scoort de analist zelf. De genotypes zitten niet in het snapshot. De driftsleutel is `evidence_hash`, een SHA-256 over het bewijs zonder wat kan verschuiven zonder een voorstel te verschuiven: het aantal genen zelf, het bedekte deel, de pLI-waarden en de versies worden vastgelegd, niet vergeleken. Een review van een SV die niet in de data van de familie zit, met of zonder CNV-classificatie, weigert de server (`404`). Heeft de familie geen assembly, dan is er geen SV-opslag om te lezen, en wordt de classificatie zonder snapshot bewaard.

**Welke rij bevroren wordt.** Meerdere callers kunnen dezelfde gebeurtenis onder één SV-id oproepen (de id van een geüploade SV noemt geen caller, en die van een NeedlR-SV heeft dezelfde vorm). Ze delen dan één review, maar elke caller heeft een eigen rij op de SV-pagina, met eigen genen en overerving. Het snapshot komt daarom van de rij van de caller waarop de classificatie gemaakt werd: de CNV-dialoog stuurt die caller mee in `source`.

- Noemt de opslag geen caller, dan neemt CoGA de enige rij van de SV.
- Roepen dan meerdere callers de SV op, dan is niet te zeggen op welke rij de classificatie gemaakt werd. De server weigert dan (`422`) in plaats van het bewijs van een andere caller te bevriezen. (`409` betekent op deze route al dat iemand anders de review intussen opsloeg.)
- Een caller die de SV niet oproept, geeft `404`.

Het snapshot noemt de caller waarvan het komt (`evidence.source`) en bevat diens genen, pLI, overerving en wat de ouders tonen; de driftcontrole vergelijkt het met de rij van die caller.

**Waar in de code:** `build_evidence_snapshot` in `backend/app/services/small_variant_review_acmg.py`; `build_structural_evidence_snapshot` en `fetch_structural_variant_records` in `backend/app/services/structural_variant_evidence.py`, de bevroren rij in `_classified_row` (`structural_variant_review_pg.py`); het auditspoor in `backend/app/services/clinical_audit_service.py` (`record_review_changes` voor small variants, `record_structural_review_changes` voor SV's en CNV's, `record_compound_het_pair_changes` voor een paar).

## Deel 5 — Classificatiedrift

Annotaties veranderen: een nieuwe ClinVar- of gnomAD-release kan het bewijs onder een classificatie verschuiven, een herimport de genen onder een CNV. Daarom vergelijkt CoGA, per geclassificeerde small variant en per SV of CNV met een CNV-classificatie, het bevroren snapshot met de huidige data, met dezelfde functie die het snapshot bouwde:

| Status | Betekenis |
| --- | --- |
| `current` | Ongewijzigd (de hashes en elke bevroren waarde zijn gelijk) |
| `drifted` | Het bewijs veranderde sinds de classificatie |
| `variant_missing` | De variant zit niet meer in de data, of alleen een lid dat uit de familie is gehaald draagt hem |
| `unknown` | Niets is zichtbaar verschoven, maar een van beide hashes ontbreekt, of het bevroren bewijs is niet te lezen; de koppeling is niet te controleren |

Ontbreekt een hash, dan meldt de controle **niet** `current` maar `unknown`; bij het ondertekenen telt `unknown` als drift. Een opgeslagen snapshot dat geen JSON-object is (de schrijver bewaart er nooit een), wordt vergeleken als een snapshot dat niets bevroor. Het meldt dus ook `unknown` (of `variant_missing`). Een drift moet herbekeken worden, of met een reden erkend, voordat een rapport ondertekend kan worden (hoofdstuk 11). Wie de classificatie opnieuw opslaat, bevriest het bewijs zoals het nu is.

Bij een small variant zegt `drifted` ook wat verschoof (`changed`):

- de ClinVar-classificatie van een ALT in CoGA's huidige release (`clinvar_coga`; de ClinVar van de annotatie wordt niet vergeleken);
- het primaire transcript (`transcript_id`);
- elke bevroren consequentie, frequentie of in-silicoscore, bij haar naam (`effect`, `impact`, `lof`, `gnomad_af`, `revel`, …);
- de missense-Z van het gen (`gene_missense_z`);
- zijn bron (`gene_missense_z_source`), als PP2 de missense-Z nu uit de andere bron leest omdat het genprofiel er een kreeg of verloor (*gnomAD missense Z 4.20 (VCF) → 3.52 (gene profile)*);
- `annotations`, als de hash veranderde.

`evidence_from` en `evidence_to` geven het transcript, de consequentie, de frequenties, de scores en de missense-Z met zijn bron, zoals bevroren en zoals nu. Regels:

- Een bevroren waarde die verschoof, is drift, ook onder dezelfde hash.
- De missense-Z van een missense-variant valt niet onder die hash: een vernieuwing van de genprofielen kan hem doen verschuiven terwijl de hash gelijk blijft. Een classificatie van een andere variant (bv. een stopcodon) bevroor er geen, en verschuift daardoor nooit.
- De controle vergelijkt elke waarde die het snapshot bevroor, en getallen op hun waarde (JSONB bewaart de cijfers van een getal, niet of het een geheel getal was).
- De huidige waarden worden gelezen zoals een classificatie die nu bewaard wordt ze zou bevriezen. Een variant die als missense-variant geclassificeerd werd en dat niet meer is, noemt zijn consequentie en zijn missense-Z als verdwenen (*gnomAD missense Z 2.95 → n/a*).
- De missense-Z van de missense-varianten van de familie wordt in één query gelezen.

Bij een SV of CNV vergelijkt de controle het snapshot met de rij van de caller waarvan het bevroren werd (`evidence.source`): het vergeleken bewijs als geheel, op zijn hash. De oproep van een andere caller is ander bewijs, geen wijziging van dit bewijs.

- `drifted` zegt ook wat verschoof (`changed`): de genen van de caller, de kopiewijziging, de gekende regio's, de genen met score 3, de genen met een hoge pLI, de benigne regio's, de rij van sectie 3, de overerving, wat de ouders tonen, het type, de positie of de overige annotatie, met de waarde ervoor en erna. Eén gen meer binnen dezelfde rij van sectie 3, of een nieuwere release die hetzelfde zegt, is geen drift.
- `variant_missing` betekent dat de oproep van die caller niet meer in de data zit, ook als een andere caller de SV nog oproept. De driftbanner en de ondertekende versie noemen die caller (*its needlr call is no longer present*).
- Bevroren bewijs dat geen caller noemt, telt als `unknown`.

De controle vergelijkt alleen de velden die het snapshot bevroor, en leest de SV zoals de SV-pagina hem leest. De header van de CNV-dialoog noemt de caller van de rij waarop hij geopend werd; de SV-tabel toont de kolom *Source* standaard.

**Waar in de code:** `backend/app/services/classification_drift_service.py` (de statuslogica in `_diff`; voor SV's en CNV's `structural_classification_drift`, met `fetch_structural_variant_records`, `frozen_evidence_source` en `diff_structural_evidence` uit `structural_variant_evidence.py`).

### Beoordeelde varianten die een overwrite wijzigde

De driftcontrole vergelijkt wat een classificatie bevroor: de annotatie, nooit de genotypes, en niets van een variant die alleen een tag of een notitie heeft. Een pakketimport met `overwrite` kan onder elke review het genotype wijzigen of de variant wegnemen. Daarom leest zo'n import, als al zijn datasets binnen zijn, elke small variant en SV met een ingevulde review in de back-up van de familie (hoofdstuk 6) en in de nieuwe rijen (`record_reviewed_variant_changes`). Elke variant die verschilt, komt op het klinische auditspoor (`reviewed_variant_data_replaced`), met de rijen ervoor en erna per callset of caller. Een import van één analyse vergelijkt de reviews die deze analyse leest, elke andere import die van alle analyses.

- **Vergeleken:** of een callset of caller de variant nu callt of niet meer callt; het genotype van elk lid (de allelen; zegt het genotype het aandeel alt-reads niet, zoals bij Mutect2, dat voor het plasma van een monogene NIPT altijd 0/1 schrijft, en bij elke mtDNA-call, dan de klasse van dat aandeel: onder 20 % (bij mtDNA onder 2 %, of 2 tot 20 %), 20 tot 80 %, 80 % of meer, of te weinig reads, onder 10), het kopieaantal van een SV-call en de FILTER van elk lid (die van de eigen call, of die van de site als de call er geen bewaart); van een small variant het gen waaronder hij staat en de zwaarste impact; van een SV de genen, en de lengte als de kortste onder 80 % van de langste ligt (de ID van een insertie bevat geen lengte). **Niet vergeleken:** diepte, kwaliteit en een allelbalans binnen haar klasse, die bij elke run verschillen, de fase, de andere genen van een small variant, de heteroplasmie van een SV op chrM, en de categorie van een monogene NIPT, die ook de foetale fractie en de vader leest.
- **Een SV met iets andere breekpunten** krijgt een andere ID. De regel noemt dan de calls die na die import dezelfde SV zijn, elk met zijn caller, volgens de regel van de telling *In CoGA*; de review verhuist niet mee.
- **Niet te lezen:** kunnen de rijen niet gelezen worden, dan staat elke beoordeelde variant op het spoor als niet vergeleken. De import blijft geslaagd.
- **Gestopt:** een import die stopte voor hij klaar was, vergeleek niets, en zijn back-up verdwijnt met zijn job. De volgende import van de familie vindt zijn merkteken (hoofdstuk 6) en zet eerst elke beoordeelde variant van de soorten die hij schreef als niet vergeleken op het spoor (`record_interrupted_overwrites`), behalve reviews die pas na het einde van die job bewaard werden. Een gestopte `update` verving niets, tenzij hij stopte terwijl de familie teruggezet werd. Het merkteken van een import die dáárbij stopte, kan ook met losse uploads met `overwrite` verdwijnen; zo'n upload van small variants of SV's zet de beoordeelde varianten dan eerst op het spoor. Elk ander merkteken laat hij aan de volgende import.
- **Weg na een stop:** van zo'n niet vergeleken variant zijn de rijen van voor de import niet gekend. Een variant die de gestopte import wegnam, staat als weg op de lijst, want die leest de rijen die de familie nu heeft.

De familiepagina, het live rapport en het NIPT-rapport tonen de reviews waarvan de variant wijzigde sinds ze het laatst bewaard werden (`GET /families/{family_id}/reviewed-variant-changes`), per analyse die de review leest. De lijst vergelijkt de rijen van voor de eerste overwrite-import die de variant sinds die opslag wijzigde met de rijen die de familie nu heeft: zijn de data terug zoals ze waren, ook door een losse upload, dan vervalt de regel. Het tijdstip is dat waarop de laatste wijziging op het spoor kwam; voor een gestopte import is dat bij het begin van de import of upload erna. De review opnieuw bewaren, ook ongewijzigd, haalt de variant van de lijst. Dat geldt ook voor een opslag vanaf een pagina die voor de import al openstond en nog de oude data toont; de melding vraagt zo'n pagina te herladen. Een variant die weg is, kan niet bewaard worden en blijft staan. De lijst houdt een ondertekening niet tegen. Een losse upload met `overwrite` wordt niet vergeleken: wat hij na een review wijzigde, telt als de data van voor de overwrite-import die de variant daarna wijzigt. Repeatloci en Paraphase-regio's vergelijken zelf wat ze bevroren.

**Waar in de code:** `backend/app/services/reviewed_variant_changes.py`; `frontend/src/pages/families/ReviewedVariantChanges.tsx`.

## Belangrijkste bestanden

| Bestand | Rol |
| --- | --- |
| `frontend/src/content/docs/acmg-classification.md` | De regels per criterium, zoals het labo ze leest |
| `frontend/src/lib/acmg/` | Catalogus, evaluator (ook mtDNA) en puntenschaal |
| `frontend/src/lib/cnvAcmg/` | De CNV-tabellen (gegenereerd uit de catalogus van de server), evaluator en puntenschaal |
| `frontend/src/pages/families/AcmgClassificationModal.tsx` · `CnvAcmgClassificationModal.tsx` | De classificatiedialogen |
| `backend/app/services/acmg_points.py` · `cnv_acmg_points.py` | Toegelaten sterktes en bereiken, de CNV-catalogus, herberekening op de server |
| `backend/app/services/small_variant_review_pg.py` · `small_variant_review_acmg.py` | Reviews opslaan, ACMG controleren, het bewijssnapshot |
| `backend/app/services/structural_variant_review_pg.py` | CNV/SV-reviews en CNV-ACMG |
| `backend/app/services/structural_variant_evidence.py` | Het bewijssnapshot van een CNV-classificatie en de vergelijking ervan |
| `backend/app/services/small_variant_review_tags.py` | Systeemtags, eigen tags, rechten |
| `backend/app/services/classification_drift_service.py` | Drift |
| `backend/app/services/reviewed_variant_changes.py` | Wat een overwrite wijzigde aan beoordeelde varianten |
| `backend/app/services/earlier_classifications.py`, `earlier_sv_classifications.py` | Hoe andere reviews de variant classificeren |
| `backend/app/services/clinical_audit_service.py` | Het klinische auditspoor |
