# Come funziona tigerASP (v4)

*Aggiornato al 21 dicembre 2026 per il branch `ast` (il codice come blocchi di regole in JSON, sotto). Prima: 18 dicembre 2026 (branch `main`: encoding sempre diretto, DECOMPOSE solo sulla porzione che esplode nel grounding, niente voti), versione 400 di `bench.py` (tigerASP v4, branch `v4`; la v3 è nel branch `v3`, la v2 nel branch `main`, la v1 nel branch `v1`). I dettagli tecnici sono nella voce "The agent, step by step" (in inglese); la specifica è nella voce "Specifica della v2"; i prompt sono nelle voci qui a sinistra, letti dal disco così come vengono inviati.*

tigerASP prende il testo di un problema e produce un encoding ASP per clingo. Lo fa **un solo agente** (un LLM con dei tool) che lavora nella **cartella del problema**. Lo stato sta solo nei file: ogni passo parte con la lista dei file della cartella e il compito del passo, e tutto quello che l'agente produce viene salvato lì.

**Branch `ast` (21 dicembre): il modello non scrive più ASP, scrive blocchi di regole in JSON.** Parte dal branch `decomposition` (spec, blocchi `% R<n>`, colpa).
- **Il meta-linguaggio** (`core/blocks.py`). Ogni requisito dello spec è un blocco, e ogni regola del blocco è un oggetto JSON con il suo `type` e le sue parti; i letterali restano scritti in ASP, quindi aggregati, confronti e letterali condizionali non hanno bisogno di una sintassi nuova. I tipi sono sei:
  - `rule`: `head` e `body`; senza corpo è un fatto.
  - `choice`: `head` contiene gli elementi come dentro `{ }`, con `lower`, `upper` e `body`.
  - `constraint`: solo `body`.
  - `weak`: `body`, `weight`, `priority` e `terms`.
  - `show`: `head` è `nome/arità`.
  - `template`: `head` è il nome del template, `renames` le coppie (predicato del template, predicato tuo).

  Lo schema è nella risposta pydantic, quindi la grammatica di Ollama lo impone. Esempio: `{"type": "constraint", "body": ["assign(T,H)", "assign(U,H)", "given_by(T,P)", "given_by(U,P)", "T < U"]}` diventa `:- assign(T,H), assign(U,H), given_by(T,P), given_by(U,P), T < U.`
- **Due rese dagli stessi blocchi.**
  - L'ASP che gira: un blocco per requisito, nell'ordine dello spec, aperto da `% R<n>: <testo>`. È lo stesso formato di `decomposition`, quindi la colpa (`core/blame.py`) lo legge com'era.
  - Una CNL, scritta senza LLM dal `meaning` dei predicati dello spec. PLAN ora scrive il `meaning` nominando gli argomenti con i loro tipi, per esempio "the Talk is given by the Person". La CNL sostituisce ogni tipo con l'argomento: `given_by(T,P)` diventa "the talk T is given by the person P". Le regole diventano "It is forbidden that ...", "For each case where ..., choose exactly 1 of: ...", "... when ...". Un predicato senza `meaning` adatto, un confronto o un aggregato restano scritti così come sono.
  - Il modello vede la CNL quando un blocco fallisce, e nei soggetti di BLOCK, DEBUG, GROUND e SPLIT.
- **Il verificatore, senza eseguire niente** (`issues`). Per ogni regola controlla:
  - i campi del suo tipo;
  - la sintassi e la safety: clingo fa il grounding della regola da sola, senza fatti; un template viene espanso prima;
  - l'arità dei predicati contro lo spec.

  Per il blocco intero controlla:
  - che legga solo gli input e ciò che definiscono i blocchi prima di lui;
  - che definisca ciò che lo spec gli assegna (`defined_by`);
  - che non definisca un input o un predicato di un altro blocco (un predicato è definito da un blocco solo);
  - che i suoi helper abbiano un nome loro, non dichiarato nel piano e senza `__`.

  Gli errori tornano nella stessa conversazione ("The framework checked your rules, without running them, and found these issues"), al massimo `ERROR_FIXES` volte di fila, e non sono tentativi.
- **BLOCK: un blocco alla volta, con un controllo sulle istanze** (`check`). I blocchi scritti fino a quello nuovo girano su ogni istanza, dalla più piccola, senza ottimizzazione (`--opt-mode=ignore`). Devono fare il grounding entro 30 s e il solving entro 30 s. Su un'istanza che ha un answer set (`.expected` con atomi, o vuoto) devono averne ancora uno, con l'output atteso forzato sui predicati di output che quei blocchi già definiscono: è lo stesso `forced` della colpa, ristretto a quei predicati. Se diventa UNSAT, i vincoli senza i quali c'è un answer set (`unsat_causes`) dicono il blocco colpevole. Se nessun vincolo lo spiega, il messaggio dice che le regole che definiscono l'output derivano atomi in più o in meno. Il controllo trova i blocchi troppo severi, non quelli troppo larghi: un blocco troppo largo si vede solo alla run dell'encoding intero.
- **Un blocco che fallisce il controllo** riceve, nella stessa conversazione, l'esito per istanza (stato, secondi, regole ground, cosa non va) e le sue regole in CNL ("The framework ran the blocks up to R1 on the instances, and they fail"), fino a `BLOCK_TRIES` (3) risposte. Se fallisce ancora, va in SPLIT. Se il controllo indica solo blocchi precedenti, il blocco passa: li giudicherà la run intera. L'ultima risposta resta comunque come blocco. Ogni risposta, con l'ASP, la CNL, i problemi e il controllo, è salvata in `blocks/R<n>.json`.
- **SPLIT** riparte dalla conversazione di ANALYZE e PLAN, come faceva DECOMPOSE, e la procedura è in parole, senza ASP. Il modello spezza il requisito in requisiti più piccoli (`R3.1`, `R3.2`, ...) e aggiunge i predicati aux che servono. Il framework fa tre cose:
  - li mette al posto del requisito nello spec;
  - assegna i predicati del requisito vecchio ai nuovi `choice`/`derived` che li nominano;
  - ricontrolla tutto lo spec: nomi delle parti, almeno due parti, solo predicati nuovi e aux, più gli errori dello spec di sempre.

  Lo spec tiene cos'era il requisito spezzato (`split`), e anche `notes/direct.md` lo dice. Il blocco vecchio viene tolto e BLOCK scrive quelli delle parti. Si può spezzare al massimo `MAX_DEPTH` (2) volte (`R3.1.1`). Un requisito che non si riesce a spezzare non viene più spezzato.
- **La run, DEBUG e GROUND.** Quando ogni requisito ha il suo blocco, l'encoding intero gira come sempre (`runs/`, `kept.json`).
  - Una run sbagliata, o che non gira, è un tentativo. Va in GROUND se è troppo lenta, altrimenti in DEBUG.
  - DEBUG e GROUND hanno ciascuno una conversazione nuova. Il soggetto è l'encoding blocco per blocco, in ASP e in CNL, con i tentativi e il report della run. Rispondono solo con i blocchi che cambiano (`blocks`), più `requirement`, il requisito che dicono di correggere. Un id nuovo è un requisito nuovo, con il suo testo, messo prima degli `show`.
  - Anche i blocchi cambiati passano dal verificatore: un blocco con errori ancora dopo `ERROR_FIXES` correzioni non cambia.
  - Quando le ultime due run sbagliate indicano lo stesso requisito (la colpa di `decomposition`), si va in SPLIT su quello.
  - Non c'è più FIX: gli errori di sintassi si fermano nel verificatore del blocco. Un encoding che non gira va in DEBUG con l'errore (`last_error.md`).
- **Il tool `clingo`** accetta `path` e `code` insieme: prima il file, poi il codice. Così il modello prova le sue regole sopra i blocchi già scritti: `{"path": "blocks/program.lp", "code": "<le sue regole in ASP>"}`.
- **Via:** WRITE, FIX, DECOMPOSE; le history condivise tra i passi del codice (ogni passo ha la sua conversazione); `parts/`.
- **Non ancora provato con il LLM vero:** i test (127) girano con un LLM finto; un bench non c'è ancora.

**Branch `decomposition` (20 dicembre): il piano è uno spec, WRITE scrive un blocco per requisito, niente più porzioni.** Il lavoro per una decomposizione utile parte da qui (il criterio, su cui siamo d'accordo con il relatore: si decompone per la correttezza, non per i tempi; si decompone solo una parte che le prove indicano come sbagliata, e un problema semplice resta diretto).
- **PLAN risponde con uno spec** (`core/spec.py`, risposta pydantic sotto lo schema JSON): i predicati, ognuno con il tipo di oggetto di ogni argomento (`Talk`, `Person`, `Int`), il ruolo (`input`, `output`, `aux`), cosa dice un suo atomo e i requisiti che lo definiscono; i requisiti atomici `R1`, `R2`, ..., ognuno di un tipo (`choice`, `derived`, `constraint`, `optimize`, `show`), con il testo a parole che usa i nomi dei predicati e, quando un template della libreria lo fa tutto, il suo nome (`piece`); le note (come si rappresenta e si limita la soluzione, come si controlla). Il formato viene dal decomposer `spec` della versione del relatore (Agentic ASP Solver), che il relatore considera buono.
- **Il framework controlla lo spec senza LLM:** gli input devono essere i predicati che le istanze danno (letti con clingo dai fatti) e viceversa; gli output quelli dei file `.expected`, quando ci sono; ogni output e aux è definito da un requisito `choice` o `derived` che lo nomina; ogni output è mostrato; ogni aux è usato; il nome di un `piece` è un template della libreria (i nascosti non ci sono). Gli errori tornano a PLAN **nella stessa conversazione** ("The framework checked your spec and found these issues: ..."), fino a 1 + `ERROR_FIXES` risposte; dopo si tiene l'ultimo spec. Il piano è scritto in `notes/direct.md` (testo con sezioni Predicates, Requirements, Notes) e `notes/spec.json`.
- **La conversazione di ANALYZE e PLAN resta in memoria** (`planning`): il passo che scriverà una parte da sola partirà da lì, senza rileggere e ripianificare. Motivo: la decomposizione deve costare poco.
- **WRITE scrive un blocco per requisito**, nell'ordine dello spec, ognuno aperto da `% R<n>: <testo>`; un requisito con un `piece` è l'applicazione di quel template, con le regole che adattano i predicati. FIX, DEBUG e GROUND tengono i blocchi. I blocchi sono la struttura su cui la decomposizione troverà la parte colpevole.
- **La colpa, dopo ogni run sbagliata** (`core/blame.py`): il framework cerca il requisito sbagliato solo con quello che esegue, mai con esempi inventati dal modello. (1) Un'istanza deve avere un answer set e l'encoding non ne ha: i vincoli senza i quali ne ha uno (lo faceva già il runner) stanno nei blocchi colpevoli. (2) Un'istanza con l'output noto (atomi nel `.expected`) che l'encoding sbaglia: si forza quell'output (`__expected(...)` e due vincoli per predicato) e si cercano i vincoli senza i quali c'è un answer set. (3) Nessuna delle due (un checker giudica le risposte, o l'encoding accetta anche l'output giusto e ne dà un altro), e l'encoding l'ha scritto DEBUG: il requisito che DEBUG dice di correggere, nel campo `requirement` della sua risposta ("the requirement of your plan (R1, R2, ...) whose rules were wrong: the one this code fixes"); se l'encoding è ancora sbagliato, quel requisito resta sospetto. Il modello lo sceglie confrontando una soluzione concreta (quella che il checker rifiuta, con il suo messaggio) con il testo dei requisiti, che è più facile che eseguire ASP a mente. (4) Nessuna di queste: i blocchi che il passo ha cambiato rispetto all'ultima run sbagliata, se sono al più metà dei blocchi. La colpa è salvata nella run (`blame`: requisiti, come, prove) e un evento la dice; quando ci sono prove (1 o 2) DEBUG le vede sotto il report ("The framework looked for the requirement at fault").
- **Il criterio di decomposizione:** quando le ultime due run sbagliate dopo il piano (e dopo l'ultimo DECOMPOSE, la sua compresa) indicano lo stesso requisito, quel requisito si decompone: la prima volta lo corregge DEBUG nella history condivisa, sapendo dove sbaglia; se resiste, va scritto da solo. Un problema semplice, giusto al primo encoding o corretto da un DEBUG, non si decompone mai. Nessuna soglia sul problema intero.
- **DECOMPOSE riscrive un requisito da solo, ripartendo dalla conversazione di ANALYZE e PLAN** (non rilegge e non ripianifica): il messaggio dà le prove delle due run, il testo del requisito, il suo blocco, cosa legge e cosa definisce, e il report; la procedura chiede di riscriverlo dal requisito, non rattoppando il blocco, di provarlo con clingo nel resto dell'encoding sull'istanza delle prove, e di rispondere solo con le regole del blocco. Il framework le mette al posto del blocco (la riga `% R<n>` resta), controlla che definiscano ancora ciò che il blocco definiva, salva la parte in `parts/R<n>.lp`, e tutto l'encoding gira di nuovo. È un tentativo.
- **Una risposta vuota si rifà subito dal suo ragionamento.** Quando il modello ragiona e non risponde niente (niente contenuto né chiamata), il messaggio vuoto non entra nella conversazione e lo stesso turno, con lo stesso schema, si chiede di nuovo con `think: false`, ma con il ragionamento appena fatto in un messaggio ("You reasoned as follows, and then wrote no message: ... Write now the message that follows from this reasoning, as one JSON object, without reasoning again."): la risposta segue da quel ragionamento, che resta salvato come suo; senza, sarebbe una risposta a caso; conta come un turno solo, non come chiamata in più né come tentativo, e un evento lo dice. Motivo: nel run del 20 dicembre su ball_sort due WRITE sono finiti senza codice: l'ultimo turno, solo risposta, è arrivato vuoto dopo 22 mila token di ragionamento, e nel secondo WRITE 5 turni di fila erano vuoti.
- **Via DECOMPOSE sulla porzione che esplode nel grounding:** un grounding troppo lungo va a GROUND. Motivo: il relatore dice che non ha senso decomporre per ridurre il tempo (decomponendo i tempi si allungano); decomporre serve a risolvere qualcosa di più semplice o a trovare un bug guardando qualcosa di più piccolo. Nella v6 le riscritture di una porzione avevano messo a terra in tempo 3 volte su 13.

**Dal 20 dicembre: l'interfaccia dei template nominati sotto il piano.** Quando il piano nomina template della libreria (`@dumbo/<nome>`, `@lib/<nome>`, con il nome con cui si applicano, maiuscole o minuscole), il framework mette sotto il piano la loro voce di catalogo, la stessa riga che dà `search_templates`: nome, cosa fa, cosa legge e cosa definisce, nella forma del suo codice. Il piano sta nella history condivisa di WRITE, FIX, DEBUG e GROUND, quindi l'interfaccia resta anche nei passi dopo. Il passo 1 della procedura dei template dice di leggerla lì, e di cercare con `search_templates` solo gli altri. Motivo: i risultati delle ricerche di PLAN restano nella sua conversazione, e WRITE riceveva solo i nomi. Nella validazione del 20 dicembre i piani nominavano template in 7 problemi su 18, ma gli encoding li applicavano solo in 3, e in tutti e 3 WRITE aveva rifatto la ricerca. Su shingoki e area_fifty_won WRITE non l'ha rifatta e ha scritto tutto a mano. Un nome che non è nella libreria, o un template nascosto, non porta niente.

**Dal 20 dicembre: i prompt con nomi che dicono dove vanno.** `task_*` è il compito di un passo (`task_analyze`, `task_plan`, `task_code`, che ora contiene anche le regole ASP e la riga della procedura, prima `asp.md` e `procedure.md`), `subject_*` il suo soggetto (`subject_encoding`, `subject_error`, `subject_portion`), `procedure_*` le procedure (prima `step_*`); i pezzi inclusi dicono a cosa servono (`last_wrong`, `searched_before`, `error_repeated`, `error_in_template`, `your_plan`). I testi mandati al modello non cambiano.

**Dal 20 dicembre: niente regole di clingo nel FIX.** Le regole del promemoria che un errore viola non arrivano più accanto all'errore (`core/clingo_rules.py`, `CLINGO_RULES`, `CLINGO_RULES_CLOSE` tolti): sotto, "Le regole di clingo accanto all'errore".

**Dal 20 dicembre: il ragionamento in ogni turno è l'unico modo.** Il flag `ADAPTIVE` non c'è più: quello che faceva `ADAPTIVE=on` (con cui sono girati tutti i bench della v6) è il comportamento fisso, e il ramo `off` è stato tolto. Ogni turno ragiona al livello di `THINK`, senza limite di token (`MAX_TOKENS` vale 0 di default: resta solo `LLM_TIMEOUT`); niente tool `think`; ANALYZE e PLAN ragionano a parole con un system prompt senza ASP, e l'ASP arriva nel compito dei passi che scrivono codice. Con il ramo `off` sono spariti anche `PLAN_TEMPLATES` (il catalogo dei template più vicini al problema nel messaggio di PLAN) e il codice morto del livello LLM (la riparazione delle chiamate native, `ask`). I messaggi mandati al modello sono identici a quelli di `ADAPTIVE=on`.

**Dal 18 dicembre: niente decomposizione completa, niente voti.**
- **L'encoding si scrive sempre diretto.** ANALYZE, un solo piano (`notes/direct.md`; senza piano si richiede, al massimo `ERROR_FIXES` volte), poi WRITE e le correzioni. Non ci sono più il voto sul piano migliore tra 3 (`PLANS`) né il voto sulla difficoltà (`DECOMPOSE_FROM`): nei bench del 18 dicembre giravano con `PLANS=1` e `DECOMPOSE_FROM=5`, quindi non decidevano niente (difficoltà [3, 3, 3] su hot_pots, hashi, fortress; [4, 3, 4] su slant).
- **DECOMPOSE lavora solo sulla porzione che esplode.** Quando il grounding di un'istanza va in timeout, il codice prende dalla run le regole dell'encoding che fanno più regole ground (al massimo 3 chiavi, fino all'80%) e quelle che leggono i predicati pesanti: è la porzione P<n> (`portions/P1.json`), con quello che legge e quello che il resto dell'encoding usa, mostra o deve dare. L'agente riscrive solo la porzione, in una conversazione sua; le nuove regole prendono il posto delle vecchie (tra due commenti `% portion P1 ...` e `% end of portion P1`) e il resto dell'encoding, magari giusto, resta com'è. Se non c'è una porzione (le regole pesanti sono di un template o dei fatti) o con `DECOMPOSE=off`, si va in GROUND su tutto l'encoding.
- **PLAN può cercare i template.** PLAN ha di nuovo `search_templates`, descritto senza dire ASP: una libreria di pezzi di codice testati che risolvono parti comuni a tanti problemi. Il piano nomina i pezzi che userà, e un piano che ne nomina uno porta in WRITE la procedura per applicare un template.
- **Via il codice della decomposizione completa:** decomposer, checker, generatore di test, subtask, template `tiger/S<k>`, encoding finale, colpa, `use=`, il comando `decompose`, `--votes`, la strategia `subtasks` dei worker. La pagina mostra ancora voti, decomposizione e subtask delle cartelle vecchie.

**La v4 in breve (fino al 18 dicembre).** È la v3 su una macchina a stati, più semplice:
- **Le mosse sono tabelle.** Ogni stato ha la sua azione e gli stati in cui può andare; una mossa verso un altro stato è un errore, non un cambio silenzioso. Il modello, dentro una conversazione, può nominare: da ANALYZE, ANALYZE o PLAN; da PLAN, PLAN; da WRITE/FIX, WRITE, FIX o DONE; dopo un tentativo fallito anche DEBUG e GROUND. Il codice, dopo una run: da WRITE, FIX, DEBUG, GROUND di nuovo a uno di questi, oppure a una fine: DONE (giusto), DECOMPOSE (l'encoding diretto dopo `DIRECT_ATTEMPTS` tentativi), STOP (tentativi finiti). Encoding diretto, encoding finale e subtask girano sulla stessa macchina; cambia solo cosa succede a un tentativo fallito.
- **La difficoltà decide.** Dopo il voto sul piano migliore tra i 3, un voto stima la difficoltà del problema da 1 a 5 leggendo il piano scelto (scelte, derivati, condizioni e quanto dipendono tra loro; 4: uno stato che cambia nei passi, o più parti che devono combaciare). Da `DECOMPOSE_FROM` (4) in su si decompone subito; sotto si scrive l'encoding diretto, e si decompone dopo `DIRECT_ATTEMPTS` (3) encoding diretti sbagliati. Con `DECOMPOSE=off` non si decompone mai: niente voto di difficoltà, e dopo `DIRECT_ATTEMPTS` encoding diretti sbagliati si va in STOP con l'encoding migliore. Sparisce il voto "continuare a correggere" (`continue_fixing`). Il voto `write_directly` della v3 diceva quasi sempre sì (v3q: [True, True, True] su ball_sort, buttons_and_scissors, centered_door e crazy_frog, poi decomposti dopo i tentativi diretti). Motivo: in v3p i 10 problemi risolti in diretto erano tutti 10/10 in circa 3 ore, quelli decomposti circa 20 ore per 6/80; in v3m il voto diceva "continua" ogni volta, quindi decideva comunque il limite.
- **Esempi neutri nei prompt** (20 dicembre). Gli esempi di codice delle procedure (FIX, GROUND, WRITE, applicazione dei template), del promemoria di clingo e della nota sull'adattamento dei template erano righe prese dai run sui problemi del benchmark: l'adattamento era l'encoding di sudoku con `@dumbo/Sudoku` (`clue(R,C,V)` → `assign(R,C,V)`), gli esempi di FIX regole di ball_sort e water_sort (`bottle(1..N) :- bottles(F,E), N = F+E.`, altezza e cima di una bottiglia, niente mosse da una bottiglia vuota), il promemoria la regola dei chip di centered_door. Ora sono scritti su un dominio che nessun problema usa (lavori, macchine, turni; per l'adattamento `@dumbo/transitive closure` su una relazione per giorno), con le stesse regole e gli stessi errori: nessun loro predicato compare nei testi, nelle istanze o negli output dei 36 problemi, e ogni esempio è stato provato con clingo (quello sbagliato dà l'errore che la procedura nomina, quello giusto gira). Perché: un esempio del prompt che è un pezzo della soluzione di un problema del benchmark lo aiuta, e i risultati su quei problemi non misurano più il framework.
- **Solo la cartella** (20 dicembre). I tool leggono e scrivono solo la cartella e mai i suoi file nascosti (il puntatore al checker, i template nascosti): `cat` e `grep` rispondono "there is no file" anche quando il percorso li nomina. Un codice con `#include` o `#script` (fuori dai commenti) non gira, né nel tool clingo né come encoding. Prima `grep` con un percorso esplicito leggeva un file nascosto, e un `#include` poteva leggere qualunque file, anche le istanze nascoste; nei 1.450 run salvati non è mai successo. Anche le descrizioni di `search_templates` non danno più esempi dei problemi ("latin square, all different" e "every value once per row" diventano "assignment, all different" e "one value for each element").
- **La soluzione attesa è la risposta** (20 dicembre). Quando un'istanza dà gli atomi della soluzione attesa, quella è la sua risposta, non una tra tante: l'encoding deve dare lei e nient'altro sui predicati di output (come `UNSAT` vuol dire nessun answer set). La run chiede due answer set a clingo, proiettati sull'output (ottimi, se ottimizza), e un encoding che ne ha un altro è sbagliato, con gli atomi che ha in più e in meno. Un'istanza con più risposte arriva con un checker invece degli atomi: i checker dei contest e, per minizinc_derby (più ordini ottimi), il controllo dell'intrattenimento. La regola non dipende dal problema né da come viene valutato. Prima un encoding con la soluzione attesa tra altri answer set era giusto sulle istanze viste.
- **Si tiene il migliore.** Dopo ogni run (diretta o finale) il codice tiene l'encoding giusto sul maggior numero di istanze viste (a parità il più nuovo; uno che non gira vale −1). Il giro finisce con quello. In v3p buttons_and_scissors finiva con l'ultimo encoding finale, 0 su 3, dopo un diretto con 2 su 3: 0/10 sul benchmark.
- **La decomposizione è quella della v3**, solo scritta sulla macchina a stati.
- **L'help della console** elenca tutte le variabili d'ambiente che cambiano il framework, prese dal codice.
- **Le regole di clingo accanto all'errore** (dal 15 al 20 dicembre, tolte). Il promemoria di clingo è una lista di regole con un nome (`Names`, `Bodies`, `Safety`, ...; 17 in tutto, comprese quelle sulla messa a terra) e resta intero nel prompt di sistema. In più, un errore di clingo porta subito sotto di sé le regole che viola: le trovano dei pattern degli errori tipici sulle righe nominate dall'errore (maiuscola prima di `(`, `=<`, `//`, `min(`, gruppi tra parentesi nel corpo, aggregati dentro l'aritmetica o in testa, `unsafe`, prosa al posto del codice) e, se nessun pattern scatta, l'embedder della ricerca dei template (al massimo 2 regole, coseno almeno `CLINGO_RULES_CLOSE` = 0.65). Perché: nella griglia g1, 99 encoding su 205 non giravano, 57 per forme di altri linguaggi, varie già vietate dal promemoria; g1D su centered_door ha scritto `Ns(N)` in 13 encoding di fila. Misurato offline sugli errori dei run v4: 459 su 462 prendono le regole dai pattern, 1 dall'embedder, 2 nessuna. Tolte il 20 dicembre: con i prompt della v6 gli errori di clingo sono diventati rari, e nel run dev della v6 le regole sono arrivate con 5 errori (4 volte Safety, che l'errore dice già con "unsafe variables"; 1 Aggregates); in validazione e nel test del 20 dicembre nessun FIX. Nessun run le ha confrontate con il FIX senza. Il promemoria intero resta in WRITE, DEBUG e GROUND.

**La v3 in breve.** Il codice è un solo ciclo: ogni messaggio del modello è un oggetto JSON, una chiamata a un tool o la risposta, con il campo `next_step`, il passo che vuole dopo (ANALYZE, PLAN, WRITE, FIX, DEBUG, GROUND, DONE).
- **Il modello propone, il codice corregge.** Una chiamata con un altro passo sposta la conversazione su quel passo. La risposta chiude la conversazione: il suo codice gira, e la run decide il passo dopo. Se non gira va in FIX, se è giusto in DONE, se è sbagliato è un tentativo e va in DEBUG (in GROUND se è troppo grande o lento). Dopo `DIRECT_ATTEMPTS` encoding diretti sbagliati si va in DECOMPOSE (v4; nella v3 decideva un voto).
- **Analisi, piano, voto.** In ANALYZE ogni messaggio è un comando (niente risposta) con `next_step` ANALYZE o PLAN: il modello resta in ANALYZE finché lo dice e passa a PLAN quando vuole (dopo `TOOL_CALLS` comandi lo sposta il codice). In ANALYZE la history si riempie con i file letti, e in PLAN c'è ancora. La risposta di PLAN è il piano (`{"tool": "answer", "next_step": "PLAN", "plan": ...}`). ANALYZE si fa una volta sola; da lì partono `PLANS` (3) piani, ognuno in una conversazione sua con un seed diverso (seed, seed+1, seed+2), e un voto `{"best": 1|2|3}` sceglie il migliore (a parità vince il primo). Il codice scrive il piano scelto in `notes/<pezzo>.md`. Poi (v4) un voto `{"difficulty": 1..5}` sul piano sceglie tra WRITE e DECOMPOSE; nella v3 era un voto `{"write_directly": bool}`. Poi la history riparte dal compito e dal piano. Dal 16 dicembre i passi sullo stesso codice (WRITE, FIX, DEBUG, GROUND) condividono una history compatta: il prompt di sistema una volta, poi per ogni passo chiuso il suo compito (il primo con il piano; dopo un run, l'errore o il report delle istanze sbagliate) e il codice che ha risposto. Le istruzioni dei passi chiusi e le loro chiamate ai tool non restano. Il passo in corso aggiunge la lista dei file com'è ora, il suo compito e cosa chiede. Un piano nuovo fa ripartire la history.
- **I template in PLAN** (dal 16 al 20 dicembre, senza `ADAPTIVE`). PLAN non vedeva più tutta la libreria (77 template, circa 21 mila caratteri), ma i template che le ricerche del modello in ANALYZE hanno trovato e i `PLAN_TEMPLATES` (8) più vicini al testo del problema (o all'obiettivo e alla descrizione del subtask), cercati con lo stesso embedder con un'istruzione per testi di problemi, senza doppioni. Senza embedder vede solo quelli trovati. Il risultato di `search_templates` e PLAN dicono che un template si applica e non si legge: in graeco_latin il modello aveva provato 5 volte a leggerne il codice con `cat` e `grep`.
- **La lista dei file.** Il prompt di sistema non descrive più la cartella. La lista dei file all'inizio di ogni passo è ricorsiva, com'è in quel momento, e dice una volta cosa contiene ogni tipo di file che c'è (`instances/: ...`, `runs/: ...`).
- **Dopo il piano non si torna indietro.** Lo schema di ogni turno ha solo i passi possibili (ANALYZE: ANALYZE, PLAN; PLAN: PLAN; dopo: WRITE, FIX, DONE, più DEBUG e GROUND solo quando il codice ha già un tentativo fallito o il passo è uno dei due), e il codice ignora comunque un ritorno ad ANALYZE. DEBUG e GROUND prima di un tentativo fallito non hanno niente da correggere: il 9 dicembre (v3g, ball_sort) gemma4 passava WRITE → DEBUG → WRITE → DEBUG senza scrivere un encoding. Motivo: il 9 dicembre gemma4, su un subtask di ball_sort, tornava in ANALYZE, riscriveva lo stesso piano e ripassava a WRITE (2.200 giri in 90 minuti); poi, con un piano nuovo ogni volta, riscriveva il piano di S1 ogni pochi minuti e non scriveva mai il codice.
- **I fallimenti restano fino al nuovo piano.** Il compito elenca i tentativi falliti dall'ultimo piano in poi.
- **La decomposizione parte dal piano.** Il decomposer riceve il piano dell'encoding diretto e i suoi fallimenti. Dopo, il piano è la decomposizione: la scelta dei subtask la riceve, e l'encoding finale la ha come piano (parte da WRITE).
- **I file.** `agent.py` (il ciclo: classi delle chiamate, decide, esecuzione dei tool, loop, main); `core/spec.py` (lo spec del piano e i suoi controlli); `support/` (run sulle istanze, eventi per la pagina, worker, statistiche del benchmark).

## Il flusso

```
ANALYZE ─► PLAN: uno spec (predicati, requisiti R1..Rn, ognuno con il template che lo fa, se c'è),
           controllato dal framework
   ─► BLOCK, per ogni requisito in ordine: regole in JSON ─► verificatore (errori: di nuovo, max ERROR_FIXES)
          ─► blocchi fin qui sulle istanze (output atteso forzato) ─► fallisce: di nuovo, max BLOCK_TRIES
          ─► ancora fallisce: SPLIT in R<n>.1, R<n>.2, ... (max MAX_DEPTH) ─► BLOCK sulle parti
   ─► run dell'encoding intero sulle istanze
   corretto: DONE
   sbagliato o non gira: tentativo F<n> ─► DEBUG (risultati sbagliati) o GROUND (troppo lento),
                                          che cambiano blocchi; stesso requisito colpevole due volte: SPLIT
   dopo MAX_ATTEMPTS=10 tentativi: STOP, si tiene il migliore (il più giusto sulle istanze viste)
```

## La cartella del problema

| file | cosa contiene |
|---|---|
| `problem.md`, `instances/<nome>.lp`, `instances/<nome>.expected` | il problema e le istanze; l'agente non può scriverli |
| `notes/direct.md`, `notes/spec.json` | il piano: lo spec della risposta di PLAN, in ordine, con i requisiti spezzati |
| `blocks/blocks.json` | le regole di ogni requisito, come il modello le ha risposte (JSON) |
| `blocks/program.lp`, `blocks/program.md` | l'encoding che fanno i blocchi, in ASP, e lo stesso in CNL |
| `blocks/R<n>.json` | ogni risposta del blocco R<n>: regole, ASP, CNL, errori del verificatore, controllo sulle istanze |
| `encodings/encoding_K.lp` (+ `.json`) | gli encoding, numerati da 1; il json dice passo, fase, strategia, conversazione e, per DECOMPOSE, la porzione riscritta |
| `runs/encoding_K.json` | come è andato l'encoding K su ogni istanza: esito, secondi di grounding e solving, regole ground divise per origine |
| `runs/encoding_K.lp` | il programma che è girato: l'encoding con i template espansi com'erano in quel momento |
| `kept.json` | `{"encoding": K}`: il migliore finora, quello con cui finisce il giro se nessuno è giusto |
| `failures.json` | i tentativi falliti: `F1`, `F2`, ... con la strategia e cosa è andato storto |
| `portions/P<n>.json` | una porzione decomposta: l'encoding da cui viene, le istanze, le regole più pesanti, le righe, il codice, cosa legge e cosa definisce |
| `votes/`, `subtasks/`, `templates/` | solo nelle cartelle di prima del 18 dicembre: i voti, la decomposizione completa e i template dei subtask |
| `conversations/` | ogni conversazione con il LLM, in ordine (l'agente non la vede) |
| `history.jsonl` | i comandi e le azioni, mostrati in diretta dalla pagina (l'agente non la vede) |

L'agente può scrivere file suoi (note, prove) ma non i file del framework: gli encoding, per esempio, li salva il codice dalla sua risposta, così la numerazione resta giusta.

## I passi

**Analisi.** L'agente legge il problema e le istanze una volta (ANALYZE), passa a PLAN quando vuole e scrive un piano. Poi si scrive l'encoding diretto. Nella v2 la scelta tra diretto e decomposizione era un passo a parte con una risposta JSON `{"decompose": bool, "why": string}`; nella v3 il `next_step` del modello, poi un voto; nella v4 fino al 18 dicembre un voto sulla difficoltà del piano e un limite di encoding diretti sbagliati (`DIRECT_ATTEMPTS`). Ora il problema intero non si decompone mai.

**L'encoding.** Prima l'analisi (stati ANALYZE e PLAN, vedi i tool): l'agente cerca i template della libreria (`search_templates`, i k più vicini) e fa il piano. Poi, in una conversazione nuova che parte dal piano, li applica e scrive il resto (WRITE), provando il codice con il tool `clingo`. L'encoding della risposta viene salvato e girato su tutte le istanze della cartella.
- Un errore di clingo (sintassi, grounding) **non è un tentativo**: l'agente lo corregge subito, al massimo 3 volte di fila; poi l'encoding conta come tentativo fallito.
- **Errori detti sull'encoding.** clingo indica righe del programma espanso, che l'agente non vede. Ogni posizione diventa la riga dell'encoding, oppure `in the rules of template @lib/<nome> (applied at line 1)`. Se l'errore è in un template, il passo di correzione lo sa: il codice del template è testato e non cambia mai, quindi la causa è cosa gli passa la chiamata; controlla arità e forma di ogni predicato rinominato e corregge le sue regole o la chiamata, oppure smette di applicarlo e scrive lui cosa fa. Fino alla v3 poteva anche copiarne le regole nell'encoding, modificate, contro la regola del system prompt.
- **Errori di dumbo-asp in chiaro.** Una chiamata `__apply_template__(...)` senza il punto finale si mangiava il resto del file, e l'errore di dumbo-asp mostrava tutto il file (qwen3.5:122b su ball_sort, 7 dicembre: 2 encoding). Ora l'errore dice le righe delle chiamate senza punto. Un template che non è della libreria (`tiger/S1` delle cartelle vecchie) è detto come tale.
- **Niente ricerche ripetute a vuoto.** Se i passi precedenti hanno cercato nella libreria e nessun encoding ha applicato un suo template, il compito non chiede più di cercare: dice le parole chiave già cercate e di non cercarle di nuovo.
- Un risultato sbagliato **è un tentativo**. Ogni nuovo compito comincia con `Attempts done: N. List of failures:` e la lista `- F1: encoding 1, <strategia> -> <cosa è andato storto>`.
- Ogni encoding sbagliato va in DEBUG, GROUND o DECOMPOSE, fino a `MAX_ATTEMPTS` (10) tentativi; poi STOP con il migliore (5 fino al 19 dicembre: in v4l hashi era giusto al quinto tentativo in un run e si fermava a 5 senza encoding giusto nel successivo). Fino al 18 dicembre, dopo `DIRECT_ATTEMPTS` (3) tentativi diretti falliti si decomponeva tutto il problema; nella v3 decideva anche un voto `{"continue_fixing": bool}`, che in v3m diceva "continua" ogni volta.

- **Template supplementari** (13 dicembre). Oltre ai 30 template di dumbo-asp (`@dumbo/<nome>`), la libreria ha 21 template supplementari (`@lib/<nome>`, `core/library/supplementary.yaml`): i pattern comuni di ASP, presi da manuali e guide e scritti nello stile generate-define-test della loro fonte, che ognuno cita (guida di Potassco, *Answer Set Solving in Practice*, *Answer Set Programming* di Lifschitz, il primer di Eiter, Ianni e Krennwallner, Gebser e Schaub su AI Magazine). Sono assegnamenti (un valore per elemento, valori distinti, biiezione, sottoinsieme con dimensione limitata, ordine con precedenze), grafi (colorazione, ciclo e cammino hamiltoniani, insieme indipendente, copertura dei vertici, cricca, matching, distanze da un nodo), adiacenza su griglia (4 e 8 vicini), azioni (un'azione per passo, transizione di stato STRIPS con inerzia e obiettivo all'orizzonte) e risorse (zaino, bin packing, copertura minima di insiemi, nessuna sovrapposizione su una risorsa). Ognuno ha test scritti a mano dalla descrizione (`supplementary_tests.yaml`, tutti gli answer set). Si definiscono nel programma che li applica, come i template dei subtask. `LIBRARY_SUPPLEMENTARY=off` li toglie, per i confronti. Motivo: la libreria di dumbo-asp copre chiusure, cammini, insiemi e qualche puzzle, ma nessuno dei pattern generate-and-test da cui parte la maggior parte degli encoding; vengono da manuali, non dai problemi del benchmark, perché la libreria resti generale.
- **Moduli e composti** (14 dicembre). La libreria supplementare è fatta di **moduli**, 35, ognuno con un solo compito: una scelta, un predicato derivato, una condizione o un'ottimizzazione. Tra questi:
  - per i grafi: `one successor and one predecessor`, `at most one successor and one predecessor`, `single first node`, `reachability`, `every node reached`;
  - per la pianificazione: `time steps`, `initial state`, `action effects`, `inertia`, `preconditions`, `goal at the horizon`, `goal reached at some time`;
  - per le risorse e la programmazione dei compiti: `sum within capacity`, `maximize the value`, `no two tasks overlap`.

  I 12 pattern fatti di più pezzi sono **composti**: il loro codice applica i moduli, con i predicati che passano tra un modulo e l'altro resi locali (`__`). Per esempio `hamiltonian path` è `at most one successor and one predecessor`, poi `single first node`, `reachability` e `every node reached`. Tra i composti c'è anche un pattern nuovo, `STRIPS reaching the goal at some time`.

  Un composto si definisce dopo i suoi moduli, ognuno una volta sola, nel programma che lo applica. La ricerca e il piano lo trovano ancora per nome, e nel catalogo la sua riga finisce con "Made of: @lib/..., @lib/... (each can be applied alone)". Un problema che vuole il pattern meno una condizione applica solo i moduli che gli servono: un cammino che non deve passare da tutti i nodi sono i primi due moduli sui nodi scelti, senza `every node reached`. Ogni modulo ha i suoi test, e i 21 pattern di prima tengono i loro, che ora girano sui composti (71 casi in tutto). Il catalogo che PLAN vede passa da circa 3.200 a circa 5.100 token.

  Motivo: in v4l e v4m il modello trovava il template giusto e non lo applicava, perché una sua condizione non andava bene. Per esempio, il cammino di crazy_frog non deve passare da tutti i nodi, e un obiettivo si può raggiungere prima dell'orizzonte. Un template fatto di un solo blocco si prende o si lascia tutto intero.

**DECOMPOSE: la porzione che esplode.** Quando il grounding di un'istanza va in timeout (`the grounding takes more than 30 s`), il codice prende dalla run le regole ground contate in 10 s per chiave (il predicato della testa, `:-p` per un vincolo su `p`) sulle istanze andate in timeout, e sceglie le chiavi più pesanti, al massimo 3, finché fanno l'80%. La porzione sono tutte le regole dell'encoding con quelle chiavi, più quelle che leggono un predicato pesante: così il predicato che esplode sta dentro la porzione e può cambiare, e l'interfaccia è quello che il resto ne legge. Dal resto dell'encoding il codice ricava cosa legge la porzione (i predicati che usa e non definisce) e cosa deve definire (i suoi predicati che il resto legge, mostra, o che l'output atteso di un'istanza nomina). Un esempio giocattolo:

```
num(1..300).
pair(X,Y,Z) :- num(X), num(Y), num(Z), X < Y.      <- pair: 900.000 regole ground su 950.000
sum(X,Y) :- pair(X,Y,_).                            <- legge pair: dentro la porzione
:- sum(X,Y), X+Y > 1000.
out(X) :- sum(X,_).

porzione P1: righe 2, 3; legge num/1; definisce sum/2
```

DECOMPOSE è una conversazione sua (non la history di WRITE, FIX, DEBUG, GROUND): la lista dei file, la porzione con le sue righe, le regole ground per chiave, cosa legge e cosa definisce, il piano, e "Rewrite only the rules of the portion above, so that they ground far less with the same meaning" con la procedura `decompose` (spezzare la porzione in parti piccole con predicati loro, legare ogni variabile al dominio più piccolo, unire su un argomento comune invece di incrociare domini, contare con un aggregato invece di portarsi un contatore; nomi nuovi per gli helper; provare con clingo il resto dell'encoding con le nuove regole). La risposta ha solo le nuove regole. Il codice le mette al posto delle vecchie, tra `% portion P1, rewritten to ground less: reads num/1; defines sum/2` e `% end of portion P1`, e gira tutto l'encoding (è un tentativo, come DEBUG e GROUND). Nuove regole che non possono stare lì sono un errore dell'encoding, da correggere in FIX: non si leggono, non definiscono un predicato che serve al resto ("the new rules do not define sum/2, which the rest of the encoding needs"), oppure un loro helper è un predicato del resto. Se il nuovo encoding va ancora in timeout, la sua run dà la porzione P2. Se la run non ha una porzione (le regole pesanti sono di un template o dei fatti) o con `DECOMPOSE=off`, si va in GROUND su tutto l'encoding.

Motivo: fino al 18 dicembre un problema difficile si spezzava in subtask, ognuno implementato e testato come template prima di un encoding finale; ma riscriveva tutto il problema anche quando esplodeva una parte sola dell'encoding, e nei bench v4j e v4k (con `DECOMPOSE_FROM=5`) non è mai partito. La porzione lascia la parte giusta dove sta.

## I comandi

Si danno dalla console nel terminale (`tiger chat`, sotto), oppure dalla riga di comando con `tiger <comando> CARTELLA` (il comando `tiger`, installato da `poetry install`; senza installarlo `python cli.py`):

| comando | cosa fa |
|---|---|
| `solve` | un giro completo: analisi, piano, encoding con correzioni e porzioni, fino a un encoding (anche sbagliato) |
| `code` | un encoding, una volta, dal piano (scritto prima se manca), finché gira, giusto o sbagliato |
| `run --encoding-n K` | gira l'encoding K sulle istanze (senza `--encoding-n`, l'ultimo) |

I tentativi si contano dai file, quindi si sommano tra comandi diversi sulla stessa cartella.

Serve Python 3.13 o successivo: dal 18 dicembre tigerASP usa dumbo-asp 0.5.1 com'è, senza patch. La 0.5 legge ogni istruzione di clingo (direttive, negazione classica, pool, confronti nella testa), dà ai costi di ogni applicazione il suo id e, con `prefix="auto"`, nomi locali uguali a ogni espansione dello stesso codice; prima un modulo apposta riscriveva il parser della 0.3.17 e il templater etichettava da sé i costi. Resta solo la registrazione dei template di dumbo-asp all'import, prima dei thread (la sua non è sicura con più thread).

Altri comandi guardano e controllano, senza l'agente e senza cambiare niente (dal 18 dicembre, come la riga di comando `tiger` della proposta v5 di Alviano, typer e rich):

| comando | cosa dà |
|---|---|
| `tiger ping` | per ogni server LLM: il modello, le impostazioni (think, campionamento, contesto, limite della risposta), il contesto con cui il modello è caricato adesso, se sa ragionare; poi se ci sono tutti i server, i modelli e l'embedder (esce con 2 se no) |
| `tiger templates [--search PAROLE] [--folder CARTELLA]` | i template che l'agente può applicare, o i più vicini alle parole chiave come li dà `search_templates`; quelli nascosti a parte |
| `tiger template NOME` | un template: descrizione, predicati letti e definiti, fonte, test, codice |
| `tiger expand CARTELLA [-k K] [-o FILE]` | un encoding (default quello tenuto) con i template espansi: ASP che clingo legge |
| `tiger status CARTELLA` | il comando in corso, ogni encoding (passo, porzione riscritta, esito, istanze giuste, template, strategia), le porzioni decomposte |
| `tiger show CARTELLA [-k K]` | problem.md, le istanze con cosa devono dare, un encoding e il report della sua run |

**Template nascosti.** `HIDE_TEMPLATES` (nomi o pattern glob separati da virgole: `@dumbo/*Latin*,@lib/reachability`) e il file `.hide_templates` della cartella (uno per riga; il bench lo scrive da `hide_templates` nel `meta.yaml` di un problema) nominano template che l'agente non trova (ricerca, PLAN) e non può applicare: un encoding o un `clingo` che ne applica uno non gira ("the template ... is hidden in this problem: write what it does instead"). Di default nessuno. Dal 20 dicembre sudoku, latin_diagonal e graeco_latin nascondono nel loro `meta.yaml` i cinque template di dumbo-asp che li risolvono interi (Sudoku, Latin Square, Diagonal Latin Square, Graeco-Latin squares, Diagonal Graeco-Latin squares): nel run v6 gli encoding tenuti di latin_diagonal e graeco_latin li applicavano, e il risultato non misurava il framework. Lo stesso vale per Claude Code.

## I tool dell'agente

Sono deterministici: il modello dà solo i contenuti (un percorso, un testo, delle parole chiave), il resto lo fa il codice.

| tool | cosa fa |
|---|---|
| `cat`, `grep` | leggono la cartella (senza i file interni); `cat` dà il file intero. La lista dei file arriva già a ogni passo |
| `echo` | scrive un file dell'agente (mai `problem.md`, un'istanza o un file del framework) |
| `clingo` | gira codice ASP su un'istanza (stato, secondi di grounding e solving, regole ground, answer set), dopo aver espanso i template della libreria (`@dumbo/...`, `@lib/...`) con dumbo-asp |
| `search_templates` | i k template della libreria più vicini a delle parole chiave (embedding), con il nome con cui si applicano; in PLAN si chiama allo stesso modo ma è descritto come una libreria di pezzi di codice testati, senza ASP |

**File interi.** `cat` dà il file intero, fino a 20.000 caratteri (circa 6.000 token). Solo un'istanza grande è più lunga (la più grande dei benchmark ha 196.530 caratteri, la mediana 354): allora `cat` dà le prime righe e dice quanto è lungo il file, e il resto si legge con `grep`.

- Motivo: prima `cat` dava i file a blocchi di 80 righe e 3.000 caratteri, e il tool `next_block` il blocco successivo. Nelle run del 7 e 8 dicembre 308 `cat` su 2.731 sono arrivati tagliati: 195 erano le note dell'agente stesso (`notes/`, che finiscono con il Plan), 37 encoding, 31 run. In 89 casi l'agente non ha chiamato `next_block` ed è andato avanti con il solo primo blocco.

**Template senza involucro** (fino al 18 dicembre). `cat` e `grep` mostravano un template dei subtask senza le righe che il framework aggiungeva (`__template__`, `__doc__`, `__end__`): su ball_sort (6 dicembre) l'agente aveva copiato l'involucro nella risposta, e dumbo-asp rifiutava il template annidato in 7 encoding su 22. Con i subtask è sparito anche l'involucro.

**Il ragionamento.** Ogni turno dell'agente, ANALYZE compreso, parte con il thinking acceso al livello di `THINK` e il modello ragiona quanto vuole, come il thinking adattivo che Claude Code chiede (`thinking: {"type": "adaptive"}`, `effort: high`): Ollama lo passa a `/api/chat` come thinking acceso, e per qwen i livelli non cambiano niente. Il turno non ha limite di token (`MAX_TOKENS` = 0: resta `LLM_TIMEOUT`, 600 s). Il ragionamento si salva nella conversazione del passo, dove la pagina lo mostra, e non viene mai rimandato al LLM. Il system prompt non parla di ASP: un agente che risolve problemi in una cartella, i passi, e solo `cat`, `grep`, `echo`. ANALYZE ha solo questi tool; PLAN anche `search_templates` descritto a parole ("Search a library of tested pieces of code, each solving a part that many problems share ..."), con il risultato senza le istruzioni per applicare un template; il loro messaggio dice di ragionare e scrivere a parole, senza codice nemmeno nel ragionamento. L'ASP arriva nel messaggio di ogni passo che scrive codice (WRITE, FIX, DEBUG, GROUND, DECOMPOSE): "The code is Answer Set Programming (ASP), for clingo. In this step you also have these tools:", `clingo` e `search_templates`, poi le regole dei template e del codice.

- **Da dove viene.** Dal 18 al 20 dicembre era l'impostazione `ADAPTIVE=on`; con `off` (il default di allora) i turni non ragionavano (`think: false`), ogni chiamata aveva `num_predict` = `MAX_TOKENS` (8192), il system prompt conteneva l'ASP e tutti i tool, e l'agente ragionava solo chiamando il tool `think` (la conversazione più una domanda, con thinking acceso e senza tool; il risultato erano le conclusioni).
- **Perché niente limite.** Il limite di 8192 veniva dai run v3f del 9 dicembre su ball_sort: il 95% delle chiamate stava sotto i 4.000 token, e le poche sopra gli 8.000 costavano ore senza dare niente (gemma4 ripeteva "I'm done. Wait, one more thing" per 48.551 token, due volte; qwen3.8 in DEBUG ha ragionato 92.005 caratteri girando in tondo). Ma nel primo bench con il ragionamento in ogni turno (v4h, 18 dicembre, 57/72) su slant 65 turni sono stati tagliati a 8192 token dopo 16-26k caratteri di ragionamento e sono tornati vuoti.
- **Perché niente `think`.** In v4c l'85% dei risultati di `think` era inutilizzabile: tagliati a 8192 token (46%) o una chiamata JSON al posto delle conclusioni (39%), e prendevano un terzo del tempo del LLM.
- **Perché il system prompt senza ASP.** In v4i, con la sola istruzione "plain words" e il system prompt su ASP e template, su hot_pots ANALYZE ha ragionato 22-23k caratteri scrivendo 43-55 regole prima di cercare un template.

Fino al 18 dicembre decomposer, checker e template_test_generator ragionavano come dice `THINK`, e i voti (piano migliore, difficoltà) poco, `VOTE_THINK=low` (dall'11 dicembre: gpt-oss non spegne il ragionamento, e con `false` un voto su tre sulla difficoltà di ball_sort ha ragionato 8192 token ed è tornato vuoto; con `low` [5, 4, 4]; con qwen3 `low` accende un ragionamento breve). Prima non ragionavano (`think: false`), come i voti della v3 (diretto o decomposizione, continuare a correggere): il 9 dicembre (v3j, ball_sort) gemma4 ha ragionato 10 minuti sul voto tra diretto e decomposizione, due risposte su tre sono state tagliate a 8192 token e sono tornate vuote, un voto vuoto conta come `false`, e il run ha decomposto con l'unico voto leggibile che diceva `true`.

**Chiamate ripetute.** Dal 16 dicembre una chiamata uguale a una già fatta nel passo gira di nuovo e ha il suo risultato normale; `TOOL_CALLS` limita le chiamate di un passo. Un file riletto con `cat` nello stesso passo ha in testa al risultato quante volte il passo l'ha letto ("(you have read this file 3 times in this step)"). In fondo a ogni risultato di `cat` c'è la checklist dei file della cartella in quel momento: `[x]` quelli che il passo ha già letto con `cat` (il testo è più su nella conversazione), `[ ]` gli altri:

```
Files read in this step ([x]: its text is above, do not read it again):
[x] instances/c1.lp
[ ] instances/c10.lp
[x] instances/example.lp
[x] problem.md
```

È stata aggiunta dopo il run v4j di pipes, dove ANALYZE ha letto `instances/c1.lp` cinque volte e il problema due, riscrivendo ogni volta lo stesso riassunto, finché `TOOL_CALLS` non l'ha spostato in PLAN. Prima non veniva rieseguita e il risultato diceva "Not run: you made this same call before...": in v4c e v4cfreeze è successo 121 volte in 395 conversazioni, e il modello ripeteva comunque la stessa chiamata fino a 9 volte di fila.

**Adattare i template.** Il risultato di `search_templates` spiega come applicare un template con argomenti di forma diversa: si rinominano i suoi predicati e si scrivono regole di conversione prima e dopo l'applicazione. Su sudoku l'agente aveva scartato `@dumbo/Sudoku` perché legge `clue((R,C),V)` e il problema dà `clue(R,C,V)`; con 3 regole di conversione il template risolve tutte e tre le istanze.

**`clingo.md`.** La guida alla sintassi di clingo è nel promemoria di clingo dei passi WRITE, DEBUG e GROUND. Dice anche che nel corpo di una regola `,` e `;` separano allo stesso modo i letterali (i template espansi sono scritti con `;`): il 9 dicembre (v3k, ball_sort) gemma4 ha letto il template di S3, con i test passati, e ha concluso che era "fundamentally broken because it uses semicolons (`;`) instead of commas".

**Le procedure dei passi.** L'idea della v2 è far seguire al modello delle procedure per un linguaggio che vede poco nel training. Ogni passo che scrive codice ha la sua procedura, scritta direttamente nel messaggio del passo (non nel system prompt: una conversazione può passare da un passo all'altro, e il messaggio del nuovo passo porta la sua procedura). Sono cinque, tutte generali, cioè valide per qualsiasi problema e mai per un tipo di problema: write per WRITE (il metodo dal testo alle regole: input, output, scelte, predicati derivati, condizioni, ottimo, show, verifica), templates per WRITE quando il piano nomina un template della libreria e per FIX di una chiamata a un template, fix per FIX, debug per DEBUG, decompose per DECOMPOSE, ground per GROUND. Fino al 9 dicembre erano skill: file con una descrizione, elencati nel system prompt e leggibili con il tool `read_skill` (idea di OpenClaw). Il compito di ogni passo conteneva già la procedura intera, e l'elenco e il tool erano rimasti in più: gemma4 in ANALYZE si leggeva `write-encoding`, che WRITE le avrebbe dato. Ora le procedure stanno solo nei passi. Nella prima versione c'erano anche procedure per un tipo di problema (`state-over-steps`, `graph-connectivity`): le ho tolte, e il loro contenuto ora è un caso della procedura di WRITE. I loro esempi sono le righe che sono fallite nei run del 6 e 7 dicembre, ognuna accanto alla riscrittura giusta, e sono tutti provati con clingo.

**La macchina a stati.** Con le skill solo elencate nel system prompt nessuno le leggeva: su ball_sort (7 dicembre) i primi passi di encoding di gpt-oss:120b e di qwen3.5:122b non ne hanno letta nessuna. Anche con la skill nominata nel compito, gpt-oss ha scritto due encoding senza leggerla. Ora ogni passo che scrive codice è uno stato, e lo stato lo sceglie il codice. Il compito contiene la procedura intera dello stato, non solo il suo nome:

| stato | quando | conversazione | procedura nel compito | tentativo |
|---|---|---|---|---|
| ANALYZE | non c'è ancora il piano (`notes/direct.md`); non ci si torna | nuova | nessuna | no |
| PLAN | il modello ci passa da ANALYZE (o dopo `TOOL_CALLS` comandi) | la stessa | nessuna: le sezioni del piano | no |
| WRITE | dopo il piano; dal piano, se l'ultimo encoding non girava o non aveva codice | la history condivisa | write (più templates se il piano nomina un template della libreria) | no |
| FIX | errore di clingo o di dumbo-asp; nuove regole di una porzione che non possono prendere il suo posto | la history condivisa | fix; templates per una chiamata a un template | no (max 3 di fila) |
| DEBUG | risultati sbagliati | la history condivisa | debug | sì |
| GROUND | solving troppo lungo (o grounding, se non c'è una porzione) | la history condivisa | ground | sì |
| DECOMPOSE | grounding troppo lungo, con una porzione di regole dell'encoding | nuova, sulla porzione | decompose | sì |
| DONE | giusto | – | – | – |

- **ANALYZE e PLAN.** In ANALYZE l'agente esplora la cartella (`cat`, `grep`, `echo`) senza scrivere codice e senza risolvere il problema, ragionando a parole (nei run v3h del 9 dicembre, senza cache, entrambi i modelli, che allora avevano il tool `think`, risolvevano tutto in ANALYZE, tagliati a 8192 token), e passa a PLAN con `"next_step": "PLAN"` appena ha capito l'input e l'output: le regole si ragionano in PLAN e in WRITE. Motivo: il 9 dicembre, in ANALYZE, gemma4 e qwen3.8 facevano un `think` da 11.000-18.000 token in cui risolvevano già tutto il problema, prima di avere un piano. In PLAN risponde con il piano, nelle sezioni `## Input`, `## Output`, `## Choices`, `## Derived`, `## Conditions`, `## Plan` (un'istruzione: il codice non le controlla); PLAN cerca da sé i pezzi di codice della libreria e nomina nel piano quelli che userà (fino al 20 dicembre, senza `ADAPTIVE`, il messaggio di PLAN conteneva i template trovati dalle ricerche e gli 8 più vicini al problema: l'11 dicembre su ball_sort gpt-oss cercava le stesse parole chiave fino a nove volte). Una risposta senza piano non conta: il piano si richiede dalla stessa analisi con un altro seed, al massimo `ERROR_FIXES` volte (`<n>_direct_plan_1.json`, `_plan_2.json`, ...). Fino al 18 dicembre dalla stessa analisi partivano `PLANS` (3) piani con seed diversi, ognuno con la richiesta di essere diverso dal precedente, e un voto `{"best": N}` sceglieva il migliore. Il codice scrive il piano in `notes/direct.md`.
- **FIX, DEBUG e GROUND** partono da una conversazione nuova. Hanno il compito del pezzo (con l'ultimo codice e la sua run, o l'errore), il piano ("Your plan, written before ...: follow it."), quello che chiede lo stato e la procedura.
- **Il modello può cambiare passo** con il `next_step` di una chiamata: per esempio da WRITE a GROUND dopo una prova con `clingo`; il messaggio dopo è il compito del nuovo passo, con la sua procedura.
- **La pagina mostra gli stati.** Ogni transizione è un evento `stato` nella cronologia. Il nodo "in corso" mostra lo stato attuale, e ogni encoding mostra lo stato che l'ha scritto (`direct · DEBUG`).

**Chiamate ai tool in JSON.** L'agente non usa le chiamate ai tool del server (Ollama). Ogni turno parte senza tool e con uno schema JSON che il server impone come grammatica: un oggetto per tool, `{"tool": "cat", "next_step": "ANALYZE", "path": "problem.md"}`, più la risposta, `{"tool": "answer", "next_step": ..., ...}` con i campi del passo (`strategy` e `code` se scrive codice, `implement` per la scelta dei subtask, `subtask` per la colpa). Ogni oggetto è lo schema di una classe del codice, una per tool. Il prompt di sistema spiega il formato ed elenca i tool con i loro argomenti, come testo.
- Il codice legge l'oggetto, esegue il tool e manda il risultato in un messaggio `Result of cat:` seguito dal testo.
- Dopo 12 chiamate arriva "You reached the limit of tool calls: answer now", e lo schema permette solo la risposta.
- I campi di testo dello schema non hanno un limite di lunghezza: un messaggio è limitato da `LLM_TIMEOUT` (600 s), e da `MAX_TOKENS` se impostato (fino al 20 dicembre, senza `ADAPTIVE`, 8192 token, ragionamento compreso). Fino al 15 dicembre lo schema metteva `maxLength` 2048 su ogni campo e il prompt di sistema diceva che un campo più lungo viene tagliato, ma non è mai successo: Ollama 0.40.11 applica `maxLength` solo fino a 2000 e ignora valori più grandi (su qwen3.8:27b, con un limite di 2000 escono 2000 caratteri, con 2001 e 2048 ne escono 6.411), e dove taglia lascia la stringa sporca (`connoeur.而` con limite 50). In v4c 20 codici su 138 superavano i 2048 caratteri (fino a 3.972), nessuno tagliato. Tolti il limite, la variabile `MAX_CHARS` e la frase del prompt. Dal 16 dicembre il prompt di sistema chiede di essere brevi, senza un numero e senza tagli: "Be brief: keep code, notes and arguments compact, with only what the step needs."
- Un messaggio che non è un oggetto JSON (tagliato dal timeout) non esegue niente: il modello viene avvisato e lo riscrive, e il turno conta.
- Primi turni di gemma4:31b su ball_sort (9 dicembre, `THINK=low`, con il tool `think` di allora): `cat` in 9,5 s, `cat` in 1,8 s, poi `{"tool": "think", "question": "How to solve the Ball Sort problem? Should I write the encoding directly or decompose it into subtasks?"}` in 2 s.
- Motivo: con le chiamate del server era Ollama a leggerle. Una chiamata che non si chiudeva tornava vuota dopo fino a 70.000 token (qwen3.8, gemma4), finiva al timeout (gemma4: 29 timeout su 2 problemi), o tornava come errore del server (paragrafo sotto). Con la grammatica il messaggio è testo che il server manda mentre arriva.

**Chiamate a tool che il server non legge.** Valeva per i ruoli che usavano le chiamate del server (il decomposer, con `search_templates`, fino al 18 dicembre); ora nessuno le usa. gpt-oss a volte scrive il JSON di una chiamata rotto, per esempio con una `]` in più dopo il codice. Ollama allora risponde `error parsing tool call: raw='...', err=...`. Rimandare la stessa richiesta ridava la stessa chiamata rotta: su ball_sort (7 dicembre), dopo 4 invii in 10 minuti, il problema è finito in crash. Adesso quella richiesta non si rimanda mai uguale:
- se l'errore è piccolo (una `]`, `}` o `,` di troppo, caratteri di controllo in una stringa, testo dopo l'oggetto) gli argomenti vengono riparati, e se corrispondono a un solo tool la chiamata gira;
- altrimenti il passo continua dicendo al modello che la sua chiamata non si leggeva e di rifarla con argomenti validi, come fa OpenClaw.
- qwen3.8 scrive le chiamate in XML: una chiamata che non si chiude torna come errore 500 con `{"error":"XML syntax error on line 331: unexpected EOF"}`. Su ball_sort (9 dicembre) la stessa richiesta ha dato lo stesso errore a ogni invio, fino al crash. Adesso anche questo errore vale come chiamata illeggibile: il modello viene avvisato e rifà la chiamata.

Il risultato di un tool è tagliato a 6.000 caratteri; il `clingo` dei tool si ferma dopo 30 s di grounding e 30 s di solving. Dopo 12 chiamate in un passo l'agente deve rispondere.

## Un esempio reale

Graeco-Latin su `qwen3.8:27b` (6 dicembre): l'analisi sceglie l'encoding diretto ("It's a single coherent constraint problem…"); l'agente legge il problema e le istanze, prova il codice con `clingo` su tre istanze e risponde. L'encoding 2 è corretto su 3/3 istanze:

```
- example: SAT, grounding 0.003 s, solving 0.002 s, 457 ground rules (counted by origin: encoding 16, instance 5)
- i2_size5: SAT, grounding 0.005 s, solving 0.002 s, 700 ground rules (counted by origin: encoding 22, instance 8)
- u1_size2: UNSAT, grounding 0.001 s, solving 0.001 s, 131 ground rules (counted by origin: encoding 6, instance 1)
```

In tutto 9 chiamate al LLM e 35.770 token.

**Regole ground per regola dell'encoding.** Con l'AST si sa quale regola dell'encoding fa le regole ground. Ogni regola ha la sua riga nel file e le regole ground contate per predicato si attribuiscono alle regole che le producono. Il report di ogni run elenca per istanza le 5 regole più pesanti, e DECOMPOSE ne prende la sua porzione. Per esempio, sull'encoding diretto 17 di ball_sort (istanza c1, 747.895 regole ground in tutto):

```
the encoding's rules with most ground rules: content (lines 18, 32, 34, 36: content(0,B,P,X) :- ball(B,P,X).): 402531;
constraints on top (line 51: ...): 134536; top (lines 20, 42, 44, 46: ...): 90134; ...
```

**Dentro i template** (fino al 18 dicembre). Le regole dei template dei subtask si indicizzavano dal template stesso, con la loro riga, e il report dava le 5 più pesanti; con i subtask è sparito anche questo.

**Perché un programma è UNSAT.** Se il programma è UNSAT su un'istanza che deve avere un answer set, il run prende la più piccola di queste istanze e toglie i vincoli del programma uno alla volta (regole con la testa vuota, dall'AST del programma con i template espansi; al massimo 30, ognuno con 10 s di grounding e 10 s di solving). Il report dice senza quali vincoli il programma ha un answer set: un vincolo dell'encoding con la sua riga, un vincolo di un template con il nome del template. Se nessun vincolo da solo basta, il report lo dice: la causa è nelle regole o nelle scelte. Su sudoku, l'encoding 6 contava su tutti i blocchi insieme, perché `B` compare solo dentro il `#count`:

```
On example, its constraints removed one at a time (3 of 3): without one of these it has an answer set: line 39:
#false :- 1 != #count { (R,C): assign(R,C,V), block_of(R,C,B) }; value(V); subgrid(K).
```

**Cosa manca a un vincolo violato** (11 dicembre). Per i primi 3 vincoli trovati il run guarda il programma senza quel vincolo (senza `#show` e senza ottimizzazione): prende un answer set, trova i valori delle variabili del vincolo facendo girare il suo corpo su quegli atomi, e calcola le conseguenze brave (gli atomi veri in qualche answer set, `--enum-mode=brave`). Per ogni atomo negato del vincolo dice se qualche answer set lo deriva, quali atomi del suo predicato sono derivati e cosa leggono le regole che lo definiscono, con i loro atomi. Così un vincolo obiettivo (`:- not goal`) non è più solo nominato: il report dice quale atomo non arriva e dove si ferma la catena. Su robeep (v3p, encoding finale 9): "it needs parity(8,1,2,1), which is never derived in any answer set ... The rules defining it read bulb/2: 1 atoms: bulb(1,2); beeped/3: none; ...". Su water_sort (encoding finale 8): "shots derives 2 atoms: shots(0,1,1), shots(0,2,1)", cioè `shots` derivato solo al passo 0. Prima il report diceva solo che l'obiettivo non era raggiunto.

**La risposta con il codice è in JSON.** Il passo finisce con il messaggio `{"tool": "answer", ...}` dello schema di ogni turno (sopra, "Chiamate ai tool in JSON"), con i campi `strategy` (cosa fa il codice, in una riga) e `code` (tutto il codice, come lo legge clingo). Fino al 18 dicembre un subtask aggiungeva `wrong_test` (se le sue prove non venivano dalla libreria) e `tests` (quando è accusato). Il codice rimette la risposta nel testo che i passi leggono: `<strategy>`, il codice in un blocco ```asp, `<wrong_test>`, `<tests>`.

- Motivo: nelle run del 7 e 8 dicembre la risposta con il codice arrivava spesso vuota o senza codice. qwen3.8:27b e gemma4:31b generavano fino a 70.000 token in un turno senza che il server ne mandasse uno, oppure la chiamata arrivava al timeout di 1800 s; qwen3-coder:30b rispondeva a parole, senza codice, in 14 dei 16 encoding di ball_sort.

**Un seed per ogni conversazione.** Ogni conversazione sul codice ha un seed suo: il seed + il numero di encoding già scritti (anche una risposta senza codice ne scrive uno). Così ogni correzione (FIX, DEBUG, GROUND) e ogni risposta richiesta viene campionata di nuovo, mentre le chiamate dentro una conversazione tengono lo stesso seed (e la cache le ritrova). Prima tutte le correzioni avevano lo stesso seed, e cambiava (+100) solo dopo una risposta senza codice.

**Errore ripetuto.** Se l'errore di clingo dell'ultimo encoding c'era già in encoding precedenti della stessa fase, nella stessa regola (stesso errore senza le posizioni, stesse righe nominate), il messaggio di FIX lo dice e mostra la regola: "This is the same error, in the same rule, as in 2 earlier encodings (...): <regola>. Writing the encoding again did not remove it: change this rule...". Motivo: il 9 dicembre (v3k, centered_door) qwen3.8 ha scritto 18 encoding finali in 11 minuti, 10 con la stessa regola unsafe `node(X) :- entrance_chips(Ne), X < Ne.`, e ogni correzione ripartiva come se l'errore fosse nuovo.

**Risposta senza codice.** Una risposta con `code` vuoto (o un JSON illeggibile) non è corretta come un errore di clingo: lo step riceve di nuovo il suo stesso compito, con un altro seed (con lo stesso seed può tornare la stessa risposta vuota). Il prompt di correzione dice solo che l'encoding non ha codice e il compito si perdeva: su sudoku lo step finale dai template ha risposto vuoto due volte, e la correzione ha riscritto da zero l'encoding diretto già fallito.

## La pagina

- **Heatmap.** Ogni encoding ha la scheda "Heatmap": quante volte ogni sua parte è cambiata negli encoding precedenti. Gli encoding si confrontano in ordine tramite AST: una regola appartiene ai predicati che definisce, un vincolo ai predicati del corpo, una chiamata al suo template; una parte cambia quando le sue regole, con le variabili rinominate in ordine (rinominare una variabile non è un cambio), non sono le stesse dell'encoding prima. Gli encoding che non si parsano si saltano. Ogni riga è colorata secondo i cambi della sua parte, e in alto ci sono le parti più calde (crazy_frog, encoding 27 di v3m: `pos` 8 volte, `free` 6, `seq` 5).
- **Solo visualizzazione**: la pagina mostra e basta; i comandi si danno dalla console (sotto). Fino all'11 dicembre c'era un terminale sotto il grafo.
- **Barra in alto**: la raccolta (le esecuzioni singole o un benchmark), la run da aprire, il riepilogo del benchmark. In alto a destra, i comandi in esecuzione adesso.
- **Grafo**: la catena di quello che l'agente ha fatto (problema, encoding, porzioni decomposte: righe, cosa legge e cosa definisce, codice) in ordine di tempo; nelle cartelle di prima del 18 dicembre anche voti, decomposizione e subtask; il nodo "In corso" mentre un comando gira. Un clic apre il pannello del nodo (codice, esecuzione per istanza con le regole per origine, tentativi, conversazioni); i nodi si trascinano.
- **Storia** (a sinistra): i comandi e le azioni della run, in diretta, con quello che il LLM sta facendo adesso.
- **Nodo "In corso"**: tutto il testo della chiamata al LLM in corso, il ragionamento e la risposta fin lì, in due riquadri. Ogni evento di streaming porta il testo arrivato dall'evento prima, e la pagina li rimette insieme dall'inizio della chiamata.
- **Aggiornamento**: la pagina si ridisegna ogni pochi secondi senza spostare la vista. I `<details>` aperti restano aperti e ogni riquadro tiene il suo scroll; un riquadro scrollato in fondo segue il testo nuovo (la storia, il ragionamento).

## La console

`tiger chat [CARTELLA]` apre nel terminale una schermata in due parti (curses), che parte da CARTELLA o dalla cartella in cui la si lancia. Ogni riga sta su una riga sola: quello che non ci entra si taglia.

- **A sinistra la console.**
  - `cd`, `ls` e `pwd` si muovono tra le cartelle come in una shell; `ls` segna con ★ la cartella di un problema, con il suo stato.
  - `solve`, `code` e `run [K]` lanciano `tiger solve` (e gli altri) sulla cartella in cui si è, in background, e si può continuare a scrivere. `stop` o Ctrl-C lo fermano.
  - `cmd COMANDO` esegue un comando della shell lì, con l'output nella console.
  - `problem_list` elenca i problemi del benchmark e `new PROBLEMA` crea la cartella di uno di loro e ci va; per un problema non nella lista si va (`cd`) nella sua cartella, con problem.md. La console lo ricorda all'avvio.
  - La console (come i comandi dell'agente e il bench) non parte se un server LLM non risponde o non ha il modello (`MODEL_NAME`), o se il server della ricerca dei template (`EMBED_URL`, di default quello del LLM) non ha l'embedder (`EMBED_MODEL`): dice cosa manca e quali variabili impostare. Senza `PROVIDER_BASE_URL` il server è l'Ollama locale (`http://localhost:11434`).
  - `set NOME=VALORE`, `load FILE` (le variabili di un file .env) e `unset NOME` impostano le variabili d'ambiente dei comandi della sessione. `env [TESTO]` elenca tutte quelle che l'agente legge (prese dal codice), con il valore di adesso e da dove viene (set, il file caricato, ambiente, `.env`, default); i segreti non si mostrano.
  - `help` si apre a schermo intero dall'inizio, come `man` (↑ ↓ PgUp PgDn spazio per scorrere, q per uscire): elenca comandi e tasti, e poi tutte le variabili d'ambiente che cambiano il framework, prese dal codice: `NOME=default  significato`, una per riga (per esempio `MAX_ATTEMPTS=10`, `DECOMPOSE=on`, `MAX_TOKENS=8192`, `THINK=`).
- **A destra il log**: passi, tool, encoding, porzioni e run della cartella del comando in corso, se no di quella in cui si è (anche la run di un benchmark che gira). L'intestazione dice lo stato della macchina a stati (`direct: WRITE`); sotto, se il pannello è abbastanza largo e alto, la macchina a stati disegnata: lo stato attuale evidenziato, in verde quelli per cui è passato l'encoding. In fondo, cosa sta facendo il LLM. A fine comando, il suo report.
- **Uscita**: `quit` o Ctrl-D chiudono la console; un comando in corso continua in background.

## Worker e benchmark

I server LLM e la strategia si danno con un file JSON (`--workers`, come `workers.example.json`):

- `multi-problem`, l'unica strategia dal 18 dicembre: ogni worker lavora su un problema alla volta (bench); `subtasks` distribuiva i subtask di una decomposizione sui worker.

Il bench (`tiger bench`) prepara per ogni problema una cartella con il testo, l'esempio e le 2 istanze viste (la più piccola e la più grande), lancia `solve` e dà il punteggio all'encoding con cui il giro finisce (quello giusto, altrimenti il migliore tenuto, com'è girato con i template di allora) su tutte le istanze, con le stesse regole della v1 (riferimento, soluzione ufficiale, checker del contest). Le altre istanze restano **nascoste**. I testi dei problemi contengono solo la definizione.

**Statistiche.** Ogni chiamata che arriva al server LLM aggiunge un record all'uso della run. Il record dice:
- per quale pezzo di codice era (`direct`) e in quale passo (`ANALYZE`, `PLAN`, `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DECOMPOSE`);
- i token letti (il prompt, cioè tutta la conversazione rimandata a ogni chiamata) e quelli generati (ragionamento compreso);
- i secondi, se ha ragionato, e se è stata tagliata (da `MAX_TOKENS` se impostato, o dal server), vuota, in timeout o illeggibile per il server.

L'agente cronometra anche i tool e le run degli encoding sulle istanze con le stesse etichette. Ogni run tiene i record in `usage.jsonl`. `summary.md` finisce con la sezione "Statistics", calcolata da questi record e dalla cartella della run:
- le porzioni decomposte perché il grounding andava in timeout, gli encoding scritti da DECOMPOSE e quanti di questi finiscono il grounding in tempo;
- per run: encoding, tentativi falliti, porzioni, encoding di DECOMPOSE (in tempo);
- le risposte tagliate (da `MAX_TOKENS` se impostato, o dal server), quelle vuote, i timeout, le chiamate a tool che il server non sa leggere;
- una riga per run: token letti e generati, il prompt medio e il più grande, il più grande come quota della finestra di contesto (`NUM_CTX`, oppure il massimo del modello secondo `/api/show` di Ollama: 262.144 per qwen3.8:27b), le chiamate oltre metà finestra;
- per passo e per pezzo di codice: chiamate, token, prompt più grande e secondi (LLM, tool, run);
- le chiamate ai tool, per tool.

Motivo: la run v3l (qwen3.8:27b, 9 dicembre) è stata fermata per il costo (ball_sort 2,2 M token, centered_door 1,8 M), e il riepilogo dava solo un totale di token e secondi per run: non diceva quale passo li spendeva, se erano letti o generati, né quanto i prompt si avvicinavano alla finestra.

## Modello e server

- I default del codice sono quelli di `qwen3.8:27b` su laia-1 gpu-0 (l'agente ragiona in ogni turno al livello di `THINK`): temperature 0.6, top_p 0.95, top_k 20 (il campionamento che Qwen consiglia con il ragionamento) e seed 0, contesto di 131.072 token (`NUM_CTX`; dal 18 dicembre, prima 32.768: in v4j, con il ragionamento in ogni turno, su hashi tre turni hanno riempito i 32.768 token, fino a 17.819 generati su 14.947 di prompt, e sono tornati vuoti. qwen3.8:27b arriva a 262.144 e con 131.072 sta tutto in VRAM in circa 17 GB).
- Il benchmark ora gira su `gpt-oss:120b` (laia-1 gpu-0), con il campionamento consigliato per gpt-oss passato dall'ambiente: `TEMPERATURE=1.0 TOP_P=1.0 TOP_K=0`. Il motivo è la lentezza di Qwen: su sudoku Qwen dopo più di 20 minuti non aveva nessun encoding giusto (ragionamenti nascosti lunghi, risposte vuote dopo 7+ minuti), gpt-oss:120b ha risolto 4/4 istanze in 15 minuti. Anche gpt-oss dà risposte vuote, ma brevi (10–70 s).
- Prima run dei 9 problemi con gpt-oss:120b (6 dicembre, fermata dopo 2 problemi): ball_sort 0/10 in 51 minuti (355 chiamate), con 7 encoding su 22 persi sul template annidato e l'ultimo encoding che non girava; buttons_and_scissors 0/10 in 55 minuti (265 chiamate), encoding UNSAT. Rilanciata dopo il cambio di `cat`/`grep` e dell'encoding tenuto alla fine.
- L'obiettivo di tempo è circa 20 minuti a problema **in media**, senza un limite rigido: un problema può metterci di più, e il giro finisce sempre con un encoding.
- Le conversazioni sul codice hanno seed + il loro numero, un piano richiesto seed + il suo numero: con temperature 0.6 le risposte possono differire.
- Una chiamata non ha limite di token (`MAX_TOKENS` = 0 di default): la limita solo `LLM_TIMEOUT` (600 s).

## I prompt

Ogni ruolo ha una cartella in `core/prompts/`. `{nome}` dentro un testo viene sostituito da `nome.md` della stessa cartella, da un valore del chiamante o da `core/prompts/clingo.md`.

| ruolo | file | quando |
|---|---|---|
| agente | `agent/system.md` | sempre: la cartella, i tool, il formato delle risposte |
| | `agent/task_analyze.md`, `agent/task_plan.md` | il compito di ANALYZE (leggere e passare a PLAN, a parole) e di PLAN (le sezioni del piano, a parole, con la ricerca dei pezzi di codice) |
| | `agent/task_code.md` | il compito di BLOCK, DEBUG, GROUND: le regole in JSON con un esempio per tipo, l'ASP e i suoi tool, i template come regole di tipo template, cosa chiede il passo, la sua procedura, i campi della risposta |
| | `agent/task_split.md` | il compito di SPLIT, a parole: i requisiti più piccoli e i nuovi predicati aux |
| | `agent/subject_task.md` | il soggetto di ANALYZE: l'encoding del problema |
| | `agent/subject_block.md`, con `agent/with_piece.md`, `agent/first.md`, `agent/blocks_before.md` | il soggetto di BLOCK: il requisito, il template che lo fa, i blocchi prima (ASP e CNL), cosa può leggere e cosa deve definire |
| | `agent/block_issues.md`, `agent/block_check.md` | gli errori del verificatore; il controllo fallito sulle istanze, con le regole in CNL |
| | `agent/subject_program.md`, con `agent/searched_before.md`, `agent/last_wrong.md`, `agent/last_error.md` | il soggetto di DEBUG e GROUND: l'encoding blocco per blocco (ASP e CNL), le ricerche già fatte senza risultato, l'ultima run sbagliata o l'errore |
| | `agent/subject_split.md`, `agent/split_issues.md` | il soggetto di SPLIT (il requisito, le sue regole, le prove che è sbagliato); gli errori dello spec che lo split fa |
| | `agent/your_plan.md`, con `agent/named_templates.md` | il piano; sotto, la voce di catalogo dei template della libreria che nomina |
| | `agent/clingo_reminder.md` | il promemoria di clingo (sotto) in BLOCK, DEBUG e GROUND |
| agente (BLOCK, DEBUG, GROUND) | `clingo.md` | promemoria di clingo, dove c'è `{clingo}`: dal 19 dicembre nei messaggi di WRITE, DEBUG e GROUND (nel branch `ast` BLOCK al posto di WRITE); dal 16 al 19 dicembre solo in WRITE (prima era nel prompt di sistema di ogni conversazione e dei voti, 5.350 dei suoi 10.000 caratteri). Motivo: un risultato sbagliato non è un errore di clingo e non porta regole, e DEBUG non vedeva il promemoria; il 19 dicembre su hashi DEBUG ha accorciato la somma dei ponti a `#sum{ N : ... }` (due ponti singoli contano una volta) e ha perso quattro tentativi, mentre il promemoria dice che le tuple uguali contano una volta |
| agente | `agent/procedure_block.md`, `procedure_templates.md`, `procedure_fix.md`, `procedure_debug.md`, `procedure_ground.md` | le procedure dei passi, nel compito del passo (`procedure_fix` per un encoding che non gira, in DEBUG) |
