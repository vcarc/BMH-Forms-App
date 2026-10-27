# Staging infrastructure

Terraform is the source of truth for staging. Change the versioned configuration
in a pull request; GitHub Actions runs Terraform from that same commit.

| File | Purpose |
| --- | --- |
| `environment.tfvars.json` | Nonsecret Terraform inputs: account, regions, server size, DNS, firewall, feature flags and internal parameter metadata. |
| `backend.config.json` | Existing S3 state bucket, state key, region, encryption and locking. |
| `main.tf` and the shared environment module | AWS resource definitions. |

Credentials and external application settings are read from `/bmh/staging/` in
Parameter Store. Do not put SMTP credentials, reCAPTCHA secrets, passwords, IAM
keys or tokens in either configuration file. The workflows validate external
parameters before provisioning, and commissioning generates missing internal
secrets once. The SMTP server, sender and reCAPTCHA site key are also supplied
through Parameter Store rather than copied into this infrastructure configuration.

## GitHub setup

Create the `staging` Environment and restrict deployment branches to `main`.
The AWS bootstrap role must trust that environment's exact OIDC subject.
Required reviewers also delay scheduled cleanup, so configure them only if that
manual intervention is intended.

No GitHub variables are needed for Terraform inputs, the state bucket/region,
or the AWS role ARN. The workflows read the two versioned configuration files
and derive the role ARN from the configured account ID and bootstrap role name.
After the updated workflows reach `main`, these obsolete GitHub variables can
be deleted: `STAGING_TFVARS`, `TF_STATE_BUCKET`, `TF_STATE_REGION`, and
`STAGING_AWS_ROLE`.

The optional repository variable `STAGING_DEPLOYMENT_ENABLED` controls automatic
application deployment after publishing a release. Keep it `false` during the
first infrastructure commissioning. This is a deployment switch, not another
copy of the Terraform configuration.

## Provision and deploy

1. Merge reviewed configuration and workflow changes to `main`. PR checks validate
   Terraform, workflow syntax and host setup without changing AWS.
2. Run **Infrastructure and configuration**, operation **plan**, with **4 hours**.
   The workflow checks external parameters and saves a real AWS plan as an artifact.
3. Review `plan.txt`, then run operation **apply** with the successful plan run ID
   from the same commit. The pipeline verifies the plan and configuration before
   applying it, generates missing internal secrets, and configures the server.
4. Deploy the tested application release to the commissioned host and run staging
   acceptance checks. Infrastructure apply itself does not publish an application.

The expiry timestamp is fixed when the creation plan is generated. Review and
apply it promptly; waiting for approval consumes part of the four-hour window.
Cleanup runs every three hours, so deletion is not guaranteed exactly at expiry.

For local operator review, standard Terraform accepts the same files:

```sh
terraform -chdir=infra/environments/staging init -backend-config=backend.config.json
terraform -chdir=infra/environments/staging plan -var-file=environment.tfvars.json
```

Authenticate with the authorized staging operator role first. The base
configuration keeps `instance_enabled=false`; the creation workflow supplies
the reviewed enablement and expiry. CI generates ignored runtime input/backend
files from the versioned files. Existing ignored local inputs, backend files and
remote state are preserved; they are not a second configuration to maintain for CI.
