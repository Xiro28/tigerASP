# Come funziona tigerASP (v4)

*Aggiornato al 15 dicembre 2026 (branch `v4c`: la v4c con le regole di clingo nel FIX e i template supplementari), versione 400 di `bench.py` (tigerASP v4, branch `v4`; la v3 è nel branch `v3`, la v2 nel branch `main`, la v1 nel branch `v1`). I dettagli tecnici sono nella voce "The agent, step by step" (in inglese); la specifica è nella voce "Specifica della v2"; i prompt sono nelle voci qui a sinistra, letti dal disco così come vengono inviati.*

tigerASP prende il testo di un problema e produce un encoding ASP per clingo. Lo fa **un solo agente** (un LLM con dei tool) che lavora nella **cartella del problema**. Lo stato sta solo nei file: ogni passo parte con la lista dei file della cartella e il compito del passo, e tutto quello che l'agente produce viene salvato lì.

**La v4 in breve.** È la v3 su una macchina a stati, più semplice:
- **Le mosse sono tabelle.** Ogni stato ha la sua azione e gli stati in cui può andare; una mossa verso un altro stato è un errore, non un cambio silenzioso. Il modello, dentro una conversazione, può nominare: da ANALYZE, ANALYZE o PLAN; da PLAN, PLAN; da WRITE/FIX, WRITE, FIX o DONE; dopo un tentativo fallito anche DEBUG e GROUND. Il codice, dopo una run: da WRITE, FIX, DEBUG, GROUND di nuovo a uno di questi, oppure a una fine: DONE (giusto), DECOMPOSE (l'encoding diretto dopo `DIRECT_ATTEMPTS` tentativi), STOP (tentativi finiti). Encoding diretto, encoding finale e subtask girano sulla stessa macchina; cambia solo cosa succede a un tentativo fallito.
- **La difficoltà decide.** Dopo il voto sul piano migliore tra i 3, un voto stima la difficoltà del problema da 1 a 5 leggendo il piano scelto (scelte, derivati, condizioni e quanto dipendono tra loro; 4: uno stato che cambia nei passi, o più parti che devono combaciare). Da `DECOMPOSE_FROM` (4) in su si decompone subito; sotto si scrive l'encoding diretto, e si decompone dopo `DIRECT_ATTEMPTS` (3) encoding diretti sbagliati. Sparisce il voto "continuare a correggere" (`continue_fixing`). Il voto `write_directly` della v3 diceva quasi sempre sì (v3q: [True, True, True] su ball_sort, buttons_and_scissors, centered_door e crazy_frog, poi decomposti dopo i tentativi diretti). Motivo: in v3p i 10 problemi risolti in diretto erano tutti 10/10 in circa 3 ore, quelli decomposti circa 20 ore per 6/80; in v3m il voto diceva "continua" ogni volta, quindi decideva comunque il limite.
- **Si tiene il migliore.** Dopo ogni run (diretta o finale) il codice tiene l'encoding giusto sul maggior numero di istanze viste (a parità il più nuovo; uno che non gira vale −1). Il giro finisce con quello. In v3p buttons_and_scissors finiva con l'ultimo encoding finale, 0 su 3, dopo un diretto con 2 su 3: 0/10 sul benchmark.
- **La decomposizione è quella della v3**, solo scritta sulla macchina a stati.
- **L'help della console** elenca tutte le variabili d'ambiente che cambiano il framework, prese dal codice.
- **Le regole di clingo accanto all'errore** (15 dicembre). Il promemoria di clingo è una lista di regole con un nome (`Names`, `Bodies`, `Safety`, ...; 17 in tutto, comprese quelle sulla messa a terra) e resta intero nel prompt di sistema. In più, un errore di clingo porta subito sotto di sé le regole che viola: le trovano dei pattern degli errori tipici sulle righe nominate dall'errore (maiuscola prima di `(`, `=<`, `//`, `min(`, gruppi tra parentesi nel corpo, aggregati dentro l'aritmetica o in testa, `unsafe`, prosa al posto del codice) e, se nessun pattern scatta, l'embedder della ricerca dei template (al massimo 2 regole, coseno almeno `CLINGO_RULES_CLOSE` = 0.65). Perché: nella griglia g1, 99 encoding su 205 non giravano, 57 per forme di altri linguaggi, varie già vietate dal promemoria; g1D su centered_door ha scritto `Ns(N)` in 13 encoding di fila. Misurato offline sugli errori dei run v4: 459 su 462 prendono le regole dai pattern, 1 dall'embedder, 2 nessuna. `CLINGO_RULES=off` lo spegne.

**La v3 in breve.** Il codice è un solo ciclo: ogni messaggio del modello è un oggetto JSON, una chiamata a un tool o la risposta, con il campo `next_step`, il passo che vuole dopo (ANALYZE, PLAN, WRITE, FIX, DEBUG, GROUND, DONE).
- **Il modello propone, il codice corregge.** Una chiamata con un altro passo sposta la conversazione su quel passo. La risposta chiude la conversazione: il suo codice gira, e la run decide il passo dopo. Se non gira va in FIX, se è giusto in DONE, se è sbagliato è un tentativo e va in DEBUG (in GROUND se è troppo grande o lento). Dopo `DIRECT_ATTEMPTS` encoding diretti sbagliati si va in DECOMPOSE (v4; nella v3 decideva un voto).
- **Analisi, piano, voto.** In ANALYZE ogni messaggio è un comando (niente risposta) con `next_step` ANALYZE o PLAN: il modello resta in ANALYZE finché lo dice e passa a PLAN quando vuole (dopo `TOOL_CALLS` comandi lo sposta il codice). In ANALYZE la history si riempie con i file letti, e in PLAN c'è ancora. La risposta di PLAN è il piano (`{"tool": "answer", "next_step": "PLAN", "plan": ...}`). ANALYZE si fa una volta sola; da lì partono `PLANS` (3) piani, ognuno in una conversazione sua con un seed diverso (seed, seed+1, seed+2), e un voto `{"best": 1|2|3}` sceglie il migliore (a parità vince il primo). Il codice scrive il piano scelto in `notes/<pezzo>.md`. Poi (v4) un voto `{"difficulty": 1..5}` sul piano sceglie tra WRITE e DECOMPOSE; nella v3 era un voto `{"write_directly": bool}`. Poi la history si azzera: ogni passo successivo sullo stesso codice parte dal compito e dal piano.
- **Dopo il piano non si torna indietro.** Lo schema di ogni turno ha solo i passi possibili (ANALYZE: ANALYZE, PLAN; PLAN: PLAN; dopo: WRITE, FIX, DONE, più DEBUG e GROUND solo quando il codice ha già un tentativo fallito o il passo è uno dei due), e il codice ignora comunque un ritorno ad ANALYZE. DEBUG e GROUND prima di un tentativo fallito non hanno niente da correggere: il 9 dicembre (v3g, ball_sort) gemma4 passava WRITE → DEBUG → WRITE → DEBUG senza scrivere un encoding. Motivo: il 9 dicembre gemma4, su un subtask di ball_sort, tornava in ANALYZE, riscriveva lo stesso piano e ripassava a WRITE (2.200 giri in 90 minuti); poi, con un piano nuovo ogni volta, riscriveva il piano di S1 ogni pochi minuti e non scriveva mai il codice.
- **I fallimenti restano fino al nuovo piano.** Il compito elenca i tentativi falliti dall'ultimo piano in poi.
- **La decomposizione parte dal piano.** Il decomposer riceve il piano dell'encoding diretto e i suoi fallimenti. Dopo, il piano è la decomposizione: la scelta dei subtask la riceve, e l'encoding finale la ha come piano (parte da WRITE).
- **I file.** `agent.py` (il ciclo: classi delle chiamate, decide, esecuzione dei tool, loop, main); `core/decomposition.py` (decomposer e checker, scelta, test e implementazione dei subtask, encoding finale, colpa); `support/` (run sulle istanze, eventi per la pagina, worker, statistiche del benchmark).

## Il flusso

```
ANALYZE ─► PLAN × 3 ─► voto {"best"} ─► voto {"difficulty": 1..5} ─► da 4: B, decomposizione subito
              │
              └─► sotto 4: A: encoding diretto ─► run sulle istanze ─► corretto: DONE
              │  errori di clingo: corretti subito (max 3 di fila), non sono tentativi
              │  risultato sbagliato: tentativo F<n> ─► DEBUG o GROUND (un altro encoding diretto, con la lista dei fallimenti)
              │         └─ dopo 3 tentativi (DIRECT_ATTEMPTS): DECOMPOSE
          └─► B: decomposizione (decomposer + checker della v1, con il cablaggio controllato dal codice) ─► subtasks/
                     │  l'agente sceglie quali subtask implementare ─► subtasks/chosen.json, skipped.json (perché no)
                     │  per ogni subtask scelto: test (libreria o template_test_generator) ─► codice ─► template tiger/S<k>
                     ▼
               encoding finale: in testa il cablaggio del decomposer (adapter + chiamate), l'agente scrive il resto ─► run
                     │ sbagliato: la colpa va a un subtask (statistiche di grounding, altrimenti lo sceglie l'agente)
                     │ non gira: nessun subtask ha colpa, si riscrive l'encoding finale
                     └─ quel subtask viene reimplementato (dal suo codice, con la run e un test suo), poi un nuovo encoding finale (max 5 tentativi)
                            dopo 5: STOP, si tiene il migliore (il più giusto sulle istanze viste, tra diretti e finali)
```

## La cartella del problema

| file | cosa contiene |
|---|---|
| `problem.md`, `instances/<nome>.lp`, `instances/<nome>.expected` | il problema e le istanze; l'agente non può scriverli |
| `notes/<pezzo>.md` | il piano di un pezzo di codice (`direct`, `S1`, `final`): la risposta del modello in PLAN |
| `encodings/encoding_K.lp` (+ `.json`) | gli encoding, numerati da 1; il json dice passo, fase, strategia e conversazione |
| `runs/encoding_K.json` | come è andato l'encoding K su ogni istanza: esito, secondi di grounding e solving, regole ground divise per origine |
| `runs/encoding_K.lp` | il programma che è girato: l'encoding con i template espansi com'erano in quel momento |
| `kept.json` | `{"encoding": K}`: il migliore finora, quello con cui finisce il giro se nessuno è giusto |
| `failures.json` | i tentativi falliti: `F1`, `F2`, ... con la strategia e cosa è andato storto |
| `votes/vote_K.json` | i voti sul piano migliore: le N risposte, i conteggi, il piano scelto e i piani |
| `subtasks/` | la decomposizione (un json per subtask), `chosen.json` e `skipped.json` (per ogni subtask non implementato, il perché) |
| `templates/S<k>.lp` | il template di un subtask, con i suoi test (`.tests.yaml`) e le misure (`.json`) |
| `conversations/` | ogni conversazione con il LLM, in ordine (l'agente non la vede) |
| `history.jsonl` | i comandi e le azioni, mostrati in diretta dalla pagina (l'agente non la vede) |

L'agente può scrivere file suoi (note, prove) ma non i file del framework: gli encoding, per esempio, li salva il codice dalla sua risposta, così la numerazione resta giusta.

## I passi

**Analisi.** L'agente legge il problema e le istanze una volta (ANALYZE), passa a PLAN quando vuole e da lì scrive 3 piani con seed diversi; un voto sceglie il migliore. Poi un voto stima la difficoltà del piano scelto (1-5): da `DECOMPOSE_FROM` (4) si va subito alla decomposizione (B); sotto si scrive l'encoding diretto (A), e la decomposizione arriva dopo `DIRECT_ATTEMPTS` encoding diretti sbagliati. Nella v2 questa scelta era un passo a parte con una risposta JSON `{"decompose": bool, "why": string}`; nella prima v3 era il `next_step` del modello alla fine di ANALYZE, poi un voto dopo il piano. La scelta dei subtask e la colpa sono risposte del ciclo (`"implement": [...], "skipped": [{"id", "reason"}]`, `"subtask": "S2"`); il perché di ogni subtask non implementato (dato dal modello, oppure: riusa il template di un altro, non è in `use=`, i suoi test non passano e non c'è template) va in `subtasks/skipped.json` e nel debugger, senza ragionamento come ogni turno: il modello ragiona con `think`.

**A: encoding diretto.** Prima l'analisi (stati ANALYZE e PLAN, vedi i tool): l'agente cerca i template della libreria (`search_templates`, i k più vicini) e fa il piano. Poi, in una conversazione nuova che parte dal piano, li applica e scrive il resto (WRITE), provando il codice con il tool `clingo`. L'encoding finale della risposta viene salvato e girato su tutte le istanze della cartella.
- Un errore di clingo (sintassi, grounding) **non è un tentativo**: l'agente lo corregge subito, al massimo 3 volte di fila; poi l'encoding conta come tentativo fallito.
- **Errori detti sull'encoding.** clingo indica righe del programma espanso, che l'agente non vede. Ogni posizione diventa la riga dell'encoding, oppure `in the rules of template tiger/S2 (applied at line 1)`. Se l'errore è in un template, il passo di correzione lo sa: il codice del template è testato e non cambia mai, quindi la causa è cosa gli passa la chiamata; controlla arità e forma di ogni predicato rinominato e corregge le sue regole o la chiamata, oppure smette di applicarlo e scrive lui cosa fa. Fino alla v3 poteva anche copiarne le regole nell'encoding, modificate, contro la regola del system prompt.
- **Errori di dumbo-asp in chiaro.** Una chiamata `__apply_template__(...)` senza il punto finale si mangiava il resto del file, e l'errore di dumbo-asp mostrava tutto il file (qwen3.5:122b su ball_sort, 7 dicembre: 2 encoding). Ora l'errore dice le righe delle chiamate senza punto. Un template annidato (`no nesting=False`) è detto come tale.
- **Niente ricerche ripetute a vuoto.** Se i passi precedenti dell'encoding diretto hanno cercato nella libreria e nessun encoding ha applicato un suo template, il compito non chiede più di cercare: dice le parole chiave già cercate e di non cercarle di nuovo.
- Un risultato sbagliato **è un tentativo**. Ogni nuovo compito comincia con `Attempts done: N. List of failures:` e la lista `- F1: encoding 1, <strategia> -> <cosa è andato storto>`.
- Dopo 3 tentativi diretti falliti (`DIRECT_ATTEMPTS`) si decompone; prima, ogni encoding sbagliato va in DEBUG o GROUND. Nella v3 dopo ogni tentativo decideva anche un voto `{"continue_fixing": bool}`: in v3m (10 dicembre), con il limite a 5, ha detto "continua" ogni volta in 4 run, che hanno passato 3,5 ore di GPU in tentativi diretti prima di decomporre. Con 3 tentativi e senza voto decide solo il limite.

- **Template supplementari** (13 dicembre). Oltre ai 30 template di dumbo-asp (`@dumbo/<nome>`), la libreria ha 21 template supplementari (`@lib/<nome>`, `core/library/supplementary.yaml`): i pattern comuni di ASP, presi da manuali e guide e scritti nello stile generate-define-test della loro fonte, che ognuno cita (guida di Potassco, *Answer Set Solving in Practice*, *Answer Set Programming* di Lifschitz, il primer di Eiter, Ianni e Krennwallner, Gebser e Schaub su AI Magazine). Sono assegnamenti (un valore per elemento, valori distinti, biiezione, sottoinsieme con dimensione limitata, ordine con precedenze), grafi (colorazione, ciclo e cammino hamiltoniani, insieme indipendente, copertura dei vertici, cricca, matching, distanze da un nodo), adiacenza su griglia (4 e 8 vicini), azioni (un'azione per passo, transizione di stato STRIPS con inerzia e obiettivo all'orizzonte) e risorse (zaino, bin packing, copertura minima di insiemi, nessuna sovrapposizione su una risorsa). Ognuno ha test scritti a mano dalla descrizione (`supplementary_tests.yaml`, tutti gli answer set). Si definiscono nel programma che li applica, come i template dei subtask. `LIBRARY_SUPPLEMENTARY=off` li toglie, per i confronti. Motivo: la libreria di dumbo-asp copre chiusure, cammini, insiemi e qualche puzzle, ma nessuno dei pattern generate-and-test da cui parte la maggior parte degli encoding; vengono da manuali, non dai problemi del benchmark, perché la libreria resti generale.
- **Moduli e composti** (14 dicembre). La libreria supplementare è fatta di **moduli**, 35, ognuno con un solo compito: una scelta, un predicato derivato, una condizione o un'ottimizzazione. Tra questi:
  - per i grafi: `one successor and one predecessor`, `at most one successor and one predecessor`, `single first node`, `reachability`, `every node reached`;
  - per la pianificazione: `time steps`, `initial state`, `action effects`, `inertia`, `preconditions`, `goal at the horizon`, `goal reached at some time`;
  - per le risorse e la programmazione dei compiti: `sum within capacity`, `maximize the value`, `no two tasks overlap`.

  I 12 pattern fatti di più pezzi sono **composti**: il loro codice applica i moduli, con i predicati che passano tra un modulo e l'altro resi locali (`__`). Per esempio `hamiltonian path` è `at most one successor and one predecessor`, poi `single first node`, `reachability` e `every node reached`. Tra i composti c'è anche un pattern nuovo, `STRIPS reaching the goal at some time`.

  Un composto si definisce dopo i suoi moduli, ognuno una volta sola, nel programma che lo applica. La ricerca e il piano lo trovano ancora per nome, e nel catalogo la sua riga finisce con "Made of: @lib/..., @lib/... (each can be applied alone)". Un problema che vuole il pattern meno una condizione applica solo i moduli che gli servono: un cammino che non deve passare da tutti i nodi sono i primi due moduli sui nodi scelti, senza `every node reached`. Ogni modulo ha i suoi test, e i 21 pattern di prima tengono i loro, che ora girano sui composti (71 casi in tutto). Il catalogo che PLAN vede passa da circa 3.200 a circa 5.100 token.

  Motivo: in v4l e v4m il modello trovava il template giusto e non lo applicava, perché una sua condizione non andava bene. Per esempio, il cammino di crazy_frog non deve passare da tutti i nodi, e un obiettivo si può raggiungere prima dell'orizzonte. Un template fatto di un solo blocco si prende o si lascia tutto intero.

**B: decomposizione.** Il decomposer della v1, con il suo checker, scrive i subtask in `subtasks/` (goal, description, in, visible, template della libreria che lo implementano). Come nella v1, scrive anche il cablaggio, prima di qualsiasi codice: `rename` porta ogni in e visible su un predicato del problema, `adapters` sono le regole che danno un in dall'istanza in un'altra forma (una coppia, un altro ordine, un passo in più) o collegano due subtask; un subtask con lo stesso schema di un altro lo riusa (`{"reuse": "S1", "rename": ..., "adapters": ...}`). La descrizione di un subtask dà i valori di ogni argomento come li dà l'istanza dove il subtask si applica (11 dicembre): l'intervallo, il primo indice (posizioni 1..4 se l'istanza le numera così, mai 0..3), le costanti del problema. Il checker lo chiede sotto la chiarezza e il generatore dei test usa esattamente quei valori. In v3p i template di water_sort numeravano le posizioni nella bottiglia da 0, l'istanza da 1: i test passavano e l'encoding finale era UNSAT.
- **Il cablaggio è controllato dal codice.** Prima del checker e prima di scrivere codice, come nella v1 (`connection_issues`): ogni in e visible rinominato su un nome di predicato; due subtask non definiscono lo stesso predicato; gli adapter si leggono, girano in clingo e non ridefiniscono un subtask o l'istanza; ogni in è dato dall'istanza, da un subtask o da un adapter; ogni output è definito; ogni predicato ha una sola arità (istanza, in/visible rinominati, adapter). Una risposta con problemi si richiede con l'elenco, fino a 3 volte (`DECOMPOSER_RETRIES`); una correzione del checker con problemi non si usa. Se dopo i tentativi restano problemi, i subtask che nominano escono dal cablaggio fisso: il compito dell'encoding finale li elenca con il template, il rename e gli adapter voluti e i problemi, e il modello li applica da sé (su hashi, in v3o, adapter con variabili unsafe erano finiti in testa a ogni encoding finale). Motivo: in v3n (10 dicembre) l'encoding finale di robeep scriveva da solo l'adattamento e passava `pos/3` a un template di `pos/2`, senza collegare il suo `next_pos`: UNSAT su tutte le istanze, 0/10 (v3m 10/10). Lo stesso S2 cablato così dà subito "pos is used with different arities: S2 adapters pos/3; S2 pos/2 -> pos/2". Nella v1 (v52), cablato dal decomposer, robeep faceva 10/10.
- **Un subtask non definisce quello che legge.** Uno stato che cambia da un passo all'altro si legge con un predicato (`state/3`) e si definisce il successivo con un altro (`next/3`); gli adapter li collegano (`state(K+1,X,V) :- next(K,X,V).`). Lo dicono il decomposer, il checker e il messaggio del controllo. Su ball_sort (6 dicembre) S7 leggeva e definiva `height_prev/3`: il controllo lo rifiutava senza dire come correggerlo, la decomposizione è rimasta così e S7 non ha mai avuto un template.
- **Non più piccoli di un template.** Il checker non chiede più di "ridurre ancora" i subtask: ognuno fa una cosa che valga un template testato, e una regola o un vincolo singolo si accorpa. Con gpt-oss:120b le decomposizioni avevano 8–10 subtask.

Poi l'agente legge i subtask e sceglie quali implementare (JSON con l'elenco degli id): un pezzo troppo piccolo può scriverlo direttamente nell'encoding finale. Il compito dice anche il costo: ogni subtask scelto costa i suoi test e almeno un'implementazione, minuti ciascuno. Su ball_sort (6 dicembre) il giro che li ha scelti tutti e 8 non ha trovato un encoding giusto; quello che ha scelto S1, S3 e S4 ha risolto 10/10 in 20 minuti.

**Implementazione di un subtask.** Prima i test: quelli del template della libreria quando il subtask ne applica esattamente uno che li ha, altrimenti li scrive il **template_test_generator** (il template designer della v1). Poi l'agente scrive il codice; il codice controlla il subtask con clingo e lo gira sui test. Se passa diventa il template `tiger/S<k>`, con le misure di ogni test (secondi, regole ground). I test falliti sono tentativi di quel subtask (max 5).
- **Un test si può contestare.** Il generatore dei test calcola le risposte a mano e può sbagliare (su ball_sort un test di S7 dava rosso in posizione 1 e blu in posizione 2, ma rosso come pallina in cima). L'agente scrive il codice che chiede la descrizione e, nel campo `wrong_test` della risposta in JSON, il caso e perché è sbagliato. Il template_test_generator lo ricontrolla, in una conversazione sua con ragionamento: corregge i test o li tiene e dice perché, e l'agente legge la risposta nel compito dopo. Se i test falliscono ancora, il tentativo conta. I test di un template della libreria non si contestano. Con la strategia `subtasks` dei worker i subtask vengono implementati in parallelo, uno per server.

**Encoding finale.** Non c'è il composer: il framework mette in testa a ogni encoding finale il cablaggio della decomposizione, per ogni subtask i suoi adapter e poi la chiamata del suo template con in e visible rinominati come ha scritto il decomposer (solo per i template con i test che passano; gli adapter degli altri restano). Il blocco è fisso: se il modello lo riscrive, la sua copia si toglie e resta quella del framework. Le regole del modello non possono ridefinire un predicato del cablaggio (un visible di un template applicato o la testa di un adapter): un encoding che lo fa non si esegue, ed è un errore da correggere come uno di clingo ("your rules define jump/3, defined by the template of S1 in the wiring; ..."). Su crazy_frog (v3o) l'encoding finale riscriveva tutta la soluzione sotto il cablaggio, con un suo `jump/3` accanto a quello del template. Il compito mostra il cablaggio, poi i subtask senza un template che passa, ognuno con i predicati che legge e definisce (`- S2: no cycle It reads reach/1; it defines nothing (a constraint).`), e chiede il resto: le loro regole e il `#show`. Prima (fino al 10 dicembre) l'adattamento lo scriveva l'encoding finale, chiamata per chiamata; in v3m ball_sort e water_sort passavano `state/4` a template di `state/3` e in hashi nessuna regola collegava `node/3` a `island/3`, in v3n robeep passava `pos/3` a un template di `pos/2`. Un subtask che finisce senza template (il suo codice non è mai stato usabile) esce dai template da usare (`subtasks/chosen.json`): su ball_sort (2026-12-06) S7 non aveva template, ma l'agente aveva letto una sua nota con `__template__("tiger/S7")` e lo ha applicato in 3 encoding, tutti con l'errore "there is no template tiger/S7". L'agente sceglie quali template applicare (`__apply_template__("tiger/S1", (in, pred), ...)`), può aggiungere regole sue e vede l'encoding diretto fallito. Quando l'encoding finale è sbagliato, la colpa va a un subtask:
- se un'istanza è troppo grande o troppo lenta e un subtask fa almeno metà delle regole ground, la colpa è sua (le statistiche sono divise per origine con l'AST: ogni predicato è attribuito al template che lo definisce);
- altrimenti l'agente sceglie il subtask colpevole (JSON con un enum degli id), oppure `none` (le regole sue).

La colpa si dà solo se l'encoding gira: un encoding finale che resta con errori di clingo è colpa dell'encoding, nessun subtask viene incolpato e si riscrive l'encoding finale (su ball_sort, 6 dicembre, la domanda "gira ma dà risultati sbagliati" era stata fatta su un encoding che non girava).

Il subtask colpevole viene reimplementato partendo dal suo ultimo codice. Il compito contiene l'encoding finale, la chiamata che applicava il template, perché la colpa è sua e la run. I suoi test passano, quindi deve trovare il caso che non coprono, scriverlo come test suo (aggiunto ai test se usabile) e correggere il codice. Prima S3 di ball_sort veniva reimplementato alla cieca: "Attempts done: 0", senza codice né motivo, contro test che già passava. Poi si scrive di nuovo l'encoding finale, fino a 5 tentativi. Dopo 5 encoding finali falliti si tiene l'ultimo encoding che gira (con risultati sbagliati); l'ultimo in assoluto solo se nessuno di quelli prima gira. Il benchmark valuta quell'encoding com'è girato, con i template di allora: su ball_sort (2026-12-06) l'ultimo encoding era un errore di dumbo-asp, mentre l'encoding 14 girava.

## I comandi

Si danno dalla console nel terminale (`python chat.py`, sotto), oppure con `python run.py CARTELLA <comando>`:

| comando | cosa fa |
|---|---|
| `solve` | un giro completo, fino a un encoding finale (anche sbagliato) |
| `decompose` | solo la decomposizione |
| `code` | l'encoding finale: dalla decomposizione, se c'è (implementa solo i subtask scelti che non hanno ancora un template), altrimenti un encoding diretto |
| `run --encoding-n=K` | gira l'encoding K sulle istanze (senza `--encoding-n`, l'ultimo) |
| `solve use=1,4,5`, `code use=1,4,5` | dopo `decompose`: i subtask dati (numeri da 1 nell'ordine della decomposizione, o id) diventano template senza la scelta dell'agente e sono gli unici nel wiring; gli altri li scrive l'encoding finale (`use=`: nessuno). `solve` salta l'encoding diretto e fa i tentativi sull'encoding finale; `code` lo scrive una volta. Con run.py: `--use=1,4,5` |

I tentativi si contano dai file, quindi si sommano tra comandi diversi sulla stessa cartella.

## I tool dell'agente

Sono deterministici: il modello dà solo i contenuti (un percorso, un testo, delle parole chiave), il resto lo fa il codice.

| tool | cosa fa |
|---|---|
| `ls`, `cat`, `grep` | leggono la cartella (senza i file interni); `cat` dà il file intero |
| `echo` | scrive un file dell'agente (mai `problem.md`, un'istanza o un file del framework) |
| `time` | secondi di grounding e solving e regole ground di un encoding su un'istanza |
| `clingo` | gira codice ASP su un'istanza, dopo aver espanso i template con dumbo-asp (`tiger/S<k>` della cartella, `@dumbo/...` e `@lib/...` della libreria) |
| `search_templates` | i k template della libreria più vicini a delle parole chiave (embedding), con il nome con cui si applicano |
| `think` | ragiona su una domanda e restituisce le conclusioni |

**File interi.** `cat` dà il file intero, fino a 20.000 caratteri (circa 6.000 token). Solo un'istanza grande è più lunga (la più grande dei benchmark ha 196.530 caratteri, la mediana 354): allora `cat` dà le prime righe e dice quanto è lungo il file, e il resto si legge con `grep`.

- Motivo: prima `cat` dava i file a blocchi di 80 righe e 3.000 caratteri, e il tool `next_block` il blocco successivo. Nelle run del 7 e 8 dicembre 308 `cat` su 2.731 sono arrivati tagliati: 195 erano le note dell'agente stesso (`notes/`, che finiscono con il Plan), 37 encoding, 31 run. In 89 casi l'agente non ha chiamato `next_block` ed è andato avanti con il solo primo blocco.

**Template senza involucro.** `cat` e `grep` mostrano un template di `templates/` senza le righe che il framework aggiunge attorno alle regole del subtask: `__template__("tiger/S1").`, `__doc__("...").` e `__end__.`. L'involucro lo mette il framework, l'agente scrive solo le regole. Su ball_sort (2026-12-06), reimplementando S5, l'agente aveva letto `templates/S5.lp` e copiato l'involucro nella risposta; il framework lo ha avvolto di nuovo e dumbo-asp ha rifiutato ogni applicazione del template annidato (`Error validating [no nesting=False]`): 7 encoding su 22.

**Il ragionamento è un tool.** L'agente risponde senza thinking e decide lui quando ragionare: chiama `think` con una domanda (per esempio "perché l'encoding 8 lascia una bottiglia mezza piena?").

- Il tool fa una chiamata con thinking attivo, sulla conversazione fino a quel punto più la domanda, senza tool.
- Con `THINK=false` anche questa chiamata è senza thinking: il run non ragiona da nessuna parte (il tool resta, come una risposta in più a una domanda). Con un livello (`THINK=low`, `medium`, `high`) ragiona a quel livello, come gli altri ruoli.
- Il risultato sono le conclusioni; il ragionamento non resta nella conversazione. Se la risposta è vuota, il risultato è la fine del ragionamento.
- **Limite di token.** Ogni chiamata ha `num_predict` = `MAX_TOKENS` (8192), ragionamento compreso. Un `think` tagliato dal limite non ha conclusioni: il risultato lo dice ("your reasoning was cut at 8192 tokens, before its conclusions; its end:") e riporta la fine del ragionamento, così quello che ha ragionato non si perde. Motivo: nei run v3f del 9 dicembre su ball_sort il 95% delle chiamate stava sotto i 4.000 token, ma le poche sopra gli 8.000 costavano ore senza dare niente. gemma4 nel decomposer ripeteva lo stesso blocco ("Final check on the move condition ... (OK)", "I'm done. Wait, one more thing") per 48.551 token fino al timeout di 1800 s, due volte. qwen3.8 in DEBUG ha ragionato 92.005 caratteri girando in tondo ("I'm completely stuck"), senza accorgersi che in `{ move(K,f,t) : bottle(f), bottle(t), f != t }` `f` e `t` sono costanti, non variabili.
- Il ragionamento si salva sul risultato del tool, nella conversazione del passo: nella pagina si apre sotto "ragionamento". Non viene mai rimandato al LLM.
- Motivo: nel bench del 6 dicembre, con il thinking sempre attivo, quasi tutti i passi su ball_sort finivano con una risposta vuota dopo 5–10 minuti di ragionamento.

Decomposer, checker e template_test_generator ragionano come dice `THINK`. I voti (piano migliore, difficoltà) ragionano poco, `VOTE_THINK=low` (dall'11 dicembre: gpt-oss non spegne il ragionamento, e con `false` un voto su tre sulla difficoltà di ball_sort ha ragionato 8192 token ed è tornato vuoto; con `low` [5, 4, 4]; con qwen3 `low` accende un ragionamento breve). Prima non ragionavano (`think: false`), come i voti della v3 (diretto o decomposizione, continuare a correggere): il 9 dicembre (v3j, ball_sort) gemma4 ha ragionato 10 minuti sul voto tra diretto e decomposizione, due risposte su tre sono state tagliate a 8192 token e sono tornate vuote, un voto vuoto conta come `false`, e il run ha decomposto con l'unico voto leggibile che diceva `true`.

Regole su `think`:

- **Dentro `think` non ci sono tool.** Il prompt lo dice: il modello deve chiudere con le conclusioni e il codice intero, non con "ora scrivo l'encoding e lo provo" (su sudoku un `think` finiva così, senza conclusioni).
- **Prima si legge l'ultimo `think`.** La descrizione del tool dice al modello di leggere il risultato dell'ultimo `think` prima di chiamarne un altro: può già contenere tutta la soluzione.

**Chiamate ripetute.** Una chiamata uguale a una già fatta nel passo (stesso tool, stessi argomenti, nessun file scritto nel frattempo) non viene rieseguita: il risultato dice che è lo stesso di prima e chiede di cambiare codice o rispondere. Senza ragionamento, su ball_sort e sudoku l'agente ripeteva lo stesso `clingo` 5–7 volte.

**Adattare i template.** Il risultato di `search_templates` spiega come applicare un template con argomenti di forma diversa: si rinominano i suoi predicati e si scrivono regole di conversione prima e dopo l'applicazione. Su sudoku l'agente aveva scartato `@dumbo/Sudoku` perché legge `clue((R,C),V)` e il problema dà `clue(R,C,V)`; con 3 regole di conversione il template risolve tutte e tre le istanze.

**`clingo.md`.** La guida alla sintassi di clingo fa parte del system prompt dell'agente: la vedono ogni passo e ogni `think`. Dice anche che nel corpo di una regola `,` e `;` separano allo stesso modo i letterali (i template espansi sono scritti con `;`): il 9 dicembre (v3k, ball_sort) gemma4 ha letto il template di S3, con i test passati, e ha concluso che era "fundamentally broken because it uses semicolons (`;`) instead of commas".

**Le procedure dei passi.** L'idea della v2 è far seguire al modello delle procedure per un linguaggio che vede poco nel training. Ogni passo che scrive codice ha la sua procedura, scritta direttamente nel messaggio del passo (non nel system prompt: una conversazione può passare da un passo all'altro, e il messaggio del nuovo passo porta la sua procedura). Sono cinque, tutte generali, cioè valide per qualsiasi problema e mai per un tipo di problema: write per WRITE (il metodo dal testo alle regole: input, output, scelte, predicati derivati, condizioni, ottimo, show, verifica), templates per WRITE dell'encoding finale e per FIX di una chiamata a un template, fix per FIX, debug per DEBUG, ground per GROUND. Fino al 9 dicembre erano skill: file con una descrizione, elencati nel system prompt e leggibili con il tool `read_skill` (idea di OpenClaw). Il compito di ogni passo conteneva già la procedura intera, e l'elenco e il tool erano rimasti in più: gemma4 in ANALYZE si leggeva `write-encoding`, che WRITE le avrebbe dato. Ora le procedure stanno solo nei passi. Nella prima versione c'erano anche procedure per un tipo di problema (`state-over-steps`, `graph-connectivity`): le ho tolte, e il loro contenuto ora è un caso della procedura di WRITE. I loro esempi sono le righe che sono fallite nei run del 6 e 7 dicembre, ognuna accanto alla riscrittura giusta, e sono tutti provati con clingo.

**La macchina a stati.** Con le skill solo elencate nel system prompt nessuno le leggeva: su ball_sort (7 dicembre) i primi passi di encoding di gpt-oss:120b e di qwen3.5:122b non ne hanno letta nessuna. Anche con la skill nominata nel compito, gpt-oss ha scritto due encoding senza leggerla. Ora ogni passo che scrive codice (encoding diretto, ogni subtask, encoding finale) è uno stato, e lo stato lo sceglie il codice. Il compito contiene la procedura intera dello stato, non solo il suo nome:

| stato | quando | conversazione | procedura nel compito | tentativo |
|---|---|---|---|---|
| ANALYZE | quel pezzo di codice non ha ancora il piano (`notes/direct.md`, `notes/S1.md`; l'encoding finale ha la decomposizione); non ci si torna | nuova | nessuna | no |
| PLAN | il modello ci passa da ANALYZE (o dopo `TOOL_CALLS` comandi) | la stessa; `PLANS` copie, ognuna col suo seed | nessuna: le sezioni del piano | no |
| WRITE | dopo il piano; dal piano, se l'ultimo encoding non girava o non aveva codice | nuova, dal piano | write (templates per l'encoding finale) | no |
| FIX | errore di clingo o di dumbo-asp; un subtask che rompe la sua interfaccia | nuova | fix; templates per una chiamata a un template; nessuna per l'interfaccia | no (max 3 di fila) |
| DEBUG | risultati sbagliati, test falliti, subtask incolpato | nuova | debug | sì |
| GROUND | istanza o test troppo grande o lento, subtask incolpato per una run così | nuova | ground | sì |
| DONE | giusto, test passati | – | – | – |

- **ANALYZE e PLAN.** In ANALYZE l'agente esplora la cartella (ls, cat, grep, clingo su un'istanza o sui fatti di un test) senza scrivere codice e senza ragionare sulle regole, con soli comandi e senza `think` (non è nello schema, e il messaggio lo dice: nei run v3h del 9 dicembre, senza cache, entrambi i modelli chiamavano ancora `think` in ANALYZE e risolvevano tutto lì, tagliati a 8192 token), e passa a PLAN con `"next_step": "PLAN"` appena ha capito l'input e l'output: le regole si ragionano in PLAN e in WRITE. Motivo: il 9 dicembre, in ANALYZE, gemma4 e qwen3.8 facevano un `think` da 11.000-18.000 token in cui risolvevano già tutto il problema, prima di avere un piano. In PLAN risponde con il piano, nelle sezioni `## Input`, `## Output`, `## Choices`, `## Derived`, `## Conditions`, `## Plan` (un'istruzione: il codice non le controlla); il messaggio di PLAN contiene tutta la libreria (30 template, circa 1.800 token, nella forma di `search_templates`), anche per l'encoding diretto, e chiede di applicare un template dove fa già un pezzo del problema e di adattarlo con regole proprie (motivo: l'11 dicembre su ball_sort gpt-oss cercava le stesse parole chiave fino a nove volte, e il piano conosceva solo i template usciti da quelle ricerche); ANALYZE si fa una volta: la sua conversazione si ferma al messaggio che chiede il piano, e da lì continuano `PLANS` (3) conversazioni, con seed + 0, + 1, + 2, ognuna con il suo piano (possono ancora leggere e provare). Ogni piano dopo il primo riceve il piano precedente (il 2 vede il 1, il 3 vede il 2) con la richiesta di proporne uno diverso: un'altra rappresentazione di cosa sceglie la soluzione o dello stato, un altro modo di ricavarlo o controllarlo, non lo stesso piano con altre parole. Motivo: con il solo seed, sotto la grammatica JSON, i piani escono quasi uguali; il 9 dicembre in ogni run due piani su tre di ball_sort erano identici (in un run di qwen tutti e tre), e su laia-3 la stessa domanda con seed da 0 a 3 dava quattro frasi diverse senza schema, e la stessa frase tre volte su quattro con lo schema. Sono salvate come `<n>_<pezzo>_plan_1.json`, `_plan_2.json`, ... Una risposta senza piano non conta e si chiede un altro seed (al massimo `PLANS + ERROR_FIXES` conversazioni). Con più di un piano, un voto sceglie il migliore: `VOTES` risposte `{"best": N}` sul compito (`problem.md` per l'encoding diretto, il compito del subtask per un subtask) e i piani numerati (`### Plan 1`, ...); vince il piano con più voti, a parità il primo. Il voto si salva con `"after": "plans"`, i conteggi e i piani; l'evento è `vote 1: direct, plan 2 of 3 ([2, 2, 1])`. Il codice scrive il piano scelto in `notes/<pezzo>.md`.
- **FIX, DEBUG e GROUND** partono da una conversazione nuova. Hanno il compito del pezzo (con l'ultimo codice e la sua run, o l'errore), il piano ("Your plan, written before ...: follow it."), quello che chiede lo stato e la procedura.
- **Il modello può cambiare passo** con il `next_step` di una chiamata: per esempio da WRITE a GROUND dopo una prova con `clingo`; il messaggio dopo è il compito del nuovo passo, con la sua procedura.
- **La pagina mostra gli stati.** Ogni transizione è un evento `stato` nella cronologia. Il nodo "in corso" mostra lo stato attuale, e ogni encoding mostra lo stato che l'ha scritto (`direct · DEBUG`).

**Chiamate ai tool in JSON.** L'agente non usa le chiamate ai tool del server (Ollama). Ogni turno parte senza tool e con uno schema JSON che il server impone come grammatica: un oggetto per tool, `{"tool": "cat", "next_step": "ANALYZE", "path": "problem.md"}`, più la risposta, `{"tool": "answer", "next_step": ..., ...}` con i campi del passo (`strategy` e `code` se scrive codice, `implement` per la scelta dei subtask, `subtask` per la colpa). Ogni oggetto è lo schema di una classe del codice, una per tool. Il prompt di sistema spiega il formato ed elenca i tool con i loro argomenti, come testo.
- Il codice legge l'oggetto, esegue il tool e manda il risultato in un messaggio `Result of cat:` seguito dal testo.
- Dopo 12 chiamate arriva "You reached the limit of tool calls: answer now", e lo schema permette solo la risposta.
- I campi di testo dello schema non hanno un limite di lunghezza: un messaggio è limitato da `MAX_TOKENS` (8192 token, ragionamento compreso). Fino al 15 dicembre lo schema metteva `maxLength` 2048 su ogni campo e il prompt di sistema diceva che un campo più lungo viene tagliato, ma non è mai successo: Ollama 0.40.11 applica `maxLength` solo fino a 2000 e ignora valori più grandi (su qwen3.8:27b, con un limite di 2000 escono 2000 caratteri, con 2001 e 2048 ne escono 6.411), e dove taglia lascia la stringa sporca (`connoeur.而` con limite 50). In v4c 20 codici su 138 superavano i 2048 caratteri (fino a 3.972), nessuno tagliato. Tolti il limite, la variabile `MAX_CHARS` e la frase del prompt.
- Un messaggio che non è un oggetto JSON (tagliato dal timeout) non esegue niente: il modello viene avvisato e lo riscrive, e il turno conta.
- Primi turni di gemma4:31b su ball_sort (9 dicembre, `THINK=low`): `cat` in 9,5 s, `cat` in 1,8 s, poi `{"tool": "think", "question": "How to solve the Ball Sort problem? Should I write the encoding directly or decompose it into subtasks?"}` in 2 s.
- Motivo: con le chiamate del server era Ollama a leggerle. Una chiamata che non si chiudeva tornava vuota dopo fino a 70.000 token (qwen3.8, gemma4), finiva al timeout (gemma4: 29 timeout su 2 problemi), o tornava come errore del server (paragrafo sotto). Con la grammatica il messaggio è testo che il server manda mentre arriva.

**Chiamate a tool che il server non legge.** Vale per i ruoli che usano ancora le chiamate del server (il decomposer, con `search_templates`). gpt-oss a volte scrive il JSON di una chiamata rotto, per esempio con una `]` in più dopo il codice. Ollama allora risponde `error parsing tool call: raw='...', err=...`. Rimandare la stessa richiesta ridava la stessa chiamata rotta: su ball_sort (7 dicembre), dopo 4 invii in 10 minuti, il problema è finito in crash. Adesso quella richiesta non si rimanda mai uguale:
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

**Regole ground per regola dell'encoding.** Anche senza decomposizione, con l'AST si sa quale regola dell'encoding fa le regole ground. Ogni regola ha la sua riga nel file e le regole ground contate per predicato si attribuiscono alle regole che le producono. Il report di ogni run elenca per istanza le 5 regole più pesanti. Per esempio, sull'encoding diretto 17 di ball_sort (istanza c1, 747.895 regole ground in tutto):

```
the encoding's rules with most ground rules: content (lines 18, 32, 34, 36: content(0,B,P,X) :- ball(B,P,X).): 402531;
constraints on top (line 51: ...): 134536; top (lines 20, 42, 44, 46: ...): 90134; ...
```

**Dentro i template.** Le regole dei template della cartella si indicizzano dal template stesso, come lo mostra `cat` (`templates/S1.lp` senza l'involucro): ogni regola con la sua riga e il suo testo. Le sue chiavi si portano nei nomi della run con le rinominazioni della chiamata; un predicato locale tiene il nome del template, e i conteggi e le regole della run si leggono senza il suffisso che dumbo-asp aggiunge a ogni espansione (`__comp_01f9862e_...` è `__comp`). Il report aggiunge per istanza le 5 regole dei template con più regole ground (strawberry_vanilla, encoding finale 6: `S4 line 2 of templates/S4.lp (comp_value(ID,V) :- ...): 14762`), e un vincolo di un template che rende il programma UNSAT arriva con la sua riga nel template (slant, encoding finale 13: `in the template S4, line 3 of templates/S4.lp: #false :- node(C); edge(C,A); edge(C,B); A != B; __comp(A,B); __comp(B,A).`, il vincolo "foresta" che scatta perché l'encoding passa gli archi nei due versi). Il report arriva all'agente in DEBUG e GROUND, nel voto e nel compito di un subtask incolpato, che così sa quale regola del suo template guardare. Prima riceveva solo il nome del template e il totale delle sue regole ground: in v3m S4 di strawberry_vanilla è stato incolpato e riscritto 4 volte, con i test che passavano ogni volta, senza che nessuna regola fosse indicata.

**Perché un programma è UNSAT.** Se il programma è UNSAT su un'istanza che deve avere un answer set, il run prende la più piccola di queste istanze e toglie i vincoli del programma uno alla volta (regole con la testa vuota, dall'AST del programma con i template espansi; al massimo 30, ognuno con 10 s di grounding e 10 s di solving). Il report dice senza quali vincoli il programma ha un answer set: un vincolo dell'encoding con la sua riga, un vincolo di un template con il nome del template. Se nessun vincolo da solo basta, il report lo dice: la causa è nelle regole o nelle scelte. Su sudoku, l'encoding 6 contava su tutti i blocchi insieme, perché `B` compare solo dentro il `#count`:

```
On example, its constraints removed one at a time (3 of 3): without one of these it has an answer set: line 39:
#false :- 1 != #count { (R,C): assign(R,C,V), block_of(R,C,B) }; value(V); subgrid(K).
```

**Cosa manca a un vincolo violato** (11 dicembre). Per i primi 3 vincoli trovati il run guarda il programma senza quel vincolo (senza `#show` e senza ottimizzazione): prende un answer set, trova i valori delle variabili del vincolo facendo girare il suo corpo su quegli atomi, e calcola le conseguenze brave (gli atomi veri in qualche answer set, `--enum-mode=brave`). Per ogni atomo negato del vincolo dice se qualche answer set lo deriva, quali atomi del suo predicato sono derivati e cosa leggono le regole che lo definiscono, con i loro atomi. Così un vincolo obiettivo (`:- not goal`) non è più solo nominato: il report dice quale atomo non arriva e dove si ferma la catena. Su robeep (v3p, encoding finale 9): "it needs parity(8,1,2,1), which is never derived in any answer set ... The rules defining it read bulb/2: 1 atoms: bulb(1,2); beeped/3: none; ...". Su water_sort (encoding finale 8): "shots derives 2 atoms: shots(0,1,1), shots(0,2,1)", cioè `shots` derivato solo al passo 0. Prima il report diceva solo che l'obiettivo non era raggiunto.

**La risposta con il codice è in JSON.** Il passo finisce con il messaggio `{"tool": "answer", ...}` dello schema di ogni turno (sopra, "Chiamate ai tool in JSON"), con i campi `strategy` (cosa fa il codice, in una riga) e `code` (tutto il codice, come lo legge clingo). Un subtask aggiunge `wrong_test` (se le sue prove non vengono dalla libreria) e `tests` (quando è accusato). Il codice rimette la risposta nel testo che i passi leggono: `<strategy>`, il codice in un blocco ```asp, `<wrong_test>`, `<tests>`.

- Motivo: nelle run del 7 e 8 dicembre la risposta con il codice arrivava spesso vuota o senza codice. qwen3.8:27b e gemma4:31b generavano fino a 70.000 token in un turno senza che il server ne mandasse uno, oppure la chiamata arrivava al timeout di 1800 s; qwen3-coder:30b rispondeva a parole, senza codice, in 14 dei 16 encoding di ball_sort.

**Un seed per ogni conversazione.** Ogni conversazione sul codice ha un seed suo: per l'encoding diretto e il finale, il seed + il numero di encoding di quella fase già scritti (anche una risposta senza codice ne scrive uno); per un subtask, il seed + il numero delle sue conversazioni precedenti. Così ogni correzione (FIX, DEBUG, GROUND) e ogni risposta richiesta viene campionata di nuovo, mentre le chiamate dentro una conversazione tengono lo stesso seed (e la cache le ritrova). Prima tutte le correzioni avevano lo stesso seed, e cambiava (+100) solo dopo una risposta senza codice.

**Errore ripetuto.** Se l'errore di clingo dell'ultimo encoding c'era già in encoding precedenti della stessa fase, nella stessa regola (stesso errore senza le posizioni, stesse righe nominate), il messaggio di FIX lo dice e mostra la regola: "This is the same error, in the same rule, as in 2 earlier encodings (...): <regola>. Writing the encoding again did not remove it: change this rule...". Motivo: il 9 dicembre (v3k, centered_door) qwen3.8 ha scritto 18 encoding finali in 11 minuti, 10 con la stessa regola unsafe `node(X) :- entrance_chips(Ne), X < Ne.`, e ogni correzione ripartiva come se l'errore fosse nuovo.

**Risposta senza codice.** Una risposta con `code` vuoto (o un JSON illeggibile) non è corretta come un errore di clingo: lo step riceve di nuovo il suo stesso compito, con un altro seed (con lo stesso seed può tornare la stessa risposta vuota). Il prompt di correzione dice solo che l'encoding non ha codice e il compito si perdeva: su sudoku lo step finale dai template ha risposto vuoto due volte, e la correzione ha riscritto da zero l'encoding diretto già fallito.

## La pagina

- **Heatmap.** Ogni encoding ha la scheda "Heatmap": quante volte ogni sua parte è cambiata negli encoding precedenti della stessa fase (diretto, finale). Gli encoding si confrontano in ordine tramite AST: una regola appartiene ai predicati che definisce, un vincolo ai predicati del corpo, una chiamata al suo template; una parte cambia quando le sue regole, con le variabili rinominate in ordine (rinominare una variabile non è un cambio), non sono le stesse dell'encoding prima. Gli encoding che non si parsano si saltano. Ogni riga è colorata secondo i cambi della sua parte, e in alto ci sono le parti più calde (crazy_frog, encoding finale 27 di v3m: `pos` 8 volte, `free` 6, `seq` 5).
- **Solo visualizzazione**: la pagina mostra e basta; i comandi si danno dalla console (sotto). Fino all'11 dicembre c'era un terminale sotto il grafo.
- **Barra in alto**: la raccolta (le esecuzioni singole o un benchmark), la run da aprire, il riepilogo del benchmark. In alto a destra, i comandi in esecuzione adesso.
- **Grafo**: la catena di quello che l'agente ha fatto (problema, analisi, encoding, voti, decomposizione, encoding finali) in ordine di tempo; i subtask sotto la decomposizione; le linee tratteggiate dai subtask agli encoding che ne applicano il template; il nodo "In corso" mentre un comando gira. Un clic apre il pannello del nodo (codice, esecuzione per istanza con le regole per origine, tentativi, conversazioni); i nodi si trascinano.
- **Storia** (a sinistra): i comandi e le azioni della run, in diretta, con quello che il LLM sta facendo adesso.
- **Nodo "In corso"**: tutto il testo della chiamata al LLM in corso, il ragionamento e la risposta fin lì, in due riquadri. Ogni evento di streaming porta il testo arrivato dall'evento prima, e la pagina li rimette insieme dall'inizio della chiamata.
- **Aggiornamento**: la pagina si ridisegna ogni pochi secondi senza spostare la vista. I `<details>` aperti restano aperti e ogni riquadro tiene il suo scroll; un riquadro scrollato in fondo segue il testo nuovo (la storia, il ragionamento).

## La console

`python chat.py [CARTELLA]` apre nel terminale una schermata in due parti (curses), che parte da CARTELLA o dalla cartella in cui la si lancia. Ogni riga sta su una riga sola: quello che non ci entra si taglia.

- **A sinistra la console.**
  - `cd`, `ls` e `pwd` si muovono tra le cartelle come in una shell; `ls` segna con ★ la cartella di un problema, con il suo stato.
  - `solve`, `decompose`, `code` e `run [K]` lanciano `run.py` sulla cartella in cui si è, in background, e si può continuare a scrivere. `stop` o Ctrl-C lo fermano.
  - `cmd COMANDO` esegue un comando della shell lì, con l'output nella console.
  - `problem_list` elenca i problemi del benchmark e `new PROBLEMA` crea la cartella di uno di loro e ci va; per un problema non nella lista si va (`cd`) nella sua cartella, con problem.md. La console lo ricorda all'avvio.
  - La console (come run.py e bench.py) non parte se un server LLM non risponde o non ha il modello (`MODEL_NAME`), o se il server della ricerca dei template (`EMBED_URL`, di default quello del LLM) non ha l'embedder (`EMBED_MODEL`): dice cosa manca e quali variabili impostare. Senza `PROVIDER_BASE_URL` il server è l'Ollama locale (`http://localhost:11434`).
  - `set NOME=VALORE`, `load FILE` (le variabili di un file .env) e `unset NOME` impostano le variabili d'ambiente dei comandi della sessione. `env [TESTO]` elenca tutte quelle che l'agente legge (prese dal codice), con il valore di adesso e da dove viene (set, il file caricato, ambiente, `.env`, default); i segreti non si mostrano.
  - `help` si apre a schermo intero dall'inizio, come `man` (↑ ↓ PgUp PgDn spazio per scorrere, q per uscire): elenca comandi e tasti, e poi tutte le variabili d'ambiente che cambiano il framework, prese dal codice: `NOME=default  significato`, una per riga (per esempio `DIRECT_ATTEMPTS=3`, `PLANS=3`, `MAX_TOKENS=8192`, `THINK=`).
- **A destra il log**: passi, tool, voti, encoding e run della cartella del comando in corso, se no di quella in cui si è (anche la run di un benchmark che gira). L'intestazione dice lo stato della macchina a stati (`direct: WRITE`); sotto, se il pannello è abbastanza largo e alto, la macchina a stati disegnata: lo stato attuale evidenziato, in verde quelli per cui è passato il pezzo di codice (direct, final, un subtask). In fondo, cosa sta facendo il LLM. A fine comando, il suo report.
- **Uscita**: `quit` o Ctrl-D chiudono la console; un comando in corso continua in background.

## Worker e benchmark

I server LLM e la strategia si danno con un file JSON (`--workers`, come `workers.example.json`):

- `multi-problem`: ogni worker lavora su un problema alla volta (bench);
- `subtasks`: i problemi uno alla volta, e i subtask di un problema distribuiti sui worker.

Il bench (`bench.py`) prepara per ogni problema una cartella con il testo, l'esempio e le 2 istanze viste (la più piccola e la più grande), lancia `solve` e dà il punteggio all'encoding con cui il giro finisce (quello giusto, altrimenti il migliore tenuto, com'è girato con i template di allora) su tutte le istanze, con le stesse regole della v1 (riferimento, soluzione ufficiale, checker del contest). Le altre istanze restano **nascoste**. I testi dei problemi contengono solo la definizione.

**Statistiche.** Ogni chiamata che arriva al server LLM aggiunge un record all'uso della run. Il record dice:
- per quale pezzo di codice era (`direct`, `final`, un subtask, `decompose`, `choose`, `blame`) e in quale passo (`ANALYZE`, `PLAN`, `VOTE`, `WRITE`, `FIX`, `DEBUG`, `GROUND`, `DECOMPOSE`, `TESTS`, `DECIDE`);
- i token letti (il prompt, cioè tutta la conversazione rimandata a ogni chiamata) e quelli generati (ragionamento compreso);
- i secondi, se ha ragionato, e se è stata tagliata da `MAX_TOKENS`, vuota, in timeout o illeggibile per il server.

L'agente cronometra anche i tool e le run del codice (gli encoding sulle istanze, i test di un subtask) con le stesse etichette. Ogni run tiene i record in `usage.jsonl`. `summary.md` finisce con la sezione "Statistics", calcolata da questi record e dalla cartella della run:
- le decisioni: la difficoltà votata in ogni run, quante run hanno decomposto subito e dopo quanti tentativi diretti falliti le altre;
- i subtask: implementati, reimplementati dopo che il fallimento di un encoding finale è stato attribuito a loro, le conversazioni sul loro codice, i tentativi falliti, i test ricontrollati, quanti passano e quanti no;
- le risposte tagliate da `MAX_TOKENS`, quelle vuote, i timeout, le chiamate a tool che il server non sa leggere;
- una riga per run: token letti e generati, il prompt medio e il più grande, il più grande come quota della finestra di contesto (`NUM_CTX`, oppure il massimo del modello secondo `/api/show` di Ollama: 262.144 per qwen3.8:27b), le chiamate oltre metà finestra;
- per passo e per pezzo di codice: chiamate, token, prompt più grande e secondi (LLM, tool, run);
- le chiamate ai tool, per tool.

Motivo: la run v3l (qwen3.8:27b, 9 dicembre) è stata fermata per il costo (ball_sort 2,2 M token, centered_door 1,8 M), e il riepilogo dava solo un totale di token e secondi per run: non diceva quale passo li spendeva, se erano letti o generati, né quanto i prompt si avvicinavano alla finestra.

## Modello e server

- I default del codice sono quelli di `qwen3.8:27b` su laia-1 gpu-0 (l'agente ragiona solo con `think`; gli altri ruoli con `THINK=true`): temperature 0.6, top_p 0.95, top_k 20 (il campionamento che Qwen consiglia con il ragionamento) e seed 0, contesto di default del server (`NUM_CTX=0`).
- Il benchmark ora gira su `gpt-oss:120b` (laia-1 gpu-0), con il campionamento consigliato per gpt-oss passato dall'ambiente: `TEMPERATURE=1.0 TOP_P=1.0 TOP_K=0`. Il motivo è la lentezza di Qwen: su sudoku Qwen dopo più di 20 minuti non aveva nessun encoding giusto (ragionamenti nascosti lunghi, risposte vuote dopo 7+ minuti), gpt-oss:120b ha risolto 4/4 istanze in 15 minuti. Anche gpt-oss dà risposte vuote, ma brevi (10–70 s).
- Prima run dei 9 problemi con gpt-oss:120b (6 dicembre, fermata dopo 2 problemi): ball_sort 0/10 in 51 minuti (355 chiamate), con 7 encoding su 22 persi sul template annidato e l'ultimo encoding che non girava; buttons_and_scissors 0/10 in 55 minuti (265 chiamate), encoding UNSAT. Rilanciata dopo il cambio di `cat`/`grep` e dell'encoding tenuto alla fine.
- L'obiettivo di tempo è circa 20 minuti a problema **in media**, senza un limite rigido: un problema può metterci di più, e il giro finisce sempre con un encoding.
- I voti usano seed diversi (seed, seed+1, ...): con temperature 0.6 le risposte possono differire. Lo stesso per i piani (seed + 0, 1, 2) e per le conversazioni sul codice (seed + il loro numero).
- Ogni chiamata ha al massimo `MAX_TOKENS` (8192) token, ragionamento compreso.
- Le risposte del LLM si possono salvare in una cache sqlite (`LLM_CACHE=cache/llm.sqlite`; di default è spenta, `off`); la chiave comprende lo schema JSON.

## I prompt

Ogni ruolo ha una cartella in `core/prompts/`. `{nome}` dentro un testo viene sostituito da `nome.md` della stessa cartella, da un valore del chiamante o da `core/prompts/clingo.md`.

| ruolo | file | quando |
|---|---|---|
| agente | `agent/system.md` | sempre: la cartella, i tool, il formato delle risposte |
| | `agent/code.md`, `agent/search.md`, `agent/searched.md` | un encoding diretto; la richiesta di cercare i template, o le ricerche già fatte senza risultato |
| | `agent/last.md` | dentro `code.md`/`final.md`: l'ultimo encoding sbagliato e la sua run |
| | `agent/error.md`, `agent/from_template.md` | la correzione di un errore di clingo; quando l'errore è in un template |
| | `agent/state_analyze.md`, `agent/state_plan.md`, `agent/vote_best_plan.md`, `agent/difficulty.md`, `agent/vote_system.md` | ANALYZE: leggere e passare a PLAN; PLAN: le sezioni del piano; il voto sul piano migliore; il voto sulla difficoltà; il system prompt dei voti, senza tool (con i tool gpt-oss ne chiama uno invece di votare) |
| | `agent/plan.md`, `agent/earlier_plan.md` | il piano nella history; il piano dell'encoding diretto e i suoi fallimenti per il decomposer |
| | `agent/state.md`, `agent/procedure.md` | WRITE, FIX, DEBUG, GROUND: cosa chiede lo stato, la sua procedura |
| | `agent/answer_wrong_test.md`, `agent/answer_tests.md` | i campi `wrong_test` e `tests` della risposta di un subtask |
| | `agent/choose.md` | la scelta dei subtask da implementare |
| | `agent/implement.md`, `agent/library.md`, `agent/implement_last.md` | l'implementazione di un subtask, i template della libreria nominati, il suo ultimo codice fallito |
| | `agent/wrong_test.md`, `agent/blamed.md` | come contestare un test; l'encoding finale fallito per colpa del subtask |
| | `agent/final.md`, `agent/direct.md` | l'encoding finale, con gli encoding diretti falliti |
| | `agent/blame.md` | la scelta del subtask colpevole |
| decomposer | `decomposer/system.md`, `decomposer/templates.md` | la decomposizione, con `search_templates` |
| checker | `decomposer_checker/system.md`, `decomposer_checker/whole.md` | un subtask da solo, poi l'insieme |
| test | `template_test_generator/system.md`, `template_test_generator/recheck.md` | i test di un subtask senza test della libreria; il ricontrollo di un test contestato |
| tutti | `clingo.md` | promemoria di clingo, dove c'è `{clingo}` |
| agente | `agent/step_write.md`, `step_templates.md`, `step_fix.md`, `step_debug.md`, `step_ground.md` | le procedure dei passi, nel messaggio del passo |
