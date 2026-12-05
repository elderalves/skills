"""Run with: python -m unittest discover <this-dir>."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import project


def make_home(files=()):
    tmp = tempfile.TemporaryDirectory()
    home = Path(tmp.name)
    for name in files:
        (home / "Projects" / name).mkdir(parents=True)
    return tmp, home


def patch_home(home):
    return mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home),
                                        "ALVES_FACTORY_HOME": str(home)})


def base_config(home, **overrides):
    config = {
        "linear_team": "Alves",
        "organizations": {
            "acme": {"name": "Acme", "defaults": {
                "base_branch": "main",
                "github_account": "acme-ci",
                "workflow": "standard",
                "upstream": {"type": "jira", "site": "acme.atlassian.net"},
            }},
        },
        "projects": [
            {"organization": "acme", "linear_project": "Proj",
             "repo": str(home / "Projects" / "proj"), "matches": ["PROJ-"]},
        ],
    }
    for key, value in overrides.items():
        config[key] = value
    return config


def write_config(home, config):
    path = home / "projects.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def check_of(config, home):
    path = write_config(home, config)
    with patch_home(home):
        diagnostics, code = project.run_check(path)
    return diagnostics, code


def errors(diagnostics):
    return [d for d in diagnostics if d["severity"] == "error"]


def warnings(diagnostics):
    return [d for d in diagnostics if d["severity"] == "warning"]


def paths(diagnostics):
    return [d["path"] for d in diagnostics]


class ResolveScalarsTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home = make_home(("proj",))
        self.env = patch_home(self.home)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_builtins_apply_and_repo_expands(self):
        config = base_config(self.home)
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["workflow"], "standard")
        self.assertEqual(entry["pr_ready"], "draft")
        self.assertEqual(Path(entry["repo"]), self.home / "Projects" / "proj")
        self.assertEqual(entry["organization"], "acme")
        self.assertEqual(entry["organization_name"], "Acme")
        self.assertEqual(entry["matches"], ["PROJ-"])
        self.assertNotIn("match", entry)

    def test_project_over_org_over_builtin(self):
        (self.home / "Projects" / "proj").mkdir(exist_ok=True)
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["workflow"] = "risk-based-review"
        config["organizations"]["acme"]["defaults"]["pr_ready"] = "auto"
        config["organizations"]["acme"]["defaults"]["base_branch"] = "main"
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["workflow"], "risk-based-review")
        self.assertEqual(entry["pr_ready"], "auto")
        self.assertEqual(entry["base_branch"], "main")
        config["projects"][0]["workflow"] = "standard"
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["workflow"], "standard")

    def test_arrays_replace_whole(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["upstream"] = {
            "type": "jira", "site": "acme.atlassian.net", "delivered_statuses": ["A", "B"]}
        config["projects"][0]["upstream"] = {"delivered_statuses": ["C"]}
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["upstream"]["delivered_statuses"], ["C"])
        self.assertEqual(entry["upstream"]["site"], "acme.atlassian.net")

    def test_null_is_an_error(self):
        config = base_config(self.home)
        config["projects"][0]["workflow"] = None
        with self.assertRaises(project.ProjectError):
            project.resolve_entry(config, config["projects"][0])
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["workflow"] = None
        with self.assertRaises(project.ProjectError):
            project.resolve_entry(config, config["projects"][0])

    def test_unknown_workflow_rejected(self):
        config = base_config(self.home)
        config["projects"][0]["workflow"] = "conditional-review"
        with self.assertRaisesRegex(project.ProjectError, "workflow"):
            project.resolve_entry(config, config["projects"][0])

    def test_native_omits_matches(self):
        config = base_config(self.home)
        config["projects"][0]["upstream"] = {"type": "linear"}
        config["projects"][0].pop("matches")
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertNotIn("matches", entry)
        self.assertEqual(entry["upstream"]["type"], "linear")

    def test_native_with_matches_rejected(self):
        config = base_config(self.home)
        config["projects"][0]["upstream"] = {"type": "linear"}
        with self.assertRaisesRegex(project.ProjectError, "omits matches"):
            project.resolve_entry(config, config["projects"][0])

    def test_ordered_policy_arrays_expand_home(self):
        (self.home / "policies").mkdir(exist_ok=True)
        (self.home / "policies" / "org.json").write_text("{}", encoding="utf-8")
        (self.home / "policies" / "proj.json").write_text("{}", encoding="utf-8")
        (self.home / "policy.json").write_text("{}", encoding="utf-8")
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["policy"] = "~/policies/org.json"
        config["projects"][0]["policy"] = ["~/policies/proj.json"]
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["policy"], [str(self.home / "policy.json"),
                                           str(self.home / "policies" / "org.json"),
                                           str(self.home / "policies" / "proj.json")])


class DiscriminatorTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home = make_home(("proj",))
        self.env = patch_home(self.home)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_upstream_same_type_merges(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["upstream"] = {
            "type": "jira", "site": "acme.atlassian.net", "delivered_statuses": ["Done"]}
        config["projects"][0]["upstream"] = {"delivered_statuses": ["Shipped"]}
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["upstream"]["site"], "acme.atlassian.net")
        self.assertEqual(entry["upstream"]["delivered_statuses"], ["Shipped"])

    def test_upstream_different_type_replaces_whole(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["upstream"] = {
            "type": "jira", "site": "acme.atlassian.net", "delivered_statuses": ["Done"]}
        config["projects"][0]["upstream"] = {"type": "linear"}
        config["projects"][0].pop("matches")
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["upstream"], {"type": "linear"})
        self.assertNotIn("site", entry["upstream"])

    def test_ux_audit_same_provider_merges_auth(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["ux_audit"] = {
            "provider": "confluence", "account": "gridx",
            "auth": {"email_env": "A", "token_env": "B"}}
        config["projects"][0]["ux_audit"] = {"auth": {"token_env": "C"},
                                             "parent_page": "123"}
        config["projects"][0]["upstream"] = {"type": "linear"}
        config["projects"][0].pop("matches")
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["ux_audit"]["provider"], "confluence")
        self.assertEqual(entry["ux_audit"]["auth"], {"email_env": "A", "token_env": "C"})

    def test_ux_audit_different_provider_replaces_whole(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["ux_audit"] = {
            "provider": "confluence", "account": "gridx",
            "auth": {"email_env": "A", "token_env": "B"}}
        config["projects"][0]["ux_audit"] = {"provider": "notion", "account": "personal",
                                             "parent_page": "123"}
        config["projects"][0]["upstream"] = {"type": "linear"}
        config["projects"][0].pop("matches")
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["ux_audit"], {"provider": "notion", "account": "personal",
                                             "parent_page": "123"})

    def test_single_prefix_defaults_project_key(self):
        config = base_config(self.home)
        config["projects"][0]["upstream"] = {"file": {}}
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["upstream"]["file"]["project_key"], "PROJ")

    def test_multi_prefix_requires_project_key(self):
        config = base_config(self.home)
        config["projects"][0]["matches"] = ["DXPX-", "AI-"]
        config["projects"][0]["upstream"] = {"file": {}}
        with self.assertRaisesRegex(project.ProjectError, "project_key"):
            project.resolve_entry(config, config["projects"][0])


class OptInTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home = make_home(("proj",))
        self.env = patch_home(self.home)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_design_inherited_only_when_declared(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["design"] = {"figma_server": "figma-acme"}
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertNotIn("design", entry)
        config["projects"][0]["design"] = {"figma_file": "ABC"}
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["design"]["figma_server"], "figma-acme")
        self.assertEqual(entry["design"]["figma_file"], "ABC")

    def test_discovery_inherited_only_when_declared(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["discovery"] = {"max_new": 3}
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertNotIn("discovery", entry)
        config["projects"][0]["discovery"] = {}
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["discovery"]["max_new"], 3)

    def test_force_discovery_opts_in(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["discovery"] = {"max_new": 3}
        entry = project.resolve_entry(config, config["projects"][0], force_discovery=True)
        self.assertEqual(entry["discovery"]["max_new"], 3)

    def test_figma_limits_merge_field_by_field(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["design"] = {"figma_limits": {"per_day": 200,
                                                                                  "per_minute": 15}}
        config["projects"][0]["design"] = {"figma_file": "A",
                                           "figma_limits": {"per_day": 50}}
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["design"]["figma_limits"], {"per_day": 50, "per_minute": 15})

    def test_variation_target_replaces_atomically(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["design"] = {
            "variation_target": {"providerInstanceId": "a", "model": "m1"}}
        config["projects"][0]["design"] = {"figma_file": "A",
                                           "variation_target": {"providerInstanceId": "b", "model": "m2"}}
        entry = project.resolve_entry(config, config["projects"][0])
        self.assertEqual(entry["design"]["variation_target"], {"providerInstanceId": "b", "model": "m2"})


class FindTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home = make_home(("pcs", "explore", "empower"))
        self.env = patch_home(self.home)
        self.env.start()
        self.config = {
            "linear_team": "Alves",
            "organizations": {
                "fullsteam": {"name": "Fullsteam", "defaults": {
                    "base_branch": "master", "github_account": "fust",
                    "upstream": {"type": "jira", "site": "fullsteam.atlassian.net"}}},
                "gridx": {"name": "GridX", "defaults": {
                    "base_branch": "master",
                    "upstream": {"type": "jira", "site": "gridx.atlassian.net"}}},
            },
            "projects": [
                {"organization": "fullsteam", "linear_project": "AgileKit",
                 "repo": str(self.home / "Projects" / "pcs"), "matches": ["PCS-"]},
                {"organization": "gridx", "linear_project": "Empower Widgets",
                 "repo": str(self.home / "Projects" / "empower"), "matches": ["RTP-"]},
                {"organization": "gridx", "linear_project": "Explore Frontend",
                 "repo": str(self.home / "Projects" / "explore"), "matches": ["RTP-"]},
            ],
        }

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_ref_takes_first_prefix_and_expands(self):
        entry = project.find(self.config, ref="PCS-6137")
        self.assertEqual(entry["linear_project"], "AgileKit")
        self.assertEqual(entry["organization"], "fullsteam")
        self.assertEqual(entry["organization_name"], "Fullsteam")
        self.assertEqual(entry["upstream"]["site"], "fullsteam.atlassian.net")

    def test_ref_alone_refuses_shared_prefix(self):
        with self.assertRaisesRegex(project.ProjectError, "Empower Widgets.*Explore Frontend"):
            project.find(self.config, ref="RTP-1")

    def test_ref_and_linear_project_pick_one(self):
        entry = project.find(self.config, ref="RTP-1", linear_project="explore frontend")
        self.assertEqual(Path(entry["repo"]), self.home / "Projects" / "explore")

    def test_candidates_cover_shared_prefix(self):
        found = project.candidates(self.config, "RTP-1")
        self.assertEqual([e["linear_project"] for e in found], ["Empower Widgets", "Explore Frontend"])

    def test_linear_project_alone_is_case_insensitive(self):
        entry = project.find(self.config, linear_project="empower widgets")
        self.assertEqual(entry["matches"], ["RTP-"])

    def test_duplicate_linear_project_refused(self):
        self.config["projects"].append({"organization": "fullsteam", "linear_project": "agilekit",
                                        "repo": str(self.home / "Projects" / "pcs"), "matches": ["ZZZ-"]})
        with self.assertRaisesRegex(project.ProjectError, "linear_project"):
            project.find(self.config, linear_project="AgileKit")

    def test_shared_prefix_needs_distinct_linear_project(self):
        bad = {"organization": "gridx", "linear_project": "empower widgets",
               "repo": str(self.home / "Projects" / "explore"), "matches": ["RTP-"]}
        with self.assertRaisesRegex(project.ProjectError, "linear_project"):
            project.candidates({"organizations": self.config["organizations"],
                                "projects": [self.config["projects"][1], bad]}, "RTP-1")

    def test_missing_repo_is_an_error(self):
        (self.home / "Projects" / "pcs").rmdir()
        with self.assertRaisesRegex(project.ProjectError, "not a directory"):
            project.find(self.config, ref="PCS-1")

    def test_relative_repo_is_an_error(self):
        self.config["projects"][0]["repo"] = "Projects/pcs"
        with self.assertRaisesRegex(project.ProjectError, "must be absolute"):
            project.find(self.config, ref="PCS-1")

    def test_main_selectors(self):
        path = write_config(self.home, self.config)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(project.main(["--ref", "PCS-1", "--config", str(path)]), 0)
        self.assertEqual(json.loads(out.getvalue())["organization"], "fullsteam")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(project.main(["--linear-project", "AgileKit", "--config", str(path)]), 0)
        self.assertEqual(json.loads(out.getvalue())["linear_project"], "AgileKit")
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(project.main(["--ref", "NOPE-1", "--config", str(path)]), 2)

    def test_match_flag_is_gone(self):
        path = write_config(self.home, self.config)
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(project.main(["--ref", "PCS-1", "--candidates", "--linear-project", "X",
                                           "--config", str(path)]), 2)


class CheckLegacyTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home = make_home(("proj",))
        self.env = patch_home(self.home)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_valid_org_fixture_exits_0(self):
        diagnostics, code = check_of(base_config(self.home), self.home)
        self.assertEqual(code, 0)
        self.assertEqual(errors(diagnostics), [])

    def test_broken_json_single_error_at_root(self):
        path = self.home / "projects.json"
        path.write_text("{oops", encoding="utf-8")
        with patch_home(self.home):
            diagnostics, code = project.run_check(path)
        self.assertEqual(code, 1)
        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0]["path"], [])
        self.assertEqual(diagnostics[0]["severity"], "error")

    def test_legacy_flat_reports_migration_errors(self):
        legacy = {"projects": [{"match": "PCS-", "repo": str(self.home / "Projects" / "proj"),
                                "linear_project": "AgileKit"}]}
        diagnostics, code = check_of(legacy, self.home)
        self.assertEqual(code, 1)
        by_path = {tuple(d["path"]): d for d in errors(diagnostics)}
        self.assertIn(("organizations",), by_path)
        self.assertIn(("projects", 0, "organization"), by_path)
        self.assertIn(("projects", 0, "match"), by_path)

    def test_unknown_keys_anywhere(self):
        config = base_config(self.home)
        config["bogus_top"] = 1
        config["organizations"]["acme"]["defaults"]["bogus_default"] = 1
        config["projects"][0]["bogus_field"] = 1
        config["projects"][0]["upstream"] = {"type": "jira", "bogus_up": 1}
        diagnostics, _ = check_of(config, self.home)
        got = [tuple(d["path"]) for d in errors(diagnostics)]
        self.assertIn(("bogus_top",), got)
        self.assertIn(("organizations", "acme", "defaults", "bogus_default"), got)
        self.assertIn(("projects", 0, "bogus_field"), got)
        self.assertIn(("projects", 0, "upstream", "bogus_up"), got)

    def test_delta_options_and_limits_are_known(self):
        config = base_config(self.home)
        config["councils"] = {"kit": {"requirements": {"target": {"providerInstanceId": "a", "model": "m"},
                                                       "delta_options": {"effort": "high"}}}}
        config["projects"][0]["council"] = "kit"
        config["projects"][0]["design"] = {"figma_file": "A",
                                           "figma_limits": {"per_day": 1, "per_minute": 2},
                                           "variation_target": {"providerInstanceId": "a", "model": "m"}}
        config["projects"][0]["ux_audit"] = {"provider": "notion", "account": "p",
                                             "space_id": "s", "parent_page": "1"}
        config["projects"][0]["upstream"] = {"type": "linear"}
        config["projects"][0].pop("matches")
        diagnostics, code = check_of(config, self.home)
        self.assertEqual(code, 0, diagnostics)

    def test_empty_org_is_valid(self):
        config = base_config(self.home)
        config["organizations"]["empty"] = {"name": "Empty"}
        config["projects"] = []
        diagnostics, code = check_of(config, self.home)
        self.assertEqual(code, 0)
        self.assertEqual(diagnostics, [d for d in diagnostics if d["severity"] != "error"])


class CheckCardinalityTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home = make_home(("proj",))
        self.env = patch_home(self.home)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_github_needs_exactly_one_rule(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["upstream"] = {"type": "github"}
        config["projects"][0]["matches"] = ["github:acme/proj#", "github:acme/other#"]
        diagnostics, _ = check_of(config, self.home)
        self.assertTrue(any(d["path"] == ["projects", 0, "matches"] for d in errors(diagnostics)))
        config["projects"][0]["matches"] = ["PROJ-"]
        diagnostics, _ = check_of(config, self.home)
        self.assertTrue(any(d["path"] == ["projects", 0, "matches", 0] for d in errors(diagnostics)))

    def test_jira_match_shape_and_duplicates(self):
        config = base_config(self.home)
        config["projects"][0]["matches"] = ["proj-"]
        diagnostics, _ = check_of(config, self.home)
        self.assertTrue(any(d["path"] == ["projects", 0, "matches", 0] for d in errors(diagnostics)))
        config["projects"][0]["matches"] = ["PROJ-", "PROJ-"]
        diagnostics, _ = check_of(config, self.home)
        self.assertTrue(any("duplicates" in d["message"] for d in errors(diagnostics)))

    def test_native_forbids_matches(self):
        config = base_config(self.home)
        config["projects"][0]["upstream"] = {"type": "linear"}
        diagnostics, _ = check_of(config, self.home)
        self.assertTrue(any(d["path"] == ["projects", 0, "matches"] for d in errors(diagnostics)))


class CheckCollisionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home = make_home(("a", "b"))
        self.env = patch_home(self.home)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_duplicate_org_name_on_every_path(self):
        config = {"organizations": {"a": {"name": "Same"}, "b": {"name": "same "}},
                  "projects": []}
        diagnostics, _ = check_of(config, self.home)
        got = [d for d in errors(diagnostics) if d["path"][-1] == "name"]
        self.assertEqual(len(got), 2)

    def test_duplicate_linear_project_on_every_path(self):
        config = base_config(self.home)
        config["projects"].append({"organization": "acme", "linear_project": "PROJ",
                                   "repo": str(self.home / "Projects" / "a"), "matches": ["ZZZ-"]})
        diagnostics, _ = check_of(config, self.home)
        got = [d for d in errors(diagnostics) if d["path"] == ["projects", 0, "linear_project"]]
        self.assertEqual(len(got), 1)
        self.assertTrue(any(d["path"] == ["projects", 1, "linear_project"] for d in errors(diagnostics)))

    def test_duplicate_repo_on_every_path(self):
        config = base_config(self.home)
        config["projects"].append({"organization": "acme", "linear_project": "Other",
                                   "repo": str(self.home / "Projects" / "proj"), "matches": ["ZZZ-"]})
        diagnostics, _ = check_of(config, self.home)
        self.assertTrue(any(d["path"] == ["projects", 0, "repo"] for d in errors(diagnostics)))
        self.assertTrue(any(d["path"] == ["projects", 1, "repo"] for d in errors(diagnostics)))

    def test_cross_org_shared_match_errors_every_path(self):
        config = {"organizations": {"a": {"name": "A"}, "b": {"name": "B"}},
                  "projects": [
                      {"organization": "a", "linear_project": "P1",
                       "repo": str(self.home / "Projects" / "a"), "matches": ["PCS-"],
                       "upstream": {"type": "jira", "site": "a.example"}},
                      {"organization": "b", "linear_project": "P2",
                       "repo": str(self.home / "Projects" / "b"), "matches": ["PCS-"],
                       "upstream": {"type": "jira", "site": "b.example"}},
                  ]}
        diagnostics, _ = check_of(config, self.home)
        got = [d for d in errors(diagnostics) if d["path"][-2:] == ["matches", 0]]
        self.assertEqual(len(got), 2)
        self.assertTrue(all("spans organizations" in d["message"] for d in got))


class CheckEffectiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home = make_home(("proj",))
        self.env = patch_home(self.home)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_missing_jira_site(self):
        config = {"organizations": {"acme": {"name": "Acme", "defaults": {}}},
                  "projects": [{"organization": "acme", "linear_project": "Proj",
                                "repo": str(self.home / "Projects" / "proj"), "matches": ["PROJ-"],
                                "upstream": {"type": "jira"}}]}
        diagnostics, _ = check_of(config, self.home)
        self.assertTrue(any(d["path"] == ["projects", 0, "upstream", "site"]
                            for d in errors(diagnostics)))

    def test_org_site_satisfies_effective(self):
        diagnostics, code = check_of(base_config(self.home), self.home)
        self.assertFalse(any(d["path"] == ["projects", 0, "upstream", "site"]
                             for d in errors(diagnostics)))

    def test_discovery_without_file(self):
        config = base_config(self.home)
        config["projects"][0]["discovery"] = {}
        diagnostics, _ = check_of(config, self.home)
        self.assertTrue(any(d["path"] == ["projects", 0, "discovery"] for d in errors(diagnostics)))
        config["projects"][0]["upstream"] = {"type": "jira", "file": {"project_key": "PROJ"}}
        diagnostics, _ = check_of(config, self.home)
        self.assertFalse(any(d["path"] == ["projects", 0, "discovery"] for d in errors(diagnostics)))

    def test_multi_prefix_needs_key(self):
        config = base_config(self.home)
        config["projects"][0]["matches"] = ["DXPX-", "AI-"]
        config["projects"][0]["upstream"] = {"type": "jira", "file": {}}
        diagnostics, _ = check_of(config, self.home)
        self.assertTrue(any(d["path"] == ["projects", 0, "upstream", "file"]
                            for d in errors(diagnostics)))

    def test_min_models_floor(self):
        config = base_config(self.home)
        policy = self.home / "floor.json"
        policy.write_text(json.dumps({"min_models": 3}), encoding="utf-8")
        config["projects"][0]["policy"] = str(policy)
        config["projects"][0]["council"] = {
            "requirements": {"target": {"providerInstanceId": "a", "model": "same"}},
            "architecture": {"target": {"providerInstanceId": "b", "model": "SAME"}},
            "testing-risk": {"target": {"providerInstanceId": "c", "model": "same."}},
        }
        diagnostics, _ = check_of(config, self.home)
        # same/same./SAME all normalize to one model, below floor 3.
        self.assertTrue(any(d["path"] == ["projects", 0, "council"] for d in errors(diagnostics)))

    def test_missing_preset_name(self):
        config = base_config(self.home)
        config["projects"][0]["council"] = "nope"
        diagnostics, _ = check_of(config, self.home)
        self.assertTrue(any(d["path"] == ["projects", 0, "council"] for d in errors(diagnostics)))

    def test_project_only_forbidden_in_defaults(self):
        config = base_config(self.home)
        config["organizations"]["acme"]["defaults"]["repo"] = "~/x"
        config["organizations"]["acme"]["defaults"]["organization"] = "acme"
        config["organizations"]["acme"]["defaults"]["upstream"] = {"type": "jira", "file": {}}
        diagnostics, _ = check_of(config, self.home)
        got = [tuple(d["path"]) for d in errors(diagnostics)]
        self.assertIn(("organizations", "acme", "defaults", "repo"), got)
        self.assertIn(("organizations", "acme", "defaults", "upstream", "file"), got)


class CheckWarningsTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home = make_home(("proj",))
        self.env = patch_home(self.home)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def seat(self, model):
        return {"target": {"providerInstanceId": "opencode", "model": model}}

    def test_billing_warning_at_defining_paths(self):
        config = base_config(self.home)
        config["councils"] = {"kit": {"requirements": self.seat("gpt-x"),
                                      "architecture": self.seat("opencode-go/m"),
                                      "testing-risk": self.seat("opencode-go/m")}}
        config["organizations"]["acme"]["defaults"]["council"] = "kit"
        diagnostics, code = check_of(config, self.home)
        warned = [d for d in diagnostics if d["severity"] == "warning" and d["kind"] == "config"]
        self.assertEqual(len(warned), 1)
        self.assertEqual(warned[0]["path"], ["councils", "kit", "requirements"])
        # Inline project seat warns at the project path instead.
        config["projects"][0]["council"] = {"requirements": self.seat("other")}
        diagnostics, _ = check_of(config, self.home)
        warned = [d for d in diagnostics if d["severity"] == "warning" and d["kind"] == "config"]
        paths = [tuple(d["path"]) for d in warned]
        self.assertIn(("projects", 0, "council", "requirements"), paths)

    def test_go_model_does_not_warn(self):
        config = base_config(self.home)
        config["projects"][0]["council"] = {"requirements": self.seat("opencode-go/muse-x")}
        diagnostics, _ = check_of(config, self.home)
        self.assertFalse(any(d["kind"] == "config" and d["severity"] == "warning"
                             for d in diagnostics))

    def test_missing_repo_is_machine_warning(self):
        config = base_config(self.home)
        config["projects"][0]["repo"] = str(self.home / "Projects" / "gone")
        diagnostics, code = check_of(config, self.home)
        self.assertEqual(code, 0)
        self.assertTrue(any(d["path"] == ["projects", 0, "repo"] and d["kind"] == "machine"
                            and d["severity"] == "warning" for d in diagnostics))

    def test_missing_policy_file_is_config_error(self):
        config = base_config(self.home)
        config["projects"][0]["policy"] = str(self.home / "nope.json")
        diagnostics, code = check_of(config, self.home)
        self.assertEqual(code, 1)
        self.assertTrue(any(d["path"] == ["projects", 0, "policy"] and d["severity"] == "error"
                            for d in diagnostics))

    def test_relative_policy_file_resolves_beside_config(self):
        (self.home / "policies").mkdir(exist_ok=True)
        (self.home / "policies" / "x.json").write_text("{}", encoding="utf-8")
        config = base_config(self.home)
        config["projects"][0]["policy"] = "policies/x.json"
        diagnostics, code = check_of(config, self.home)
        self.assertFalse(any(d["path"] == ["projects", 0, "policy"] and d["severity"] == "error"
                             for d in diagnostics))

    def test_malformed_home_policy_at_root(self):
        (self.home / "policy.json").write_text("{oops", encoding="utf-8")
        diagnostics, _ = check_of(base_config(self.home), self.home)
        self.assertTrue(any(d["path"] == [] and d["severity"] == "error" for d in errors(diagnostics)))

    def test_checker_is_offline(self):
        import socket
        config = base_config(self.home)
        real_connect = socket.socket.connect
        def fail(*args, **kwargs):
            raise AssertionError("network call during --check")
        with mock.patch.object(socket.socket, "connect", fail):
            diagnostics, code = check_of(config, self.home)
        self.assertEqual(code, 0)
        _ = real_connect


class CheckCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home = make_home(("proj",))
        self.env = patch_home(self.home)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_check_cli_json_and_exits(self):
        path = write_config(self.home, base_config(self.home))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(project.main(["--check", "--config", str(path)]), 0)
        payload = json.loads(out.getvalue())
        self.assertIn("diagnostics", payload)
        legacy = {"projects": [{"match": "PCS-", "repo": "x"}]}
        bad = write_config(self.home, legacy)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(project.main(["--check", "--config", str(bad)]), 1)


if __name__ == "__main__":
    unittest.main()
