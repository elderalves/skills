import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.request
import urllib.parse

import audit
import confluence
import render_evidence
from test_audit import fixture


ENTRY = {"match": "linear-project:Demo", "ux_audit": {"provider": "confluence", "account": "work",
         "site": "https://example.atlassian.net", "parent_page": "parent", "space_key": "EN",
         "auth": {"token_env": "UX_TEST_TOKEN"}}}


class RemoteConfluence:
    url = confluence.Client.url
    def __init__(self):
        self.records = {"parent": {"id": "parent", "spaceId": "space1"}}
        self.files = {}
        self.base = "https://example.atlassian.net/wiki"
        self.creates = 0

    def page(self, pid):
        return copy.deepcopy(self.records[pid])

    def pages(self, path):
        return iter(copy.deepcopy([v for k, v in self.records.items() if k != "parent"]))

    def request(self, method, path, data=None, *args, **kwargs):
        if path.startswith("/download/"):
            return self.files[path]["bytes"]
        if method == "GET" and "/spaces/" in path:
            return {"key": "EN"}
        if method == "POST":
            self.creates += 1
            record = {**data, "id": "page1", "version": {"number": 1},
                      "body": {"storage": {"value": data["body"]["value"]}}}
            self.records["page1"] = record
            return copy.deepcopy(record)
        if method == "PUT":
            self.records["page1"].update(data)
            self.records["page1"]["body"] = {"storage": {"value": data["body"]["value"]}}
            return copy.deepcopy(self.records["page1"])
        raise AssertionError((method, path))

    def attachments(self, pid):
        return [v["attachment"] for v in self.files.values()]

    def upload(self, pid, path, filename):
        key = "/download/" + filename
        attachment = {"id": str(len(self.files) + 1), "title": filename, "_links": {"download": key}}
        self.files[key] = {"attachment": attachment, "bytes": Path(path).read_bytes()}
        return attachment


class ConfluenceBehavior(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "run"
        fixture(self.root)
        render_evidence.render(self.root)
        self.remote = RemoteConfluence()

    def test_publish_and_retry_reuse_page_and_content_addressed_package(self):
        first = confluence.publish(self.root, ENTRY, self.remote)
        uploads = len(self.remote.files)
        second = confluence.publish(self.root, ENTRY, self.remote)
        self.assertEqual(first["package"]["sha256"], second["package"]["sha256"])
        self.assertEqual(self.remote.creates, 1)
        self.assertEqual(len(self.remote.files), uploads)

    def test_human_edits_are_not_overwritten_by_retry(self):
        confluence.publish(self.root, ENTRY, self.remote)
        self.remote.records["page1"]["body"]["storage"]["value"] += "<p>Human note</p>"
        with self.assertRaisesRegex(ValueError, "published text changed"):
            confluence.publish(self.root, ENTRY, self.remote)
        self.assertIn("Human note", self.remote.records["page1"]["body"]["storage"]["value"])

    def test_native_inline_markers_survive_retry_and_do_not_count_as_report_edits(self):
        confluence.publish(self.root, ENTRY, self.remote)
        fid = audit.load(self.root)["report"]["findings"][0]["id"]
        body = self.remote.records["page1"]["body"]["storage"]["value"]
        changed = body.replace(fid, f'<ac:inline-comment-marker ac:ref="comment-1">{fid}</ac:inline-comment-marker>', 1)
        self.remote.records["page1"]["body"]["storage"]["value"] = changed
        result = confluence.publish(self.root, ENTRY, self.remote)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(self.remote.records["page1"]["body"]["storage"]["value"], changed)
        self.assertEqual(self.remote.creates, 1)
        self.remote.records["page1"]["body"]["storage"]["value"] = changed.replace(fid, "Edited finding", 1)
        with self.assertRaisesRegex(ValueError, "published text changed"):
            confluence.publish(self.root, ENTRY, self.remote)

    def test_wrong_destination_fails_before_creating_page(self):
        self.remote.records["parent"]["spaceId"] = "other"
        entry = copy.deepcopy(ENTRY)
        entry["ux_audit"]["space_id"] = "space1"
        with self.assertRaisesRegex(ValueError, "configured space"):
            confluence.publish(self.root, entry, self.remote)
        self.assertEqual(self.remote.creates, 0)

    def test_credentials_are_not_forwarded_to_download_redirect(self):
        request = urllib.request.Request("https://example.atlassian.net/wiki/download/x",
                                         headers={"Authorization": "Bearer test-token"})
        redirected = confluence.SafeRedirect().redirect_request(
            request, None, 302, "Moved", {}, "https://cdn.example/x")
        self.assertIsNone(redirected.get_header("Authorization"))

    def test_api_paths_preserve_wiki_prefix_and_reject_another_origin(self):
        with patch.dict(os.environ, {"UX_TEST_TOKEN": "test-token"}):
            client = confluence.Client(ENTRY["ux_audit"])
        self.assertEqual(client.url("/download/x"), "https://example.atlassian.net/wiki/download/x")
        self.assertEqual(client.url("/spaces/EN/pages/123/Report"),
                         "https://example.atlassian.net/wiki/spaces/EN/pages/123/Report")
        with self.assertRaisesRegex(ValueError, "changed origin"):
            client.url("https://different.example/x")

    def test_partial_comment_read_preserves_observed_feedback_and_marks_gap(self):
        confluence.publish(self.root, ENTRY, self.remote)
        fid = audit.load(self.root)["report"]["findings"][0]["id"]
        class FeedbackRemote:
            def pages(self, path):
                if "/children" in path:
                    raise ValueError("HTTP 403 reading replies")
                if "/inline-comments" in path:
                    return iter([{"id": "c1", "body": {"storage": {"value": "<p>Keep this layout</p>"}},
                                  "properties": {"inlineOriginalSelection": fid}}])
                return iter([])
            def page(self, pid):
                return {"id": pid}
        result = confluence.retrieve_feedback(self.root, FeedbackRemote())
        self.assertFalse(result["complete"])
        self.assertEqual(result["comments"][0]["body"], "Keep this layout")
        self.assertIn("403", result["gaps"][0])

    def test_inline_feedback_includes_resolved_threads_and_maps_native_selection(self):
        confluence.publish(self.root, ENTRY, self.remote)
        fid = audit.load(self.root)["report"]["findings"][0]["id"]
        class FeedbackRemote:
            def pages(self, path):
                if "/pages/" in path and "/inline-comments?" in path:
                    query = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
                    self.asserted = set(query["resolution-status"]) == {"open", "resolved", "dangling", "reopened"}
                    return iter([{"id": "resolved1", "body": {"storage": {"value": "<p>Validated</p>"}},
                                  "properties": {"inlineOriginalSelection": fid}, "resolutionStatus": "resolved"}])
                return iter([])
            def page(self, pid):
                return {"id": pid}
        remote = FeedbackRemote()
        result = confluence.retrieve_feedback(self.root, remote)
        self.assertTrue(remote.asserted)
        self.assertTrue(result["complete"])
        self.assertEqual(result["comments"][0]["finding_id"], fid)
        self.assertEqual(result["comments"][0]["status"], "resolved")

    def test_list_pagination_follows_link_header(self):
        requests = []
        class Response:
            def __init__(self, number):
                self.number = number
                self.headers = {"Link": '</wiki/api/v2/pages?cursor=two>; rel="next"'} if number == 1 else {}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read(self):
                return json.dumps({"results": [{"id": str(self.number)}]}).encode()
        def opener(request, timeout):
            requests.append(request.full_url)
            return Response(len(requests))
        with patch.dict(os.environ, {"UX_TEST_TOKEN": "test-token"}):
            client = confluence.Client(ENTRY["ux_audit"], opener)
            self.assertEqual([r["id"] for r in client.pages('/wiki/api/v2/pages')], ["1", "2"])
        self.assertTrue(requests[-1].endswith('cursor=two'))
