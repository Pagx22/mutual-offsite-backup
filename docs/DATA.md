# Dati da salvare e consistenza applicativa

> Guida della modalità reciproca originaria. Per un server che riceve più sorgenti, usare [HUB.md](HUB.md).

## Inventario reale

La selezione finale dei dati dipende dall'inventario sul nodo scelto. Non usare
percorsi di esempi o inventari passati come se fossero verificati. Il comando
`inventory` mostra mapping di tutti i container attivi senza esportare gli env.
Controllare anche container arrestati, volumi non collegati, file Compose ed
eventuali applicazioni native. Il controllo DB dell'installer include i container
arrestati noti a Docker.

| Includere dopo verifica | Escludere o trattare separatamente |
| --- | --- |
| File Compose, override, configurazioni e `.env` | Immagini Docker scaricabili, layer e build cache |
| Volumi realmente persistenti | Socket, PID, log non necessari e directory temporanee |
| Documenti, originali foto/video, musica | Cache ML, download rigenerabili, transcodifiche facoltative |
| `/etc` e configurazioni di rete/servizi pertinenti | `/proc`, `/sys`, `/dev`, `/run`, filesystem intero alla cieca |
| Export consistenti dei DB | Directory dati di database attivi copiate come normali file |
| Manifest privato dei mount e delle versioni applicative | Qualsiasi repository Restic locale o ricevuto |

I `.env` applicativi sono dati sensibili ma necessari al ripristino: includerli
nel backup cifrato senza inserirli in Git. Lo stato di questo deployment è
separato per evitare ricorsione/cache: conservare offline le sue credenziali,
eventualmente una copia cifrata del manifest e della configurazione a stack fermo.
I dati si recuperano anche senza questa copia.

## PostgreSQL e SQLite

Preparare un manifest **privato** prendendo come struttura
`config/databases.example.json`; rimuovere i job non presenti e usare nomi,
container, database e percorsi confermati dall'inventario. Si può passarlo al
wizard con `--databases`. Nessuna password nel manifest: PostgreSQL usa il socket
locale del container con la politica di autenticazione già configurata. Se tale
politica richiede una password, il dump fallisce: serve una configurazione
autorizzata di autenticazione locale; non vengono estratte password dagli env.

- PostgreSQL: `pg_dump -Fc` eseguito dal container stesso, quindi con il client
  della versione installata; verifica del catalogo mediante `pg_restore --list`.
  Un job per database. Ruoli globali/tablespace e autenticazione vanno ricostruiti
  dalla configurazione o esportati separatamente con gli strumenti PostgreSQL.
- SQLite: API ufficiale Online Backup attraverso `sqlite3.Connection.backup`,
  seguita da `PRAGMA integrity_check`. Include le modifiche commesse nel WAL;
  la sorgente non viene modificata, arrestata o copiata byte per byte.

I dump sono prodotti sul proprietario da un timer systemd orario, senza montare
`docker.sock` nel container Backrest. Scrittura su temporaneo, sostituzione atomica
del singolo file finito; un errore marca il set come fallito e conserva l'ultimo
export valido. Backrest vede solo i dump in sola lettura e rifiuta backup con
dump falliti, assenti o più vecchi di due ore. Il limite si può modificare nello
script dopo aver valutato il carico; non esiste una GUI aggiuntiva per i dump.

La frequenza del dump è indipendente dallo schedule dei piani: anticipa entrambi
e può introdurre fino a circa un'ora di anzianità del DB rispetto ai file.
Non garantisce un punto atomico comune tra DB e filesystem. Se l'applicazione
richiede questa proprietà, è necessaria una finestra di quiete o snapshot coerenti
dell'applicazione: non viene simulata bloccando le copie in modo artigianale.

Il wizard esclude i mount PostgreSQL dichiarati e i file SQLite + WAL/SHM.
Rifiuta sorgenti che comprendano dati di container DB noti senza export dichiarato.
Individua anche SQLite dai nomi `.db`, `.sqlite`, `.sqlite3` e dall'intestazione,
ma non può riconoscere ogni database embedded, cifrato o con nome arbitrario.
L'inventario applicativo rimane necessario. MySQL, MariaDB e MongoDB richiedono
ricette ufficiali revisionate: questa versione li rifiuta se inclusi come dati raw.
Per cache Redis/Valkey ricostruibili scegliere sorgenti che le escludano; non
presumere che qualsiasi Redis sia una cache senza dati importanti.

Per cambiare sorgenti/DB dopo il collaudo su fixture fermare lo stack, rivedere
il manifest e i bind mount; questa prima versione non offre un wizard di migrazione
automatica delle sorgenti. Non rimpiazzare silenziosamente la directory di prova
con dati reali: cambierebbero percorso e piano da verificare. Una nuova installazione
di produzione può usare stato e repository nuovi, mantenendo separato il test.

## Immich

Salvare insieme database e file richiesti dalla versione installata: originali
upload, library e profile; inventariare anche external libraries. Non presumere
che il solo volume media contenga gli originali esterni. Thumbnail e video
transcodificati sono rigenerabili ma ripristinarli può risparmiare molte ore sul Pi.

Immich offre backup DB ufficiali in `UPLOAD_LOCATION/backups`. Se vengono usati
come unica fonte DB, verificare periodicità, ultima esecuzione e restore secondo
la versione effettiva; il controllo di freshness incluso qui riguarda i **nostri**
export dichiarati, non certifica automaticamente i backup incorporati Immich.

Il manifest può dichiarare un export PostgreSQL dedicato oltre a conservare i
backup automatici Immich. Annotare versione di Immich, immagine PostgreSQL e
estensioni richieste: il recupero di un dump può dipenderne. `pg_restore --list`
verifica che l'archivio sia leggibile ma **non equivale** a un ripristino del DB
con verifica funzionale dell'applicazione.

Eseguire quel restore in un ambiente isolato, con dati di prova, prima della
produzione. Non arrestare, mettere in pausa o cambiare i container esistenti
durante la preparazione di questo progetto.

Questo è un backup di dati e configurazioni, **non un'immagine avviabile del disco**:
OS, bootloader e Docker si reinstallano prima di ripristinare i servizi.
