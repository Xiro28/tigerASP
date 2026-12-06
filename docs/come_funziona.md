# Come funziona tigerASP (v53)

*Aggiornato al 3 dicembre 2026, versione 53 di `bench.py`. Il diagramma è nella voce "Architettura"; i dettagli tecnici sono nel README (in inglese); i prompt sono nelle voci qui a sinistra, letti dal disco così come vengono inviati.*

tigerASP prende il testo di un problema (`problem.md`) e produce un programma ASP per clingo. Lo fa dividendo il problema in pezzi piccoli e generici (subtask), scrivendo ogni pezzo separatamente e mettendoli insieme con dumbo-asp.

## Il flusso

```
problema ─► decomposer ⇄ search_templates (libreria di 30 template)
               │
               ▼
          subtask neutri (goal, description, in, visible, rename, adapters, templates)
               ▲              │
               └─ corretti ◄──┤ checker: ogni subtask da solo, poi l'insieme
                              │
          test di ogni subtask: quelli del template della libreria, altrimenti il template designer
                              │
          writer per ogni subtask (2 alla volta) ⇄ run_code (controlli + test + dimensione)
                              │
          assemble ─► clingo sugli esempi ─► LLM del composer (con clingo) ─► OK: program.lp
             ▲               ▲                  │ │ problemi nel codice
             │               └── rewire: il composer corregge renaming e adapter da sé
             └── il writer del subtask lo corregge ◄┘
                              │ ancora errori
          al decomposer solo i subtask falliti, ognuno come problema a sé (fino a 3 round in tutto)
```

## I ruoli

**Decomposer** (`core/decomposer.py`). Divide il problema in subtask indipendenti. Ogni subtask è un pattern generico con un'interfaccia sua (per esempio in: `edge/2`, `start/1`; out: `reach/1`), scritto senza conoscere il problema né gli altri subtask. Il decomposer scrive anche il *renaming*, cioè come i nomi del subtask diventano i predicati del problema, e gli *adapter*, regole che rimodellano un input quando ha un'altra forma.

- Non vede il catalogo dei template: lo cerca con il tool `search_templates`, dando parole chiave ("graph, reachability, acyclic").
- La ricerca restituisce gli 8 template più vicini per embedding (`qwen3-embedding:8b`, scelto nello studio sugli embedder).
- Per un subtask può nominare uno o più template della libreria.
- Una risposta malformata (un in non rinominato, due subtask che definiscono lo stesso predicato, un output che nessuno definisce) gli viene rimandata.

**Checker della decomposizione** (stesso file). Prima valuta ogni subtask da solo, con il solo problema accanto, poi l'insieme. Risponde OK oppure con la decomposizione corretta, che viene ricontrollata, per al massimo 3 round.

**Test di ogni subtask.**

- Un subtask che applica un solo template della libreria riceve i test di quel template: quelli di dumbo-asp, più quelli scritti per tigerASP per i template che non ne avevano.
- Gli altri subtask ricevono 2-3 test dal **template designer** (`core/template_designer.py`), scritti prima del codice: fatti inventati sugli input e tutti gli answer set attesi. Un test inutilizzabile (atomi fuori dall'interfaccia, fatti che clingo non legge, o un fatto ripetuto: `val(3). val(3).` è un fatto solo e non può sommare a 6) torna una volta al designer con il motivo.

**Writer** (`core/agent.py`). Scrive il codice ASP di un subtask, decide come e spiega il metodo in `<how>`.

- Lavora in una sola conversazione e ha il tool `run_code`, che esegue sul suo codice:
  - i controlli del pezzo: parsing, interfaccia, aggregati, grounding;
  - i test del subtask;
  - la misura della dimensione.
- Ha al massimo 3 tentativi.
- Ci sono due writer al lavoro insieme: ognuno parte su un subtask quando i subtask da cui legge sono già scritti.

**Dimensione.**

- Dopo i test, il codice viene messo a terra (grounding) sull'istanza più grande che il framework vede, insieme ai subtask che gli danno gli input.
- Se un predicato produce più di 100.000 regole ground, il writer riceve il conteggio e riscrive il codice solo per questo problema ("specific").
- Dopo 2 misure "troppo grande" il writer si ferma, e il subtask torna al decomposer.

**Stato di ogni subtask** (v50): passato, senza test, tenuto con test falliti, tenuto troppo grande, scartato. Un subtask scartato fa fallire la run; i costi (weak constraint) di subtask diversi si sommano sempre, perché ognuno porta il suo id nel tupla.

**Templater** (`core/templater.py`, senza LLM). Il codice accettato diventa un template di dumbo-asp (`tiger/Sk`), con i predicati ausiliari resi locali.

**Composer** (`core/composer.py`). È un solo agente: assembla, esegue, giudica e corregge il wiring.

- Assembla i template applicati con il loro renaming e lo esegue con clingo sugli esempi: l'esempio del problema e le 2 istanze viste, la più piccola e la più grande. Il grounding ha 30 s, la risoluzione 120 s.
- Poi il suo **LLM** giudica sempre il programma: ha clingo come tool (`run_clingo`, `run_program`) e segnala solo problemi che ha mostrato con clingo. Fino alla v53 questo ruolo si chiamava Validate.
- Corregge da sé il **wiring** (renaming e adapter, al massimo 6 regole per subtask), dalla v53: con il tool `rewire` il programma viene riassemblato e rieseguito subito e il composer vede il nuovo risultato; i wiring scritti nella risposta vengono applicati e ricontrollati al round dopo. Fino alla v52 lo faceva un secondo LLM, lo shallow fixer.
- I problemi nel codice di un subtask tornano al suo writer, che continua la propria conversazione.
- Ha al massimo 2 round di correzioni.

**Di nuovo al decomposer, solo per quello che è fallito.** Se il programma ha ancora errori, il round successivo decompone di nuovo solo i subtask falliti: quelli nominati dal composer, quelli misurati troppo grandi da clingo e quelli scartati.

- Ogni subtask fallito diventa un **problema a sé**: il suo obiettivo e la sua descrizione, i suoi `in` come fatti dati, i suoi `visible` come output da definire, e il motivo per cui il suo codice è fallito.
- Va al decomposer in una conversazione nuova, con lo stesso system prompt e lo stesso checker.
- I nuovi subtask prendono il suo posto sulla stessa interfaccia. Un predicato tra di loro che il resto del programma usa già viene rinominato (`nome_s2`).
- Gli altri subtask restano come sono, con il loro codice e la conversazione del loro writer: non vengono riscritti.
- Solo se nessun subtask è nominato (è fallito il collegamento) la conversazione del decomposer continua con gli errori e tutto il problema viene decomposto di nuovo.
- Al massimo 3 round in tutto.
- Le decomposizioni dei round falliti restano nella run (`earlier_rounds` in `live.json` e `result.json`), con il codice, i test, gli errori e il motivo del fallimento. Il grafo le disegna in grigio sopra quella attuale; il pulsante "Giri precedenti" le porta in vista.

## Memoria delle conversazioni (v51, v52)

Ogni ruolo (decomposer, checker, template designer, writer, composer) tiene della sua conversazione solo il **primo messaggio** (il compito: il problema, il subtask, il programma) e l'**ultimo turno** (l'ultimo messaggio inviato, con le chiamate ai tool e la risposta). I turni in mezzo vengono scartati. Con `CONVERSATION=all` si torna a tenere tutto, come fino alla v50. Il checker riceve le valutazioni dei singoli subtask in testa al messaggio con cui controlla la decomposizione intera.

I **writer** tengono ancora meno (v52): dentro un tentativo solo l'ultimo `run_code` con il suo risultato (il codice provato prima viene scartato); tra un tentativo e l'altro il loro subtask, l'ultimo messaggio ricevuto e la loro ultima risposta con il codice, senza le chiamate ai tool. Le conversazioni di tutti i ruoli sono in `core/conversation.py`.

Con `WRITER_THINK=plan` (v53; di default `all`) un writer ragiona solo nella prima chiamata di ogni turno, cioè sulla strategia (il compito, il risultato dei controlli, i problemi trovati dal composer); le chiamate dopo un risultato di `run_code` vanno senza ragionamento e scrivono il codice dalla strategia già pensata. Nella cache del 1° dicembre quelle chiamate erano il 56% del tempo dei writer. Con gpt-oss il ragionamento non si spegne.

## Cosa vede il framework, cosa no

- Vede il testo del problema, il suo esempio e 2 istanze: la più piccola e la più grande.
- Le altre istanze sono **nascoste**: servono solo a dare il punteggio. Il riepilogo riporta sia il totale sia le sole nascoste.
- Il testo dei problemi contiene solo la definizione, senza suggerimenti aggiunti. Restano le correzioni delle ambiguità del testo originale del contest.

## Modello e server

- Il LLM è `qwen3.8:27b`, con reasoning attivo, temperature 0 e seed 0.
- Il contesto è quello di default del server (`NUM_CTX=0`): 262.144 token con Ollama 0.40.11. Fino alla v50 le run usavano 131.072 token.
- I server sono quattro Ollama: laia-1 gpu-0 (remoto, con chiave) e laia-3 gpu-0, gpu-1 e gpu-2. Ogni worker del bench usa un server e lavora su un problema alla volta.
- Il bench *reduced-thinking* (2 dicembre) gira solo su laia-1, dove il reasoning ha un budget forzato di 32k token, con un solo worker e un solo writer alla volta (`WRITERS=1`).
- Le risposte del LLM sono salvate in una cache sqlite (`cache/llm.sqlite`, o quella data da `LLM_CACHE`), indicizzata su tutti i messaggi.
- L'embedder della ricerca è `qwen3-embedding:8b` sullo stesso server del worker.

## La baseline

La baseline è `agentic-asp-solver` (branch main, senza modifiche), con i suoi due prompt: solver e validator.

- `baseline_clingo` è la stessa baseline, con il promemoria `core/prompts/clingo.md` di tigerASP aggiunto dopo il prompt del solver.
- La baseline non vede nessuna istanza: tutte le sue istanze sono nascoste.

## I prompt

Ogni ruolo ha una cartella in `core/prompts/`. `system.md` è il prompt di sistema; gli altri file sono messaggi o pezzi che il codice aggiunge.

Dentro un testo, `{nome}` viene sostituito in tre modi:

- da `nome.md` della stessa cartella, quando il chiamante lo attiva;
- da un valore del chiamante (`{problem}`, `{errors}`);
- da `core/prompts/clingo.md`, per `{clingo}`.

| ruolo | file | quando |
|---|---|---|
| decomposer | `decomposer/system.md` | sempre |
| | `decomposer/templates.md` | con la libreria: come usare `search_templates` |
| | `decomposer/subproblem.md` | round successivo: un subtask fallito come problema a sé |
| | `decomposer/failed.md` | con il precedente: perché il suo codice è fallito |
| | `decomposer/again.md` | round successivo quando nessun subtask è nominato: tutto il problema di nuovo |
| checker | `decomposer_checker/system.md` | un subtask da solo |
| | `decomposer_checker/whole.md` | la decomposizione intera |
| | `decomposer_checker/issues.md` | i problemi che i controlli di tigerASP trovano ancora nella decomposizione |
| template designer | `template_designer/system.md` | test dei subtask senza template, o con più template |
| writer | `writer/system.md` | sempre |
| | `writer/own.md` | subtask scritto da zero |
| | `writer/templates.md` | subtask che applica template della libreria |
| | `writer/run.md` | il tool `run_code` |
| | `writer/specific.md` | riscrittura solo per questo problema (troppo grande) |
| | `writer/mcp.md` | solo con `--mcp` (spento nei bench) |
| composer | `composer/system.md` | giudizio sul programma composto e correzione del wiring |
| | `composer/tools.md` | i tool `run_clingo`, `run_program` e `rewire` |
| tutti | `clingo.md` | promemoria di clingo, inserito dove c'è `{clingo}` |
| baseline | `solver_instructions.md`, `validator_instructions.md` | i prompt di agentic-asp-solver |
