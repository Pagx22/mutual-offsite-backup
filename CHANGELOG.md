# Changelog

## 0.1.0-alpha.1 — 2026-12-22

Prima alpha pubblicabile del deployment Backrest/Restic per due endpoint indipendenti.

- Setup CLI con selezione numerata dei dischi, refresh e destinazioni opzionali.
- Backup locale indipendente, disabilitabile; funzionamento solo remoto.
- Directory dedicate sui dischi selezionati: niente formattazione, cancellazione
  dei dati esistenti o adozione automatica di directory non vuote.
- SFTP privato con chiave dedicata, verifica host key e jail OpenSSH opzionale.
- Guardia mount/UUID, sorgenti read-only, configurazione GUI autenticata.
- Export PostgreSQL/SQLite e procedura di disaster recovery.
- Bootstrap CLI versionato e documentazione dell'associazione reciproca.

**Limite alpha:** collaudo hardware Raspberry, backup Restic/SFTP reale e restore
applicativo ancora da completare. I risultati offline sono in `docs/TESTS.md`.
