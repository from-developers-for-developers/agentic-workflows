# SPDX-License-Identifier: GPL-3.0-or-later
"""``discover``, the project ``enabled`` switch, and the shipped ww skill."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from tests.workflow_helpers import start_after_init
from ww.cli import main
from ww.defaults import AGENT_INSTRUCTIONS, SKILLS
from ww.errors import ConfigurationError, StateError
from ww.extensions import Extension, ExtensionRegistry
from ww.project_config import ProjectConfig
from ww.service import WorkflowService
from ww.storage import Storage

WW_SKILL = SKILLS["ww"]
WORKFLOWS = """modes:
  - name: economy
    description:
      - Use as few tokens as possible.
      - Prefer short answers.
workflows:
  - name: task
    description: Implement a change.
    modes: [economy]
    steps:
      - work: Work.
  - name: bugfix
    steps:
      - fix: Fix.
"""


def _project(tmp_path: Path, config: dict[str, object] | None = None) -> Path:
    (tmp_path / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (tmp_path / "ww.json").write_text(json.dumps(config or {}), encoding="utf-8")
    return tmp_path


def _discover(root: Path, capsys: pytest.CaptureFixture[str], *flags: str) -> str:
    assert main(["--root", str(root), "discover", *flags]) == 0
    return capsys.readouterr().out


def test_discover_leaves_out_manual_workflows_but_start_runs_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    (root / "ww.yaml").write_text(
        WORKFLOWS + "  - name: hidden\n    manual: true\n    steps:\n      - go: Go.\n",
        encoding="utf-8",
    )

    page = _discover(root, capsys)
    report = json.loads(_discover(root, capsys, "--json"))
    assert "hidden" not in page
    assert [entry["name"] for entry in report["workflows"]] == ["task", "bugfix"]
    assert main(["--root", str(root), "workflows"]) == 0
    listed = {
        entry["name"]: entry["manual"]
        for entry in json.loads(capsys.readouterr().out)["workflows"]
    }
    assert listed["hidden"] is True and listed["task"] is False
    service = WorkflowService(Storage(root))
    assert service.start("hidden", "T-1", agent="codex").workflow == "hidden"


def test_discover_lists_choices_options_and_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(
        tmp_path,
        {
            "extensions": {
                "ww/git": {
                    "branch_name_formats": {
                        "default": "feature/{{ww.task.id}}",
                        "bugfix": "hotfix/{{ww.task.id}}",
                    }
                }
            }
        },
    )

    output = _discover(root, capsys)

    assert output.startswith(
        "# ww discover\n\nww is enabled for this project: every file change goes "
        "through it"
    )
    for expected in (
        "- task — [project: ww.yaml] Implement a change. Default modes: `economy`.",
        "- bugfix — [project: ww.yaml] No description.",
        "- `economy` — Use as few tokens as possible. Prefer short answers.",
        "- `ext/ww/git/modes:conventional-commits` — Write commit messages",
        "`single` (project default) — One session plays both manager and worker",
        "`auto` — The manager delegates each assignment to a worker agent",
        "`claudecode`",
        "or `custom:<name>`.",
        "[--runtime <single|auto>]",
        "[--model <model>]",
        "[--branch-strategy <default|bugfix>]",
        "./ww start [<task-id>] --workflow <workflow> --agent <agent> \\",
        '--requirements "<the user\'s requirements, normalized>" \\',
        '--description "<the task in one short line>" \\',
        "- Description: the task in one short line, at most 120 characters; "
        "`ww tasks` lists it.",
        "Square brackets denote optional arguments.",
        "./ww tasks",
        "./ww instruction <task-id> --role manager",
        "./ww status <task-id>",
        "./ww plan --workflow <workflow> --agent <agent>",
    ):
        assert expected in output, expected


def test_discover_json_carries_the_same_choices(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = json.loads(_discover(_project(tmp_path), capsys, "--json"))

    assert report["enabled"] is True
    assert report["workflows"] == [
        {
            "name": "task",
            "description": "Implement a change.",
            "source": "ww.yaml",
            "source_level": "project",
            "default_modes": ["economy"],
            "runtime": None,
            "inherits": None,
            "recommended_next_workflow": None,
            "delegation_requests": [],
        },
        {
            "name": "bugfix",
            "description": "",
            "source": "ww.yaml",
            "source_level": "project",
            "default_modes": [],
            "runtime": None,
            "inherits": None,
            "recommended_next_workflow": None,
            "delegation_requests": [],
        },
    ]
    assert [runtime["name"] for runtime in report["runtimes"]] == ["single", "auto"]
    assert [runtime["default"] for runtime in report["runtimes"]] == [True, False]
    assert [role["name"] for role in report["roles"]] == ["manager", "worker"]
    assert report["branch_strategies"] == []
    assert set(report["commands"]) == {
        "start",
        "tasks",
        "instruction",
        "status",
        "plan",
    }


def test_discover_without_branch_strategies_says_to_omit_the_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _discover(_project(tmp_path), capsys)

    assert "--branch-strategy" not in output
    assert "--project" not in output


def test_a_disabled_project_tells_agents_not_to_use_ww(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, {"enabled": False})
    # The workflow file is not even read once ww is disabled.
    (root / "ww.yaml").write_text("not: [valid", encoding="utf-8")

    output = _discover(root, capsys)
    report = json.loads(_discover(root, capsys, "--json"))

    assert output.startswith("# ww discover\n\n**ww is disabled for this project.**")
    assert "Do not use ww for this work" in output
    assert '"enabled": false' in output
    assert report == {"enabled": False, "message": report["message"]}
    assert "Do not use ww for this work" in report["message"]


def test_a_disabled_project_refuses_to_start(tmp_path: Path) -> None:
    root = _project(tmp_path, {"enabled": False})
    service = WorkflowService(Storage(root))

    with pytest.raises(StateError, match="ww is disabled for this project"):
        service.start("task", "TASK-1", agent="codex")
    assert not service.tasks.task_exists("TASK-1")


def test_an_on_request_project_lists_everything_but_says_to_wait_for_a_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, {"enabled": "on_request"})

    output = _discover(root, capsys)
    report = json.loads(_discover(root, capsys, "--json"))

    assert output.startswith(
        "# ww discover\n\n**ww is used here only on request: use it only when "
        "the user explicitly asks for ww"
    )
    assert "otherwise carry out the request without ww and do not ask." in output
    assert "When the user has asked for ww, choose a workflow" in output
    assert "ww is enabled for this project." not in output
    # The full catalog follows, so an explicit request can proceed.
    assert "- task — [project: ww.yaml] Implement a change." in output
    assert "./ww start [<task-id>] --workflow <workflow>" in output
    direct_work = output.split("## Direct work", 1)[1]
    assert "Only when the user has asked for ww; otherwise make the change" in (
        direct_work
    )
    assert report["enabled"] == "on_request"
    assert [workflow["name"] for workflow in report["workflows"]] == [
        "task",
        "bugfix",
    ]
    assert report["direct_work"]["guidance"].startswith("Only when the user has asked")


def test_an_enabled_project_says_nothing_about_requests(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, {"enabled": True})

    output = _discover(root, capsys)

    assert "only on request" not in output
    assert "Only when the user has asked for ww" not in output


def test_an_on_request_project_starts_a_task_when_asked(tmp_path: Path) -> None:
    root = _project(tmp_path, {"enabled": "on_request"})
    service = WorkflowService(Storage(root))

    service.start("task", "TASK-1", agent="codex")

    assert service.tasks.task_exists("TASK-1")


@pytest.mark.parametrize("enabled", [True, "on_request"])
def test_lookup_under_on_request_proceeds_only_for_an_explicit_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], enabled: object
) -> None:
    root = _project(tmp_path, {"enabled": enabled})
    arguments = ["--root", str(root), "lookup", "--agent", "codex"]

    assert main(arguments) == 0
    output = capsys.readouterr().out
    assert main([*arguments, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)

    note = "ww is used here only on request. Go on only if the user explicitly"
    assert (note in output) is (enabled == "on_request")
    assert report["on_request"] is (enabled == "on_request")


def test_discover_is_read_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)

    _discover(root, capsys)

    assert not (root / ".ww").exists()


def test_branch_strategies_come_only_from_configured_extensions(
    tmp_path: Path,
) -> None:
    def failing(_settings: object) -> tuple[str, ...]:
        raise RuntimeError("boom")

    naming = Extension("acme", "naming", branch_strategies=lambda s: ("a", "b"))
    broken = Extension("acme", "broken", branch_strategies=failing)
    quiet = Extension("acme", "quiet", branch_strategies=lambda s: ("never",))

    registry = ExtensionRegistry(
        tmp_path,
        (naming, quiet),
        ProjectConfig(extensions={"acme/naming": {"x": 1}}),
    )
    assert registry.branch_strategies() == ("a", "b")

    registry = ExtensionRegistry(
        tmp_path, (broken,), ProjectConfig(extensions={"acme/broken": {"x": 1}})
    )
    with pytest.raises(ConfigurationError, match="failed to report branch strategies"):
        registry.branch_strategies()
    with pytest.raises(TypeError, match="branch_strategies must be callable"):
        Extension("acme", "bad", branch_strategies="nope")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# The shipped skill and init
# --------------------------------------------------------------------------- #


def test_the_skill_and_instructions_send_agents_to_discover() -> None:
    assert WW_SKILL.startswith("---\nname: ww\ndescription: ")
    assert "./ww discover" in WW_SKILL
    assert "./ww discover" in AGENT_INSTRUCTIONS
    assert len(AGENT_INSTRUCTIONS.splitlines()) < 60


def test_the_skill_and_instructions_let_discover_decide_whether_to_use_ww() -> None:
    instructions = " ".join(AGENT_INSTRUCTIONS.split())
    skill = " ".join(WW_SKILL.split())
    description = WW_SKILL.split("\n")[2]

    assert "It says whether ww is used here" in instructions
    assert "before the first change, once per session" in instructions
    assert "Do not run it for questions, reviews" in instructions
    assert "A worker never runs `./ww discover`" in instructions
    assert "where `./ww discover` says ww is used by default" in description
    assert "used only on request and the user did not explicitly ask" in skill


def test_the_skill_and_instructions_analyse_the_request_before_discover() -> None:
    instructions = " ".join(AGENT_INSTRUCTIONS.split())
    skill = " ".join(WW_SKILL.split())

    analysis = instructions.index("first analyse it briefly")
    assert analysis < instructions.index("Only then run `./ww discover`")
    assert "the ticket or document it names" in instructions
    analysis = skill.index("1. Analyse the request briefly")
    assert analysis < skill.index("Then run `./ww discover` and read all of it")
    assert "such as a Jira ticket" in skill


def test_init_installs_the_skill_into_existing_agent_directories(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".codex").mkdir()
    kept = tmp_path / ".codex/skills/ww/SKILL.md"
    kept.parent.mkdir(parents=True)
    kept.write_text("custom", encoding="utf-8")

    assert main(["--root", str(tmp_path), "init", "--no-input", "--skills"]) == 0
    output = capsys.readouterr().out

    assert (tmp_path / ".claude/skills/ww/SKILL.md").read_text(encoding="utf-8") == (
        WW_SKILL
    )
    assert kept.read_text(encoding="utf-8") == "custom"
    assert not (tmp_path / ".cursor").exists()
    assert (tmp_path / ".claude/skills/noww/SKILL.md").read_text(
        encoding="utf-8"
    ) == SKILLS["noww"]
    # A directory set up before noww existed gains it; its ww skill is kept.
    assert (tmp_path / ".codex/skills/noww/SKILL.md").is_file()
    assert ".claude/skills/ww/SKILL.md" in output
    assert "install the ww skills" not in output


def test_init_without_skills_suggests_installing_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".claude").mkdir()

    assert main(["--root", str(tmp_path), "init", "--no-input"]) == 0
    output = capsys.readouterr().out

    assert not (tmp_path / ".claude/skills").exists()
    assert (
        f"Optionally install the ww skills ({', '.join(SKILLS)}) with "
        "`init --skills` for: .claude." in output
    )
    config = json.loads((tmp_path / "ww.json").read_text())
    assert config["enabled"] is True


@pytest.mark.parametrize(
    ("answer", "enabled"),
    [("", True), ("true", True), ("on_request", "on_request"), ("false", False)],
)
def test_init_asks_when_agents_use_ww_and_explains_each_value(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
    enabled: object,
) -> None:
    class InteractiveInput(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr("sys.stdin", InteractiveInput(f"{answer}\nuuid\n\ny\nnone\n"))

    assert main(["--root", str(tmp_path), "init"]) == 0
    output = capsys.readouterr().out

    assert "Choose when agents use ww in this project:" in output
    assert "true        by default, for requests that carry out project work" in (
        output
    )
    assert "on_request  only when the user explicitly asks for ww" in output
    assert "false       never" in output
    assert "Use ww [true/on_request/false] (true): " in output
    config = json.loads((tmp_path / "ww.json").read_text())
    assert config["enabled"] == enabled
    choices = json.loads((tmp_path / ".ww/init-choices.json").read_text())
    assert choices["enabled"] == enabled

    # The file now answers the question: a second run does not ask again.
    monkeypatch.setattr("sys.stdin", InteractiveInput(""))
    assert main(["--root", str(tmp_path), "init"]) == 0
    assert "Choose when agents use ww" not in capsys.readouterr().out


def test_init_asks_before_installing_each_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ww.cli.initialization import _skill_installs

    (tmp_path / ".claude").mkdir()
    (tmp_path / ".cursor").mkdir()
    prompts: list[str] = []

    def answer(prompt: str) -> str:
        # Answer by what is being asked, not by position: the order and the
        # number of agent directories both change as integrations are added.
        prompts.append(prompt)
        if ".claude/skills?" in prompt:
            return ""  # accept the default, which is yes for a directory here
        if "Create which?" in prompt:
            return "none"
        return "n"

    monkeypatch.setattr("builtins.input", answer)

    paths = _skill_installs(Storage(tmp_path), None, interactive=True)

    assert paths == tuple((".claude", name) for name in SKILLS)
    # A directory that exists is asked about on its own...
    question = f"Install the ww skills ({', '.join(SKILLS)}) into {{}}/skills? [Y/n]: "
    assert question.format(".claude") in prompts
    assert question.format(".cursor") in prompts
    # ...and every agent without one shares a single question.
    assert "Create which? (comma-separated, or none): " in prompts
    assert len(prompts) == 3
    assert _skill_installs(Storage(tmp_path), False, interactive=True) == ()


def test_init_offers_the_absent_agent_directories_in_one_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ww.cli.initialization import _known_agent_directories, _skill_installs

    prompts: list[str] = []

    def answer(prompt: str) -> str:
        prompts.append(prompt)
        return ".codex, .claude"

    monkeypatch.setattr("builtins.input", answer)

    paths = _skill_installs(Storage(tmp_path), None, interactive=True)

    # One question, not one per agent ww knows about.
    assert len(prompts) == 1
    assert len(_known_agent_directories(Storage(tmp_path))) > 1
    assert paths == tuple(
        (directory, name) for directory in (".codex", ".claude") for name in SKILLS
    )


def test_declining_every_agent_directory_takes_one_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ww.cli.initialization import _skill_installs

    prompts: list[str] = []

    def answer(prompt: str) -> str:
        prompts.append(prompt)
        return "n"

    monkeypatch.setattr("builtins.input", answer)

    assert _skill_installs(Storage(tmp_path), None, interactive=True) == ()
    assert len(prompts) == 1


def _answers(monkeypatch: pytest.MonkeyPatch, reply: str) -> list[str]:
    """Answer every init question with ``reply`` and record the questions."""
    prompts: list[str] = []

    def answer(prompt: str) -> str:
        prompts.append(prompt)
        return reply

    monkeypatch.setattr("builtins.input", answer)
    return prompts


@pytest.mark.parametrize(("reply", "installed"), [("", True), ("n", False)])
def test_a_newly_bundled_skill_is_offered_once_into_the_chosen_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: str, installed: bool
) -> None:
    from ww.cli.initialization import _skill_installs

    (tmp_path / ".claude").mkdir()
    # Yes for the existing .claude directory, none of the absent ones.
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: "none" if "Create which?" in prompt else "y",
    )
    bundled = tuple((".claude", name) for name in SKILLS)
    assert _skill_installs(Storage(tmp_path), None, interactive=True) == bundled

    # A later ww version bundles another skill.
    monkeypatch.setitem(SKILLS, "extra", "---\nname: extra\n---\n")
    prompts = _answers(monkeypatch, reply)
    installs = _skill_installs(Storage(tmp_path), None, interactive=True)

    # One question, about the skill only: the directories are remembered.
    assert prompts == ["ww now ships the `extra` skill. Install into .claude? [Y/n]: "]
    assert ((".claude", "extra") in installs) is installed
    # Either answer is remembered, so the next run asks nothing.
    prompts = _answers(monkeypatch, "y")
    assert _skill_installs(Storage(tmp_path), None, interactive=True) == installs
    assert prompts == []


def test_a_project_set_up_before_skills_were_remembered_is_asked_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ww.cli.initialization import _known_agent_directories, _skill_installs

    (tmp_path / ".claude/skills/ww").mkdir(parents=True)
    (tmp_path / ".claude/skills/ww/SKILL.md").write_text("ww", encoding="utf-8")
    choices = tmp_path / ".ww/init-choices.json"
    choices.parent.mkdir()
    agents = {
        name: name == ".claude" for name in _known_agent_directories(Storage(tmp_path))
    }
    choices.write_text(json.dumps({"agents": agents}), encoding="utf-8")
    monkeypatch.setitem(SKILLS, "extra", "---\nname: extra\n---\n")

    prompts = _answers(monkeypatch, "")
    installs = _skill_installs(Storage(tmp_path), None, interactive=True)

    # The installed ww skill counts as accepted; only the new one is asked.
    # The installed ww skill counts as accepted; only the others are asked.
    new = [name for name in SKILLS if name != "ww"]
    label = ", ".join(f"`{name}`" for name in new)
    plural = "s" if len(new) > 1 else ""
    assert prompts == [
        f"ww now ships the {label} skill{plural}. Install into .claude? [Y/n]: "
    ]
    assert installs == tuple((".claude", name) for name in SKILLS)


def test_the_permission_notice_is_shown_once_and_getting_started_until_a_workflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    init = ["--root", str(tmp_path), "init", "--no-input"]

    assert main(init) == 0
    first = capsys.readouterr().out
    assert "Allow ww to run without confirmation" in first
    assert "Getting started" in first

    (tmp_path / "ww.yaml").write_text(
        "workflows:\n  - name: task\n    steps:\n      - work: Work.\n",
        encoding="utf-8",
    )
    assert main(init) == 0
    second = capsys.readouterr().out
    assert "Allow ww to run without confirmation" not in second
    assert "Getting started" not in second
    # The documentation links and the next step always stay.
    assert "Documentation" in second
    assert "documentation/specification.md" in second
    for output in (first, second):
        assert output.rstrip().endswith(
            "Next steps\n\n"
            "  Run the ww-setup skill to set ww up for this project.\n"
            "  In Claude Code, for example, type /ww-setup."
        )


def test_discover_tells_agents_to_use_the_ticket_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _discover(_project(tmp_path), capsys)

    assert "[<task-id>] --workflow" in output
    assert "use it as the task ID so the task matches the issue" in output
    assert "use that key as the task ID" in WW_SKILL


def test_explicit_task_format_requires_an_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, {"task_format": "explicit"})
    (root / "ww.yaml").write_text(
        WORKFLOWS
        + """  - name: tracked
    steps:
      - create: Create the issue and return its key.
        variables:
          - task_id: The issue key.
      - work: Work.
  - name: parent
    steps:
      - split: Split.
        children:
          workflow: task
""",
        encoding="utf-8",
    )
    service = WorkflowService(Storage(root))

    output = _discover(root, capsys)
    assert "This project requires an explicit task ID" in output
    assert " start <task-id> --workflow" in output
    assert "[<task-id>]" not in output
    with pytest.raises(StateError, match="requires an explicit task ID"):
        service.start("task", None, agent="codex")
    assert service.start("task", "PROJ-7", agent="codex").task_id == "PROJ-7"
    request = service.start("tracked", None, agent="codex")
    assert request.task_id.startswith("REQUEST-")
    service.start("parent", "P", agent="codex")
    service.next("P")
    with pytest.raises(StateError, match="requires an explicit task ID"):
        service.add_child("P", None, "Part")
    assert service.add_child("P", "PROJ-8", "Part").id == "PROJ-8"


@pytest.mark.parametrize(
    ("task_format", "explicit"), [(None, False), ("explicit", True)]
)
def test_discover_json_states_whether_the_task_id_is_explicit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    task_format: str | None,
    explicit: bool,
) -> None:
    config = {"task_format": task_format} if task_format else {}
    root = _project(tmp_path, config)

    report = json.loads(_discover(root, capsys, "--json"))
    markdown = _discover(root, capsys)

    assert report["explicit_task_id"] is explicit
    # The Markdown renders from the structured fact and the JSON guidance.
    assert report["task_id"] in markdown
    assert (" start <task-id> --workflow" in markdown) is explicit
    assert ("[<task-id>] --workflow" in markdown) is not explicit


def test_discover_json_carries_the_concise_guidance_the_markdown_shows(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    report = json.loads(_discover(root, capsys, "--json"))
    markdown = _discover(root, capsys)

    for field in ("model_and_reasoning", "runtime_guidance", "modes_guidance"):
        assert report[field] in markdown
    assert "{default}" not in report["runtime_guidance"]
    for runtime in report["runtimes"]:
        assert runtime["description"].rstrip(".") in markdown


def test_the_project_may_choose_the_default_runtime(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, {"runtime": "auto"})
    service = WorkflowService(Storage(root))

    text = _discover(root, capsys)
    report = json.loads(_discover(root, capsys, "--json"))
    assert "`auto` (project default) — " in text
    assert "then the project default `auto`." in text
    assert [r["default"] for r in report["runtimes"]] == [False, True]

    defaulted = service.start("task", "T1", agent="codex")
    explicit = service.start("task", "T2", agent="codex", workflow_runtime="single")
    assert defaulted.workflow_runtime == "auto"
    assert explicit.workflow_runtime == "single"
    assert (
        main(
            [
                "--root",
                str(root),
                "start",
                "T3",
                "-w",
                "task",
                "-a",
                "codex",
                "--requirements",
                "x",
                "--description",
                "Test task.",
                "--role",
                "manager",
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["workflow_runtime"] == "auto"


def test_the_configured_runtime_must_exist(tmp_path: Path) -> None:
    root = _project(tmp_path, {"runtime": "cluster"})

    with pytest.raises(
        ConfigurationError, match="runtime must be one of: single, auto"
    ):
        WorkflowService(Storage(root)).start("task", "T1", agent="codex")


def _runtime_advice_project(tmp_path: Path) -> Path:
    (tmp_path / "ww.yaml").write_text(
        """
workflows:
  - name: plain
    description: Nothing is requested.
    steps:
      - develop: Implement it.

  - name: reviewed
    description: Cheap triage, careful review.
    steps:
      - triage: Sort the reports.
        model: cheapest
      - review: Review it properly.
        reasoning: high
""",
        encoding="utf-8",
    )
    return tmp_path


def test_discover_points_a_workflow_that_requests_workers_at_the_auto_runtime(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _discover(_runtime_advice_project(tmp_path), capsys)

    assert "`triage`, `review`" in output
    assert "Requests specific workers on `triage`, `review`; use `--runtime auto`" in (
        output
    )
    # The workflow that asks for nothing is left alone.
    plain = next(line for line in output.splitlines() if line.startswith("- plain"))
    assert "auto" not in plain


def test_discover_asks_for_a_deliberate_runtime_instead_of_the_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _discover(_runtime_advice_project(tmp_path), capsys)

    assert "Use `auto` when the workflow requests specific workers" in output
    assert "`single` when nothing is requested" in output


def test_discover_reports_worker_requests_as_data(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = json.loads(_discover(_runtime_advice_project(tmp_path), capsys, "--json"))

    requests = {
        workflow["name"]: workflow["delegation_requests"]
        for workflow in report["workflows"]
    }
    assert requests == {"plain": [], "reviewed": ["triage", "review"]}


def test_discover_describes_direct_work_instead_of_a_catchall(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _discover(_project(tmp_path), capsys)

    workflows, rest = output.split("## Direct work", 1)
    assert "catchall" not in output
    assert "## Changes no workflow covers" not in output
    assert "`catchall`" not in workflows
    for rule in (
        "Follow the first rule that fits; only the rule for new work that "
        "matches a workflow asks the operator",
        "1. Read-only work (a question, review or investigation) needs no task.",
        "2. The operator named a workflow, or said to just do it: do that.",
        "3. A request on a task with an open run: continue that run.",
        "4. Once this session has done direct work, every later change in it "
        "is direct work too.",
        "5. A follow-up on a task whose workflow run has finished",
        "6. A small change: direct work, even when it names a ticket",
        "7. A new request that names a ticket or clearly matches a workflow "
        "above: ask once, in one short question, whether to run that workflow "
        "or just do it",
        "8. Anything else: direct work.",
        "Ask only when the request is genuinely ambiguous between these rules",
        "Never turn direct work into a workflow because small requests add up",
        "name the task's ID in the commit messages",
        "ww records the commits it had not seen on the next run",
        "./ww lookup [<task>] --agent <agent>",
        './ww record <task-id> --summary "<what was done>"',
    ):
        assert rule in rest
    report = json.loads(_discover(tmp_path, capsys, "--json"))
    assert "catchall" not in report
    assert "just do it, register afterwards" not in output
    assert report["direct_work"]["record"] == (
        './ww record <task-id> --summary "<what was done>"'
    )
    assert report["direct_work"]["lookup"] == ("./ww lookup [<task>] --agent <agent>")


def test_discover_ignores_a_stale_catchall_switch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, {"workflows": {"catchall": {"enabled": False}}})

    output = _discover(root, capsys)

    assert "catchall" not in output
    assert "## Direct work" in output


def test_the_noww_skill_only_turns_ww_off() -> None:
    noww = SKILLS["noww"]

    assert noww.startswith("---\nname: noww\ndescription: ")
    assert "Do not use ww" in noww
    assert "./ww record" in noww


def test_the_ww_rule_skill_carries_the_judgment_and_writes_through_the_cli() -> None:
    skill = SKILLS["ww-rule"]

    assert skill.startswith("---\nname: ww-rule\ndescription: ")
    for duty in (
        "./ww rules --json",
        "`targets`",
        "agent_owned",
        "never invent one",
        "atomic obligations",
        "amendment",
        "match count",
        "one imperative sentence",
        "Confirm once",
        "./ww rules promote <check>",
        "Write only through the CLI",
        "./ww lint",
        "/ww-rule split <file>",
        "/ww-rule from-review",
    ):
        assert duty in skill, duty
    for write in ("add", "add --group", "edit", "move", "filter", "promote"):
        assert f"./ww rules {write} " in skill, write


def test_init_offers_the_ww_rule_skill_once_to_a_project_set_up_before_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ww.cli.initialization import _known_agent_directories, _skill_installs

    (tmp_path / ".claude/skills/ww").mkdir(parents=True)
    (tmp_path / ".claude/skills/ww/SKILL.md").write_text("ww", encoding="utf-8")
    choices = tmp_path / ".ww/init-choices.json"
    choices.parent.mkdir()
    agents = {
        name: name == ".claude" for name in _known_agent_directories(Storage(tmp_path))
    }
    choices.write_text(
        json.dumps(
            {
                "agents": agents,
                "skills": {name: True for name in SKILLS if name != "ww-rule"},
            }
        ),
        encoding="utf-8",
    )
    prompts = _answers(monkeypatch, "")

    installs = _skill_installs(Storage(tmp_path), None, interactive=True)

    assert prompts == [
        "ww now ships the `ww-rule` skill. Install into .claude? [Y/n]: "
    ]
    assert (".claude", "ww-rule") in installs
    prompts.clear()
    assert main(["--root", str(tmp_path), "init", "--no-input"]) == 0
    assert prompts == []
    skill = tmp_path / ".claude/skills/ww-rule/SKILL.md"
    assert skill.read_text(encoding="utf-8") == SKILLS["ww-rule"]
    assert (tmp_path / ".claude/skills/ww/SKILL.md").read_text(encoding="utf-8") == "ww"


def test_discover_lists_no_unfinished_tasks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    service = WorkflowService(Storage(root))
    for task_id in ("T1", "T2"):
        start_after_init(service, "task", task_id, agent="claudecode")
        service.next(task_id)

    assert main(["--root", str(root), "discover"]) == 0
    page = capsys.readouterr().out
    assert main(["--root", str(root), "discover", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)

    assert "Unfinished tasks" not in page
    assert "interrupted" not in page.lower()
    assert "unfinished_tasks" not in report
    assert "interrupted_recently" not in report
    assert "unreadable_tasks" not in report


def _layered_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    (home / ".config" / "ww").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WW_USER_CONFIG_DIR", str(home / ".config" / "ww"))
    (home / ".config" / "ww" / "ww.yaml").write_text(
        "workflows:\n  - generic-fix: General bug-fix workflow.\n"
        "    steps:\n      - fix: Fix.\n"
        "  - develop: Global develop.\n    steps:\n      - work: Work.\n",
        encoding="utf-8",
    )
    root = tmp_path / "repo"
    root.mkdir()
    (root / "ww.yaml").write_text(
        "workflows:\n  - develop: Implement and verify a change.\n"
        "    steps:\n      - work: Work.\n"
        "  - review: Shared review.\n    steps:\n      - look: Look.\n"
        "  - ww-custom: Prefixed but a project workflow.\n"
        "    steps:\n      - work: Work.\n",
        encoding="utf-8",
    )
    (root / "ww.local.yaml").write_text(
        "workflows:\n  - review: Review incoming PR feedback.\n"
        "    steps:\n      - look: Look.\n",
        encoding="utf-8",
    )
    return root


def test_discover_sorts_workflows_local_project_global_with_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _layered_project(tmp_path, monkeypatch)

    output = _discover(root, capsys)
    report = json.loads(_discover(root, capsys, "--json"))

    listed = [line for line in output.splitlines() if " — [" in line]
    assert listed == [
        "- review — [local: ww.local.yaml] Review incoming PR feedback.",
        "- develop — [project: ww.yaml] Implement and verify a change.",
        "- ww-custom — [project: ww.yaml] Prefixed but a project workflow.",
        "- generic-fix — [global: ~/.config/ww/ww.yaml] General bug-fix workflow.",
    ]
    assert "prefer local over project over global" in output
    assert "Honor an explicitly requested workflow" in output
    # Only the rendering is ordered; JSON keeps the declaration order.
    assert [w["name"] for w in report["workflows"]] == [
        "generic-fix",
        "develop",
        "review",
        "ww-custom",
    ]
    assert {w["name"]: w["source_level"] for w in report["workflows"]} == {
        "generic-fix": "global",
        "develop": "project",
        "review": "local",
        "ww-custom": "project",
    }


def test_discover_never_labels_an_unconfigured_workflow_local() -> None:
    from ww.cli.discover import _workflow_line

    line = _workflow_line(
        {
            "name": "ext",
            "description": "From an extension.",
            "source": None,
            "source_level": None,
            "default_modes": [],
        }
    )

    assert line == "- ext — [other: not from a configuration file] From an extension."


HANDLERS = """handlers:
  - run-tests: >-
      Run the whole suite and fix every failing test. Complete when no test
      fails because of this change.
  - review-security: >-
      Review the change for injection, authentication and authorization flaws,
      secrets in the code, unsafe deserialization and every other weakness a
      reviewer would flag. Report each finding.
  - create-pull-request: ~
    argv: [gh, pr, create, --fill]
  - lint: ~
    shell: make lint
  - lint-and-test: ~
    handlers:
      - lint: ~
      - shell: make test
  - fetch-requirements: ~
"""


def _handlers_project(tmp_path: Path) -> Path:
    root = _project(tmp_path)
    (root / "ww.yaml").write_text(HANDLERS + WORKFLOWS, encoding="utf-8")
    return root


def test_discover_handlers_lists_each_handler_in_one_short_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _handlers_project(tmp_path)

    page = _discover(root, capsys, "--handlers")

    assert page.startswith("# ww discover --handlers\n")
    assert "carried out as direct work on the same task" in page
    assert "`./ww discover --handlers <name>`" in page
    assert (
        "- `run-tests` (agent) — Run the whole suite and fix every failing test.\n"
    ) in page
    assert "Complete when no test" not in page
    review = next(line for line in page.splitlines() if "`review-security`" in line)
    assert review.endswith("…")
    assert len(review.split(" — ", 1)[1]) <= 100
    assert "- `create-pull-request` (command) — gh pr create --fill" in page
    assert "- `lint-and-test` (group) — Runs lint, " in page
    assert "fetch-requirements" not in page
    report = json.loads(_discover(root, capsys, "--handlers", "--json"))
    assert [entry["name"] for entry in report["handlers"]] == [
        "run-tests",
        "review-security",
        "create-pull-request",
        "lint",
        "lint-and-test",
    ]
    assert report["show"] == "./ww discover --handlers <name>"


def test_discover_handlers_shows_one_handler_in_full(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _handlers_project(tmp_path)

    page = _discover(root, capsys, "--handlers", "run-tests")
    assert page.startswith("# Handler `run-tests` (agent)\n")
    assert "Complete when no test fails because of this change." in page
    command = _discover(root, capsys, "--handlers", "create-pull-request")
    assert "```console\ngh pr create --fill\n```" in command
    report = json.loads(
        _discover(root, capsys, "--handlers", "lint-and-test", "--json")
    )
    assert report["kind"] == "group"
    assert len(report["members"]) == 2
    assert main(["--root", str(root), "discover", "--handlers", "nope"]) == 1
    assert "unknown handler 'nope'; known handlers: create-pull-request" in (
        capsys.readouterr().err
    )


def test_discover_points_to_the_handler_list_once_per_session(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _discover(_project(tmp_path), capsys)

    direct_work = output.split("## Direct work", 1)[1]
    assert "When direct work looks finished" in direct_work
    assert "`./ww discover --handlers` lists" in direct_work
    assert "Run that command at most once per session" in direct_work
    assert "in the task's worktree when it has one, and otherwise ask the" in (
        direct_work
    )
    assert "one of your own skills that fits; check your skills too" in direct_work
    assert "a commit whose message names a task's ID goes to that task" in (direct_work)
    assert "do not offer again until there is new direct work" in direct_work
    assert "No handlers are configured." in _discover(
        _project(tmp_path), capsys, "--handlers"
    )


def test_discover_handlers_says_what_a_skill_or_slash_command_handler_uses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    (root / "ww.yaml").write_text(
        "handlers:\n"
        "  - name: review-skill\n    kind: skill\n"
        "  - name: deploy\n    kind: slash_command\n" + WORKFLOWS,
        encoding="utf-8",
    )

    page = _discover(root, capsys, "--handlers")
    assert "- `review-skill` (agent) — Use the skill `review-skill`." in page
    assert "- `deploy` (agent) — Run the slash command `/deploy`." in page
    full = _discover(root, capsys, "--handlers", "review-skill")
    assert "Use the skill `review-skill`." in full
    report = json.loads(_discover(root, capsys, "--handlers", "deploy", "--json"))
    assert report["uses"] == ["Run the slash command `/deploy`."]
