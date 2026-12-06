# tigerASP v2: un solo agente

## In breve

La v2 sostituisce la pipeline a moduli fissi (decomposer → test → writer → composer) con **un solo agente**. L'agente lavora nella cartella di un problema: la legge, decide cosa fare, usa dei tool e salva tutto su file. Le scelte che prima erano fisse nella pipeline ora le prende l'agente:

- scrivere l'encoding direttamente o decomporre il problema;
- continuare a correggere un encoding o passare alla decomposizione;
- quali subtask implementare;
- quali template usare nell'encoding finale.

---

## 1. La cartella del problema

- **Stato solo su file.** L'agente non ha una memoria propria tra un passo e l'altro: a ogni passo rilegge la cartella e vede cosa è già stato fatto.
- **All'inizio la cartella contiene:**
  - `problem.md`, il testo del problema;
  - le istanze `*.lp`.
- **Ogni artefatto viene salvato su file**, senza eccezioni:
  - subtask e template;
  - encoding;
  - esiti dei run;
  - voti delle decisioni;
  - conversazioni.

---

## 2. Il flusso dell'agente

### 2.1 Analisi iniziale

L'agente legge `problem.md`, guarda le istanze e sceglie se:

- **A. scrivere l'encoding direttamente** (sezione 2.2);
- **B. decomporre il problema in subtask** (sezione 2.4).

### 2.2 Ramo A: encoding diretto

1. Con il tool di ricerca dei template, l'agente recupera i **k template** che gli servono.
2. Scrive il codice che manca.
3. L'encoding viene eseguito sulle istanze della cartella.
4. Se il risultato è sbagliato, l'agente decide con una **decisione a voti** (sezione 4) tra:
   - **continuare a correggere**, se servono solo piccole modifiche: si torna al punto 2 con un nuovo tentativo;
   - **decomporre**: si passa al ramo B.

### 2.3 Tentativi e lista dei fallimenti

A ogni nuovo tentativo il prompt contiene il numero dei tentativi fatti e le strategie già fallite:

```
Attempts done: 2. List of failures:
- F1: ...
- F2: ...
```

- **Cosa conta come tentativo:** solo un encoding che **gira ma dà risultati sbagliati** sulle istanze.
- **Gli errori di clingo** (sintassi, grounding) non contano come tentativo e non entrano nella lista: si correggono e basta.
- **Mentre si lavora sul programma intero**, un fallimento riguarda tutto l'encoding. L'agente cerca la parte problematica con le statistiche di clingo: tempi e conteggi del grounding.
- **Dopo la decomposizione**, un fallimento va attribuito a un subtask:
  - con l'AST si sa da quale subtask o template viene ogni regola dell'encoding, quindi le statistiche si possono dividere per subtask;
  - se questo non basta, decide l'agente quale subtask è fallimentare.

### 2.4 Ramo B: decomposizione

1. Il problema viene diviso in sotto-problemi, come nel decomposer di tigerASP v1, e la decomposizione viene salvata in `subtasks/`.
2. Si torna all'agente, che rilegge la cartella e decide **quali subtask vale la pena implementare**.
3. Ogni subtask implementato produce il suo codice ASP, che **diventa un template**.
4. **Ogni template va sempre testato** con il modulo che genera i test. In v1 si chiama `template_designer`: in v2 va rinominato, ad esempio `template_test_generator`.
5. Mentre implementa, l'agente cerca di **minimizzare** il tempo e i conteggi del grounding.

### 2.5 Encoding finale

- **Il composer non c'è più:** i template generati tornano all'agente.
- **Quali template usare lo decide l'agente**, anche alla luce dell'encoding sbagliato del ramo A, se c'è stato. Può:
  - usarli tutti;
  - usarne solo una parte e aggiungere regole o vincoli specifici fuori dai template.
- **Niente adapter.** Il codice di un template sta tutto nel template; se serve adattarlo, è l'agente a farlo nell'encoding.

---

## 3. Tool

| tool | uso |
|---|---|
| `ls` | elenca i file della cartella |
| `cat` | legge un file |
| `grep` | cerca nei file |
| `echo` | crea o scrive un file |
| `time` | misura i run, per confrontare le versioni |
| clingo + dumbo-asp (da Python) | esegue un encoding sulle istanze ed espande i template |
| ricerca template | recupera i k template più adatti dalla libreria |
| `think` | ragiona su una domanda e restituisce le conclusioni (vedi sotto) |

**Tool deterministici:** dove possibile il modello fornisce solo il contenuto (un percorso, il testo di un file) e il framework costruisce il comando. Così si evitano errori di sintassi nei comandi.

**Ragionamento come tool (`think`).** L'agente risponde **senza thinking**: il ragionamento lo attiva lui, quando serve, chiamando il tool `think` con una domanda (per esempio quale strategia usare, o perché un encoding fallisce).

- Il tool fa una chiamata con thinking attivo. Riceve la conversazione fino a quel punto più la domanda, e non ha tool.
- Restituisce come risultato le **conclusioni** del ragionamento. Il ragionamento stesso non resta nella conversazione. Se la risposta è vuota, restituisce la fine del ragionamento.
- Il ragionamento si salva nella conversazione del passo, sul risultato del tool, così si può leggere nella UI. Al LLM non viene più rimandato.
- Motivo: con il thinking sempre attivo, nel benchmark del 2026-12-06 quasi tutti i passi di ball_sort finivano con una risposta vuota. Il modello ragionava per 5–10 minuti e non scriveva nulla. Ogni risposta vuota diventava un encoding che non gira, e alcune contavano come tentativi.
- Le altre chiamate restano come dice `THINK`: decomposer, checker, template_test_generator e voti.

---

## 4. Decisione a voti (jev-like)

- **Domanda con risposta strutturata:** la decisione si chiede con un JSON schema che contiene un solo booleano:
  ```json
  {"continue_fixing": true}
  ```
- **Probabilità:** la domanda viene ripetuta **N** volte e la probabilità di "continuare" è la frazione di risposte `true`.
- **N** è una variabile globale, impostabile dalla CLI. Default: **3**.

---

## 5. Configurazione dei worker (GPU)

Un file JSON dice quali endpoint usare e come distribuire il lavoro:

```json
{
  "strategy": "multi-problem",
  "workers": [
    {"url": "laia-1", "token": "..."},
    {"url": "laia-3:0"},
    {"url": "laia-3:1"},
    {"url": "laia-3:2"}
  ]
}
```

`strategy` ha due valori possibili:

- **`multi-problem`**: risolve più problemi contemporaneamente, tanti quanti sono i worker;
- **`subtasks`**: conta solo quando un problema viene decomposto, e distribuisce sui worker la generazione dei template dei subtask.

---

## 6. UI

- **Resta la vista attuale del grafo.**
- **Mi permette d visualizzare attraverso un optionbar i benchmar e grafi dei run precedenti **
- Visualizzare in live quale problema sta eseguendo e mi fa vedere anceh la history dei comandi e azioni svolti
- **Sotto il grafo c'è un terminale** con questi comandi:

| comando | cosa fa |
|---|---|
| `solve` | un giro completo dell'agente, fino a un encoding finale (anche sbagliato) |
| `decompose` | solo la decomposizione del problema descritto in `problem.md` |
| `code` | genera l'encoding finale, partendo dalla decomposizione se esiste, altrimenti da `problem.md` |
| `run --encoding-n=K` | esegue le istanze sull'encoding numero K (1..n); di default l'ultimo |
| `add-test` *(in futuro)* | aggiunge test a un encoding o a un subtask |

---

## 7. Cosa cambia rispetto a v1

| v1 | v2 |
|---|---|
| moduli separati (decomposer, writer, composer, validate) | un solo agente con tool |
| si decompone sempre | l'agente sceglie: encoding diretto o decomposizione |
| il composer assembla i template | l'agente sceglie quali template usare e scrive il resto |
| adapter tra template | nessun adapter: gli adattamenti li fa l'agente |
| `template_designer` | lo stesso modulo, rinominato (es. `template_test_generator`) |

---

## 8. Punti ancora aperti

Questi punti non sono decisi nel testo originale. Accanto a ciascuno c'è la proposta, che si applica se non si decide altro.

1. **Tetto agli errori di clingo.** Non contano come tentativi, ma senza un limite l'agente può girare all'infinito. *Proposta:* al massimo 3 correzioni di sintassi di fila.
2. **Soglia della decisione a voti.** *Proposta:* si continua a correggere se la maggioranza vota `true` (≥ 2 su 3).
3. **Numero massimo di tentativi di correzione.** *Proposta:* dopo 5 tentativi si passa comunque a decomporre.
4. **Come si minimizzano tempo e grounding.** *Proposta:* l'agente vede i numeri misurati per ogni subtask e per il programma, e li usa per ottimizzare. Non si generano più versioni dello stesso subtask.
5. **Istanze visibili all'agente.** Nei benchmark le istanze stanno in `instances/` e le verifica `checker.py`. Da decidere: l'agente le vede tutte o solo un'istanza di test, come in v1?
6. **URL dei worker.** Per laia-1 si usa l'API nativa di Ollama. Per `laia-3:0/1/2` servono host e porta reali di ogni GPU.

---

## 9. Organizzazione del lavoro

- Creare un repo git per tigerASP.
- Salvare lo stato attuale (v1) nel branch `ap1`.
- Sviluppare la v2 su `main`, partendo da `ap1`.
- Seguire questa specifica senza aggiungere altro. Le considerazioni in più vanno riportate a fine implementazione, o subito se qualcosa non torna.
