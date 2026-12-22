# Disaster recovery senza il server originale

> Guida della modalità reciproca originaria. Per un server che riceve più sorgenti, usare [HUB.md](HUB.md).

## Kit offline del proprietario

Conservare in almeno due luoghi sicuri, di cui uno offline e fuori casa:

- Account Tailscale, secondo fattore e codici di recupero dell'account.
- FQDN/IPv4 del peer **come visto dalla propria Tailnet**, porta, utente e percorso
  SFTP del proprio repository. Annotare anche come contattare il proprietario ospitante.
- Chiave privata SSH **del proprio client backup**, sua chiave pubblica e
  `known_hosts` verificato. Non è la chiave SSH amministrativa del server.
- Password Restic **offsite** e, se presente, password **locale**: file separati.
- Mappa `/sources/s000`, `/sources/s001`, … → percorsi originali, ricavata da
  `endpoint.json`; manifest delle applicazioni e delle versioni richieste.
- Versione Restic/Backrest e copie di Compose, configurazioni applicative ed env.

Questi file si trovano nella directory di stato scelta: `secrets/offsite.password`,
`secrets/local.password`, `ssh/id_ed25519`, `ssh/id_ed25519.pub`, `ssh/known_hosts`,
`endpoint.json`. Non inserirli in Git, chat condivise o sul server che ospita i
propri cifrati. Un password manager affidabile e un supporto cifrato offline sono
opzioni possibili. Provare di saper aprire il kit senza il vecchio server.

La configurazione e l'indice operativo Backrest sono utili ma **non necessari**
per aprire un repository con Restic. Il server remoto conserva i file del
repository, non una password Restic da cui dipendere.

## Recupero su una macchina nuova

1. Installare un OS affidabile, Tailscale, client OpenSSH e Restic upstream.
   Restic `0.20.0` è la versione iniziale di riferimento.
2. Entrare nel proprio account Tailscale con la nuova macchina **user-owned**.
   Verificare che il nodo condiviso dal peer sia visibile e che lo sharing sia
   ancora valido. Se necessario, il peer rinnova l'invito senza ricevere la password.
3. Recuperare il kit offline e impostare permessi `0700` per la directory,
   `0600` per chiave privata, password e configurazione SSH.
4. Preparare una configurazione SSH separata per il recupero, senza sovrascrivere
   quella ordinaria della nuova macchina. Aggiornare solo i percorsi locali:

```sshconfig
Host backup-peer
    HostName REPLACE_WITH_PEERS_TAILSCALE_HOST
    Port 2022
    User REPLACE_WITH_SFTP_USERNAME
    IdentityFile /ABSOLUTE/RECOVERY/id_ed25519
    IdentitiesOnly yes
    BatchMode yes
    StrictHostKeyChecking yes
    UserKnownHostsFile /ABSOLUTE/RECOVERY/known_hosts
    ConnectTimeout 15
```

5. Controllare fingerprint e destinazione. Non sostituire `known_hosts` con un
   risultato `ssh-keyscan` accettato alla cieca. Se il peer ha ricostruito il
   server, verificare la nuova fingerprint separatamente con lui.
6. Aprire il repository e leggere gli snapshot:

```bash
./scripts/recovery.sh \
  --repo sftp:backup-peer:/repo/repository \
  --password-file /ABSOLUTE/RECOVERY/offsite.password \
  --ssh-config /ABSOLUTE/RECOVERY/ssh_config snapshots
```

Usare il percorso reale annotato nel kit se differisce. Lo script è un wrapper
standalone per Restic e non legge né richiede lo stato dell'installazione originale.
Per un repository locale usare `--repo /MOUNT/REPOSITORY` e la password locale;
omettere `--ssh-config`. Un disco locale perso non impedisce il recupero offsite.

7. Eseguire un check strutturale e ripristinare **in una directory vuota**, senza
   sovrascrivere dati o configurazioni della nuova macchina:

```bash
./scripts/recovery.sh \
  --repo sftp:backup-peer:/repo/repository \
  --password-file /ABSOLUTE/RECOVERY/offsite.password \
  --ssh-config /ABSOLUTE/RECOVERY/ssh_config check

./scripts/recovery.sh \
  --repo sftp:backup-peer:/repo/repository \
  --password-file /ABSOLUTE/RECOVERY/offsite.password \
  --ssh-config /ABSOLUTE/RECOVERY/ssh_config \
  restore SNAPSHOT_ID --target /ABSOLUTE/EMPTY_RESTORE
```

Per pochi file usare `--include` del comando `restore`, oppure `dump SNAPSHOT_ID
/sources/s000/PERCORSO` per estrarre un singolo file. Il ripristino mantiene i
percorsi interni del backup, non li rimappa automaticamente sugli originali.

8. Verificare hash dei file campione e degli export DB. Ricreare le applicazioni
   con versioni/estensioni compatibili, importare i dump attraverso gli strumenti
   ufficiali e verificare il servizio in isolamento. Solo dopo decidere il cutover.
9. Installare eventualmente Backrest sulla nuova macchina e importare il repository
   esistente. **Non fare init, forget o prune durante il primo recupero.**

Se si sospetta che la macchina originale sia compromessa, il proprietario del
server ospitante deve revocare la chiave del client e proteggere eventuali snapshot
prima di concedere nuove scritture. La procedura non tenta di recuperare una
password Restic dimenticata o di aggirare la cifratura.

## Prova mensile

Il canary automatico confronta i byte di un piccolo file ripristinato dopo il
check mensile. Aggiungere una prova periodica più rappresentativa su una macchina
senza Backrest: una foto/video, un documento e almeno un export DB, usando solo il
kit offline. Registrare durata, snapshot, checksum, versione del software e risultato
della prova applicativa. Non serve alterare l'installazione di produzione.
