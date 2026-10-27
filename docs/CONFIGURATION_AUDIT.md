# Deployment configuration audit

Scope: application configuration, production Compose, staging workflows, host
configuration, and deployment/backup helpers. No AWS resources or Parameter Store
values were changed during this audit.

## Changes made

| Finding | Result |
| --- | --- |
| Application silently substituted an SES hostname if `mail-server` was missing | SMTP hostname must exist in the selected environment's Parameter Store path; missing values prevent startup. |
| Application silently substituted `bmh_user` if `db-user` was missing | Database username must exist in Parameter Store. Production Compose also requires the loaded username. |
| Application and production Compose defaulted Parameter Store to a particular region | Application uses `AWS_REGION`, `AWS_DEFAULT_REGION`, or SDK profile configuration. Production Compose requires the region loaded by the host parameter loader. |
| Staging workflows used a fixed region for both AWS login and Terraform state | AWS login reads the versioned staging Terraform inputs; the backend reads the versioned backend configuration. Input preparation validates both and derives the role ARN. |
| Ansible playbooks supplied fixed compute and SSM region defaults | Both regions must come from the environment's Terraform host configuration. The host-tool check also uses the configured compute region. |
| Staging SMTP hostname and sender had been inserted into ignored local Terraform inputs | Those entries were removed. The application reads `mail-server` and `mail-sender` from staging Parameter Store. No production settings are implicitly copied. |
| Infrastructure workflow still defaulted staging to 24 hours | The dispatch and fallback defaults now use the requested four-hour lifetime. |
| Parameter Store errors always said “production,” including staging failures | Errors now identify the selected environment. |

## Remaining explicit configuration and compatibility defaults

These are audit findings, not claims that every literal in the repository was
removed:

| Location | Finding / behavior |
| --- | --- |
| `scripts/runner_access.py` | Manual SSH helper defaults `--region` to `us-east-1`. The staging workflows explicitly pass the instance's configured region. |
| `scripts/backup_health.py`, `scripts/lib/environment.sh` | Legacy monitoring defaults to `us-east-1` when no metric region is configured. Commissioned hosts receive `BMH_BACKUP_METRIC_REGION` from Terraform through Ansible. |
| `app/parameter_store.py`, `scripts/lib/environment.sh`, `docker-compose.prod.yml` | Legacy manual operation defaults an unspecified environment to production. Explicit staging selection is validated and never falls back to production parameters. |
| Terraform region variable defaults | Environment and bootstrap modules retain overridable regional defaults. The actual local environment inputs explicitly select regions. |
| `config.py` | Scheduler timezone has an overridable `America/Sao_Paulo` default. |
| `scripts/lib/backups.sh` | `us-east-1` is used in a local CLI skeleton capability check; that command makes no AWS request. |

Docker service names (`db`, `redis`), the schema name, internal health/PDF URLs,
protocol ports, Google verification endpoints, dependency download URLs, example
addresses, and synthetic test fixtures were also inspected. They describe the
application topology, external service APIs, or test data rather than selecting
an account-specific SMTP endpoint or application credential.

## Configuration required before staging

- Review `infra/environments/staging/environment.tfvars.json` and
  `backend.config.json` in Git. No GitHub copy of the Terraform inputs, backend
  bucket/region, or role ARN is required.
- Supply `mail-server` and `mail-sender` as `String` parameters in the selected
  environment, alongside externally issued SMTP and reCAPTCHA credentials.
  The application no longer substitutes deployment values for missing parameters.
- The region used to discover Parameter Store must be supplied by deployment
  configuration or the AWS profile: it cannot be discovered from a parameter
  before a regional Parameter Store client exists.
- The infrastructure workflow validates external parameters before creation plans
  and again before applying a plan that enables compute. Cleanup plans bypass
  this readiness check. Commissioning uses existing SSM external parameters;
  GitHub `STAGING_SECRETS` ingestion is no longer used by the staging workflow.
