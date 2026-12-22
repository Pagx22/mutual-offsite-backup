# Riferimenti upstream

Documentazione consultata il **22 dicembre 2026**. I link al codice sono fissati
alla release usata; alcune pagine di documentazione seguono invece la versione
corrente e vanno ricontrollate prima degli aggiornamenti.

- [Backrest v1.15.1 e note della release](https://github.com/garethgeorge/backrest/releases/tag/v1.15.1)
- [Schema di configurazione v1.15.1](https://github.com/garethgeorge/backrest/blob/v1.15.1/proto/v1/config.proto)
- [Migrazioni: versione config 7](https://github.com/garethgeorge/backrest/blob/v1.15.1/internal/config/migrations/migrations.go)
- [Password GUI bcrypt e formato base64](https://github.com/garethgeorge/backrest/blob/v1.15.1/internal/auth/auth.go)
- [Dockerfile upstream con Restic e OpenSSH inclusi](https://github.com/garethgeorge/backrest/blob/v1.15.1/Dockerfile.alpine)
- [Architetture e tag delle immagini](https://github.com/garethgeorge/backrest/blob/v1.15.1/.goreleaser.yaml)
- [Hook Backrest](https://github.com/garethgeorge/backrest/blob/v1.15.1/docs/src/docs/hooks.md)
- [Restic: repository, copy e chunker](https://restic.readthedocs.io/en/stable/045_working_with_repos.html)
- [Tailscale: Node Sharing, quarantena e mutual sharing](https://tailscale.com/docs/features/sharing)
- [Tailscale: controllo accessi](https://tailscale.com/docs/features/access-control)
- [OpenSSH sshd_config](https://man.openbsd.org/sshd_config)
- [SQLite Online Backup API](https://www.sqlite.org/backup.html)
- [PostgreSQL pg_dump](https://www.postgresql.org/docs/current/app-pgdump.html)
- [Immich: backup e ripristino](https://docs.immich.app/administration/backup-and-restore/)

I test hardware e i pull effettivi sono distinti dai manifest dichiarati in docs/TESTS.md. L'assenza di un tipo di piano `copy` è verificata nello schema
di questa versione: eventuali funzioni di versioni future richiedono nuova analisi.

Riferimenti aggiuntivi per la modalità hub, verificati sulla release fissata:

- [Multihost 1.15.1](https://github.com/garethgeorge/backrest/blob/v1.15.1/docs/src/docs/multihost.md)
- [Schema RPC 1.15.1](https://github.com/garethgeorge/backrest/blob/v1.15.1/proto/v1/service.proto)
- [Compatibilità SFTP e BatchMode upstream](https://github.com/garethgeorge/backrest/blob/v1.15.1/internal/orchestrator/repo/repo.go)
- [Asset nativi e digest della release](https://github.com/garethgeorge/backrest/releases/tag/v1.15.1)
