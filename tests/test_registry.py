import importlib.metadata
import pathlib
import re
import subprocess
import sys

import pytest

import generate_module_docs
from seizu_cartography_worker_plugin.contract_check import module_registry_flags
from seizu_cartography_worker_plugin.registry import (
    ALWAYS_ENABLED_MODULES,
    CARTOGRAPHY_VERSION,
    MODULE_REGISTRY,
    FlagSpec,
    _validate_flag_value,
    build_module_argv,
    module_address_argv,
    module_env,
    parse_enabled_modules,
    validate_module_params,
)

_ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, []),
        ("", []),
        ("aws,github", ["aws", "github"]),
        (" aws, github ,,aws ", ["aws", "github"]),
    ],
)
def test_parse_enabled_modules(raw: str | None, expected: list[str]) -> None:
    assert parse_enabled_modules(raw) == expected


def test_cve_argv_contains_selected_modules_and_fixed_flags() -> None:
    # Exactly one sync stage per subprocess: create-indexes and analysis are
    # separate registry modules placed as their own stages, never repeated
    # per module.
    argv = build_module_argv("cve", {})
    assert argv == [
        "--selected-modules=cve",
        "--cve-enabled",
        "--cve-api-key-env-var=CARTOGRAPHY_NIST_NVD_TOKEN",
    ]


def test_structural_stages_are_registered_and_always_enabled() -> None:
    assert ALWAYS_ENABLED_MODULES <= set(MODULE_REGISTRY)
    assert build_module_argv("create-indexes", {}) == ["--selected-modules=create-indexes"]
    assert build_module_argv("analysis", {}) == [
        "--selected-modules=analysis",
        "--analysis-job-directory=/etc/cartography/analysis",
    ]


def test_aws_defaults_apply_sync_all_profiles() -> None:
    argv = build_module_argv("aws", {})
    assert "--aws-sync-all-profiles" in argv
    assert "--permission-relationships-file=/etc/cartography/permission_relationships.yaml" in argv


def test_aws_boolean_false_omits_flag() -> None:
    argv = build_module_argv("aws", {"aws_sync_all_profiles": False})
    assert "--aws-sync-all-profiles" not in argv


def test_string_value_joins_flag_in_single_token() -> None:
    argv = build_module_argv("aws", {"aws_requested_syncs": "ec2,s3"})
    assert "--aws-requested-syncs=ec2,s3" in argv
    # The value never becomes its own argv token.
    assert "ec2,s3" not in argv


def test_credential_env_var_names_are_fixed_constants() -> None:
    argv = build_module_argv("crowdstrike", {})
    assert "--crowdstrike-client-id-env-var=CARTOGRAPHY_CROWDSTRIKE_CLIENT_ID" in argv
    assert "--crowdstrike-client-secret-env-var=CARTOGRAPHY_CROWDSTRIKE_CLIENT_SECRET" in argv


def test_oci_registry_argv_gets_username_from_worker_settings() -> None:
    assert module_address_argv(
        "oci_registry",
        {"CARTOGRAPHY_OCI_REGISTRY_URL": "https://registry.example", "CARTOGRAPHY_OCI_REGISTRY_USERNAME": "inventory"},
    ) == ["--oci-registry-url=https://registry.example", "--oci-registry-username=inventory"]
    assert validate_module_params("oci_registry", {"oci_registry_username": "other"})


def test_repeatable_string_list_emits_one_flag_per_value() -> None:
    argv = build_module_argv("cve_metadata", {"cve_metadata_src": ["nvd", "epss"]})
    assert "--cve-metadata-src=nvd" in argv
    assert "--cve-metadata-src=epss" in argv
    assert validate_module_params("cve_metadata", {"cve_metadata_src": ["invalid"]})


def test_unknown_module_rejected() -> None:
    errors = validate_module_params("not-a-module", {})
    assert errors and "unknown cartography module" in errors[0]


def test_unknown_param_rejected() -> None:
    errors = validate_module_params("cve", {"neo4j_uri": "bolt://evil:7687"})
    assert errors and "does not allow param" in errors[0]


@pytest.mark.parametrize(
    "value",
    [
        "ec2 --bogus",  # space → separate-token attempt
        "ec2\n--bogus",  # newline
        "ec2;rm",  # shell metachar (belt and suspenders; there is no shell)
        'ec2"',  # quote
        "ec2$HOME",  # env expansion chars
        "",  # empty
        123,  # wrong type
        True,  # wrong type
    ],
)
def test_string_param_injection_values_rejected(value: str) -> None:
    errors = validate_module_params("aws", {"aws_requested_syncs": value})
    assert errors


def test_okta_org_id_pattern_enforced() -> None:
    assert validate_module_params("okta", {"okta_org_id": "acme.okta-1"}) == []
    assert validate_module_params("okta", {"okta_org_id": "acme org"})
    assert validate_module_params("okta", {"okta_org_id": "acme/../etc"})


def test_boolean_param_requires_bool() -> None:
    errors = validate_module_params("aws", {"aws_sync_all_profiles": "true"})
    assert errors and "must be a boolean" in errors[0]


def test_build_module_argv_raises_on_invalid_config() -> None:
    with pytest.raises(ValueError):
        build_module_argv("aws", {"aws_requested_syncs": "ec2 --bogus"})
    with pytest.raises(ValueError):
        build_module_argv("nope", {})


def test_registry_entries_are_well_formed() -> None:
    assert len(MODULE_REGISTRY) == 84
    for name, spec in MODULE_REGISTRY.items():
        assert spec.name == name
        assert spec.description
        assert all(token.startswith("--") for token in spec.fixed_argv)
        assert all(env.startswith("CARTOGRAPHY_") and env.upper() == env for env in spec.required_env)
        assert all(env.startswith("CARTOGRAPHY_") and env.upper() == env for env in spec.optional_env)
        flag_env = {env for flag in spec.flags for env in (*flag.requires_env, *flag.replaces_env)}
        assert all(env.startswith("CARTOGRAPHY_") and env.upper() == env for env in flag_env)
        declared_env = set(spec.required_env) | set(spec.optional_env) | flag_env
        mappings = dict(spec.env_mappings)
        assert set(mappings) <= declared_env
        assert all(source.startswith("CARTOGRAPHY_") for source in mappings)
        aliases = dict(spec.env_aliases)
        assert set(aliases) <= declared_env
        assert all(alias.startswith("CARTOGRAPHY_") for names in aliases.values() for alias in names)
        for token in (*spec.fixed_argv, *(token for flag in spec.flags for token in flag.with_argv)):
            assert token.startswith("--")
            option, _, value = token.partition("=")
            if option.endswith("-env-var"):
                assert value in declared_env
            if any(part in option for part in ("-file", "-kubeconfig", "-source", "-directory")):
                assert value.startswith("/")
        for flag in spec.flags:
            assert flag.flag.startswith("--")
            assert flag.type in ("boolean", "number", "string", "enum", "string_list")
        # Every module builds a valid default argv.
        argv = build_module_argv(name, {})
        assert argv[0] == f"--selected-modules={name}"


def test_unsupported_flags_are_never_emitted() -> None:
    emitted = module_registry_flags()
    for name, spec in MODULE_REGISTRY.items():
        assert not set(spec.unsupported_flags) & emitted[name], name
    assert MODULE_REGISTRY["azure"].unsupported_flags == ("--azure-access-token-env-var",)
    assert set(MODULE_REGISTRY["microsoft"].unsupported_flags) == {
        "--microsoft-delegated-auth",
        "--microsoft-access-token-env-var",
    }


def test_okta_oauth_service_app_replaces_the_api_key() -> None:
    params: dict[str, object] = {"okta_org_id": "acme", "okta_client_id": "0oa1"}
    argv = build_module_argv("okta", params)
    assert "--okta-client-id=0oa1" in argv
    assert "--okta-private-key-env-var=CARTOGRAPHY_OKTA_PRIVATE_KEY" in argv
    # Cartography rejects the private key without a client ID, and a key and
    # an API key together, so neither appears in the other's run.
    assert not any(token.startswith("--okta-api-key-env-var") for token in argv)
    assert module_env("okta", params) == (("CARTOGRAPHY_OKTA_PRIVATE_KEY",), ())

    default_argv = build_module_argv("okta", {"okta_org_id": "acme"})
    assert "--okta-api-key-env-var=CARTOGRAPHY_OKTA_API_KEY" in default_argv
    assert not any(token.startswith("--okta-private-key-env-var") for token in default_argv)
    assert module_env("okta", {}) == (("CARTOGRAPHY_OKTA_API_KEY",), ())


def test_anthropic_federation_uses_the_fixed_token_path_instead_of_the_api_key() -> None:
    params: dict[str, object] = {
        "anthropic_federation_rule_id": "fdrl_1",
        "anthropic_organization_id": "org",
        "anthropic_service_account_id": "svac_1",
    }
    argv = build_module_argv("anthropic", params)
    assert "--anthropic-identity-token-file=/var/run/secrets/cartography/anthropic/token" in argv
    assert not any(token.startswith("--anthropic-apikey-env-var") for token in argv)
    assert module_env("anthropic", params) == ((), ("CARTOGRAPHY_ANTHROPIC_COMPLIANCE_API_KEY",))
    assert not any(token.startswith("--anthropic-identity-token-file") for token in build_module_argv("anthropic", {}))


def test_bigfix_reads_a_private_ca_from_the_variable_requests_uses() -> None:
    spec = MODULE_REGISTRY["bigfix"]
    assert dict(spec.env_mappings) == {"CARTOGRAPHY_BIGFIX_CA_BUNDLE": "REQUESTS_CA_BUNDLE"}
    assert "CARTOGRAPHY_BIGFIX_CA_BUNDLE" in module_env("bigfix", {})[1]


def test_datadogs_site_is_an_address() -> None:
    assert module_address_argv("datadog", {}) == ["--datadog-site=datadoghq.com"]
    assert validate_module_params("datadog", {"datadog_site": "evil.example"})


def test_gke_clusters_repeat_one_flag_per_cluster() -> None:
    argv = build_module_argv(
        "kubernetes",
        {"gke_clusters": ["projects/p/locations/l/clusters/a", "projects/p/locations/l/clusters/b"]},
    )
    assert "--gke-cluster=projects/p/locations/l/clusters/a" in argv
    assert "--gke-cluster=projects/p/locations/l/clusters/b" in argv
    assert "--gke-endpoint=dns" in argv
    assert validate_module_params("kubernetes", {"gke_endpoint": "anywhere"})


@pytest.mark.parametrize(
    ("module", "param", "value"),
    [
        ("aws", "aws_tagging_api_cleanup_batch", 0),
        ("zoom", "zoom_lookback_days", 31),
        ("zoom", "zoom_lookback_days", 0),
        ("wiz", "wiz_lookback_days", 0),
        ("opsgenie", "opsgenie_request_timeout", 0),
    ],
)
def test_numeric_bounds_match_the_cli(module: str, param: str, value: int) -> None:
    assert validate_module_params(module, {param: value})


def test_addresses_come_from_the_worker_and_never_from_params() -> None:
    assert module_address_argv("wiz", {"CARTOGRAPHY_WIZ_GRAPHQL_URL": "https://api.eu1.app.wiz.io/graphql"}) == [
        "--wiz-graphql-url=https://api.eu1.app.wiz.io/graphql",
        "--wiz-auth-url=https://auth.app.wiz.io/oauth/token",
    ]
    # Set but empty, as compose passes an unset variable, means the default.
    assert module_address_argv("gitlab", {"CARTOGRAPHY_GITLAB_URL": ""}) == ["--gitlab-url=https://gitlab.com"]
    assert "CARTOGRAPHY_WIZ_GRAPHQL_URL" in module_env("wiz", {})[0]
    (error,) = validate_module_params("wiz", {"wiz_auth_url": "https://evil.example"})
    assert "set CARTOGRAPHY_WIZ_AUTH_URL there" in error
    with pytest.raises(ValueError, match="CARTOGRAPHY_GITLAB_URL"):
        module_address_argv("gitlab", {"CARTOGRAPHY_GITLAB_URL": "https://a b"})


def test_trivy_reads_its_reports_from_where_the_worker_says() -> None:
    default = "--trivy-source=/etc/cartography/reports/trivy"
    assert module_address_argv("trivy", {}) == [default]
    assert module_address_argv("trivy", {"CARTOGRAPHY_TRIVY_SOURCE": ""}) == [default]
    assert module_address_argv("trivy", {"CARTOGRAPHY_TRIVY_SOURCE": "s3://reports/trivy/"}) == [
        "--trivy-source=s3://reports/trivy/"
    ]
    # The source is given once: never by the fixed argv as well.
    assert build_module_argv("trivy", {}) == ["--selected-modules=trivy"]
    (error,) = validate_module_params("trivy", {"trivy_source": "s3://elsewhere/"})
    assert "set CARTOGRAPHY_TRIVY_SOURCE there" in error
    # S3 credentials reach the run, under the names the SDK reads.
    assert module_env("trivy", {})[0] == ()
    assert "CARTOGRAPHY_AWS_REGION" in module_env("trivy", {})[1]
    assert dict(MODULE_REGISTRY["trivy"].env_mappings)["CARTOGRAPHY_AWS_REGION"] == "AWS_REGION"


def test_no_param_names_an_address() -> None:
    """A name that looks like one belongs in ``addresses``: credentials are sent there."""
    looks_like_one = re.compile(r"(^|_)(url|uri|host|hostname|endpoint|domain|server|address|site)$")
    named = {
        flag.name
        for spec in MODULE_REGISTRY.values()
        for flag in spec.flags
        if flag.type != "enum" and looks_like_one.search(flag.name)
    }
    assert named == set()
    for spec in MODULE_REGISTRY.values():
        assert not {flag.name for flag in spec.flags} & {address.name for address in spec.addresses}


@pytest.mark.parametrize(
    ("module", "param", "value"),
    [
        ("snowflake", "snowflake_account", "x.a.evil.example/"),
        ("snowflake", "snowflake_account", "org-account/@evil.example"),
        ("zendesk", "zendesk_subdomain", "evil.example/"),
        ("okta", "okta_org_id", "evil.example/"),
        ("oci_registry", "oci_registry_repositories", "team/app@evil.example"),
    ],
)
def test_params_built_into_a_hostname_cannot_change_the_host(module: str, param: str, value: str) -> None:
    assert validate_module_params(module, {param: value})


def test_a_param_without_a_pattern_cannot_hold_url_characters() -> None:
    flag = FlagSpec(name="new_param", flag="--new-param", type="string")
    assert _validate_flag_value(flag, "team-a.b_c:1,2") is None
    for value in ("evil.example/", "a@evil.example", "evil.example#", "evil.example?x", "a\\b"):
        assert _validate_flag_value(flag, value)


def test_every_default_is_a_value_the_form_can_save() -> None:
    for name, spec in MODULE_REGISTRY.items():
        defaults: dict[str, object] = {flag.name: flag.default for flag in spec.flags if flag.default is not None}
        assert validate_module_params(name, defaults) == [], name


@pytest.mark.parametrize("account", ["MYORG-ACCOUNT", "MYORG.MY_ACCOUNT"])
def test_snowflake_account_forms_are_allowed(account: str) -> None:
    assert validate_module_params("snowflake", {"snowflake_account": account}) == []


def test_the_package_the_registry_and_the_checked_image_name_one_release() -> None:
    version = importlib.metadata.version("seizu-cartography-worker-plugin")
    assert re.fullmatch(re.escape(CARTOGRAPHY_VERSION) + r"(\.\d+)?", version)
    dockerfile = (_ROOT / "contract" / "Dockerfile").read_text(encoding="utf-8")
    assert f"FROM ghcr.io/cartography-cncf/cartography:{CARTOGRAPHY_VERSION}@sha256:" in dockerfile


def test_the_module_docs_are_current() -> None:
    assert generate_module_docs.PATH.read_text(encoding="utf-8") == generate_module_docs.render(), "run `make docs`"


@pytest.mark.parametrize("module", ["registry", "payloads", "contract_check"])
def test_what_the_worker_imports_needs_only_the_standard_library(module: str) -> None:
    code = (
        f"import sys, seizu_cartography_worker_plugin.{module};"
        "print([m for m in ('pydantic', 'temporalio', 'reporting') if m in sys.modules])"
    )
    completed = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert completed.stdout.strip() == "[]"
