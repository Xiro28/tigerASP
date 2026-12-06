## Task: Risolvere trovare soluzioni per gli encoding ASP dati in input:
Il modello deve agire in stateless rispetto alla cartella in cui si trova, analizza il suo contenuto e prende le seguenti decisioni:
 - Legge il problem.md che contine la definizione del problema e da un occhiata alle istanze *.lp che trova all'interno della cartella 
 - Decide dopo se vuole provare a scrivere direttamente l'encoding (utilizzando i template che ricava con tool-calling) o se procedere nel creare subtask che lo possono aiutare.
 - Se decide di procedere direttamnete, esso chiama con i tool call quale k-templates gli possono servire e scrive il codice rimanente. Alla fine si fa un run del programma che ha generato sulle istanze presenti nella cartella e da li può prendere due decisioni, la prima è quella che se ci sono piccole modifiche da fare continua a sistemarlo oppure se gli conviene decomporre il problema i sotto-task. Il sistema che gli permette di capire se continuare o meno deve essere fatto jev-like quindi dare in output la probabilità delle due scelte. 
 Inoltre, quando gli facciamo fare i tentativi successivi, incrementiamo l'indice dei tentativi e lo diamo nel prompt come "Attempts done: %d. List of failures (se parliamo di codice generato che sulle istanze va male e viene dedotto che proviene dal relativo subtask tramite albero AST? altrimenti non figura in questa lista - sarà l'agente stesso a valutare quale subtask è fallimentare): - F1 - F2 ...", cosi il modello sa le strategie che ha già applicato e sono fallimentari. Gli errori di clingo non rientrano come tentativo. Nel caso stiamo ancora lavorando come programma intero piuttosto che sotoproblema, il fallimento è dato dall'intero encoding, l'agente proverà a capire dalle statiche clingo, count dei ground etc, quale porzione dell'encoding è problematica. Quando passiamo alla decomposizione, seguiamo un pò la pipeline che abbiamo già in tigerASP, ovvero decomponiamo il problema in sotto problemi e lo salviamo nella cartella subtasks/. Finita la decomposizione, ritorniamo all'agente principale che rianalizza la cartella e vede cosa è stato svolto, cosi che possa decidere quali subtask abbiano effivamente senso implementare e li implementa, utilizzando come goal minizzazione le statistiche di time e ground_counts.

I template generati (ostruiti sulla generazione del codice ASP di ogni subtask generato) devono essere sempre testati con il modulo che testa definito in tigerASP (template_designer). Rinominalo con un nome piu pertinente (tipo template_test_generator o qualcosa del genere)

Il framework deve fornire i segunti tool_call: [ls, cat, dumboasp+clingo(tramite python), time(per fa fare benchmark nei vari run), echo (per creare file), grep]. Molti di questi tool call possono essere deterministici (il modello genera slo il contenuto non tutto il comando cosi evitiamo errori di sintassi)

Dopo avere enerato i template, essi non vengono più composti ma torniamo all'agente finale i template che ha generato. Sarà poi lui a capire, in base all'encoding sbagliato sviluppato preceedentemente (sempre se ha provato inizialmente a farlo) se utilizzarli tutti quelli generati o se usarne solo una parte per poi invece ottimizzare il codice inserendo delle regole/costraint specifici all'infuori del template.

Niente adapters o altro, il codice dei template deve stare tutto nel template. Gli adattamenti li deve svolgere l'agente se ce ne fosse la necessità.

Jev-like ovvero la decisione si chiede con un output strutturato (classe json-schema) che contiene solo un bool (es. {"continue_fixing": true}). La stessa domanda viene ripetuta N volte e la probabilità è la frazione di risposte true. N lo possiamo fissare nella cli (guarda successivamente), come variabile globale. Valore default: 3 voti

Importante: tutti gli output degli artifatti deve essere salvato su file!


predisponiamo anche un file json di configurazione dell'endpoi delle gpu da usare, ecco un esempio:
{
    strategy: multi-problem | subtasks (multi -problem risolve piu problemi contemporaneamente rispetto al numero di worker definiti; subtasks si attiva solo se si decompone il problema e si vuole parallelizzare la generazione dei template di ogni subtasks)
    workers: [
        {"url": laia-1, token:"..."}
        {"url": laia-3:0}
        {"url": laia-3:1}
        {"url": laia-3:2}
    ]
}

## UI

Prendiamo la UI corrente e sistemiamola in questo modo:
- Abbiamo la stessa visualizzazione di ora del grafo, solo che facciamo in modo che mettiamo un terminale cli sotto cosi possiamo dare dei comandi speicifici per gestire l'intera pipeline [
    "solve": esegue tutto l'agente fino ad un encoding finale (solo 1 turno completo quindi un giro della pipeline intera fino al codice finale (anche sbagliato))
    "decompose": ci fornisce solo la decoposizione del problema nel problem.md
    "code": dalla decomposizione (se esiste) o dal problem.md prova a generare l'encoding finale
    "run": esegue le istanze su un determinato encoding specificato con --encoding-n=1..n. Default ultimo encoding 
    "add-test" (futuro): aggiungere dei test supplementari per un encoding o un subtask
] 




## 

 --- prompt dato a claude:

 crea una repo di tigerASP e metti tutto questo dentro un branch chiamato "ap1", poi ragioniamo e sviluppiamo quello che il mio relatore mi ha etto durante la riunione di oggi (branch main partend da ap1):

Dobbiamo cambiar come funziona l'intera pipeline. Non abbiamo piu moduli diversi con compiti diversi, abbiamo piuttosto tutto sotto un agente che prende decisioni stile "claude-code". Siccome viene eseguito in locale con una specie di chat, questo è quello che propongo (scritto in un file pipeline_v2.md in docs).

Segui ettagliatamente e senza implementare cose extra, le considerazioni extra piuttosto me le darai a fine implementazione o solo se hai qualcosa che non ti quadra 


