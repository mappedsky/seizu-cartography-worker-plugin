"""Allowlist registry of cartography intel modules and their settable flags.

This is the security boundary for user-configured cartography runs: a module
run may only ever produce argv the registry approves. Users pick a module and
set typed params; every credential flag hardcodes the env-var *name* (the
``--*-env-var`` indirection cartography supports) and every file path is a
fixed container path, and every service address is a worker setting — user
input never names an env var, a path, the Neo4j URI, or where a credential is
sent. Values are validated per flag and against a global character allowlist, and
always emitted as a single ``--flag=value`` token, so a value can never become its
own argv token.

Adding a module or a param: follow "Adding a module or param" in AGENTS.md.

Seizu reads it to build the form and check a config as it is saved. The worker
installs the same package and is where it is enforced: the activity validates
every payload against its own copy and builds argv itself, so a forged Temporal
payload can't escape the allowlist. A saved run holds only the params a user set,
and the worker's copy supplies the defaults, so changing a default, or what a param
does, makes a version incompatible with older ones.

Standard library only: the worker imports this module.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

# The cartography release this registry was reviewed against, and the start of this
# package's own version. contract_check compares it with an installed CLI.
CARTOGRAPHY_VERSION = "0.146.0"

# Global character allowlist for string values (defense in depth on top of the
# per-flag pattern): no whitespace, quotes, or control characters. Some flags
# intentionally accept regex/URL punctuation; argv is never passed to a shell.
VALUE_PATTERN = r"[A-Za-z0-9._/@:,+=?&%#{}\[\]\\^$|()*!-]+"
_VALUE_RE = re.compile(VALUE_PATTERN)

# What a STRING param accepts when it has no pattern: no "/", "@", "#", "?" or
# other character that could end or redirect a hostname it is built into.
DEFAULT_STRING_PATTERN = r"[A-Za-z0-9._:,=+-]+"
# For a param whose use in cartography was read and never reaches a URL's host.
ANY_VALUE = VALUE_PATTERN

BOOLEAN = "boolean"
NUMBER = "number"
STRING = "string"
ENUM = "enum"
STRING_LIST = "string_list"

_FLAG_TYPES = (BOOLEAN, NUMBER, STRING, ENUM, STRING_LIST)
OCI_REGISTRY_ID = "oci_registry_id"
OCI_REGISTRY_ID_PATTERN = r"[a-z0-9][a-z0-9_-]{0,63}"
OCI_REGISTRY_SCOPE_PARAMS = ("oci_registry_username", "oci_registry_repositories")


def parse_enabled_modules(value: str | None) -> list[str]:
    """Parse the operator's comma-separated module allowlist.

    Empty input means every registered module is enabled. Whitespace around
    entries is insignificant, empty entries are ignored, and duplicates are
    removed while preserving their first occurrence.
    """
    if not value:
        return []
    return list(dict.fromkeys(name for item in value.split(",") if (name := item.strip())))


@dataclass(frozen=True)
class FlagSpec:
    """One user-settable cartography CLI flag."""

    name: str  # param name in a module run, e.g. "aws_sync_all_profiles"
    flag: str  # argv flag it maps to, e.g. "--aws-sync-all-profiles"
    type: str  # one of BOOLEAN | NUMBER | STRING | ENUM | STRING_LIST
    description: str = ""
    # Applied when the param is absent from the run's params.
    default: bool | int | str | None = None
    pattern: str | None = None  # re.fullmatch for STRING values; None is DEFAULT_STRING_PATTERN
    choices: tuple[str, ...] = ()  # for ENUM and STRING_LIST item values
    min_value: int | None = None
    max_value: int | None = None
    # Constant argv emitted only alongside this flag: credential env-var-NAME
    # flags and fixed container paths an alternate authentication needs, which
    # cartography rejects when they appear without it.
    with_argv: tuple[str, ...] = ()
    # Prefixed worker env vars required when this flag is emitted.
    requires_env: tuple[str, ...] = ()
    # Module credentials this flag's authentication replaces. When the flag is
    # emitted they are neither required, copied into the subprocess, nor named
    # by the module's fixed argv.
    replaces_env: tuple[str, ...] = ()


@dataclass(frozen=True)
class AddressSpec:
    """A cartography CLI flag naming a service or a report source, set by the operator on the worker.

    Cartography uses the module's credentials there, so it is never a param.
    """

    name: str  # e.g. "wiz_auth_url", also the param it is refused as
    flag: str  # e.g. "--wiz-auth-url"
    env: str  # the worker's variable, e.g. "CARTOGRAPHY_WIZ_AUTH_URL"
    default: str | None = None
    # Without it cartography skips the module and still reports success.
    required: bool = False


@dataclass(frozen=True)
class CartographyModuleSpec:
    """One cartography sync stage runnable from a scheduled sync."""

    name: str  # the --selected-modules name
    description: str
    flags: tuple[FlagSpec, ...] = ()
    addresses: tuple[AddressSpec, ...] = ()
    # Constant argv appended for every run: credential env-var-NAME flags and
    # fixed container paths. Never derived from user input.
    fixed_argv: tuple[str, ...] = ()
    # Prefixed worker env vars the activity must copy or translate into the
    # subprocess (missing → config error before the subprocess starts).
    required_env: tuple[str, ...] = ()
    # Prefixed worker env vars copied or translated only when present (e.g.
    # AWS SDK credential/region configuration supplied by the operator).
    optional_env: tuple[str, ...] = ()
    # Worker-facing CARTOGRAPHY_* name → upstream SDK-mandated subprocess
    # name. CLI --*-env-var options can read CARTOGRAPHY_* names directly and
    # therefore do not need a mapping.
    env_mappings: tuple[tuple[str, str], ...] = ()
    # Preferred worker-facing name → deprecated prefixed aliases. Aliases are
    # resolved worker-side and never copied into the subprocess.
    env_aliases: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # Upstream options deliberately never emitted, each for a reason given
    # where it is set. The contract check accepts them as reviewed.
    unsupported_flags: tuple[str, ...] = ()


# Credential-free structural stages that must never be blocked by the operator
# intel-module allowlist: existing CARTOGRAPHY_ENABLED_MODULES values don't
# list them, yet every useful pipeline needs indexes first and analysis after
# ingestion.
ALWAYS_ENABLED_MODULES: frozenset[str] = frozenset({"create-indexes", "analysis"})


_AWS_SDK_ENV = (
    "AWS_PROFILE",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
    "AWS_CONFIG_FILE",
    "AWS_SHARED_CREDENTIALS_FILE",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE",
    "AWS_EC2_METADATA_SERVICE_ENDPOINT",
    "AWS_ROLE_ARN",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
)


def _cartography_env(name: str) -> str:
    return f"CARTOGRAPHY_{name}"


def _prefixed_env(names: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(_cartography_env(name) for name in names)


def _sdk_env_mappings(names: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    return tuple((_cartography_env(name), name) for name in names)


_AWS_OPTIONAL_ENV = _prefixed_env(_AWS_SDK_ENV)
_AWS_ENV_MAPPINGS = _sdk_env_mappings(_AWS_SDK_ENV)


def _flag(
    name: str,
    *,
    type: str = STRING,  # noqa: A002 - reads as the field it sets
    default: bool | int | str | None = None,
    pattern: str | None = None,
    choices: tuple[str, ...] = (),
    min_value: int | None = None,
    max_value: int | None = None,
    description: str = "",
    with_argv: tuple[str, ...] = (),
    requires_env: tuple[str, ...] = (),
    replaces_env: tuple[str, ...] = (),
) -> FlagSpec:
    """Build a conventional ``--kebab-case`` option from a config name."""
    return FlagSpec(
        name=name,
        flag=f"--{name.replace('_', '-')}",
        type=type,
        default=default,
        pattern=pattern,
        choices=choices,
        min_value=min_value,
        max_value=max_value,
        description=description,
        with_argv=with_argv,
        requires_env=requires_env,
        replaces_env=replaces_env,
    )


def _address(name: str, *, default: str | None = None, required: bool = False) -> AddressSpec:
    return AddressSpec(
        name=name,
        flag=f"--{name.replace('_', '-')}",
        env=_cartography_env(name.upper()),
        default=default,
        required=required,
    )


def _module(
    name: str,
    *,
    flags: tuple[FlagSpec, ...] = (),
    addresses: tuple[AddressSpec, ...] = (),
    fixed_argv: tuple[str, ...] = (),
    required_env: tuple[str, ...] = (),
    optional_env: tuple[str, ...] = (),
    env_mappings: tuple[tuple[str, str], ...] = (),
    env_aliases: tuple[tuple[str, tuple[str, ...]], ...] = (),
    unsupported_flags: tuple[str, ...] = (),
    description: str | None = None,
) -> CartographyModuleSpec:
    return CartographyModuleSpec(
        name=name,
        description=description or f"Cartography {name.replace('_', ' ')} intelligence module.",
        flags=flags,
        addresses=addresses,
        fixed_argv=fixed_argv,
        required_env=required_env,
        optional_env=optional_env,
        env_mappings=env_mappings,
        env_aliases=env_aliases,
        unsupported_flags=unsupported_flags,
    )


_GOOGLE_SDK_ENV = ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT", "CLOUDSDK_CONFIG")
_GOOGLE_OPTIONAL_ENV = _prefixed_env(_GOOGLE_SDK_ENV)
_GOOGLE_ENV_MAPPINGS = _sdk_env_mappings(_GOOGLE_SDK_ENV)

# Delegated user authentication is unsupported: a signed-in user's token
# expires within hours, so a worker env var cannot carry one between scheduled
# runs, and the Azure CLI login the other delegated mode reads is absent from
# the worker image. Schedules use application (service principal) credentials.

# Comma-separated lists of identifiers.
_ID_LIST = r"[A-Za-z0-9_.,:-]+"
_SYNC_LIST = r"[a-z0-9_,:-]+"

# This is deliberately exhaustive for Cartography 0.146.0. Options whose value
# is an environment-variable name or a filesystem path are fixed here, and those
# naming a service are worker settings (``addresses``), rather than exposed to
# schedule authors. Deprecated aliases (the ``entra`` names and legacy
# report-source flags) are omitted in favor of their canonical option, and each
# module's ``unsupported_flags`` names the options never emitted.
MODULE_REGISTRY: dict[str, CartographyModuleSpec] = {
    "create-indexes": _module(
        "create-indexes",
        description="Creates Cartography's Neo4j indexes; run before ingestion modules.",
    ),
    "airbyte": _module(
        "airbyte",
        addresses=(_address("airbyte_api_url", default="https://api.airbyte.com/v1"),),
        flags=(_flag("airbyte_client_id"),),
        fixed_argv=("--airbyte-client-secret-env-var=CARTOGRAPHY_AIRBYTE_CLIENT_SECRET",),
        required_env=("CARTOGRAPHY_AIRBYTE_CLIENT_SECRET",),
    ),
    "databricks": _module(
        "databricks",
        addresses=(
            _address("databricks_workspace_url", required=True),
            _address("databricks_account_host", default="https://accounts.cloud.databricks.com"),
        ),
        flags=(
            _flag("databricks_client_id"),
            _flag("databricks_account_id"),
            _flag("databricks_account_client_id"),
            _flag("databricks_azure_tenant_id"),
            _flag("databricks_azure_client_id"),
        ),
        fixed_argv=(
            "--databricks-token-env-var=CARTOGRAPHY_DATABRICKS_TOKEN",
            "--databricks-client-secret-env-var=CARTOGRAPHY_DATABRICKS_CLIENT_SECRET",
            "--databricks-account-client-secret-env-var=CARTOGRAPHY_DATABRICKS_ACCOUNT_CLIENT_SECRET",
            "--databricks-azure-client-secret-env-var=CARTOGRAPHY_DATABRICKS_AZURE_CLIENT_SECRET",
        ),
        optional_env=(
            "CARTOGRAPHY_DATABRICKS_TOKEN",
            "CARTOGRAPHY_DATABRICKS_CLIENT_SECRET",
            "CARTOGRAPHY_DATABRICKS_ACCOUNT_CLIENT_SECRET",
            "CARTOGRAPHY_DATABRICKS_AZURE_CLIENT_SECRET",
        ),
    ),
    "anthropic": _module(
        "anthropic",
        flags=(
            _flag(
                "anthropic_federation_rule_id",
                description=(
                    "Workload identity federation rule (fdrl_...). Authenticates with the OIDC token"
                    " mounted at /var/run/secrets/cartography/anthropic/token instead of an Admin API key."
                ),
                with_argv=("--anthropic-identity-token-file=/var/run/secrets/cartography/anthropic/token",),
                replaces_env=("CARTOGRAPHY_ANTHROPIC_API_KEY",),
            ),
            _flag("anthropic_organization_id"),
            _flag("anthropic_service_account_id"),
            _flag("anthropic_workspace_id"),
        ),
        fixed_argv=(
            "--anthropic-apikey-env-var=CARTOGRAPHY_ANTHROPIC_API_KEY",
            "--anthropic-compliance-apikey-env-var=CARTOGRAPHY_ANTHROPIC_COMPLIANCE_API_KEY",
        ),
        required_env=("CARTOGRAPHY_ANTHROPIC_API_KEY",),
        optional_env=("CARTOGRAPHY_ANTHROPIC_COMPLIANCE_API_KEY",),
    ),
    "aws": _module(
        "aws",
        flags=(
            _flag(
                "aws_sync_all_profiles",
                type=BOOLEAN,
                default=True,
                description="Sync every discovered named AWS profile.",
            ),
            _flag("aws_regions", pattern=r"[a-z0-9,-]+"),
            _flag("aws_organization_account_ids", pattern=r"[0-9,]+"),
            _flag("aws_best_effort_mode", type=BOOLEAN),
            _flag("aws_cloudtrail_management_events_lookback_hours", type=NUMBER),
            _flag("aws_requested_syncs", pattern=r"[a-z0-9_,:-]+"),
            _flag(
                "aws_guardduty_severity_threshold",
                type=ENUM,
                choices=("LOW", "MEDIUM", "HIGH", "CRITICAL"),
            ),
            _flag("experimental_aws_inspector_batch", type=NUMBER, default=1000),
            _flag("aws_tagging_api_cleanup_batch", type=NUMBER, default=1000, min_value=1),
            _flag(
                "aws_inspector_ecr_in_use_days",
                type=NUMBER,
                min_value=2,
                description="Sync findings on an ECR image only if ECS or EKS used it in this many days. Default: all.",
            ),
            _flag("aws_ssm_public_parameter_prefix_allowlist", pattern=r"[A-Za-z0-9/_.,-]+"),
        ),
        fixed_argv=("--permission-relationships-file=/etc/cartography/permission_relationships.yaml",),
        optional_env=_AWS_OPTIONAL_ENV,
        env_mappings=_AWS_ENV_MAPPINGS,
        description="AWS asset inventory using the mounted AWS configuration or AWS environment credentials.",
    ),
    "azure": _module(
        "azure",
        flags=(
            _flag("azure_sync_all_subscriptions", type=BOOLEAN),
            _flag("azure_sp_auth", type=BOOLEAN),
            _flag("azure_tenant_id"),
            _flag("azure_client_id"),
            _flag("azure_subscription_id"),
            _flag("azure_requested_syncs", pattern=_SYNC_LIST),
        ),
        fixed_argv=(
            "--azure-client-secret-env-var=CARTOGRAPHY_AZURE_CLIENT_SECRET",
            "--azure-permission-relationships-file=/etc/cartography/azure_permission_relationships.yaml",
        ),
        optional_env=("CARTOGRAPHY_AZURE_CLIENT_SECRET",),
        unsupported_flags=("--azure-access-token-env-var",),  # delegated user authentication
    ),
    "microsoft": _module(
        "microsoft",
        flags=(
            _flag("microsoft_tenant_id"),
            _flag("microsoft_client_id"),
            _flag("microsoft_requested_syncs", pattern=_SYNC_LIST),
        ),
        fixed_argv=("--microsoft-client-secret-env-var=CARTOGRAPHY_MICROSOFT_CLIENT_SECRET",),
        required_env=("CARTOGRAPHY_MICROSOFT_CLIENT_SECRET",),
        # Delegated user authentication.
        unsupported_flags=("--microsoft-delegated-auth", "--microsoft-access-token-env-var"),
    ),
    "cloudflare": _module(
        "cloudflare",
        fixed_argv=("--cloudflare-token-env-var=CARTOGRAPHY_CLOUDFLARE_TOKEN",),
        required_env=("CARTOGRAPHY_CLOUDFLARE_TOKEN",),
    ),
    "crowdstrike": _module(
        "crowdstrike",
        addresses=(_address("crowdstrike_api_url"),),
        fixed_argv=(
            "--crowdstrike-client-id-env-var=CARTOGRAPHY_CROWDSTRIKE_CLIENT_ID",
            "--crowdstrike-client-secret-env-var=CARTOGRAPHY_CROWDSTRIKE_CLIENT_SECRET",
        ),
        required_env=("CARTOGRAPHY_CROWDSTRIKE_CLIENT_ID", "CARTOGRAPHY_CROWDSTRIKE_CLIENT_SECRET"),
    ),
    "gcp": _module(
        "gcp",
        flags=(
            _flag("gcp_requested_syncs", pattern=_SYNC_LIST),
            _flag("gcp_excluded_org_ids", pattern=r"[0-9,]+"),
            _flag("gcp_excluded_folder_ids", pattern=r"[0-9,]+"),
            _flag("gcp_exclude_org_root_projects", type=BOOLEAN),
        ),
        fixed_argv=("--gcp-permission-relationships-file=/etc/cartography/gcp_permission_relationships.yaml",),
        optional_env=_GOOGLE_OPTIONAL_ENV,
        env_mappings=_GOOGLE_ENV_MAPPINGS,
    ),
    "googleworkspace": _module(
        "googleworkspace",
        flags=(
            _flag(
                "googleworkspace_auth_method",
                type=ENUM,
                default="delegated",
                choices=("delegated", "oauth", "default"),
            ),
        ),
        fixed_argv=("--googleworkspace-tokens-env-var=CARTOGRAPHY_GOOGLEWORKSPACE_GOOGLE_APPLICATION_CREDENTIALS",),
        required_env=("CARTOGRAPHY_GOOGLEWORKSPACE_GOOGLE_APPLICATION_CREDENTIALS",),
    ),
    "gsuite": _module(
        "gsuite",
        flags=(
            _flag(
                "gsuite_auth_method",
                type=ENUM,
                default="delegated",
                choices=("delegated", "oauth", "default"),
            ),
        ),
        fixed_argv=("--gsuite-tokens-env-var=CARTOGRAPHY_GSUITE_GOOGLE_APPLICATION_CREDENTIALS",),
        required_env=("CARTOGRAPHY_GSUITE_GOOGLE_APPLICATION_CREDENTIALS",),
    ),
    "cve": _module(
        "cve",
        addresses=(_address("nist_cve_url", default="https://services.nvd.nist.gov/rest/json/cves/2.0/"),),
        fixed_argv=("--cve-enabled", "--cve-api-key-env-var=CARTOGRAPHY_NIST_NVD_TOKEN"),
        optional_env=("CARTOGRAPHY_NIST_NVD_TOKEN",),
        description="NIST NVD CVE feed.",
    ),
    "oci": _module(
        "oci",
        flags=(_flag("oci_sync_all_profiles", type=BOOLEAN),),
        optional_env=_prefixed_env(("OCI_CONFIG_FILE", "OCI_CONFIG_PROFILE", "OCI_CLI_AUTH", "OCI_CLI_REGION")),
        env_mappings=_sdk_env_mappings(("OCI_CONFIG_FILE", "OCI_CONFIG_PROFILE", "OCI_CLI_AUTH", "OCI_CLI_REGION")),
    ),
    "okta": _module(
        "okta",
        addresses=(_address("okta_base_domain", default="okta.com"),),
        flags=(
            _flag("okta_org_id", pattern=r"[A-Za-z0-9.-]+"),
            _flag(
                "okta_saml_role_regex",
                pattern=ANY_VALUE,
                default=r"^aws\#\S+\#(?{{role}}[\w\-]+)\#(?{{accountid}}\d+)$",
            ),
            _flag(
                "okta_client_id",
                description=(
                    "Client ID of an Okta OAuth service app. Authenticates with the private key in"
                    " CARTOGRAPHY_OKTA_PRIVATE_KEY instead of an API key."
                ),
                with_argv=("--okta-private-key-env-var=CARTOGRAPHY_OKTA_PRIVATE_KEY",),
                requires_env=("CARTOGRAPHY_OKTA_PRIVATE_KEY",),
                replaces_env=("CARTOGRAPHY_OKTA_API_KEY",),
            ),
            _flag("okta_private_key_id"),
            _flag("okta_scopes", pattern=r"[A-Za-z0-9_.,:]+"),
            _flag("okta_disable_dpop", type=BOOLEAN),
        ),
        fixed_argv=("--okta-api-key-env-var=CARTOGRAPHY_OKTA_API_KEY",),
        required_env=("CARTOGRAPHY_OKTA_API_KEY",),
    ),
    "openai": _module(
        "openai",
        flags=(_flag("openai_org_id"),),
        fixed_argv=("--openai-apikey-env-var=CARTOGRAPHY_OPENAI_API_KEY",),
        required_env=("CARTOGRAPHY_OPENAI_API_KEY",),
    ),
    "github": _module(
        "github",
        flags=(_flag("github_commit_lookback_days", type=NUMBER, default=30),),
        fixed_argv=("--github-config-env-var=CARTOGRAPHY_GITHUB_CONFIG",),
        required_env=("CARTOGRAPHY_GITHUB_CONFIG",),
        env_aliases=(("CARTOGRAPHY_GITHUB_CONFIG", ("CARTOGRAPHY_GITHUB_TOKEN",)),),
        # A run with it fails unless every organization has a snapshot, so a fixed path can't always be passed.
        unsupported_flags=("--github-enterprise-server-token-source",),
    ),
    "gitlab": _module(
        "gitlab",
        addresses=(_address("gitlab_url", default="https://gitlab.com"),),
        flags=(
            _flag("gitlab_organization_id", type=NUMBER),
            _flag("gitlab_commits_since_days", type=NUMBER, default=90),
        ),
        fixed_argv=("--gitlab-token-env-var=CARTOGRAPHY_GITLAB_TOKEN",),
        required_env=("CARTOGRAPHY_GITLAB_TOKEN",),
    ),
    "digitalocean": _module(
        "digitalocean",
        fixed_argv=("--digitalocean-token-env-var=CARTOGRAPHY_DIGITALOCEAN_TOKEN",),
        required_env=("CARTOGRAPHY_DIGITALOCEAN_TOKEN",),
    ),
    "kandji": _module(
        "kandji",
        addresses=(_address("kandji_base_uri", required=True),),
        flags=(_flag("kandji_tenant_id"),),
        fixed_argv=("--kandji-token-env-var=CARTOGRAPHY_KANDJI_TOKEN",),
        required_env=("CARTOGRAPHY_KANDJI_TOKEN",),
    ),
    "keycloak": _module(
        "keycloak",
        addresses=(_address("keycloak_url", required=True),),
        flags=(
            _flag("keycloak_client_id", pattern=ANY_VALUE),
            _flag("keycloak_realm", default="master"),
        ),
        fixed_argv=("--keycloak-client-secret-env-var=CARTOGRAPHY_KEYCLOAK_CLIENT_SECRET",),
        required_env=("CARTOGRAPHY_KEYCLOAK_CLIENT_SECRET",),
    ),
    "salesforce": _module(
        "salesforce",
        addresses=(_address("salesforce_login_url", default="https://login.salesforce.com"),),
        flags=(
            _flag("salesforce_client_id"),
            _flag("salesforce_username", pattern=ANY_VALUE),
        ),
        fixed_argv=(
            "--salesforce-client-secret-env-var=CARTOGRAPHY_SALESFORCE_CLIENT_SECRET",
            "--salesforce-private-key-env-var=CARTOGRAPHY_SALESFORCE_PRIVATE_KEY",
        ),
        optional_env=("CARTOGRAPHY_SALESFORCE_CLIENT_SECRET", "CARTOGRAPHY_SALESFORCE_PRIVATE_KEY"),
    ),
    "kubernetes": _module(
        "kubernetes",
        flags=(
            _flag("managed_kubernetes"),
            FlagSpec(
                name="gke_clusters",
                flag="--gke-cluster",
                type=STRING_LIST,
                description=(
                    "GKE clusters (projects/PROJECT/locations/LOCATION/clusters/NAME) read with Google"
                    " application default credentials, in addition to the kubeconfig."
                ),
            ),
            _flag("gke_endpoint", type=ENUM, default="dns", choices=("dns", "private", "public")),
            _flag("gke_impersonate_service_account", pattern=ANY_VALUE),
        ),
        fixed_argv=("--k8s-kubeconfig=/etc/cartography/kube.config",),
        optional_env=(*_AWS_OPTIONAL_ENV, *_GOOGLE_OPTIONAL_ENV),
        env_mappings=(*_AWS_ENV_MAPPINGS, *_GOOGLE_ENV_MAPPINGS),
    ),
    "jumpcloud": _module(
        "jumpcloud",
        flags=(_flag("jumpcloud_org_id"),),
        fixed_argv=("--jumpcloud-api-key-env-var=CARTOGRAPHY_JUMPCLOUD_API_KEY",),
        required_env=("CARTOGRAPHY_JUMPCLOUD_API_KEY",),
    ),
    "lastpass": _module(
        "lastpass",
        fixed_argv=(
            "--lastpass-cid-env-var=CARTOGRAPHY_LASTPASS_CID",
            "--lastpass-provhash-env-var=CARTOGRAPHY_LASTPASS_PROVHASH",
        ),
        required_env=("CARTOGRAPHY_LASTPASS_CID", "CARTOGRAPHY_LASTPASS_PROVHASH"),
    ),
    "bigfix": _module(
        "bigfix",
        addresses=(_address("bigfix_root_url", required=True),),
        flags=(_flag("bigfix_username", pattern=ANY_VALUE),),
        fixed_argv=("--bigfix-password-env-var=CARTOGRAPHY_BIGFIX_PASSWORD",),
        required_env=("CARTOGRAPHY_BIGFIX_PASSWORD",),
        # An operator's file for a private CA, read by requests. The flag for it has no way to be left out.
        optional_env=("CARTOGRAPHY_BIGFIX_CA_BUNDLE",),
        env_mappings=(("CARTOGRAPHY_BIGFIX_CA_BUNDLE", "REQUESTS_CA_BUNDLE"),),
        unsupported_flags=("--bigfix-ca-bundle",),
    ),
    "duo": _module(
        "duo",
        addresses=(_address("duo_api_hostname", required=True),),
        fixed_argv=(
            "--duo-api-key-env-var=CARTOGRAPHY_DUO_API_KEY",
            "--duo-api-secret-env-var=CARTOGRAPHY_DUO_API_SECRET",
        ),
        required_env=("CARTOGRAPHY_DUO_API_KEY", "CARTOGRAPHY_DUO_API_SECRET"),
    ),
    "workday": _module(
        "workday",
        addresses=(_address("workday_api_url", required=True),),
        flags=(_flag("workday_api_login", pattern=ANY_VALUE),),
        fixed_argv=("--workday-api-password-env-var=CARTOGRAPHY_WORKDAY_API_PASSWORD",),
        required_env=("CARTOGRAPHY_WORKDAY_API_PASSWORD",),
    ),
    "scaleway": _module(
        "scaleway",
        flags=(_flag("scaleway_org"), _flag("scaleway_access_key")),
        fixed_argv=("--scaleway-secret-key-env-var=CARTOGRAPHY_SCALEWAY_SECRET_KEY",),
        required_env=("CARTOGRAPHY_SCALEWAY_SECRET_KEY",),
    ),
    "semgrep": _module(
        "semgrep",
        flags=(_flag("semgrep_dependency_ecosystems"),),
        fixed_argv=(
            "--semgrep-app-token-env-var=CARTOGRAPHY_SEMGREP_APP_TOKEN",
            "--semgrep-oss-source=/etc/cartography/reports/semgrep",
        ),
        optional_env=("CARTOGRAPHY_SEMGREP_APP_TOKEN",),
    ),
    "sentry": _module(
        "sentry",
        addresses=(_address("sentry_host", default="https://sentry.io"),),
        flags=(_flag("sentry_org"),),
        fixed_argv=("--sentry-token-env-var=CARTOGRAPHY_SENTRY_TOKEN",),
        required_env=("CARTOGRAPHY_SENTRY_TOKEN",),
    ),
    "snipeit": _module(
        "snipeit",
        addresses=(_address("snipeit_base_uri", required=True),),
        flags=(_flag("snipeit_tenant_id"),),
        fixed_argv=("--snipeit-token-env-var=CARTOGRAPHY_SNIPEIT_TOKEN",),
        required_env=("CARTOGRAPHY_SNIPEIT_TOKEN",),
    ),
    "socketdev": _module(
        "socketdev",
        fixed_argv=("--socketdev-token-env-var=CARTOGRAPHY_SOCKETDEV_TOKEN",),
        required_env=("CARTOGRAPHY_SOCKETDEV_TOKEN",),
    ),
    "tailscale": _module(
        "tailscale",
        addresses=(_address("tailscale_base_url", default="https://api.tailscale.com/api/v2"),),
        flags=(_flag("tailscale_org", pattern=ANY_VALUE),),
        fixed_argv=(
            "--tailscale-token-env-var=CARTOGRAPHY_TAILSCALE_TOKEN",
            "--tailscale-oauth-client-id-env-var=CARTOGRAPHY_TAILSCALE_OAUTH_CLIENT_ID",
            "--tailscale-oauth-client-secret-env-var=CARTOGRAPHY_TAILSCALE_OAUTH_CLIENT_SECRET",
        ),
        optional_env=(
            "CARTOGRAPHY_TAILSCALE_TOKEN",
            "CARTOGRAPHY_TAILSCALE_OAUTH_CLIENT_ID",
            "CARTOGRAPHY_TAILSCALE_OAUTH_CLIENT_SECRET",
        ),
    ),
    "jamf": _module(
        "jamf",
        addresses=(_address("jamf_base_uri", required=True),),
        flags=(_flag("jamf_user", pattern=ANY_VALUE),),
        fixed_argv=("--jamf-password-env-var=CARTOGRAPHY_JAMF_PASSWORD",),
        required_env=("CARTOGRAPHY_JAMF_PASSWORD",),
    ),
    "pagerduty": _module(
        "pagerduty",
        flags=(_flag("pagerduty_request_timeout", type=NUMBER),),
        fixed_argv=("--pagerduty-api-key-env-var=CARTOGRAPHY_PAGERDUTY_API_KEY",),
        required_env=("CARTOGRAPHY_PAGERDUTY_API_KEY",),
    ),
    "docker_scout": _module(
        "docker_scout",
        fixed_argv=("--docker-scout-source=/etc/cartography/reports/docker-scout",),
    ),
    "trivy": _module(
        "trivy",
        description="Trivy image scan results, from a directory or S3.",
        # An s3:// source is read with the AWS SDK's own credentials.
        addresses=(_address("trivy_source", default="/etc/cartography/reports/trivy"),),
        optional_env=_AWS_OPTIONAL_ENV,
        env_mappings=_AWS_ENV_MAPPINGS,
    ),
    "syft": _module("syft", fixed_argv=("--syft-source=/etc/cartography/reports/syft",)),
    "aibom": _module("aibom", fixed_argv=("--aibom-source=/etc/cartography/reports/aibom",)),
    "ubuntu": _module(
        "ubuntu",
        addresses=(_address("ubuntu_security_api_url"),),
        fixed_argv=("--ubuntu-security-enabled",),
    ),
    "sentinelone": _module(
        "sentinelone",
        addresses=(_address("sentinelone_api_url", required=True),),
        flags=(
            _flag("sentinelone_account_ids"),
            _flag("sentinelone_site_ids"),
        ),
        fixed_argv=("--sentinelone-api-token-env-var=CARTOGRAPHY_SENTINELONE_API_TOKEN",),
        required_env=("CARTOGRAPHY_SENTINELONE_API_TOKEN",),
    ),
    "tenable": _module(
        "tenable",
        addresses=(_address("tenable_url"),),
        flags=(
            _flag("tenable_tenant_id"),
            _flag("tenable_findings_lookback_days", type=NUMBER, default=180, min_value=1),
        ),
        fixed_argv=(
            "--tenable-access-key-env-var=CARTOGRAPHY_TENABLE_ACCESS_KEY",
            "--tenable-secret-key-env-var=CARTOGRAPHY_TENABLE_SECRET_KEY",
        ),
        required_env=("CARTOGRAPHY_TENABLE_ACCESS_KEY", "CARTOGRAPHY_TENABLE_SECRET_KEY"),
    ),
    "cve_metadata": _module(
        "cve_metadata",
        flags=(_flag("cve_metadata_src", type=STRING_LIST, choices=("nvd", "epss", "kev", "vulnrichment", "euvd")),),
        fixed_argv=("--cve-metadata-nist-api-key-env-var=CARTOGRAPHY_NIST_NVD_TOKEN",),
        optional_env=("CARTOGRAPHY_NIST_NVD_TOKEN",),
        description="CVE metadata enrichment, from every source by default; run after CVE-producing modules.",
    ),
    "slack": _module(
        "slack",
        flags=(_flag("slack_teams"), _flag("slack_channels_memberships", type=BOOLEAN)),
        fixed_argv=("--slack-token-env-var=CARTOGRAPHY_SLACK_TOKEN",),
        required_env=("CARTOGRAPHY_SLACK_TOKEN",),
    ),
    "spacelift": _module(
        "spacelift",
        addresses=(_address("spacelift_api_endpoint", required=True),),
        flags=(
            _flag("spacelift_ec2_ownership_aws_profile", pattern=ANY_VALUE),
            _flag("spacelift_ec2_ownership_s3_bucket"),
            _flag("spacelift_ec2_ownership_s3_prefix", pattern=ANY_VALUE),
        ),
        fixed_argv=(
            "--spacelift-api-token-env-var=CARTOGRAPHY_SPACELIFT_API_TOKEN",
            "--spacelift-api-key-id-env-var=CARTOGRAPHY_SPACELIFT_API_KEY_ID",
            "--spacelift-api-key-secret-env-var=CARTOGRAPHY_SPACELIFT_API_KEY_SECRET",
        ),
        optional_env=(
            "CARTOGRAPHY_SPACELIFT_API_TOKEN",
            "CARTOGRAPHY_SPACELIFT_API_KEY_ID",
            "CARTOGRAPHY_SPACELIFT_API_KEY_SECRET",
            *_AWS_OPTIONAL_ENV,
        ),
        env_mappings=_AWS_ENV_MAPPINGS,
    ),
    "workos": _module(
        "workos",
        flags=(_flag("workos_client_id"),),
        fixed_argv=("--workos-apikey-env-var=CARTOGRAPHY_WORKOS_API_KEY",),
        required_env=("CARTOGRAPHY_WORKOS_API_KEY",),
    ),
    "subimage": _module(
        "subimage",
        addresses=(
            _address("subimage_tenant_url", required=True),
            _address("subimage_authkit_url", default="https://auth.subimage.io"),
        ),
        fixed_argv=(
            "--subimage-client-id-env-var=CARTOGRAPHY_SUBIMAGE_CLIENT_ID",
            "--subimage-client-secret-env-var=CARTOGRAPHY_SUBIMAGE_CLIENT_SECRET",
        ),
        required_env=("CARTOGRAPHY_SUBIMAGE_CLIENT_ID", "CARTOGRAPHY_SUBIMAGE_CLIENT_SECRET"),
    ),
    "vercel": _module(
        "vercel",
        addresses=(_address("vercel_base_url", default="https://api.vercel.com"),),
        flags=(_flag("vercel_team_id"),),
        fixed_argv=("--vercel-token-env-var=CARTOGRAPHY_VERCEL_TOKEN",),
        required_env=("CARTOGRAPHY_VERCEL_TOKEN",),
    ),
    "circleci": _module(
        "circleci",
        addresses=(_address("circleci_base_url", default="https://circleci.com/api/v2"),),
        flags=(_flag("circleci_project_slugs", pattern=ANY_VALUE),),
        fixed_argv=("--circleci-token-env-var=CARTOGRAPHY_CIRCLECI_TOKEN",),
        required_env=("CARTOGRAPHY_CIRCLECI_TOKEN",),
    ),
    "ontology": _module(
        "ontology",
        flags=(_flag("ontology_users_source"), _flag("ontology_devices_source")),
    ),
    "bitbucket": _module(
        "bitbucket",
        flags=(
            _flag("bitbucket_workspaces"),
            _flag("bitbucket_auth_method", type=ENUM, default="token", choices=("token", "oauth")),
            _flag("bitbucket_oauth_client_id"),
        ),
        fixed_argv=(
            "--bitbucket-token-env-var=CARTOGRAPHY_BITBUCKET_TOKEN",
            "--bitbucket-oauth-client-secret-env-var=CARTOGRAPHY_BITBUCKET_OAUTH_CLIENT_SECRET",
            "--bitbucket-oauth-refresh-token-env-var=CARTOGRAPHY_BITBUCKET_OAUTH_REFRESH_TOKEN",
        ),
        optional_env=(
            "CARTOGRAPHY_BITBUCKET_TOKEN",
            "CARTOGRAPHY_BITBUCKET_OAUTH_CLIENT_SECRET",
            "CARTOGRAPHY_BITBUCKET_OAUTH_REFRESH_TOKEN",
        ),
    ),
    "huntress": _module(
        "huntress",
        addresses=(_address("huntress_base_uri"),),
        fixed_argv=(
            "--huntress-api-key-env-var=CARTOGRAPHY_HUNTRESS_API_KEY",
            "--huntress-api-secret-env-var=CARTOGRAPHY_HUNTRESS_API_SECRET",
        ),
        required_env=("CARTOGRAPHY_HUNTRESS_API_KEY", "CARTOGRAPHY_HUNTRESS_API_SECRET"),
    ),
    "miradore": _module(
        "miradore",
        addresses=(_address("miradore_base_uri"),),
        flags=(_flag("miradore_site_name"),),
        fixed_argv=("--miradore-api-key-env-var=CARTOGRAPHY_MIRADORE_API_KEY",),
        required_env=("CARTOGRAPHY_MIRADORE_API_KEY",),
    ),
    "opsgenie": _module(
        "opsgenie",
        addresses=(_address("opsgenie_api_url", default="https://api.opsgenie.com"),),
        flags=(_flag("opsgenie_request_timeout", type=NUMBER, default=60, min_value=1),),
        fixed_argv=("--opsgenie-api-key-env-var=CARTOGRAPHY_OPSGENIE_API_KEY",),
        required_env=("CARTOGRAPHY_OPSGENIE_API_KEY",),
    ),
    "jira": _module(
        "jira",
        addresses=(_address("jira_site_url"),),
        flags=(
            _flag("jira_cloud_id"),
            _flag("jira_email", pattern=ANY_VALUE),
        ),
        fixed_argv=("--jira-api-token-env-var=CARTOGRAPHY_JIRA_API_TOKEN",),
        required_env=("CARTOGRAPHY_JIRA_API_TOKEN",),
    ),
    "zoom": _module(
        "zoom",
        flags=(
            _flag("zoom_account_id"),
            _flag("zoom_client_id"),
            _flag("zoom_sections", pattern=r"[a-z_,]+"),
            _flag("zoom_lookback_days", type=NUMBER, default=7, min_value=1, max_value=30),
            _flag("zoom_request_limit", type=NUMBER, default=100000, min_value=1),
        ),
        fixed_argv=("--zoom-client-secret-env-var=CARTOGRAPHY_ZOOM_CLIENT_SECRET",),
        required_env=("CARTOGRAPHY_ZOOM_CLIENT_SECRET",),
    ),
    "langsmith": _module(
        "langsmith",
        addresses=(
            _address("langsmith_api_url", default="https://api.smith.langchain.com"),
            _address("langsmith_host_api_url", default="https://api.host.langchain.com"),
        ),
        flags=(_flag("langsmith_org_id"),),
        fixed_argv=("--langsmith-pat-env-var=CARTOGRAPHY_LANGSMITH_PAT",),
        required_env=("CARTOGRAPHY_LANGSMITH_PAT",),
    ),
    "notion": _module(
        "notion",
        fixed_argv=("--notion-config-env-var=CARTOGRAPHY_NOTION_CONFIG",),
        required_env=("CARTOGRAPHY_NOTION_CONFIG",),
    ),
    "sentra": _module(
        "sentra",
        addresses=(_address("sentra_api_url"),),
        fixed_argv=("--sentra-api-key-env-var=CARTOGRAPHY_SENTRA_API_KEY",),
        required_env=("CARTOGRAPHY_SENTRA_API_KEY",),
    ),
    "wiz": _module(
        "wiz",
        addresses=(
            _address("wiz_graphql_url", required=True),
            _address("wiz_auth_url", default="https://auth.app.wiz.io/oauth/token"),
        ),
        flags=(
            _flag("wiz_tenant_id"),
            _flag("wiz_project_ids", pattern=_ID_LIST),
            _flag(
                "wiz_lookback_days",
                type=NUMBER,
                min_value=1,
                description="Fetch only recent issue and finding updates; skips cleanup of older records.",
            ),
        ),
        fixed_argv=(
            "--wiz-client-id-env-var=CARTOGRAPHY_WIZ_CLIENT_ID",
            "--wiz-client-secret-env-var=CARTOGRAPHY_WIZ_CLIENT_SECRET",
        ),
        required_env=("CARTOGRAPHY_WIZ_CLIENT_ID", "CARTOGRAPHY_WIZ_CLIENT_SECRET"),
    ),
    "orca": _module(
        "orca",
        addresses=(_address("orca_api_endpoint", required=True),),
        fixed_argv=("--orca-api-token-env-var=CARTOGRAPHY_ORCA_API_TOKEN",),
        required_env=("CARTOGRAPHY_ORCA_API_TOKEN",),
    ),
    "supabase": _module(
        "supabase",
        addresses=(_address("supabase_base_url", default="https://api.supabase.com"),),
        flags=(_flag("supabase_organizations", pattern=_ID_LIST),),
        fixed_argv=("--supabase-access-token-env-var=CARTOGRAPHY_SUPABASE_ACCESS_TOKEN",),
        required_env=("CARTOGRAPHY_SUPABASE_ACCESS_TOKEN",),
    ),
    "neon": _module(
        "neon",
        addresses=(_address("neon_base_url", default="https://console.neon.tech/api/v2"),),
        flags=(_flag("neon_org_ids", pattern=_ID_LIST),),
        fixed_argv=("--neon-api-key-env-var=CARTOGRAPHY_NEON_API_KEY",),
        required_env=("CARTOGRAPHY_NEON_API_KEY",),
    ),
    "railway": _module(
        "railway",
        addresses=(_address("railway_base_url", default="https://backboard.railway.com/graphql/v2"),),
        flags=(_flag("railway_workspace_id"),),
        fixed_argv=("--railway-token-env-var=CARTOGRAPHY_RAILWAY_TOKEN",),
        required_env=("CARTOGRAPHY_RAILWAY_TOKEN",),
    ),
    "netlify": _module(
        "netlify",
        addresses=(_address("netlify_base_url", default="https://api.netlify.com/api/v1"),),
        flags=(_flag("netlify_account_slug"),),
        fixed_argv=("--netlify-token-env-var=CARTOGRAPHY_NETLIFY_TOKEN",),
        required_env=("CARTOGRAPHY_NETLIFY_TOKEN",),
    ),
    "modal": _module(
        "modal",
        flags=(_flag("modal_token_id"), _flag("modal_environments", pattern=_ID_LIST)),
        fixed_argv=("--modal-token-secret-env-var=CARTOGRAPHY_MODAL_TOKEN_SECRET",),
        required_env=("CARTOGRAPHY_MODAL_TOKEN_SECRET",),
    ),
    "snowflake": _module(
        "snowflake",
        flags=(
            _flag("snowflake_account", pattern=r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)?"),
            _flag("snowflake_user", pattern=ANY_VALUE),
            _flag("snowflake_role", pattern=ANY_VALUE),
            _flag("snowflake_warehouse", pattern=ANY_VALUE),
            _flag("snowflake_databases", pattern=ANY_VALUE),
        ),
        fixed_argv=(
            "--snowflake-pat-env-var=CARTOGRAPHY_SNOWFLAKE_PAT",
            "--snowflake-private-key-env-var=CARTOGRAPHY_SNOWFLAKE_PRIVATE_KEY",
            "--snowflake-private-key-passphrase-env-var=CARTOGRAPHY_SNOWFLAKE_PRIVATE_KEY_PASSPHRASE",
        ),
        optional_env=(
            "CARTOGRAPHY_SNOWFLAKE_PAT",
            "CARTOGRAPHY_SNOWFLAKE_PRIVATE_KEY",
            "CARTOGRAPHY_SNOWFLAKE_PRIVATE_KEY_PASSPHRASE",
        ),
    ),
    "zendesk": _module(
        "zendesk",
        flags=(_flag("zendesk_subdomain", pattern=r"[A-Za-z0-9-]+"),),
        fixed_argv=("--zendesk-oauth-token-env-var=CARTOGRAPHY_ZENDESK_OAUTH_TOKEN",),
        required_env=("CARTOGRAPHY_ZENDESK_OAUTH_TOKEN",),
    ),
    "bbot": _module("bbot", fixed_argv=("--bbot-source=/etc/cartography/reports/bbot",)),
    "zizmor": _module(
        "zizmor",
        fixed_argv=("--zizmor-source=/etc/cartography/reports/zizmor",),
        description="Cartography zizmor findings, from the repository mapping YAML in the fixed report directory.",
    ),
    "onepassword": _module(
        "onepassword",
        fixed_argv=("--onepassword-source=/etc/cartography/reports/onepassword",),
        description="1Password collector snapshots from the fixed report directory.",
    ),
    "analysis": _module(
        "analysis",
        fixed_argv=("--analysis-job-directory=/etc/cartography/analysis",),
        description="Runs analysis jobs from the fixed mounted analysis directory.",
    ),
    "baseten": _module(
        "baseten",
        flags=(
            _flag(
                "baseten_skip_cleanup",
                type=BOOLEAN,
                description="Keep nodes Baseten no longer returns, for a key that can't see the whole organization.",
            ),
        ),
        fixed_argv=("--baseten-api-key-env-var=CARTOGRAPHY_BASETEN_API_KEY",),
        required_env=("CARTOGRAPHY_BASETEN_API_KEY",),
    ),
    "datadog": _module(
        "datadog",
        # Becomes https://api.<site>.
        addresses=(_address("datadog_site", default="datadoghq.com"),),
        fixed_argv=(
            "--datadog-api-key-env-var=CARTOGRAPHY_DATADOG_API_KEY",
            "--datadog-app-key-env-var=CARTOGRAPHY_DATADOG_APP_KEY",
        ),
        # The CLI refuses a named variable that is empty, so both are needed.
        required_env=("CARTOGRAPHY_DATADOG_API_KEY", "CARTOGRAPHY_DATADOG_APP_KEY"),
        description="Datadog access governance, with an API key and an application key.",
    ),
    "devin": _module(
        "devin",
        addresses=(_address("devin_api_url", default="https://api.devin.ai"),),
        flags=(_flag("devin_enterprise_id", description="Required. A stable name for the enterprise in the graph."),),
        fixed_argv=("--devin-api-key-env-var=CARTOGRAPHY_DEVIN_API_KEY",),
        required_env=("CARTOGRAPHY_DEVIN_API_KEY",),
    ),
    "fireworks": _module(
        "fireworks",
        flags=(_flag("fireworks_account_id", description="Required. Without it nothing is synced."),),
        fixed_argv=("--fireworks-apikey-env-var=CARTOGRAPHY_FIREWORKS_API_KEY",),
        required_env=("CARTOGRAPHY_FIREWORKS_API_KEY",),
    ),
    "fivetran": _module(
        "fivetran",
        flags=(_flag("fivetran_account_id", description="Required."),),
        fixed_argv=(
            "--fivetran-api-key-env-var=CARTOGRAPHY_FIVETRAN_API_KEY",
            "--fivetran-api-secret-env-var=CARTOGRAPHY_FIVETRAN_API_SECRET",
        ),
        required_env=("CARTOGRAPHY_FIVETRAN_API_KEY", "CARTOGRAPHY_FIVETRAN_API_SECRET"),
    ),
    "hex": _module(
        "hex",
        addresses=(_address("hex_api_url", default="https://app.hex.tech"),),
        flags=(_flag("hex_workspace_id", description="Fail unless the token is for this workspace."),),
        fixed_argv=("--hex-api-token-env-var=CARTOGRAPHY_HEX_API_TOKEN",),
        required_env=("CARTOGRAPHY_HEX_API_TOKEN",),
    ),
    "oci_registry": _module(
        "oci_registry",
        addresses=(_address("oci_registry_url", required=True),),
        flags=(
            _flag("oci_registry_username", pattern=ANY_VALUE, description="Omit for anonymous access."),
            _flag(
                "oci_registry_repositories",
                pattern=r"[a-z0-9._/,-]+",
                description="Comma-separated repositories. Required when the registry has no catalog.",
            ),
        ),
        fixed_argv=("--oci-registry-password-env-var=CARTOGRAPHY_OCI_REGISTRY_PASSWORD",),
        optional_env=("CARTOGRAPHY_OCI_REGISTRY_PASSWORD",),
        description="Images in any OCI registry; run before the modules whose containers use them.",
    ),
    "pylon": _module(
        "pylon",
        # Without one, cartography picks the region the token is for.
        addresses=(_address("pylon_base_url"),),
        fixed_argv=("--pylon-api-token-env-var=CARTOGRAPHY_PYLON_API_TOKEN",),
        required_env=("CARTOGRAPHY_PYLON_API_TOKEN",),
    ),
    "sweet": _module(
        "sweet",
        addresses=(_address("sweet_api_url", default="https://eapi.sweet.security"),),
        flags=(
            _flag("sweet_tenant_id", description="Required. A stable name for the tenant in the graph."),
            _flag(
                "sweet_min_score",
                type=NUMBER,
                min_value=0,
                max_value=10,
                description="Lowest score of the vulnerabilities to sync, as a whole number. Default: all.",
            ),
        ),
        fixed_argv=(
            "--sweet-api-key-env-var=CARTOGRAPHY_SWEET_API_KEY",
            "--sweet-api-secret-env-var=CARTOGRAPHY_SWEET_API_SECRET",
        ),
        required_env=("CARTOGRAPHY_SWEET_API_KEY", "CARTOGRAPHY_SWEET_API_SECRET"),
    ),
    "trufflehog": _module(
        "trufflehog",
        fixed_argv=("--trufflehog-source=/etc/cartography/reports/trufflehog",),
        description="TruffleHog image scan results, from the fixed report directory.",
    ),
    "zitadel": _module(
        "zitadel",
        addresses=(_address("zitadel_url", required=True),),
        fixed_argv=("--zitadel-token-env-var=CARTOGRAPHY_ZITADEL_TOKEN",),
        required_env=("CARTOGRAPHY_ZITADEL_TOKEN",),
    ),
}


def module_enabled(module: str, enabled_modules: list[str]) -> bool:
    """Whether the operator's allowlist lets ``module`` run; empty allows all."""
    return not enabled_modules or module in ALWAYS_ENABLED_MODULES or module in enabled_modules


def _validate_flag_value(spec: FlagSpec, value: object) -> str | None:
    """Return an error string when ``value`` is not acceptable for ``spec``."""
    if spec.type == BOOLEAN:
        if not isinstance(value, bool):
            return f"param '{spec.name}' must be a boolean"
        return None
    if spec.type == NUMBER:
        if isinstance(value, bool) or not isinstance(value, int):
            return f"param '{spec.name}' must be an integer"
        if spec.min_value is not None and value < spec.min_value:
            return f"param '{spec.name}' must be >= {spec.min_value}"
        if spec.max_value is not None and value > spec.max_value:
            return f"param '{spec.name}' must be <= {spec.max_value}"
        return None
    if spec.type == STRING_LIST:
        if not isinstance(value, list) or not value:
            return f"param '{spec.name}' must be a non-empty list of strings"
        for item in value:
            if not isinstance(item, str) or not item:
                return f"param '{spec.name}' must contain only non-empty strings"
            if not _VALUE_RE.fullmatch(item):
                return f"param '{spec.name}' contains characters outside the allowed set"
            if spec.choices and item not in spec.choices:
                return f"param '{spec.name}' values must be one of {sorted(spec.choices)}"
        return None
    # STRING / ENUM
    if not isinstance(value, str) or not value:
        return f"param '{spec.name}' must be a non-empty string"
    if not _VALUE_RE.fullmatch(value):
        return f"param '{spec.name}' contains characters outside the allowed set"
    if spec.type == ENUM and value not in spec.choices:
        return f"param '{spec.name}' must be one of {sorted(spec.choices)}"
    if spec.type == STRING and not re.fullmatch(spec.pattern or DEFAULT_STRING_PATTERN, value):
        return f"param '{spec.name}' does not match the allowed pattern"
    return None


def validate_module_params(module: str, params: dict[str, object]) -> list[str]:
    """Validate a module run's params against the registry; [] means valid."""
    spec = MODULE_REGISTRY.get(module)
    if spec is None:
        return [f"unknown cartography module '{module}' (known: {sorted(MODULE_REGISTRY)})"]
    errors: list[str] = []
    flags_by_name = {flag.name: flag for flag in spec.flags}
    addresses = {address.name: address for address in spec.addresses}
    for name, value in params.items():
        if module == "oci_registry" and name == OCI_REGISTRY_ID:
            if not isinstance(value, str) or not re.fullmatch(OCI_REGISTRY_ID_PATTERN, value):
                errors.append(f"module '{module}': '{OCI_REGISTRY_ID}' must be a registry ID")
            continue
        if module == "oci_registry" and OCI_REGISTRY_ID in params and name in OCI_REGISTRY_SCOPE_PARAMS:
            errors.append(f"module '{module}': '{name}' is configured by the registry profile")
            continue
        flag = flags_by_name.get(name)
        if name in addresses:
            errors.append(
                f"module '{module}': '{name}' is a setting of the cartography worker, not a param;"
                f" set {addresses[name].env} there and remove it here"
            )
            continue
        if flag is None:
            allowed = sorted(flags_by_name) if flags_by_name else "none"
            errors.append(f"module '{module}' does not allow param '{name}' (allowed: {allowed})")
            continue
        error = _validate_flag_value(flag, value)
        if error is not None:
            errors.append(f"module '{module}': {error}")
    return errors


def _emitted_flags(spec: CartographyModuleSpec, params: dict[str, object]) -> list[tuple[FlagSpec, object]]:
    """The flags a run emits, with their values (param, else registry default)."""
    emitted: list[tuple[FlagSpec, object]] = []
    for flag in spec.flags:
        value = params.get(flag.name, flag.default)
        if value is None or value is False:
            continue
        emitted.append((flag, value))
    return emitted


def _replaced_env(emitted: list[tuple[FlagSpec, object]]) -> set[str]:
    return {name for flag, _ in emitted for name in flag.replaces_env}


def build_module_argv(module: str, params: dict[str, object]) -> list[str]:
    """Build the cartography argv for one validated module run.

    Raises ``ValueError`` when validation fails — callers must not pass the
    result of an unvalidated config to a subprocess.
    """
    errors = validate_module_params(module, params)
    if errors:
        raise ValueError("; ".join(errors))
    spec = MODULE_REGISTRY[module]
    emitted = _emitted_flags(spec, params)
    replaced = _replaced_env(emitted)
    # Exactly one sync stage per subprocess: create-indexes and analysis are
    # their own registry modules users place as stages, so parallel module
    # runs never repeat them or run analysis mid-ingestion.
    argv = [f"--selected-modules={module}"]
    argv.extend(token for token in spec.fixed_argv if token.partition("=")[2] not in replaced)
    for flag, value in emitted:
        if flag.type == BOOLEAN:
            argv.append(flag.flag)
        elif flag.type == STRING_LIST:
            # Validated above, or the registry's own default.
            argv.extend(f"{flag.flag}={item}" for item in cast(list[str], value))
        elif isinstance(value, (int, str)) and not isinstance(value, bool):
            # Validation (or the trusted registry default) guarantees the type
            # matches the flag; values always join the flag in one token.
            argv.append(f"{flag.flag}={value}")
        argv.extend(flag.with_argv)
    return argv


def module_address_argv(module: str, environ: Mapping[str, str]) -> list[str]:
    """The argv naming the services of one module, from the worker's environment.

    A required address that is not set is left out: ``module_env`` lists it as a
    required variable. Raises ``ValueError`` for one that is not usable.
    """
    argv: list[str] = []
    for address in MODULE_REGISTRY[module].addresses:
        value = environ.get(address.env) or address.default
        if value is None:
            continue
        if not _VALUE_RE.fullmatch(value):
            raise ValueError(f"{address.env} contains characters outside the allowed set")
        argv.append(f"{address.flag}={value}")
    return argv


def module_env(module: str, params: dict[str, object]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return the ``(required, optional)`` worker env vars of one module run.

    A run's emitted flags add the credentials their authentication needs and
    drop the module credentials it replaces, so the scrubbed subprocess env
    matches the argv ``build_module_argv`` builds for the same params.
    """
    spec = MODULE_REGISTRY[module]
    emitted = _emitted_flags(spec, params)
    replaced = _replaced_env(emitted)
    required = [name for name in spec.required_env if name not in replaced]
    required.extend(address.env for address in spec.addresses if address.required)
    for flag, _ in emitted:
        required.extend(name for name in flag.requires_env if name not in required)
    optional = [name for name in spec.optional_env if name not in replaced and name not in required]
    return tuple(required), tuple(optional)
