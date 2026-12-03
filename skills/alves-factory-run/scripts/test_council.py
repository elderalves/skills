"""Run with: python -m unittest discover -s <this-dir> -p test_council.py."""

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import council


OPUS = ("claudeAgent", "claude-opus-5-5")
SONNET = ("claudeAgent", "claude-sonnet-5-5")
OPUS_VIA_COPILOT = ("acpRegistry_github_copilot", "claude-opus-5.5")


def seat(instance, model, **options):
    target = {"providerInstanceId": instance, "model": model}
    if options:
        target["options"] = options
    return {"target": target}


DEFAULT_PLAN_ARCHITECTURE = seat(*SONNET, effort="high")


def seats(*targets):
    lenses = ["requirements", "architecture", "testing-risk"]
    return {lens: seat(*target) for lens, target in zip(lenses, targets)}


def config(**fields):
    return {"projects": [{"match": "PCS-"}, {"match": "SIDE-"}], **fields}


def policy(**fields):
    return council.gate.merge(council.gate.load_policy([]), fields)


class Resolve(unittest.TestCase):
    def test_existing_projects_use_the_pinned_default_council(self):
        result = council.resolve(config(), "PCS-")
        self.assertEqual(result, {
            "requirements": seat("codex", "gpt-6.1-terra", reasoningEffort="medium"),
            "architecture": DEFAULT_PLAN_ARCHITECTURE,
            "testing-risk": seat("opencode", "opencode-go/muse-spark-1.3-contributor", variant="high"),
        })

    def test_project_replaces_owner_target_without_leaking_options(self):
        owner = seat("opencode", "opencode-go/muse-spark-1.3-contributor", variant="xhigh")
        project = seat("codex", "gpt-6.1-sol", reasoningEffort="high")
        settings = config(council={"testing-risk": owner})
        settings["projects"][0]["council"] = {"testing-risk": project}
        before = copy.deepcopy(settings)

        selected = council.resolve(settings, "PCS-")
        other = council.resolve(settings, "SIDE-")
        self.assertEqual(selected["testing-risk"], project)
        self.assertNotIn("variant", selected["testing-risk"]["target"]["options"])
        self.assertEqual(other["testing-risk"], owner)
        self.assertEqual(selected["requirements"], other["requirements"])
        self.assertEqual(settings, before)

    def test_one_model_may_sit_on_every_lens(self):
        same = seats(OPUS, OPUS, OPUS)
        self.assertEqual(council.resolve(config(council=same), "PCS-"), same)

    def test_seat_without_options_leaves_reasoning_to_the_reviewer(self):
        settings = config(council={"testing-risk": seat("opencode", "opencode-go/another-model")})
        self.assertNotIn("options", council.resolve(settings, "PCS-")["testing-risk"]["target"])

    def test_missing_or_ambiguous_project_is_an_error(self):
        for settings, match in [
            (config(), "UNKNOWN-"),
            ({"projects": [{"match": "PCS-"}] * 2}, "PCS-"),
        ]:
            with (
                self.subTest(settings=settings),
                self.assertRaisesRegex(council.ConfigError, "exactly one"),
            ):
                council.resolve(settings, match)

    def test_bad_config_names_the_field(self):
        cases = [
            ({"projects": {}}, "projects"),
            ({"council": None}, "council"),
            ({"council": {"testing": seat("opencode", "model")}}, "unknown lenses"),
            ({"council": {"testing-risk": {}}}, "needs a target"),
            ({"council": {"testing-risk": {"provider": "anthropic", **seat("claudeAgent", "m")}}},
             "provider was removed"),
            ({"council": {"testing-risk": {"target": {"model": "m"}}}}, "providerInstanceId"),
            ({"council": {"testing-risk": {"target": {"providerInstanceId": "opencode"}}}},
             "target.model"),
            ({"council": {"testing-risk": seat("opencode", "")}}, "target.model"),
            ({"council": {"testing-risk": seat("opencode", "model", variant=3)}}, "options"),
            ({"council": {"testing-risk": {"target": {"providerInstanceId": "opencode", "modelId": "m"}}}},
             "providerInstanceId, model and options"),
        ]
        for fields, message in cases:
            with (
                self.subTest(fields=fields),
                self.assertRaisesRegex(council.ConfigError, message),
            ):
                council.resolve(config(**fields), "PCS-")


class NamedCouncils(unittest.TestCase):
    def test_entries_share_a_named_council(self):
        metronome = seats(OPUS, SONNET, ("claudeAgent", "claude-haiku-5-5"))
        settings = {"councils": {"metronome": metronome},
                    "projects": [{"match": "DXPX-", "council": "metronome"},
                                 {"match": "RTP-", "council": "metronome"},
                                 {"match": "PCS-"}]}
        self.assertEqual(council.resolve(settings, "DXPX-"), metronome)
        self.assertEqual(council.resolve(settings, "RTP-"), metronome)
        self.assertEqual(council.resolve(settings, "PCS-")["architecture"],
                         DEFAULT_PLAN_ARCHITECTURE)

    def test_shared_prefix_entries_are_told_apart_by_linear_project(self):
        explore = seats(OPUS, OPUS, SONNET)
        settings = {"councils": {"explore": explore},
                    "projects": [{"match": "RTP-", "linear_project": "Empower Widgets"},
                                 {"match": "RTP-", "linear_project": "Explore Frontend", "council": "explore"}]}
        self.assertEqual(council.resolve(settings, "RTP-", linear_project="explore frontend"), explore)
        self.assertEqual(council.resolve(settings, "RTP-", linear_project="Empower Widgets")["architecture"],
                         DEFAULT_PLAN_ARCHITECTURE)
        with self.assertRaisesRegex(council.ConfigError, "exactly one"):
            council.resolve(settings, "RTP-")
        with self.assertRaisesRegex(council.ConfigError, "exactly one"):
            council.resolve(settings, "RTP-", linear_project="Metronome")

    def test_partial_named_council_layers_over_owner_and_defaults(self):
        owner = {"requirements": seat(*SONNET)}
        agilekit = {"testing-risk": seat("codex", "gpt-6.1-sol")}
        settings = config(council=owner, councils={"agilekit": agilekit})
        settings["projects"][0]["council"] = "agilekit"
        result = council.resolve(settings, "PCS-")
        self.assertEqual(result["requirements"], seat(*SONNET))
        self.assertEqual(result["architecture"], DEFAULT_PLAN_ARCHITECTURE)
        self.assertEqual(result["testing-risk"], agilekit["testing-risk"])

    def test_unknown_name_is_an_error_not_a_fallback(self):
        settings = config(councils={"metronome": seats(OPUS)})
        settings["projects"][0]["council"] = "metronom"
        with self.assertRaisesRegex(council.ConfigError, r"'metronom'.*\['metronome'\]"):
            council.resolve(settings, "PCS-")

    def test_named_council_is_validated_with_its_name(self):
        settings = config(councils={"metronome": {"testing-risk": seat("claudeAgent", "")}})
        settings["projects"][0]["council"] = "metronome"
        with self.assertRaisesRegex(council.ConfigError, r"councils\.metronome\.testing-risk"):
            council.resolve(settings, "PCS-")

    def test_councils_must_be_an_object(self):
        settings = config(councils=[])
        settings["projects"][0]["council"] = "metronome"
        with self.assertRaisesRegex(council.ConfigError, "councils must be an object"):
            council.resolve(settings, "PCS-")


class ModelFloor(unittest.TestCase):
    def test_default_policy_has_no_floor(self):
        same = config(council=seats(OPUS, OPUS, OPUS))
        self.assertEqual(council.resolve(same, "PCS-", policy()), seats(OPUS, OPUS, OPUS))

    def test_floor_counts_distinct_models(self):
        mixed = config(council=seats(OPUS, SONNET, OPUS))
        council.resolve(mixed, "PCS-", policy(min_models=2))
        with self.assertRaisesRegex(council.ConfigError, r"min_models is 3.*2 distinct"):
            council.resolve(mixed, "PCS-", policy(min_models=3))

    def test_one_model_through_two_connections_counts_once(self):
        settings = config(council=seats(OPUS, OPUS_VIA_COPILOT, SONNET))
        with self.assertRaisesRegex(council.ConfigError, "2 distinct"):
            council.resolve(settings, "PCS-", policy(min_models=3))

    def test_error_names_each_seat_and_its_layer(self):
        settings = config(councils={"metronome": seats(OPUS, OPUS, OPUS)})
        settings["projects"][0]["council"] = "metronome"
        with self.assertRaisesRegex(council.ConfigError, r"architecture=claude-opus-5-5 \(councils\.metronome\)"):
            council.resolve(settings, "PCS-", policy(min_models=2))


class BillingWarnings(unittest.TestCase):
    def test_go_default_has_no_warning(self):
        warnings = []
        council.resolve(config(), "PCS-", warnings=warnings)
        self.assertEqual(warnings, [])

    def test_credit_billed_model_is_allowed_but_named_with_its_layer(self):
        settings = config(
            council={"testing-risk": seat("opencode", "opencode/muse-spark-1.3")},
            councils={"side": {"architecture": seat("opencode", "opencode/muse-wonder-1.0")}},
        )
        settings["projects"][0]["council"] = "side"
        warnings = []
        result = council.resolve(settings, "PCS-", warnings=warnings)
        self.assertEqual(result["testing-risk"]["target"]["model"], "opencode/muse-spark-1.3")
        self.assertEqual(len(warnings), 2)
        self.assertIn("councils.side.architecture", warnings[0])
        self.assertIn("council.testing-risk uses opencode/muse-spark-1.3", warnings[1])
        self.assertIn("OpenCode Models credits", warnings[1])

    def test_other_connections_are_not_flagged(self):
        settings = config(council={"requirements": seat("codex", "opencode/lookalike")})
        warnings = []
        council.resolve(settings, "PCS-", warnings=warnings)
        self.assertEqual(warnings, [])


GPT = ("codex", "gpt-6.2-sol")


def design_seats(*targets):
    return {lens: seat(*target) for lens, target in zip(["product-designer", "art-director", "design-system"], targets)}


def design_policy(**fields):
    gate = council.design_gate()
    return gate.merge(gate.load_policy([]), fields)


class DesignCouncils(unittest.TestCase):
    def test_default_design_council(self):
        result = council.resolve(config(), "PCS-", design_policy(), design=True)
        self.assertEqual(result, design_seats(OPUS, GPT, SONNET))

    def test_the_plan_council_is_untouched_by_design_settings(self):
        cfg = config(design_council=design_seats(SONNET, SONNET, GPT))
        self.assertEqual(council.resolve(cfg, "PCS-")["architecture"], DEFAULT_PLAN_ARCHITECTURE)

    def test_layers_shared_then_named_project_seats(self):
        cfg = config(design_council={"design-system": seat(*GPT)},
                     design_councils={"agilekit": {"product-designer": seat(*SONNET)}})
        cfg["projects"][0]["design"] = {"council": "agilekit", "figma_file": "K"}
        result = council.resolve(cfg, "PCS-", design_policy(), design=True)
        self.assertEqual(result, design_seats(SONNET, GPT, GPT))
        self.assertEqual(council.resolve(cfg, "SIDE-", design_policy(), design=True)["product-designer"], seat(*OPUS))

    def test_inline_project_design_council(self):
        cfg = config()
        cfg["projects"][0]["design"] = {"council": {"art-director": seat(*SONNET)}}
        self.assertEqual(council.resolve(cfg, "PCS-", design_policy(), design=True)["art-director"], seat(*SONNET))

    def test_unknown_design_council_name_is_an_error(self):
        cfg = config()
        cfg["projects"][0]["design"] = {"council": "nope"}
        with self.assertRaisesRegex(council.ConfigError, "not in design_councils"):
            council.resolve(cfg, "PCS-", design_policy(), design=True)

    def test_plan_lenses_are_not_design_seats(self):
        with self.assertRaisesRegex(council.ConfigError, "unknown lenses"):
            council.resolve(config(design_council={"requirements": seat(*OPUS)}), "PCS-", design_policy(), design=True)

    def test_copilot_is_excluded_from_design_seats(self):
        cfg = config(design_council={"art-director": seat(*OPUS_VIA_COPILOT)})
        with self.assertRaisesRegex(council.ConfigError, "excluded from design review"):
            council.resolve(cfg, "PCS-", design_policy(), design=True)

    def test_the_design_floor_of_two_models_counts_one_model_once(self):
        cfg = config(design_council=design_seats(OPUS, ("opencode", "opencode/claude-opus-5.5"), OPUS))
        with self.assertRaisesRegex(council.ConfigError, "1 distinct model.*product-designer=claude-opus-5-5"):
            council.resolve(cfg, "PCS-", design_policy(), design=True)

    def test_cli_design_mode_writes_the_design_council(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "projects.json"
            path.write_text(json.dumps(config()))
            out = Path(tmp) / "design-council.json"
            with redirect_stdout(io.StringIO()):
                code = council.main(["--design", "--project", "PCS-", "--config", str(path), "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertEqual(set(json.loads(out.read_text())), {"product-designer", "art-director", "design-system"})

    def test_cli_design_mode_exits_2_below_the_floor(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "projects.json"
            path.write_text(json.dumps(config(design_council=design_seats(OPUS, OPUS, OPUS))))
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = council.main(["--design", "--project", "PCS-", "--config", str(path)])
            self.assertEqual(code, 2)
            self.assertIn("distinct model", err.getvalue())
class DeltaOptions(unittest.TestCase):
    def test_seat_may_carry_delta_options(self):
        architecture = {**seat(*OPUS, effort="high"), "delta_options": {"effort": "low"}}
        result = council.resolve(config(council={"architecture": architecture}), "PCS-")
        self.assertEqual(result["architecture"], architecture)

    def test_delta_options_are_validated_like_options(self):
        bad = {**seat(*OPUS), "delta_options": {"effort": 3}}
        with self.assertRaisesRegex(council.ConfigError, r"architecture\.delta_options"):
            council.resolve(config(council={"architecture": bad}), "PCS-")

    def test_other_seat_fields_are_still_rejected(self):
        bad = {**seat(*OPUS), "extra": True}
        with self.assertRaisesRegex(council.ConfigError, "a target and optional delta_options"):
            council.resolve(config(council={"architecture": bad}), "PCS-")


def planner(plan=None, revise=None):
    roles = {}
    if plan:
        roles["plan"] = seat(*plan)
    if revise:
        roles["revise"] = seat(*revise)
    return roles


class Planner(unittest.TestCase):
    def test_default_plans_on_opus_and_revises_on_sonnet(self):
        self.assertEqual(council.resolve_planner(config(), "PCS-"), {
            "plan": seat("claudeAgent", "claude-opus-5-5", effort="high"),
            "revise": seat("claudeAgent", "claude-sonnet-5-5", effort="high"),
        })

    def test_layers_replace_whole_roles(self):
        codex = ("codex", "gpt-6.2-sol")
        settings = config(planner=planner(revise=SONNET))
        settings["projects"][0]["planner"] = planner(plan=codex)
        result = council.resolve_planner(settings, "PCS-")
        self.assertEqual(result["plan"], seat(*codex))
        self.assertEqual(result["revise"], seat(*SONNET))
        self.assertEqual(council.resolve_planner(settings, "SIDE-")["plan"],
                         seat("claudeAgent", "claude-opus-5-5", effort="high"))

    def test_named_planner_is_shared_and_told_apart_by_linear_project(self):
        fast = planner(plan=SONNET, revise=SONNET)
        settings = {"planners": {"fast": fast},
                    "projects": [{"match": "RTP-", "linear_project": "Empower Widgets"},
                                 {"match": "RTP-", "linear_project": "Explore Frontend", "planner": "fast"}]}
        self.assertEqual(council.resolve_planner(settings, "RTP-", "Explore Frontend"), fast)
        self.assertEqual(council.resolve_planner(settings, "RTP-", "Empower Widgets")["plan"],
                         seat("claudeAgent", "claude-opus-5-5", effort="high"))

    def test_bad_planner_config_is_an_error(self):
        cases = [
            ({"planner": {"review": seat(*OPUS)}}, "unknown roles"),
            ({"planner": {"plan": seat("claudeAgent", "")}}, r"planner\.plan\.target\.model"),
            ({"planner": {"plan": {**seat(*OPUS), "delta_options": {}}}}, "exactly a target"),
        ]
        for fields, message in cases:
            with (
                self.subTest(fields=fields),
                self.assertRaisesRegex(council.ConfigError, message),
            ):
                council.resolve_planner(config(**fields), "PCS-")

    def test_unknown_named_planner_is_an_error(self):
        settings = config(planners={"fast": planner(plan=SONNET)})
        settings["projects"][0]["planner"] = "fsat"
        with self.assertRaisesRegex(council.ConfigError, r"'fsat'.*\['fast'\]"):
            council.resolve_planner(settings, "PCS-")

    def test_credit_billed_planner_is_warned(self):
        warnings = []
        council.resolve_planner(config(planner={"plan": seat("opencode", "opencode/x")}), "PCS-",
                                warnings=warnings)
        self.assertEqual(len(warnings), 1)
        self.assertIn("planner.plan uses opencode/x", warnings[0])

class Cli(unittest.TestCase):
    def test_cli_writes_planner_snapshot(self):
        with tempfile.TemporaryDirectory() as work:
            planner_out = Path(work) / "planner.json"
            code, output, stdout, _ = self.run_cli(work, config(), "--planner-out", str(planner_out))
            self.assertEqual(code, 0)
            self.assertEqual(stdout.split(), [str(output), str(planner_out)])
            self.assertEqual(json.loads(planner_out.read_text(encoding="utf-8"))["revise"],
                             seat("claudeAgent", "claude-sonnet-5-5", effort="high"))

    def test_cli_bad_planner_writes_neither_file(self):
        with tempfile.TemporaryDirectory() as work:
            planner_out = Path(work) / "planner.json"
            code, output, _, stderr = self.run_cli(
                work, config(planner={"plan": seat("claudeAgent", "")}), "--planner-out", str(planner_out))
            self.assertEqual(code, 2)
            self.assertIn("planner.plan", stderr)
            self.assertFalse(output.exists())
            self.assertFalse(planner_out.exists())

    def run_cli(self, work, settings, *extra):
        path = Path(work) / "projects.json"
        if settings is not None:
            path.write_text(settings if isinstance(settings, str) else json.dumps(settings),
                            encoding="utf-8")
        output = Path(work) / "council.json"
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = council.main(["--project", "PCS-", "--config", str(path),
                                 "--out", str(output), *extra])
        return code, output, stdout.getvalue(), stderr.getvalue()

    def test_cli_warns_on_stderr_and_still_writes(self):
        with tempfile.TemporaryDirectory() as work:
            code, output, _, stderr = self.run_cli(
                work, config(council={"testing-risk": seat("opencode", "opencode/x")}))
            self.assertEqual(code, 0)
            self.assertTrue(output.exists())
            self.assertRegex(stderr, r"^warning: council\.testing-risk uses opencode/x")

    def test_cli_writes_dispatch_configuration(self):
        with tempfile.TemporaryDirectory() as work:
            code, output, stdout, _ = self.run_cli(work, config())
            self.assertEqual(code, 0)
            self.assertEqual(stdout.strip(), str(output))
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["architecture"],
                             DEFAULT_PLAN_ARCHITECTURE)

    def test_cli_applies_policy_layers_in_order(self):
        with tempfile.TemporaryDirectory() as work:
            owner = Path(work) / "owner.json"
            owner.write_text(json.dumps({"min_models": 3}), encoding="utf-8")
            project = Path(work) / "project.json"
            project.write_text(json.dumps({"min_models": 2}), encoding="utf-8")
            settings = config(council=seats(OPUS, SONNET, OPUS))

            code, output, _, stderr = self.run_cli(work, settings, "--policy", str(owner))
            self.assertEqual(code, 2)
            self.assertIn("min_models is 3", stderr)
            self.assertFalse(output.exists())
            code, *_ = self.run_cli(work, settings, "--policy", str(owner), "--policy", str(project))
            self.assertEqual(code, 0)

    def test_cli_rejects_bad_files_without_writing_output(self):
        with tempfile.TemporaryDirectory() as work:
            bad_policy = Path(work) / "bad-policy.json"
            bad_policy.write_text(json.dumps({"min_providers": 2}), encoding="utf-8")
            cases = [(None, ()), ("{broken", ()), ("[]", ()), ('{"projects": []}', ()),
                     (json.dumps(config()), ("--policy", str(bad_policy)))]
            for content, extra in cases:
                with self.subTest(content=content, extra=extra):
                    code, output, _, _ = self.run_cli(work, content, *extra)
                    self.assertEqual(code, 2)
                    self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
