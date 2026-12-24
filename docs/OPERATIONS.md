# Production operations

Use this guide for an installed environment (staging or prod). Local work is in
[Development setup](DEV_SETUP.md). The deployment, AWS setup, testing and infrastructure
guides named below are not in the repository yet; ask the maintainer for them.

Commands run on the server as the deployment user, from `/opt/bmh-forms-app`. The scripts are in
the release folders: `current/scripts/` is the active release. Messages that say `scripts/...`
mean that folder.

## Deploying a release

CI builds, scans and tests an application image and an Nginx image for each merge to main and, once every CI job passed, authorizes them as a GitHub Release.
Normal delivery uses the **CD** workflow (`cd.yml`: it deploys the release of a successful CI run to staging, and a person deploys a chosen release to staging or prod)
and Ansible: the same image digests go to both environments. Servers are created by **Infra - Terraform** and configured by the CD deploy.
These operational commands apply to both environments.

### Deploying by hand on the server

Only when CD cannot be used. Use the two images and the release folder of the same commit: the
folder holds the Compose file and the scripts that go with those images.

```bash
cd /opt/bmh-forms-app
commit=$(cat .deploy/previous-release)      # the release before the active one; or another folder in releases/
docker images --digests --filter "label=org.opencontainers.image.revision=$commit"
export BMH_NGINX_IMAGE=ghcr.io/OWNER/bmh-forms-app-nginx@sha256:NGINX_DIGEST
bash "releases/$commit/scripts/deploy.sh" ghcr.io/OWNER/bmh-forms-app@sha256:APP_DIGEST
```

Images that are not on the server need read access to their GHCR packages. Unlike CD, a deploy by
hand may stop the application when MySQL or Redis changes.

There is one deploy path. The script checks the schema itself; the optional
`--maintenance` is only for a risky migration ([below](#database-migrations-and-rollback)).
Images are built by CI. If CI is unavailable, recover using an already tested,
cached release; do not build a replacement image on the server.

`deploy.sh`:

1. Loads host secrets, validates the Compose file and pulls the image if needed.
   The image must carry a release ID (`BMH_VERSION` build argument).
2. Checks the image against the live schema (`app.database --check`) before
   anything is touched. Up to date: no migration. Safe pending migrations: back up,
   stop the scheduler and migrate while the old release keeps serving. A risky
   migration, or a schema the image cannot run on, stops the deploy.
3. Starts a second web container from the new image next to the old one, waits
   for its health check and confirms it reports the new release.
4. Selects only the healthy candidate in the upstream file and reloads Nginx.
   It waits for old proxy workers to drain before stopping the old application.
   Graceful application shutdown retains a 150-second deadline.
5. Starts the scheduler from the new image and applies the other images
   (Nginx, phpMyAdmin, Certbot) that changed, then checks public HTTPS
   `/login` for the release.

If Nginx is not serving when a rolling deploy or a rollback starts, the deploy first starts the Nginx of the release being deployed and waits until it is
healthy. A rollback runs the restored release's own `deploy.sh`, so only a release that contains this change can be put back this way.

When a release also changes the Nginx image, the deploy recreates Nginx and
waits for its health check (a TCP check of port 443). A container without any
health check counts as ready once it stays running for a moment.

Nginx, MySQL, Redis and Certbot keep running throughout (unless their definition changed, see below). Each web container
has its public static files extracted before routing changes. Nginx serves
`/static/releases/<release>/` from a read-only host mount containing the current
and previous asset releases. Cold assets remain available after an app stops or
the proxy restarts; availability does not depend on a warm cache.

A failed health or release check removes the new container (its log goes to
`.deploy/last-failed-deploy.log`) and restarts the previous scheduler; the old
web container never stopped. A failed public `/login` check happens after the
swap: the new release is live, so inspect it or roll back. In CD a failed
live-site test, or a failed deploy after the new release took traffic (`deploy.sh`
leaves `.deploy/new-release-live` then), redeploys the previous images automatically
(recorded from the running containers before the deploy) and the run stays red.
A deploy that stopped before the switch left the old release serving, so CD changes nothing.

**Known limits of the marker (by design, not changed).** In a deploy with the maintenance page, when Nginx is not
running at the switch, `deploy.sh` writes `.deploy/new-release-live` before Nginx starts and before the public check.
If that check then fails, the new release stays running and `current` points at it even though it never served a
request; in CD the marker is what makes the automatic rollback redeploy the previous images, so nothing is lost there.
Outside CD (`scripts/deploy.sh` run by hand), or when that rollback itself fails, the unproven release stays: follow
the rollback command the failure prints. A `--maintenance` run by a person removes the marker when it closes the site
again, so the site stays on the maintenance page instead of being rolled back. A Docker or Compose
command that cannot report Nginx's state at the switch fails the deploy (the site is closed again) instead of being
read as "Nginx stopped".

**Release folders.** A deploy puts the selected commit on the server as `releases/<commit>` (a
`git archive` of exactly that commit: the Compose file, `versions.env`, `scripts/` and `deploy/`, which
holds the systemd units and the Chromium seccomp profile), built in a `.prepare-*` folder and renamed into
place only when complete, then made read-only; an existing release folder is never changed. The shared state
(`.env`, `.deploy`, `nginx/tls`, `nginx/certbot`) stays in `/opt/bmh-forms-app`, and every release runs the one
Compose project `bmh-forms-app`, so containers and volumes are the same whichever release folder started
them. `current` points at the active release and is switched (atomically) by `deploy.sh` only after the new
release answered over HTTPS; the previous one is recorded in `.deploy/previous-release`. The newest four release
folders, the active one and the previous one are kept; older ones and old `.prepare-*` folders are removed at the end
of a deploy. A rollback redeploys the previous images with the release folder that ran them (recorded before the deploy).
To run Compose by hand use `/opt/bmh-forms-app/current/scripts/compose.sh ps` (it sets the project directory, the files and
`BMH_RELEASE_DIR`; a bare `docker compose` does not). The registry login of a deploy lives in a folder made for that run under `/run/bmh-docker`
(never `~/.docker`) and is removed when the run ends.

**One host lock.** `/run/lock/bmh-forms-app.lock` (made by systemd-tmpfiles, root-owned, group docker, opened
read-only with `flock`, released by the kernel even if the script is killed) is taken by a deploy and its rollback
(including the pre-migration backup, the migration and the retention of old releases), the daily backup (it waits up to
30 minutes), a restore, a certificate publication and the weekly update, so none of them runs while another changes
the same state. Never delete or replace it; if a command says it is held, find the holder (`sudo fuser /run/lock/bmh-forms-app.lock`).

MySQL and Redis are pinned in `versions.env` (exact version and `@sha256` digest).
When the Compose definition of MySQL or Redis changed (image, command flags, healthcheck,
environment, volumes), the deploy recreates it. It compares the container's
`com.docker.compose.config-hash` label with `docker compose config --hash` and logs
whether "the image changed" or "the configuration changed (same image)". It backs up
MySQL first, stops web and the scheduler (Nginx shows the maintenance page), recreates
the service with `up --wait` and then starts web. If Compose cannot compute the hash,
the deploy stops before touching anything. A running unhealthy MySQL is never replaced.

If the recreated service does not become healthy:

- The previous containers are restored from the active release's Compose file and
  `versions.env`, with the previous images and configuration revision, but only when that
  reproduces the hash of the container that ran and the MySQL series (major.minor) is
  unchanged. Otherwise the deploy stops.
- When nothing can be restored, the application stays stopped behind the maintenance page.
  Inspect `current/scripts/compose.sh ps` and `current/scripts/compose.sh logs db redis`, correct the cause (the
  previous commit, or a new Parameter Store value and Configure) and deploy again.
- For a MySQL container that keeps restarting, see [MySQL did not start](#mysql-did-not-start).

A MySQL major data upgrade (for example 9.7 to the next LTS) cannot be undone by starting the old
version: plan it with a restore point. A Docker Compose upgrade that changes how hashes
are computed causes one extra restart behind the maintenance page (backup first).
Web and the scheduler are recreated on every deploy; Nginx, phpMyAdmin and Certbot
only when their definition changed. Do not recreate database volumes.

Database and Redis passwords are files, not environment values: Configure writes them to
`.deploy/secrets/` (each owned by the one container user that reads it, mode 0400) and
`docker-compose.prod.yml` mounts them (`MYSQL_*_PASSWORD_FILE`, `DB_PASSWORD_FILE`,
`REDIS_PASSWORD_FILE`, MySQL client option files, Redis's users file with only the SHA-256 of
the password). Each file name ends in a configuration revision, recorded in `.env` and as a
container label; a file is never rewritten. MySQL root exists only as `root@localhost`: it is
reached through the database container's own socket (`docker exec`), never over the network.
Backups log in as the read-only account `bmh_backup`. See
[Rotating database and Redis passwords](#rotating-database-and-redis-passwords).

When the application is unreachable (502/503/504) Nginx serves a static
maintenance page (503, `Retry-After: 120`). Rate-limit rejections are 429.
Renovate groups minor, patch and digest updates monthly (days 1-3); MySQL and Redis updates get
their own PR titled `database updates: plan a quiet hour` (label `database-update`).

### After cancelling a CD run

Cancelling the run in GitHub stops the runner, not the server: `deploy.sh` keeps running there and finishes or fails by itself, and no rollback starts.
Do not start another deploy or edit anything until it has ended:

1. Wait until this prints nothing: `pgrep -af scripts/deploy.sh`. Until then the host lock makes any other deploy stop with "Another deploy ... holds the host lock".
2. See what runs: `docker ps`, `readlink /opt/bmh-forms-app/current`, and the `X-BMH-Release` header of the login page.
3. Run CD by hand with the release you want. Run it even when that release is already running: it repeats the steps the cancelled run skipped
   (the certificate and the scheduled jobs) and changes nothing else. To go back, choose the earlier release.

Rehearsed on real containers (2026-12-17): the server finished the cancelled deploy by itself, a deploy started too early was refused and changed no
release, container or image (its own rollback is refused too), and later deploys of both releases worked. Each cancelled run leaves one registry login
folder, which a deploy removes once it is a day old. Not rehearsed: a job that stops before traffic has moved, and the step
`Configure the server with Ansible`, which does not take the host lock; this is why step 1 comes before any new CD run.

## Planned maintenance (deferred deploys)

A release that would stop the application (a MySQL or Redis container change) is **deferred** unless the CD run was started by hand with **Allow planned downtime** ticked. Automatic runs never allow it.

- **Deferred:** nothing is stopped. The run stays green, its summary says "Deferred", and prod does not start after a deferred staging deploy. The issue "Planned maintenance: <environment>" is opened or updated, assigned to the repository owner, with the reason, affected services, estimated downtime, maintenance page and backup.
- **To carry it out:** Actions → CD → Run workflow, the same release (or a later one), tick **Allow planned downtime**, at a quiet time away from 06:00 UTC (backup) and Wednesday 03:30 São Paulo (weekly update).
- **The issue closes** only after a deploy of that release or a later one succeeds and passes acceptance. A failed attempt comments and keeps it open; an older release never closes it.
- **Never deferred:** bringing back a stopped application with no MySQL/Redis change, the automatic rollback, and `scripts/deploy.sh` run by hand on the server.
- **Prod:** the first prod issue appears on the first manual prod run. Earlier notice comes from the PR's Deployment impact section and the staging issue. Running prod CD with the box unticked is a safe preview: it defers and opens the prod issue.

## Docker runtime changes (engine or containerd)

A change of the pinned `docker-ce` or `containerd.io` (in `infra/ansible/configure.yml`) on a server that runs a release needs planned downtime: live-restore does not cover a daemon change across releases, so Configure stops the whole stack first, Nginx included (no maintenance page). Buildx and Compose changes do not count.

- **Without "Allow planned downtime":** Configure writes the requirement and ends before changing anything; CD reports it in the "Planned maintenance: <environment>" issue.
- **Before ticking the box:** start a manual backup (`sudo systemctl start bmh-backup@<user>.service`) and confirm it in S3. Choose a window outside 06:00 UTC (backup), 03:17 and 15:17 UTC (certificate) and Wednesday 03:30 São Paulo (weekly update): the host lock is held while the stack stops, not during the package install.
- **With the box ticked:** Configure checks `dpkg --audit`, 2 GiB free on `/` and downloads the packages while the site serves; then, under the host lock, `compose stop` and a check that MySQL shut down cleanly in this run (exit 0, not OOM-killed, "Shutdown complete" since its last start); then the pinned install. The Deploy step of the same run starts the stack again.

### Recovery, by validation status

| Situation | Procedure | Status |
|---|---|---|
| Stack stopped, Docker healthy (any failure after the stop, before or during Deploy) | Run CD again by hand with the same release and the box ticked | **Rehearsed in CI** (full-stop step of the deployment rehearsal) |
| Configure failed after the stop (MySQL check, apt error, cancelled run) | Read the failed step. MySQL check failed: start `db` alone (`current/scripts/compose.sh up -d db`), read its log for crash recovery, then run CD again. Otherwise run CD again with the box ticked | Same path as above; **not separately tested** |
| `apt` or `dpkg` was interrupted | `sudo dpkg --configure -a`, then run CD again with the box ticked | **Standard Debian procedure, not tested by us** |
| Planned downgrade | Revert the version PR (not the stop mechanism); run CD with the box ticked: the stack stops, `apt` installs the older pins (allow_downgrade), Deploy restarts | **Not tested on real packages.** Docker does not document downgrades; an older daemon reading newer state is not guaranteed |
| Docker or containerd will not start after a downgrade | Stop docker and containerd; move `/var/lib/docker` and `/var/lib/containerd` aside (never delete); start the daemons on empty state; recreate the project volumes and copy their `_data` back, or restore the S3 backup with the restore procedure | **UNTESTED LAST RESORT, not a validated procedure.** Before any CD run afterwards, confirm by hand that `bmh_db` has its tables and `alembic_version`: MySQL on an empty volume starts an empty database and nothing prevents it |

Never run `apt purge`, `apt remove` or `docker system prune` during these procedures.

## Database migrations and rollback

Migrations follow expand/contract: each release must work with the schema of the
release before it. `deploy.sh` runs `python -m app.database --check`
(add `--rollback` for an older image) and acts on the exit code:

| Exit | Meaning | Deploy |
| --- | --- | --- |
| 0 | Database up to date | No migration |
| 10 | Safe migrations pending | Back up, migrate while the old release serves, rolling swap |
| 11 | Risky migration without `BMH_SAFE_REASON` | Refused unless `--maintenance` |
| 12 | Rollback incompatible: the image needs tables or columns the database lacks | Refused |
| 13 | Database revision unknown to this image (an older image) | Checked with `--rollback`; no migration |
| 1 | Error | Refused |

A migration is risky when it drops, renames or alters, adds a NOT NULL column
without a default, or runs raw SQL. To ship one anyway in a normal deploy, split it
across releases (add, switch the code, then drop) and set a module-level
`BMH_SAFE_REASON` string in the migration file saying why it is safe for the
previous release. A unit test scans every real migration for this. Migrations wait
at most 10 seconds for a table lock.

For a risky migration that cannot be split, plan downtime:

```bash
bash current/scripts/deploy.sh IMAGE --maintenance
```

This stops the web container, backs up, migrates with `--allow-risky` and starts the
new release; visitors get the maintenance page meanwhile. A failed migration leaves
the scheduler stopped (and, with `--maintenance`, the web container); MySQL DDL is
not transactional, so inspect `.deploy/migrations.log` and the schema before retrying.
Nothing is downgraded or restored automatically. The backup goes to S3 and a backup
failure stops the deploy before any migration.

When the CD job Configure & Deploy fails, its step `Collect server diagnostics` prints read-only
server state (memory, disk, containers, deploy lock, backup setup files and services) into the job log.
For staging (synthetic data only) it also prints the recent deploy, migration and container logs and the backup journal; for
prod it leaves application logs and the backup journal out, because they can hold personal data. Older logs are in CloudWatch: `/bmh/<env>/app`, `/bmh/<env>/nginx` and `/bmh/<env>/backup`. The Nginx access log never holds link tokens (`/shared-result/`, `/reset-password/`, `/redefinir-senha/`, `/confirmar-email/`), query strings or the full Referer: it logs `[redacted]` and the Referer's origin. The application's own logs (the `app` group) are written by the application and can still hold email addresses.

A rollback is a normal deploy of an older release: run CD with an earlier release tag (CD never runs Terraform), or
[deploy it by hand](#deploying-by-hand-on-the-server).

The script decides whether the older image fits the current schema
(`app.database --check --rollback`); if not, it refuses. It never downgrades
the database, which is why each release must stay compatible with the one before.

Verified on staging (2026-12-09): CD with an earlier release tag rolled back to the previous release and CD with the
newest tag restored it. Each time the web and nginx images, the release folder and the previous-release marker matched the
selected release, the database and its data were untouched, and the browser checks passed.

Do not roll back to a release from before phpMyAdmin became private (December 2026): it needs MySQL root access over the
network, which newer releases remove, and would publish phpMyAdmin again. Fix forward instead.

Never redeploy a revision from before the MySQL 9.7 change on a server that already runs 9.7: the playbooks and `versions.env` come from the revision being deployed, so it would bring back MySQL 8.0 on 9.7 data. MySQL cannot downgrade, so `deploy.sh` stops with the application down. Roll back to a revision at or after the 9.7 change.

The rolling swap runs two web containers at once. There is no memory check; the
staging and prod hosts each have a 2 GiB swapfile as a safety margin.
`--maintenance` runs one container.

### Counts to check before migrating legacy data

Run both checks on a **local copy** of the data only, never on legacy production. What to do with any
row they find is a separate, approved decision.

**Forms stored as expired.** This release never writes or changes the status `expired`, and only a
cancelled form can be sent again:

```sql
SELECT COUNT(*) FROM form_result WHERE submission_status = 'expired';
```

**Answers that patient deletion cannot attribute.** Deleting patients removes the answers linked by form token to their results. It never matches by
email. These stay, and nothing removes them automatically:

- answers with no form token (code from before October 2025) or no professional;
- answers whose result no longer exists, including those left by earlier patient deletions;
- results with no patient ID, and their answers.

```sql
SELECT COUNT(*) FROM user_response WHERE form_token IS NULL OR professional_id IS NULL;
SELECT COUNT(*) FROM user_response u LEFT JOIN form_result f ON f.form_token = u.form_token
  WHERE u.form_token IS NOT NULL AND f.id IS NULL;
SELECT COUNT(*) FROM form_result WHERE patient_id IS NULL AND user_identifier NOT IN
  (SELECT email FROM user WHERE email IS NOT NULL);
```

The last count is results with no patient ID that are not self-evaluations.

## Emergency runbook

| Situation | Action |
| --- | --- |
| CI is down or GHCR unreachable | [Deploy by hand](#deploying-by-hand-on-the-server) a tested release whose images are still on the server |
| New release misbehaves | Run CD with an earlier release tag, or deploy the previous release by hand |
| "holds the host lock" | Something else is running: `sudo fuser -v /run/lock/bmh-forms-app.lock` names it. Wait for it. The lock ends with its process; never delete the file |
| "A database restore did not finish", or the site stays on the maintenance page after a restore | See the restore window under [Backups](#daily-s3-backup) |
| Health check failed | Read `.deploy/last-failed-deploy.log`; the old release is still serving |
| Migration failed | Old web still serves (not for `--maintenance`); inspect `.deploy/migrations.log`, fix forward, rerun. Restore from backup only as a deliberate decision ([restore](#daily-s3-backup)) |
| No web container after a failed `--maintenance` deploy | Fix the cause and deploy again, or deploy the image the error names with its own release folder |
| Site down, containers fine | `current/scripts/compose.sh logs --tail=100 nginx`; check certificates |
| MySQL did not start | [MySQL did not start](#mysql-did-not-start) |

### Schema initialization and direct maintenance

`app/database.py`, called by `python -m app.database`, is the single schema path.
It builds a minimal Flask app without HTTP sessions/routes/scheduler jobs, applies
committed Alembic revisions and checks the revision, model tables/columns and
`flask_sessions` columns. It does not check every type/index/constraint variation.

- Empty schema: create tables through the committed chain, without users or seed data.
- Older/current versioned schema: apply pending revisions and validate, preserving records.
- `--validate-only`: inspect without schema/data writes.
- `--check [--rollback]`: report the exit code above without writes; `--allow-risky` is used only by `--maintenance`.
- Application tables without a revision: refuse automatic stamping or repair.
- Data-clearing/force flags: unsupported.

Normal deployment runs the migration automatically; do not run it by itself. To inspect an
installed server without changing anything:

```bash
cd /opt/bmh-forms-app
export BMH_APP_IMAGE=$(docker inspect -f '{{.Config.Image}}' "$(current/scripts/compose.sh ps -q web)")
# Read-only schema validation:
current/scripts/compose.sh run --rm --no-deps -T web python -m app.database --validate-only
# The Alembic revision:
current/scripts/compose.sh run --rm --no-deps -T web flask --app app.database:create_migration_app db current
```

Do not rebuild retained tags, import an old schema dump, call
`create_all()` as a migration substitute, or delete production volumes.

Create the first administrator on staging as described in
[Create the first administrator on staging](#create-the-first-administrator-on-staging);
for production use the deployment guide.
Real membership/result imports use the UI. Synthetic users/patients/results belong
only in disposable fixtures or the environment-restricted development seed.
SQLAlchemy controls transaction commit/rollback; MySQL DDL and operations spanning
multiple explicit commits are not automatically atomic.

## Backups and retention

### Daily S3 backup

`scripts/backup.sh daily|pre-migration|manual` finds the running database container,
dumps it consistently (`mysqldump --single-transaction`) through gzip, verifies the dump
(complete gzip, a `CREATE TABLE`, mysqldump's `Dump completed` line) and uploads it to S3 with
a SHA-256 checksum. It logs in to MySQL as the read-only account `bmh_backup`. A dump that fails
any check is never uploaded. Restores are always explicit operator actions
(`current/scripts/restore.sh /full/path/dump.sql.gz`, inside the explicit maintenance window below).

**Key name.** `mysql/<kind>/bmh-<env>-YYYY-MM-DD-HH-MM-<8 hex>.sql.gz`, for example
`mysql/daily/bmh-staging-2026-11-18-06-00-3fa9c2d1.sql.gz`. The time is always UTC, whatever the
server's timezone. The random part keeps names unguessable: the backup profile can upload but not
read, and an upload to an existing key replaces that object.

**What `restore.sh` accepts.** Only a `*.sql.gz` file already on the server, given as an absolute path: a downloaded
backup, or a dump made by hand (for example when moving a database between servers). It never contacts S3. It takes
the host lock, so it refuses while a deploy or the daily backup runs; it needs an empty database
and refuses a dump that is truncated or that contains `USE` or `CREATE DATABASE`.

**Bring a backup to the server.** The server cannot read the backups, so the operator downloads one on their own computer with the
restore profile (see the AWS setup guide) and copies it over SSH. The file holds patient data: keep it private and delete both copies afterwards.

```bash
umask 077
aws --profile bmh-restore-<env> --region us-east-1 s3 cp s3://BACKUP_BUCKET_NAME/mysql/<kind>/<name>.sql.gz ./restore.sql.gz
ssh SERVER 'umask 077; cat > /var/tmp/restore.sql.gz' < ./restore.sql.gz
# after the restore window is closed:
rm ./restore.sql.gz; ssh SERVER 'rm /var/tmp/restore.sql.gz'
```

**Restore window.** It replaces all data; take it only as a deliberate decision.

1. `bash current/scripts/restore.sh maintenance-on` shows the maintenance page, writes `.deploy/restore-in-progress` and stops web, the
   scheduler and phpMyAdmin. No deploy starts while that marker exists, except one with `--maintenance`.
2. Empty the database. **This deletes everything in it**, so first confirm the server (`hostname`) and that the copied backup is the right
   one. If the current data can still be read, take a last backup:

   ```bash
   set -a; . .deploy/environment; set +a
   bash current/scripts/backup.sh manual
   ```

   Then:

   ```bash
   current/scripts/compose.sh exec -T db mysql --defaults-extra-file=/run/secrets/mysql_root_cnf \
     -e 'DROP DATABASE bmh_db; CREATE DATABASE bmh_db'
   bash current/scripts/restore.sh /var/tmp/restore.sql.gz
   ```

   If the import fails, the application stays stopped and the marker stays: empty the database and restore again.
3. Start the application with the release that is active:

   ```bash
   bash current/scripts/deploy.sh "$(docker inspect -f '{{.Config.Image}}' "$(current/scripts/compose.sh ps -a -q web)")" --maintenance
   ```

   It backs up the restored data, migrates, starts the application and removes the marker. It is also the way out when the restore is
   abandoned before step 2.

phpMyAdmin stays stopped until that deploy serves. The same holds for any deploy that closes the site behind the maintenance
page (`--maintenance`, a MySQL or Redis change): phpMyAdmin stops with the application and returns with the release.

| Setting | Value |
| --- | --- |
| Folder / Compose project | `/opt/bmh-forms-app` / `bmh-forms-app` |
| Service user | `ubuntu` |
| Settings | `.deploy/environment`, written by Ansible: `BMH_ENVIRONMENT`, `BMH_BACKUP_BUCKET`, `BMH_BACKUP_REGION`, `BMH_BACKUP_SERVER`, `BMH_BACKUP_METRIC_REGION` |
| Upload credentials | profile `bmh-server-<env>` (upload only on S3) in `~/.aws/credentials`, written by Ansible |
| CloudWatch | `us-east-1`, namespace `BMH/Backups`, metric `BackupHealthy`, dimensions `Environment=<env>`, `Server=bmh-<env>` |
| Daily backup | 06:00 UTC / 03:00 São Paulo, `bmh-backup@ubuntu.timer` |
| Alarm | `<prefix>-backup-health`: no successful daily backup in 26 hours |

Only a successful `daily` run publishes `BackupHealthy=1`; pre-migration and manual backups do
not hide a broken daily schedule. The upload profile cannot read, list or delete backups, and
operator restore credentials stay off the server. S3 lifecycle expires current objects after 35
days and noncurrent versions after seven days; deletion is asynchronous, not an exact file
count. Temporary dumps are removed after completion or failure. The deploy and the daily backup
share the host lock, so they never run at once.

### CloudWatch and SNS

Terraform creates the bucket, the alarm and the SNS topic. The person who receives the alerts must confirm the
subscription email once. The AWS setup guide covers the permissions and the first setup.

### Install backup scheduling with Ansible

Every CD deploy installs and refreshes the systemd units (`infra/ansible/tasks/timers.yml`) and the AWS profile, and enables the
timers. Nothing runs at that moment: the first backup is at the next 06:00 UTC. To repair the units, run CD with the release that is
already running. A direct `deploy.sh` call changes the application only, never the systemd units.

After a first installation, start one backup by hand (below) and confirm the object in S3, the metric and the alarm email.

### Check or pause backup automation

```bash
systemctl list-timers --all 'bmh-backup*'
sudo journalctl -u bmh-backup@ubuntu.service --since today --no-pager
sudo systemctl start bmh-backup@ubuntu.service   # run a daily backup now
```

`BackupHealthy=1` is published only after a verified daily upload. A failed run retries every
15 minutes (`Restart=on-failure`), including when Docker restarts during the dump (the unit `Wants=` Docker, so a Docker restart fails the dump instead of silently stopping it). If the backup reached S3 but the metric could not be published (three tries), `backup.sh` exits 70: the unit is marked failed but is not restarted, so the stored backup is not dumped again, and the alarm fires until the metric path works; the alarm goes to ALARM only when 26 hours pass without a
success, and a new server stays in ALARM until its first 06:00 UTC backup or a manual start.
CloudWatch owns alarm and recovery delivery.

For planned maintenance, pause alarm actions in AWS if interruptions are expected, then restore
them afterwards. To pause the timer:

```bash
sudo systemctl disable --now bmh-backup@ubuntu.timer
```

This does not stop an active dump. If cancellation is needed, stop only the backup service.
Docker runs with `live-restore` (set by the Configure step), so a Docker daemon restart no longer stops the containers; it is not a guarantee across Docker major upgrades, reboots or changed daemon networking options. Automatic database restore is never part of
application rollback.

### Pre-migration backup

`deploy.sh` runs `scripts/backup.sh pre-migration` before any maintenance (schema) deploy and stops
if the backup fails. It is skipped when the database has no tables yet. A migration failure keeps
the uploaded backup. Pre-migration backups do not cover writes between deployments. There is no
local backup mode and no `backups/` folder on the server.

A deploy keeps the application and Nginx images of the running and the previous release and removes older ones. Nginx serves the
static files of both from `.deploy/assets`, mounted read-only; a page older than that may need a reload.

Do not delete `.deploy/`: it holds the passwords, the routing and the release records. Container logs keep five 10 MB files per
container. Never use `docker system prune -a` to free space.

CI restores a dump of synthetic data, which tests the method and not a particular production backup.
Restoring a real database requires a reviewed recovery decision and can discard
writes since the dump; the deploy/rollback commands never do it automatically.

## Server updates and health checks

Ansible installs two more systemd jobs next to the backup (`deploy/systemd/bmh-maintenance-*`, script `scripts/server-maintenance.sh`):

| Job | When | What it does |
|---|---|---|
| `bmh-maintenance-update@ubuntu.timer` | Wednesday 03:30 Sao Paulo | the only root unit: runs `/usr/local/sbin/bmh-server-update` (root-owned, installed by Ansible from `scripts/server-update.sh` with `/etc/bmh/maintenance.env`; it runs the release's scripts only as the deployment user). It waits for the host lock (up to 30 minutes), installs Ubuntu security updates, reboots only if `/var/run/reboot-required` exists, then runs the health check as the deployment user (also when the updates failed: a failed update never hides an unhealthy site or an expiring certificate) |
| `bmh-maintenance-check@ubuntu.service` | after every boot (runs as the deployment user, not root) | containers running and healthy, `https://<domain>/login` answers, the certificate has more than 21 days left |

Both are silent when everything is fine. A problem sends one email to the backup alert address (the SNS topic `bmh-<env>-backup-alerts`) and fails the unit, so it also shows in the journal. Certbot renews 30 days before expiry, so under 21 days left means several renewals have failed: look at `journalctl -u bmh-certificate@ubuntu` (the renewal runs twice a day).

```bash
systemctl list-timers 'bmh-maintenance*'
sudo journalctl -u 'bmh-maintenance-*' --since '7 days ago' --no-pager
sudo systemctl start bmh-maintenance-check@ubuntu.service   # run the health check now
sudo systemctl start bmh-maintenance-update@ubuntu.service  # run the updates now (reboots if one is pending)
```

Docker is not updated here: its version is pinned in `infra/ansible/configure.yml` and changes only through a pull request. Ubuntu's automatic updates never touch Docker's own repository, so once a month check the Docker release notes for security fixes and bump the four Docker versions (and the AWS CLI and CloudWatch agent pins) in a pull request; staging proves the bump before prod. A server that does not come back after the reboot is caught by the backup alarm within hours.

### Rolling back the AWS CLI or the CloudWatch agent

CD's automatic rollback restores only the application release; it never undoes Configure. The AWS CLI and the CloudWatch agent are installed
by Configure (`infra/ansible/tasks/packages.yml` and `logging.yml`), which reinstalls each one whenever the pin in `infra/ansible/configure.yml`
differs from the installed version, upgrade or downgrade alike. So going back is a pin change, never a manual install:

1. On a branch from main, put back the previous `bmh_awscli_version` and `bmh_awscli_sha256`, or `bmh_cloudwatch_version` and
   `bmh_cloudwatch_sha256` (from the commit that changed them; `git log -p infra/ansible/configure.yml`). Change nothing else.
2. Merge it. CD runs Configure, which downloads the previous file, checks its SHA-256 and installs it (`aws/install --update` for the AWS CLI,
   `dpkg` for the agent's package, which accepts an older version), then deploys the same application release again.
3. Check: `aws --version` on the server shows the previous version; `amazon-cloudwatch-agent-ctl -a status` says `running`; new lines arrive in
   `/bmh/<env>/app` and `/bmh/<env>/nginx`. For the AWS CLI, also start a manual backup and check its object in S3 (next section).

**If Configure itself fails** (a download, the checksum, the installer, or a later task that uses the new AWS CLI, such as the profile check with
`sts get-caller-identity`): CD stops at Configure, so the deploy and the rollback steps are skipped and the running release, its containers and the
database are untouched. Every later CD run stops at the same point until the pin is put back as above. Both installed versions are read again at every
run, and a half-installed one does not match its pin, so the next Configure installs the pinned version again; the AWS CLI is installed (in
`packages.yml`) before anything that uses it, so restoring its pin repairs the AWS CLI first. The agent's journal is kept for 7 days on the server, so
logs written while it is stopped are still there.

Neither touches the database, Docker or the application, so this needs no maintenance window. Until it is merged the backup timer keeps running with the
installed AWS CLI: if that is what fails, the BackupHealthy alarm fires within a day.

### Checking the AWS CLI after an update

The AWS CLI 2.44 uploads with its CRT transfer client by default. The next daily backup (06:00 UTC, `bmh-backup@<user>.timer`) is the check: it
runs the same `upload` function as every other backup kind, against the real bucket. After it, read (nothing is changed):
`journalctl -u bmh-backup@<user> --since today` ends without an error; the newest object under `mysql/daily/` has `ServerSideEncryption: AES256`
and a `ChecksumSHA256` (`aws --profile bmh-server-<env> s3api head-object --bucket <bucket> --key <key> --checksum-mode ENABLED`); and the
`BackupHealthy` metric has a new value. A failure there raises the BackupHealthy alarm within a day.

## Create the first administrator on staging

A staging server that was destroyed and applied again starts empty, so its first administrator is created by hand, once
per rebuild, after the first release has been deployed. There is deliberately no
pipeline action for it, so no password passes through GitHub. Prod is never destroyed by the
pipeline; its administrators live in its database.

Open an interactive shell on the staging server as `ubuntu` with temporary SSH
access. There is no helper script for this: the pipeline uses the `.github/actions/ssh-access` action, which
calls `aws lightsail get-instance-access-details` and opens port 22 only for the runner. By hand you
need your AWS operator credentials (the `bmh-infra-staging` role) to do the same and to close the port afterwards.

The instance name is the `instance_name` output of `infra/environments/staging`;
see the infrastructure guide. Then, on the
server:

```bash
cd /opt/bmh-forms-app
read -rs -p 'Password: ' ADMIN_PASSWORD; echo
printf '%s\n' "$ADMIN_PASSWORD" | current/scripts/create_admin.sh admin@example.com 'Admin Name' '123.456.789-00' --password-stdin
unset ADMIN_PASSWORD
```

Replace the email, name and CPF (11 digits, shown as `123.456.789-00`). `read -s`
keeps the password off the screen and out of shell history and process arguments;
only the first line of standard input is read as the password. Repeat after every
Destroy followed by Apply and a CD deploy, because that
empties the database. An existing email or CPF is rejected and the existing account
is left unchanged.

For a throwaway staging account, paste this as it is. It creates Jane Doe with a random password and prints
the password once, so note it down:

```bash
cd /opt/bmh-forms-app
ADMIN_PASSWORD="$(openssl rand -base64 12 | tr -d '/+=')Aa1#"
printf '%s\n' "$ADMIN_PASSWORD" | current/scripts/create_admin.sh jane.doe@example.com 'Jane Doe' '123.456.789-00' --password-stdin && echo "Password: $ADMIN_PASSWORD"
unset ADMIN_PASSWORD
```

The ending `Aa1#` makes sure the password has an uppercase letter, a lowercase letter, a digit and a special
character, which the application requires. A password shown on the screen is acceptable only for synthetic staging
data. For a real administrator, use the prompt above.

## Database administration (phpMyAdmin)

phpMyAdmin is private to the server: Nginx has no route for it and the application has no link or gate for it. Its container
publishes `127.0.0.1:8081` only (never another address), and MySQL publishes no port at all. You reach it from your Mac through an SSH tunnel and
sign in with the application database account (`DB_USER`, password `/bmh/<env>/db-password`). Root, an empty password and a server other than `db` are
refused by `deploy/phpmyadmin/config.user.inc.php` (and root cannot log in over the network anyway). The account sees only `bmh_db`. It can view, edit, import
and export; the limits are PHP's own (50 MB upload and post, 256 MB memory).

The server's SSH port is closed except for the addresses in `/bmh/<env>/allowed-cidrs` and the Lightsail browser client. The tunnel uses the
temporary Lightsail access of the other sections. From any computer with `aws` (an operator profile; Lightsail is in `us-east-1`), `jq`,
`curl` and `ssh`, one self-contained command opens your own address for the session only (a rule that already exists is left untouched and never closed), gets a
certificate that expires on its own and the host keys from the Lightsail API (strict host-key checking, no trust on first use, `-F /dev/null` so your own SSH
configuration cannot interfere), keeps every temporary file private (mode 600, in a directory removed at the end), forwards only `127.0.0.1:8081`, and cleans up
as soon as the tunnel ends, you press Ctrl-C, or a step fails before the tunnel is up. Nothing is installed or stored.

```bash
bash <<'EOS'
set -euo pipefail
umask 077
export AWS_PROFILE=OPERATOR_PROFILE AWS_PAGER=""   # your own AWS operator profile
INSTANCE=bmh-staging REGION=us-east-1   # prod: its own instance name
D=$(mktemp -d); IP=""; OPENED=0; WATCHER=""
cleanup() {
  trap - EXIT INT TERM
  [ -n "$WATCHER" ] && kill "$WATCHER" 2>/dev/null || true
  if [ "$OPENED" = 1 ]; then
    aws lightsail close-instance-public-ports --region "$REGION" --instance-name "$INSTANCE" \
      --port-info "fromPort=22,toPort=22,protocol=tcp,cidrs=$IP/32" >/dev/null \
      && echo "Firewall rule for $IP/32 closed." \
      || echo "WARNING: could not close $IP/32 on port 22; close it in the Lightsail console (Networking)." >&2
  fi
  rm -rf "$D"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
if nc -z 127.0.0.1 8081 2>/dev/null; then echo "Local port 8081 is already in use." >&2; exit 1; fi
IP=$(curl -fsS --max-time 10 https://checkip.amazonaws.com | tr -d '[:space:]')
echo "$IP" | grep -Eq '^[0-9]+(\.[0-9]+){3}$' || { echo "Could not determine your public IPv4 address." >&2; exit 1; }
STATES=$(aws lightsail get-instance-port-states --region "$REGION" --instance-name "$INSTANCE" --output json)
if echo "$STATES" | jq -e --arg c "$IP/32" 'any(.portStates[]; .fromPort==22 and .protocol=="tcp" and (.cidrs | index($c)))' >/dev/null; then
  echo "SSH is already allowed for $IP/32; that rule stays as it is."
else
  OPENED=1
  aws lightsail open-instance-public-ports --region "$REGION" --instance-name "$INSTANCE" \
    --port-info "fromPort=22,toPort=22,protocol=tcp,cidrs=$IP/32" >/dev/null
fi
aws lightsail get-instance-access-details --region "$REGION" --instance-name "$INSTANCE" --protocol ssh \
  --query accessDetails --output json > "$D/d.json"
jq -er .privateKey "$D/d.json" > "$D/id"
jq -er .certKey "$D/d.json" | awk '{print $1" "$2}' > "$D/id-cert.pub"
jq -er '.ipAddress as $ip | .hostKeys[] | "\($ip) \(.algorithm) \(.publicKey)"' "$D/d.json" > "$D/known_hosts"
HOST=$(jq -er .ipAddress "$D/d.json"); LOGIN=$(jq -er .username "$D/d.json")
rm -f "$D/d.json"
for f in id id-cert.pub known_hosts; do [ -s "$D/$f" ] || { echo "Missing temporary credential: $f" >&2; exit 1; }; done
echo "Opening the tunnel to $INSTANCE. Browse http://localhost:8081/ ; press Ctrl-C to close everything."
( for _ in $(seq 1 60); do
    if nc -z 127.0.0.1 8081 2>/dev/null; then
      echo "Tunnel ready: http://localhost:8081/  (sign in as bmh_user)"
      open "http://localhost:8081/" || echo "Could not open the browser; use the URL above."
      exit 0
    fi
    sleep 1
  done ) &
WATCHER=$!
ssh -F /dev/null -n -N -L 127.0.0.1:8081:127.0.0.1:8081 \
  -o ExitOnForwardFailure=yes -o ConnectionAttempts=5 -o ConnectTimeout=10 -o ServerAliveInterval=30 \
  -o BatchMode=yes -o IdentitiesOnly=yes -i "$D/id" -o CertificateFile="$D/id-cert.pub" \
  -o UserKnownHostsFile="$D/known_hosts" -o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=yes "$LOGIN@$HOST"
EOS
```

Once the tunnel is ready it opens <http://localhost:8081/> with the macOS `open` command (if that fails, the tunnel stays up and the URL is printed to use by hand; it needs `nc`, present on macOS). Sign in as `bmh_user`. The password is the SSM parameter `/bmh/<env>/db-password`, which lives in
**sa-east-1** (not the Lightsail region). In a second terminal, copy it without printing it, paste it, then clear the clipboard:

```bash
AWS_PROFILE=OPERATOR_PROFILE aws ssm get-parameter --region sa-east-1 --name /bmh/staging/db-password --with-decryption --query Parameter.Value --output text | pbcopy
pbcopy < /dev/null   # after pasting
```

phpMyAdmin has its own cookie session, independent of the application's: log out there (the "Log out" icon) when you finish, then press Ctrl-C in the tunnel
terminal; it prints that the firewall rule it opened is closed. A rule left behind by a killed terminal (the command prints a warning if it cannot close
it) can be closed by hand in the Lightsail console (Networking, IPv4 firewall); the next Infra Apply removes it anyway, because Terraform owns the complete
firewall.

phpMyAdmin stops with the application during a restore or any `--maintenance` deploy (see [Restore window](#backups-and-retention)), so the tunnel shows a refused
connection then: that is intended, so nobody edits data while it is restored or migrated. After the deploy that ends the window it answers again. Every
other deploy leaves it running. MySQL's own warning that the connection from phpMyAdmin is not encrypted is expected: the traffic never leaves the
Docker network of this host.

## Resource limits

The reported Lightsail host has roughly 2 GiB RAM and 2 GiB swap; the observed app
used about 266 MiB and scheduler 144 MiB. Those are observations, not peak limits.
Chromium/PDF generation, builds and database activity can use more.

Images are built in CI and pulled by the server. A deploy needs 3 GB of free disk before it pulls a new
image (`BMH_MIN_FREE_MB`). This guard does not reserve resources or guarantee that a small server cannot
run out of memory. Deploy during quieter periods.

## Configuration and secret updates

`config.py` selects `BaseConfig` plus development/testing/production behavior
through `configure_app()` before extensions initialize. Normal startup requires
an explicit `APP_ENV`; debug does not select an environment. Both app images set
`FLASK_SKIP_DOTENV=1`; only development configuration loads dotenv files. Production
reads its secrets from environment variables and the scheduler uses the same
factory/configuration path.

Parameter Store has one reader: Ansible on the runner (the Configure step). It writes `.env` (mode 0600)
with the values Compose and the application need, and the database and Redis passwords as separate files
(next section). Neither the server nor the containers read Parameter Store. Compose rejects an empty or
missing value before startup, and the application refuses to start, naming the missing variables (never
their values). The application never receives the database root password. Names, types and IAM access are
in the AWS setup guide.

### Rotating database and Redis passwords

Covers `db-password`, `db-root-password`, `db-backup-password` and `redis-password`. It needs
planned downtime. Do not rotate in the same deploy as the first release with configuration
revisions: deploy that release first. Changing `db-user` is a rename, not a rotation, and is refused.

1. Take a backup (`sudo systemctl start bmh-backup@<user>.service`) and confirm it in S3.
2. With the administrator profile (see the AWS setup guide), overwrite the passwords to rotate
   (staging shown; name one to four of them):

   ```bash
   ansible-playbook infra/ansible/create-secrets.yml -e bmh_environment=staging \
     -e '{"bmh_rotate": ["db-password", "redis-password"]}' -e bmh_rotate_confirm=staging
   ```

   It checks the names, the confirmation, the account and that every named parameter exists before
   it writes, generates each value the same way as at creation, prints none, and touches nothing
   else. `secret-key` is refused. Parameter Store keeps the earlier versions.
3. Run CD by hand for the running release with **Allow planned downtime** ticked. No image is rebuilt.

The writes are not atomic. If the playbook fails, it names what was not stored and what is
confirmed changed. Run it again for the rest before any CD run; repeating one that did change is
safe. A lost connection can leave a write unconfirmed: rotating that name again settles it. The
server does not change until Configure runs.

What happens: Configure writes files under a new revision; the running containers keep theirs.
MySQL accepts the new password beside the old one (dual passwords), the data services are
recreated, and only after the release answers are the old passwords discarded and unused
revision files removed.

| Situation | What to do |
|---|---|
| Deferred (box not ticked) | Nothing changed in MySQL or in the running containers. Run CD with the box ticked |
| MySQL does not start with the new definition | The run fails. It restores the previous MySQL when it safely can; otherwise the application stays stopped. See [MySQL did not start](#mysql-did-not-start) |
| Interrupted or failed at any step | Run CD again. Old passwords stay valid until a deploy succeeds. Do not restore them from Parameter Store to recover |
| New containers not healthy | The deploy restores the previous containers and revision when it can reproduce them |
| Release serves but the run failed at "Discarding old database passwords" | The site is up; both passwords still work. Run CD again |

Rehearsed in CI (deployment rehearsal); not yet run on a server.

**Returning to release `afb03fb` after a rotation.** Its Configure step escapes `"` and `\` wrongly in the
MySQL option files, so a database password containing either makes that release's MySQL clients fail to log in. Later releases accept both.
`create-secrets.yml` generates 48 letters and digits, which work in every release: keep using it, and set no password by hand with those
characters, while the migration and a return to that release are still possible. The application enforces no such rule.

### MySQL did not start

When MySQL or Redis fails, the deploy first waits up to 180 seconds for each one that is still starting, so a slow start is not taken for a
failure. The previous MySQL is restored only within the same series (`9.7.x` or `9.7.x.y`); another series or an unrecognized version never is.

When the new MySQL does not become healthy and could be replaced by the previous one, the deploy
first turns the container's restart off, so the running process is never interrupted, and waits up
to 180 seconds:

| What the container does | Result |
|---|---|
| Exits | The previous image and configuration are started again. The run still fails |
| Becomes healthy | It is kept, the restart policy is put back, and the run fails: run CD again |
| Keeps running | It is left alone (it may be recovering) and the restart policy is put back |

The previous MySQL is used only within the same series, and only when its image, data volume and
password files are all still there. A restored MySQL that needs a long recovery (about 80 seconds
or more) can be reported as not started. If Redis was updated and is healthy while MySQL was put
back, the application stays stopped behind the maintenance page.

**If the deploy was killed or the server crashed** during the wait, the restart can stay off, and
MySQL would not start after a reboot. Read the policy, and put it back if it says `no`:

```bash
db=$(/opt/bmh-forms-app/current/scripts/compose.sh ps -a -q db)
docker inspect -f '{{.HostConfig.RestartPolicy.Name}} {{.State.Status}} {{.RestartCount}}' "$db"
docker update --restart=unless-stopped "$db"
```

This does not start a stopped container. `current/scripts/compose.sh up -d db` does: read the log
first (`current/scripts/compose.sh logs db`).

**Removing a failed container by hand**, only when the run says the application stays stopped and
all of this is true:

- No deploy is running (`pgrep -af scripts/deploy.sh` prints nothing).
- Two checks a few minutes apart show it `exited`, or `restarting` with a rising restart count. A
  `running` container with an unchanged count may be recovering: wait.
- The log shows why it cannot start, and that cause is fixed.
- A current backup is in S3.
- The MySQL series did not change. If it did, do not start either version: use the pre-update
  backup and [Database migrations and rollback](#database-migrations-and-rollback).

```bash
/opt/bmh-forms-app/current/scripts/compose.sh stop db
/opt/bmh-forms-app/current/scripts/compose.sh rm -f db
```

The data stays in its volume. Never use `down -v` or `docker volume rm`. Then run CD with **Allow
planned downtime** ticked. That run creates MySQL straight from the new definition: it takes no
pre-update backup first and cannot restore the previous one by itself.

### Rotating the application signing key (`secret-key`)

Changing a secret takes two separate steps. **Synchronizing** (CD, which runs Configure)
writes the Parameter Store value to the server's `.env`. **Activating** it recreates the
containers. Deploying the release that is already running does the first but not the
second: the containers keep the old value until the `--maintenance` command below.

Effect: every application session and open form token becomes invalid, so everyone logs
in again. Passwords and data do not change. The site shows the maintenance page briefly
and a pre-migration backup is uploaded. phpMyAdmin keeps its own database login.

1. Note the current parameter version, for recovery. Then, from an administrator computer
   (staging shown; use the `/bmh/prod/` prefix for production):

   ```bash
   aws ssm put-parameter --region sa-east-1 --name /bmh/staging/secret-key \
     --type SecureString --overwrite --value "$(openssl rand -hex 32)" --query Version
   ```

2. Run the CD workflow for the same environment with the release that is already running.
3. On the server:

   ```bash
   bash /opt/bmh-forms-app/current/scripts/deploy.sh \
     "$(docker inspect -f '{{.Config.Image}}' "$(/opt/bmh-forms-app/current/scripts/compose.sh ps -q web)")" \
     --maintenance
   ```

   It deploys the running web image and keeps the running Nginx image.
   Web and the scheduler get new containers; MySQL, Redis, Nginx and phpMyAdmin are not
   restarted. The output may only say `Started`, so confirm with the creation time:
   `docker ps --format '{{.Names}} {{.CreatedAt}}'`.
4. Check that an old session is logged out and that logging in works.

Recovery: write the previous version back, then repeat steps 2 and 3. Replace `VERSION`
with the number noted in step 1.

```bash
aws ssm put-parameter --region sa-east-1 --name /bmh/staging/secret-key \
  --type SecureString --overwrite --query Version \
  --value "$(aws ssm get-parameter --region sa-east-1 --name /bmh/staging/secret-key:VERSION \
    --with-decryption --query Parameter.Value --output text)"
```

Do not use `docker compose restart web`: it stops the only web container without a swap.
Database and Redis passwords have their own procedure above. AWS credential rotation is not
covered by these steps.

Production defaults include eight-hour sessions and seven-day form links.
Flask-Limiter uses Redis database 1; caching uses database 0. There is no
application-wide default limit: only routes that name one are limited (shared-result
verification 10/minute and one-time-code requests 5/minute per client IP), and account
protections remain separate. Nginx limits request rates per client IP before requests
reach Flask. `/health` and the `/errors/<code>` pages are exempt, because Docker and
Nginx call them from inside the host. Shared public IPs share IP budgets. A Redis outage does not
stop the site; limits are then counted per worker.

The proxy boundary is one public Nginx hop and no published app port. Nginx
overwrites client-IP forwarding headers; Flask trusts one forwarded IP/protocol
value and not forwarded host/port/prefix. Review before adding a CDN/proxy layer.

## Logs, certificates and failures

```bash
cd /opt/bmh-forms-app
current/scripts/compose.sh config --quiet
current/scripts/compose.sh ps
current/scripts/compose.sh logs --tail=100 web scheduler nginx
```

`config --quiet` avoids displaying resolved credentials. Check
`.deploy/last-failed-deploy.log`, `.deploy/migrations.log` and the backup results
before retrying a failure. Public `/health` is intentionally blocked; use the container
health and public HTTPS `/login` checks. Do not run concurrent recovery/deployment.

On a first deploy the Ansible release task creates a one-day placeholder certificate for Nginx
(marker `nginx/tls/.placeholder`) before `deploy.sh` runs, as `nginx/tls/bundle.pem` (chain and key in one file);
`deploy.sh` never creates certificates and checks HTTPS without verifying it while the marker exists.
`scripts/renew-certificate.sh` issues the real certificate (Certbot as a one-shot container, never a loop), validates it
(key matches, name, validity, trusted chain), publishes it as one bundle by a rename inside `nginx/tls` (`bundle.pem.good` is the last bundle that was served and checked, made only after that check), runs `nginx -t`, reloads Nginx gracefully and checks the certificate
Nginx answers with; if it is not the published one the last known-good bundle comes back and the run fails. The marker goes only
after a real certificate was served. Certbot's own folder (`.deploy/letsencrypt`, with the ACME account key) is never given to
Nginx. The `bmh-certificate@<user>.timer` runs it twice a day (Persistent, bounded, retried hourly up to three times; the
alert unit sends one email through the existing topic after that); every run also repairs an earlier failed publication or reload. Certificate issuance, automatic renewal and persistent mount permissions are
covered in the deployment guide. Keep the ACME
webroot, Let's Encrypt account/renewal state and live certificate symlinks.
Separate existing host crons are outside this repository. Normal worker restarts
do not migrate, create users or clear data.

## What was proven on staging

- **Scheduler:** all six jobs ran on their schedule on staging. The hourly and 15-minute jobs' last-run times advanced. The four daily jobs recorded runs at 05:00, 06:00, 07:00 and 08:00 UTC on 2026-12-10 in `apscheduler_jobs`. Their effects are covered by service-level tests. A run on staging with real expired data to delete was not observed.
- **Recovery:** staging proved a backup restore and a rollback to the previous release (2026-12-04/09). Recovery after a *partially failed* MySQL or Redis update is covered only by the deploy-script tests and the deployment rehearsal; it was not exercised on a server.
- **Alarms:** CloudWatch-to-SNS email delivery was proven by setting the alarm state by hand (2026-12-08). Detection from a real metric (a missing backup or a failing check) has not been observed.

## Command map

| Purpose | Entry point | Boundary |
| --- | --- | --- |
| Deploy/rollback | `scripts/deploy.sh IMAGE [--maintenance]` | Host; called by CI or an operator |
| First install | `infra/ansible/deploy.yml` → `scripts/deploy.sh` | Same deployment path as later releases |
| Backup scheduling | `infra/ansible/tasks/timers.yml` | Ansible deployment, after database startup |
| Database backup | `scripts/backup.sh daily\|pre-migration\|manual` | Host; verified dump uploaded to S3 (daily also publishes `BackupHealthy`) |
| Database restore | `scripts/restore.sh /absolute/path/dump.sql.gz` | Operator; maintenance window, empty target database, dump already on the server |
| Schema initializer | `python -m app.database [--check [--rollback]\|--validate-only]` | Inside the selected app image |
| Administrator creation | `scripts/create_admin.sh ...` | Host; active-image CLI, no dependency startup |
| Certificate issuance | `infra/ansible/tasks/https.yml` | Ansible deployment; ACME webroot and checked reload |
| Full tests | GitHub Actions → CI → Run workflow (run title `<branch>: Test`) | CI; disposable services, no publishing or deployment on manual runs |
| Screenshot references | GitHub Actions → Update Visual Baselines → Run workflow (run title `<branch>: Update Visual Baselines`) | `update-visual-baselines.yml`; ARM64 capture, opens a PR, then starts CI on the new branch |
| Dependency locks | `scripts/lock_requirements.sh [--upgrade]` | Development machine; staged resolution, upgrades explicit |

Administrator creation prefers `--password-stdin`; omitting a password
pre-registers the user. Duplicates are rejected without changing the existing
account. Root `run_scheduler.py` and `gunicorn.conf.py` are runtime entry points;
`nginx/start-nginx.sh` is for the development image only; production Nginx uses the official image's own start-up. Host verification/deployment tools
are not packaged as app-container entry points.

## After a server reboot

Containers, sessions, data, timers and the post-boot health check come back on their own
(staging, 2026-12-08 and 2026-12-09). The health check does not cover log shipping.

The CloudWatch agent runs as `cwagent` and reads the journal through the `systemd-journal`
group. Without the fix, an agent started at boot (and on some restarts) could lack that
group ("insufficient permissions" in
`/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log`) and no new logs
reached CloudWatch until `sudo systemctl restart amazon-cloudwatch-agent`, which also
recovered the entries written meanwhile. Suspected cause (from the agent's source, not
reproduced): its start program sets the groups of one thread only before launching the
agent. The Ansible override now gives the group through systemd
(`SupplementaryGroups=systemd-journal`). Verified on staging: ten restarts and a reboot,
each with the group, and journal and CloudWatch counts equal from boot onward.

Check a running server:

```bash
systemctl show amazon-cloudwatch-agent -p SupplementaryGroups
grep Groups /proc/"$(systemctl show -p MainPID --value amazon-cloudwatch-agent)"/status
```

The weekly update reboots the server itself when needed. Its unit then shows "Failed with
result 'signal'": systemd stopped it for the reboot, and no alert is sent. This is expected.

### Final staging acceptance: controlled reboot

Pending. Done once by the operator, after the Docker Engine update. CI only simulates the order in which containers start; a real boot also
involves Docker, systemd and the timers. Note the time, run `sudo reboot`, change nothing by hand afterwards, and check:

- [ ] Every container is back, healthy and without repeated restarts: `docker ps`
- [ ] The public login page answers over HTTPS with the expected `X-BMH-Release`
- [ ] The health check after boot passed: `systemctl status bmh-maintenance-check@ubuntu.service`
- [ ] The backup, certificate and weekly update timers have a next run: `systemctl list-timers 'bmh-*'`
- [ ] The host lock file exists again: `ls -l /run/lock/bmh-forms-app.lock`
- [ ] New application and Nginx entries reach CloudWatch Logs
- [ ] The next scheduled backup succeeds
