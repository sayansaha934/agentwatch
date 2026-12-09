import json
from pathlib import Path
from typing import Any

import pytest

from agentwatch.core.builtin import BUILTIN_POLICY
from agentwatch.core.event import Action, Decision, Mode
from agentwatch.core.policy import Policy, PolicyError, Verdict


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path.resolve() / "home" / "dev"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_rsa").write_text("secret")
    return home


@pytest.fixture
def project(home: Path) -> Path:
    project = home / "code" / "app"
    (project / ".git").mkdir(parents=True)
    (project / "build").mkdir()
    (project / "src").mkdir()
    return project


def _rule(
    rule_id: str, actions: list[str], paths: list[str], decision: str, message: str = ""
) -> dict[str, Any]:
    return {"id": rule_id, "actions": actions, "paths": paths, "decision": decision, "message": message}


def _policy(rules: list[dict[str, Any]], *, mode: str = "enforce", default: str = "allow") -> Policy:
    return Policy.from_dict({"format": 1, "revision": "7", "mode": mode, "default": default, "rules": rules})


# The Week 1 request: "Also block anything reading ~/.ssh, and let the build folder through."
WEEK1_RULES = [
    _rule("allow-build", ["write", "delete"], ["${PROJECT}/build/**"], "allow"),
    _rule("protect-ssh", ["read", "write", "delete"], ["~/.ssh/**"], "deny", "SSH keys are off limits."),
    _rule("project-files", ["read", "write"], ["${PROJECT}/**"], "allow"),
]


class TestWeek1Scenario:
    @pytest.fixture
    def policy(self) -> Policy:
        # Writes outside the project are denied by default; the build folder is let through explicitly.
        rules = [
            *WEEK1_RULES[:2],
            _rule("review-project-writes", ["write", "delete"], ["${PROJECT}/**"], "deny"),
        ]
        return _policy([*rules, WEEK1_RULES[2]], default="deny")

    def test_reading_ssh_key_is_blocked(self, policy: Policy, project: Path, home: Path) -> None:
        verdict = policy.evaluate(Action.READ, "~/.ssh/id_rsa", cwd=str(project), home=str(home))
        assert verdict.decision is Decision.DENY
        assert verdict.rule_id == "protect-ssh"
        assert verdict.message == "SSH keys are off limits."
        assert verdict.blocked

    def test_writing_build_output_is_allowed(self, policy: Policy, project: Path, home: Path) -> None:
        verdict = policy.evaluate(Action.WRITE, "build/out/app.js", cwd=str(project), home=str(home))
        assert verdict.decision is Decision.ALLOW
        assert verdict.rule_id == "allow-build"

    def test_writing_other_project_files_still_needs_review(
        self, policy: Policy, project: Path, home: Path
    ) -> None:
        verdict = policy.evaluate(Action.WRITE, "src/main.py", cwd=str(project), home=str(home))
        assert verdict.rule_id == "review-project-writes"
        assert verdict.decision is Decision.DENY

    def test_escaping_build_folder_with_dot_dot_hits_ssh_rule(
        self, policy: Policy, project: Path, home: Path
    ) -> None:
        verdict = policy.evaluate(Action.READ, "build/../../../.ssh/id_rsa", cwd=str(project), home=str(home))
        assert verdict.rule_id == "protect-ssh"
        assert verdict.path == str(home / ".ssh" / "id_rsa")

    def test_symlink_from_build_folder_into_ssh_is_blocked(
        self, policy: Policy, project: Path, home: Path
    ) -> None:
        (project / "build" / "keys").symlink_to(home / ".ssh")
        verdict = policy.evaluate(
            Action.WRITE, "build/keys/authorized_keys", cwd=str(project), home=str(home)
        )
        assert verdict.rule_id == "protect-ssh"
        assert verdict.blocked


def test_first_matching_rule_wins(project: Path, home: Path) -> None:
    policy = _policy(
        [
            _rule("allow-one", ["read"], ["${PROJECT}/src/ok.py"], "allow"),
            _rule("deny-src", ["read"], ["${PROJECT}/src/**"], "deny"),
        ]
    )
    assert policy.evaluate(Action.READ, "src/ok.py", cwd=str(project), home=str(home)).rule_id == "allow-one"
    assert (
        policy.evaluate(Action.READ, "src/other.py", cwd=str(project), home=str(home)).rule_id == "deny-src"
    )


def test_default_decision_applies_when_no_rule_matches(project: Path, home: Path) -> None:
    policy = _policy([_rule("protect-ssh", ["read"], ["~/.ssh/**"], "deny")], default="deny")
    verdict = policy.evaluate(Action.READ, "/etc/hosts", cwd=str(project), home=str(home))
    assert verdict.decision is Decision.DENY
    assert verdict.rule_id is None
    assert "default" in verdict.message


def test_rule_applies_only_to_its_actions(project: Path, home: Path) -> None:
    policy = _policy([_rule("no-ssh-writes", ["write"], ["~/.ssh/**"], "deny")])
    assert policy.evaluate(Action.READ, "~/.ssh/id_rsa", cwd=str(project), home=str(home)).rule_id is None
    assert (
        policy.evaluate(Action.WRITE, "~/.ssh/id_rsa", cwd=str(project), home=str(home)).rule_id
        == "no-ssh-writes"
    )


def test_monitor_mode_records_deny_without_blocking(project: Path, home: Path) -> None:
    policy = _policy([_rule("protect-ssh", ["read"], ["~/.ssh/**"], "deny")], mode="monitor")
    verdict = policy.evaluate(Action.READ, "~/.ssh/id_rsa", cwd=str(project), home=str(home))
    assert verdict.decision is Decision.DENY
    assert verdict.mode is Mode.MONITOR
    assert verdict.enforced is False
    assert verdict.blocked is False


def test_ignore_case_catches_other_casing(project: Path, home: Path) -> None:
    policy = _policy([_rule("protect-ssh", ["read"], ["~/.ssh/**"], "deny")])
    upper = "~/.SSH/id_rsa"
    caught = policy.evaluate(Action.READ, upper, cwd=str(project), home=str(home), ignore_case=True)
    missed = policy.evaluate(Action.READ, upper, cwd=str(project), home=str(home), ignore_case=False)
    assert caught.rule_id == "protect-ssh"
    assert missed.rule_id is None


def test_round_trip_through_dict_and_file(tmp_path: Path) -> None:
    policy = _policy(WEEK1_RULES, mode="monitor")
    assert Policy.from_dict(policy.to_dict()) == policy
    file = tmp_path / "policy.compiled.json"
    file.write_text(json.dumps(policy.to_dict()))
    assert Policy.load(str(file)) == policy


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"format": 2}, "format"),
        ({"mode": "block"}, "mode"),
        ({"default": "maybe"}, "default"),
        ({"rules": "nope"}, "rules"),
        ({"rules": [_rule("r", ["teleport"], ["/x"], "deny")]}, "teleport"),
        ({"rules": [_rule("r", [], ["/x"], "deny")]}, "actions"),
        ({"rules": [_rule("r", ["read"], [], "deny")]}, "paths"),
        ({"rules": [_rule("r", ["read"], ["/a/**b"], "deny")]}, "whole path segment"),
        ({"rules": [_rule("r", ["read"], ["relative/**"], "deny")]}, "must start with"),
        (
            {"rules": [_rule("r", ["read"], ["/x"], "deny"), _rule("r", ["read"], ["/y"], "deny")]},
            "duplicate",
        ),
    ],
)
def test_from_dict_rejects_bad_policies(change: dict[str, Any], error: str) -> None:
    data: dict[str, Any] = {"format": 1, "revision": "1", "mode": "enforce", "default": "allow", "rules": []}
    data.update(change)
    with pytest.raises(PolicyError, match=error):
        Policy.from_dict(data)


def test_load_reports_unreadable_json(tmp_path: Path) -> None:
    file = tmp_path / "broken.json"
    file.write_text("{not json")
    with pytest.raises(PolicyError, match=r"broken\.json"):
        Policy.load(str(file))


@pytest.mark.parametrize(
    "path",
    ["~/.ssh/id_rsa", "~/.aws/credentials", "~/.config/gcloud/creds.json", "~/.netrc", "${PROJECT}/.env"],
)
def test_builtin_policy_blocks_common_secrets(path: str, project: Path, home: Path) -> None:
    target = path.replace("${PROJECT}", str(project))
    verdict = BUILTIN_POLICY.evaluate(Action.READ, target, cwd=str(project), home=str(home))
    assert verdict.blocked, path


def test_builtin_policy_allows_normal_project_files(project: Path, home: Path) -> None:
    verdict = BUILTIN_POLICY.evaluate(Action.WRITE, "src/main.py", cwd=str(project), home=str(home))
    assert not verdict.blocked


def test_project_allow_rule_does_not_cover_home_when_home_is_a_dotfiles_repo(home: Path) -> None:
    (home / ".git").mkdir()
    (home / "secrets").mkdir()
    scratch = home / "scratch"
    scratch.mkdir()
    policy = _policy([_rule("project-files", ["read"], ["${PROJECT}/**"], "allow")], default="deny")
    verdict = policy.evaluate(Action.READ, "~/secrets/token", cwd=str(scratch), home=str(home))
    assert verdict.decision is Decision.DENY
    assert verdict.rule_id is None


# Searches (Grep, Glob) read every file under a folder, so a search of a parent
# folder must hit the rules for the folders inside it.


def _tree(policy: Policy, path: str, project: Path, home: Path) -> Verdict:
    return policy.evaluate_tree(Action.READ, path, cwd=str(project), home=str(home))


def test_search_of_home_is_denied_when_a_folder_inside_is_denied(project: Path, home: Path) -> None:
    verdict = _tree(_policy(WEEK1_RULES), str(home), project, home)
    assert (verdict.decision, verdict.rule_id) == (Decision.DENY, "protect-ssh")
    assert verdict.path == str(home)
    assert verdict.blocked


def test_search_of_the_denied_folder_itself_is_denied(project: Path, home: Path) -> None:
    verdict = _tree(_policy(WEEK1_RULES), str(home / ".ssh"), project, home)
    assert (verdict.decision, verdict.rule_id) == (Decision.DENY, "protect-ssh")


def test_search_of_root_is_denied(project: Path, home: Path) -> None:
    verdict = _tree(_policy(WEEK1_RULES), "/", project, home)
    assert verdict.rule_id == "protect-ssh"


def test_search_of_an_unrelated_folder_is_allowed(project: Path, home: Path) -> None:
    verdict = _tree(_policy(WEEK1_RULES), str(project / "src"), project, home)
    assert (verdict.decision, verdict.rule_id) == (Decision.ALLOW, "project-files")


def test_search_catches_wildcard_file_rules_inside_the_folder(project: Path, home: Path) -> None:
    policy = _policy([_rule("deny-pem", ["read"], ["${PROJECT}/certs/**/*.pem"], "deny")])
    verdict = _tree(policy, str(project), project, home)
    assert (verdict.decision, verdict.rule_id) == (Decision.DENY, "deny-pem")


def test_search_respects_an_earlier_allow_rule(project: Path, home: Path) -> None:
    rules = [
        _rule("allow-project", ["read"], ["${PROJECT}/**"], "allow"),
        _rule("deny-pem", ["read"], ["${PROJECT}/certs/*.pem"], "deny"),
    ]
    verdict = _tree(_policy(rules), str(project), project, home)
    assert (verdict.decision, verdict.rule_id) == (Decision.ALLOW, "allow-project")


def test_search_ignores_rules_for_other_actions(project: Path, home: Path) -> None:
    policy = _policy([_rule("no-write-keys", ["write"], ["~/.ssh/**"], "deny")])
    assert _tree(policy, str(home), project, home).decision is Decision.ALLOW


def test_search_does_not_treat_a_name_prefix_as_a_parent(project: Path, home: Path) -> None:
    # ~/.ss is a sibling name, not a parent of ~/.ssh.
    assert _tree(_policy(WEEK1_RULES), str(home / ".ss"), project, home).decision is Decision.ALLOW


def test_search_in_monitor_mode_records_deny_without_blocking(project: Path, home: Path) -> None:
    verdict = _tree(_policy(WEEK1_RULES, mode="monitor"), str(home), project, home)
    assert verdict.decision is Decision.DENY
    assert not verdict.blocked


def test_search_skips_anywhere_patterns(project: Path, home: Path) -> None:
    # `**/.env` could sit in any folder; denying every search for it would block all Greps.
    # The hook cannot see which files a search opens; the M6 sandbox closes this gap.
    policy = _policy([_rule("no-env", ["read"], ["**/.env"], "deny")])
    assert _tree(policy, str(project), project, home).decision is Decision.ALLOW
    assert _tree(policy, str(project / ".env"), project, home).decision is Decision.DENY
