"""Load application parameters from the explicitly selected deployment environment."""

import os

# (Flask config key, parameter suffix, decrypt, missing-parameter default).
# Deployment-only secrets such as db-root-password are deliberately absent.
PARAMETERS = (
    ("SECRET_KEY", "secret-key", True, None),
    ("RECAPTCHA_SITE_KEY", "recaptcha-site-key", False, None),
    ("RECAPTCHA_SECRET_KEY", "recaptcha-secret-key", True, None),
    ("AWS_ACCESS_KEY", "aws-access-key", True, None),
    ("AWS_SECRET_KEY", "aws-secret-key", True, None),
    (
        "MAIL_SERVER",
        "mail-server",
        False,
        "email-smtp.sa-east-1.amazonaws.com",
    ),
    ("MAIL_USERNAME", "mail-username", True, None),
    ("MAIL_PASSWORD", "mail-password", True, None),
    ("MAIL_DEFAULT_SENDER", "mail-sender", False, None),
    ("DB_USER", "db-user", False, "bmh_user"),
    ("DB_PASSWORD", "db-password", True, None),
    ("REDIS_PASSWORD", "redis-password", True, None),
)


def load_secrets():
    """Return a complete validated mapping or fail without revealing values.

    Keep GetParameter and the existing AWS credential chain. Reuse one client
    for the load, with bounded per-request timeouts and standard retries. There
    is no global secret cache: a fresh application load reads current values.
    """
    environment = os.getenv("BMH_ENVIRONMENT") or (
        os.getenv("SSM_PARAMETER_PREFIX", "/bmh/prod").rsplit("/", 1)[-1]
    )
    prefix = os.getenv("SSM_PARAMETER_PREFIX") or f"/bmh/{environment}"
    if environment not in ("prod", "staging") or prefix != f"/bmh/{environment}":
        raise RuntimeError("Application parameter path must match BMH_ENVIRONMENT (prod or staging)")

    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError

    try:
        client = boto3.client(
            "ssm",
            region_name=os.getenv("AWS_REGION", "sa-east-1"),
            config=Config(
                connect_timeout=2,
                read_timeout=5,
                retries={"mode": "standard", "total_max_attempts": 3},
            ),
        )
    except Exception:
        raise RuntimeError("Unable to initialize Parameter Store client") from None

    values = {}
    invalid = []
    for key, suffix, decrypt, default in PARAMETERS:
        name = f"{prefix}/{suffix}"
        try:
            value = client.get_parameter(Name=name, WithDecryption=decrypt)[
                "Parameter"
            ]["Value"]
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") == "ParameterNotFound":
                value = default
            else:
                raise RuntimeError(
                    f"Unable to retrieve production parameter {name}"
                ) from None
        except Exception:
            # SDK error text may contain request/response details; do not expose it.
            raise RuntimeError(
                f"Unable to retrieve production parameter {name}"
            ) from None

        if not isinstance(value, str) or not value.strip():
            invalid.append(name)
        else:
            # Preserve passwords verbatim, including leading/trailing spaces.
            values[key] = value

    if invalid:
        raise RuntimeError(
            "Missing or empty production parameters: " + ", ".join(invalid)
        )
    return values
