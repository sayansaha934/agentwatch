from pathlib import Path

import pytest

from agentwatch.core.event import Action, Decision, Mode
from agentwatch.core.policy import Policy
from agentwatch.policyfile import (
    PolicyFileError,
    default_policy_text,
    load_policy_file,
    parse_policy_text,
)

VALID = """\
format: 1
mode: monitor
default: allow
rules:
  - id: allow-build
    description: Let agents write build output
    actions: [write, delete]
    paths: ["${PROJECT}/build/**"]
    decision: allow
  - id: protect-ssh
    actions: [read, write, delete]
    paths: ["~/.ssh/**"]
    decision: deny
    message: SSH keys are off limits to agents.
"""


def _errors(text: str) -> list[str]:
    with pytest.raises(PolicyFileError) as info:
        parse_policy_text(text, source="rules.yaml")
    return info.value.errors


def test_valid_policy_parses_into_core_policy() -> None:
    policy = parse_policy_text(VALID)
    assert policy.mode is Mode.MONITOR
    assert policy.default is Decision.ALLOW
    assert [r.id for r in policy.rules] == ["allow-build", "protect-ssh"]
    assert policy.rules[1].actions == frozenset({Action.READ, Action.WRITE, Action.DELETE})
    assert policy.rules[1].message == "SSH keys are off limits to agents."


def test_compiled_form_loads_in_core_without_yaml() -> None:
    policy = parse_policy_text(VALID)
    assert Policy.from_dict(policy.to_dict()) == policy


def test_load_policy_file_reads_from_disk(tmp_path: Path) -> None:
    file = tmp_path / "rules.yaml"
    file.write_text(VALID)
    assert load_policy_file(str(file)) == parse_policy_text(VALID)


def test_missing_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(PolicyFileError, match=r"missing\.yaml"):
        load_policy_file(str(tmp_path / "missing.yaml"))


def test_typo_in_field_name_is_rejected_not_ignored() -> None:
    errors = _errors(VALID.replace("    decision: deny", "    decsion: deny"))
    assert any("rule 2 (protect-ssh)" in e and "decsion" in e for e in errors), errors


def test_unknown_action_names_the_rule_and_lists_valid_actions() -> None:
    errors = _errors(VALID.replace("[read, write, delete]", "[raed]"))
    assert errors == [
        "rules.yaml: rule 2 (protect-ssh): actions.0: Input should be 'read', 'write', 'delete' or 'exec'"
    ]


def test_bad_pattern_is_rejected() -> None:
    errors = _errors(VALID.replace("~/.ssh/**", "~/.ssh**"))
    assert any("rule 2 (protect-ssh): paths" in e and "whole path segment" in e for e in errors), errors


def test_unknown_variable_is_rejected() -> None:
    errors = _errors(VALID.replace("${PROJECT}", "${REPO}"))
    assert any("rule 1 (allow-build)" in e and "unknown variable" in e for e in errors), errors


def test_duplicate_rule_ids_are_rejected() -> None:
    errors = _errors(VALID.replace("id: allow-build", "id: protect-ssh"))
    assert any("duplicate rule id 'protect-ssh'" in e for e in errors), errors


@pytest.mark.parametrize("bad_id", ["Protect SSH", "-leading-dash", "x" * 65])
def test_rule_ids_must_be_short_lowercase_slugs(bad_id: str) -> None:
    errors = _errors(VALID.replace("id: protect-ssh", f'id: "{bad_id}"'))
    assert any("rule 2" in e and "id" in e for e in errors), errors


def test_duplicate_yaml_key_is_rejected_with_line_number() -> None:
    text = VALID.replace("    decision: deny\n", "    decision: deny\n    decision: allow\n")
    errors = _errors(text)
    assert len(errors) == 1
    assert "duplicate key 'decision'" in errors[0]
    assert "line 14" in errors[0]  # the second `decision:` key


def test_yaml_syntax_error_reports_line() -> None:
    errors = _errors("format: 1\nrules: [\n")
    assert errors[0].startswith("rules.yaml: invalid YAML")
    assert "line" in errors[0]


def test_empty_file_is_rejected() -> None:
    assert _errors("") == ["rules.yaml: file is empty"]


def test_top_level_must_be_mapping() -> None:
    assert _errors("- a\n- b\n") == ["rules.yaml: top level must be a mapping of policy settings"]


def test_mode_and_default_are_required() -> None:
    errors = _errors("format: 1\nrules: []\n")
    assert "rules.yaml: mode: Field required" in errors
    assert "rules.yaml: default: Field required" in errors


def test_unsupported_format_is_rejected() -> None:
    errors = _errors(VALID.replace("format: 1", "format: 2"))
    assert any(e.startswith("rules.yaml: format:") for e in errors), errors


def test_all_errors_are_reported_together() -> None:
    text = VALID.replace("[write, delete]", "[wrte]").replace("decision: deny", "decision: block")
    assert len(_errors(text)) == 2


def test_default_policy_is_valid_and_starts_in_monitor_mode() -> None:
    policy = parse_policy_text(default_policy_text())
    assert policy.mode is Mode.MONITOR
    assert policy.default is Decision.ALLOW


@pytest.mark.parametrize(
    "path",
    [
        "~/.ssh/id_rsa",
        "~/.aws/credentials",
        "~/.config/gcloud/application_default_credentials.json",
        "~/.kube/config",
    ],
)
def test_default_policy_flags_credential_reads(path: str, tmp_path: Path) -> None:
    home = tmp_path.resolve()
    verdict = parse_policy_text(default_policy_text()).evaluate(
        Action.READ, path, cwd=str(home), home=str(home)
    )
    assert verdict.decision is Decision.DENY, path
    assert verdict.enforced is False  # monitor mode until the admin switches to enforce


def test_default_policy_flags_env_file_but_not_example(tmp_path: Path) -> None:
    home = tmp_path.resolve()
    policy = parse_policy_text(default_policy_text())
    secret = policy.evaluate(Action.READ, "app/.env", cwd=str(home), home=str(home))
    example = policy.evaluate(Action.READ, "app/.env.example", cwd=str(home), home=str(home))
    assert secret.decision is Decision.DENY
    assert example.decision is Decision.ALLOW


def test_default_policy_allows_normal_project_work(tmp_path: Path) -> None:
    home = tmp_path.resolve()
    project = home / "code" / "app"
    (project / ".git").mkdir(parents=True)
    policy = parse_policy_text(default_policy_text())
    for action in (Action.READ, Action.WRITE, Action.DELETE):
        verdict = policy.evaluate(action, "src/main.py", cwd=str(project), home=str(home))
        assert verdict.decision is Decision.ALLOW, action
