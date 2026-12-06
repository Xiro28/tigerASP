# Embedder di search_templates

*30 novembre 2026, libreria di 30 template. Script: `scripts/embedder_test.py`, dati: `studies/embedder_report.json`.*

Quanto bene l'embedder del tool `search_templates` trova il template giusto della libreria, a partire dalle parole chiave che scrive il decomposer.

## In breve

- `qwen3-embedding:8b` è il migliore su tutto: trova sempre il template giusto entro gli 8 risultati che il tool restituisce, e lo mette primo nel 67% delle query sintetiche (contro il 45% di nomic-embed-text-v2-moe, quello in uso).
- Sulle query vere del decomposer tutti gli embedder, anche BM25 senza modello, hanno R@8 = 1.00: il decomposer scrive quasi sempre il nome stesso del template.
- Il 70% delle ricerche vere (140 su 200 etichettate) cerca cose che la libreria non ha. Il limite principale è la copertura della libreria, non l'embedder.
- Nello stesso bench problemi diversi usano embedder diversi: laia-1 ha solo nomic-embed-text v1.5, i server di laia-3 usano la v2-moe.

## Come è misurato

**Query sintetiche.** 60, cioè 2 per ognuno dei 30 template. Sono scritte come le scrive il decomposer, ma con parole diverse dal nome del template. Per esempio "n by n board, each value once per row and column" per Latin Square.

**Query vere.** Le 230 diverse che il decomposer ha mandato al tool nei bench. Sono etichettate con regole a mano (in `scripts/embedder_test.py`): 60 hanno un template adatto, 140 nessuno, 30 sono incerte e sono escluse.

**Metriche.**

- R@k: quante volte il template giusto è tra i primi k risultati. Il tool ne restituisce 8, quindi R@8 è ciò che conta in pratica.
- MRR: la media di 1/posizione del template giusto; 1 vuol dire sempre primo.
- AUC: quanto il punteggio migliore distingue le query che hanno un template adatto da quelle che non ne hanno (0.5 a caso, 1 perfetto).

**Embedder.** I modelli di Ollama con i prefissi che usa il codice (`search_query:` e `search_document:` per nomic), qwen3-embedding con la sua istruzione, e BM25 come riferimento solo lessicale.

## Risultati

| embedder | sintetiche R@1 | R@3 | R@8 | MRR | vere R@1 | R@3 | R@8 | MRR | AUC |
|---|---|---|---|---|---|---|---|---|---|
| nomic-embed-text-v2-moe (laia-3, in uso) | 0.45 | 0.75 | 0.93 | 0.63 | 0.87 | 0.95 | 1.00 | 0.91 | 0.90 |
| nomic-embed-text v1.5 (laia-1) | 0.40 | 0.73 | 0.92 | 0.59 | 0.82 | 0.97 | 1.00 | 0.90 | 0.82 |
| **qwen3-embedding 8b** | **0.67** | **0.92** | **1.00** | **0.79** | **0.92** | **1.00** | **1.00** | **0.96** | **0.95** |
| BM25 (nessun modello) | 0.33 | 0.53 | 0.80 | 0.50 | 0.70 | 0.90 | 0.98 | 0.81 | 0.90 |

### Query sintetiche fuori dai primi 8

| query | template giusto | posizione (v2-moe) | primo risultato (v2-moe) | qwen3 |
|---|---|---|---|---|
| graph, all pairs joined by a path, ancestor | transitive closure | 16 | all simple directed paths | entro 8 |
| n by n board, each value once per row and column | Latin Square | 19 | generate grid | entro 8 |
| every row and every column is a permutation | Latin Square | 29 | generate grid | entro 8 |
| collections of elements, containment relation | subsets | 10 | relation composition | entro 8 |

nomic v1.5 ne perde 5 (reflexive, symmetric e transitive closure, relation composition, Latin Square), BM25 ne perde 12.

### Errori al primo posto

v2-moe sbaglia il primo risultato in 33 query sintetiche su 60, qwen3 in 20. Sono quasi tutti template "fratelli":

- supersets al posto di subsets, strict subsets al posto di strict supersets;
- una variante dei simple paths al posto di un'altra;
- strongly connected components al posto di condensation graph.

Con 8 risultati il fratello giusto è comunque nella lista e sceglie l'LLM, quindi pesano poco.

### Ricerche senza template adatto

Le 140 ricerche vere senza template cercano soprattutto:

- planning e stati (mosse, azioni, stack, travasi);
- somme e ottimizzazione;
- geometria della griglia (linee, segmenti, rettangoli);
- centro e centroide di un albero, ponti e punti di articolazione.

Il punteggio migliore mediano è:

| embedder | con template adatto | senza |
|---|---|---|
| nomic-embed-text-v2-moe | 0.53 | 0.32 |
| qwen3-embedding 8b | 0.64 | 0.47 |

Con una soglia il tool potrebbe dire "nessun template adatto" invece di restituire 8 risultati inutili. qwen3-embedding separa meglio i due casi (AUC 0.95).

## Cosa fare

1. **Un solo embedder per tutto il bench.** Oggi ogni worker usa il server su cui gira: laia-1 ha solo `nomic-embed-text:latest` (v1.5), i server di laia-3 prendono il primo `nomic-embed-text*` in ordine alfabetico (v2-moe).
2. **qwen3-embedding:8b**, con la sua istruzione al posto dei prefissi di nomic. **Fatto nella v48:** il 30 novembre l'ho installato anche su laia-1 gpu-0, e `core/template_search.py` lo usa di default su ogni server (`EMBED_MODEL`), con un contesto di 2048 token che occupa 5,4 GB invece di 11,3. Il costo è trascurabile: 30 documenti, una volta per processo.
3. **Coprire la libreria** con i template che il decomposer cerca più spesso: planning con stati e azioni, somme, centro di un albero.

## Limiti

- Le query sintetiche le ho scritte io, non il decomposer. Misurano la robustezza alle parafrasi, non l'uso reale.
- Le etichette delle query vere vengono da regole sul testo: qualche query è etichettata male (per esempio "sequence, distinct, path, longest" risulta senza template).
- La libreria è piccola (30 template): con più template i fratelli e le parafrasi pesano di più.
