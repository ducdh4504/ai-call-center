"""Offline tests for private bundle validation and refresh semantics."""
import base64
from dataclasses import asdict
import hashlib
import json
import time
import unittest
from unittest.mock import MagicMock, patch

from src import skill_snapshot as skills


def wire(entries):
    payload = json.dumps(entries, ensure_ascii=False).encode()
    return {"abi": skills.ABI, "revision": hashlib.sha256(payload).hexdigest(),
            "payload": base64.b64encode(payload).decode()}


class SkillSnapshotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.entries = [asdict(entry) for entry in skills.cache.current().entries]
        self.cache = skills.SnapshotCache()

    async def test_refresh_transient_error_expiry_and_revocation(self):
        self.cache.install(wire(self.entries))
        first = self.cache.current()
        client = MagicMock()
        response = client.get.return_value.__aenter__.return_value
        response.status = 503
        await self.cache.refresh(client, "fixture")
        self.assertIs(self.cache.current(), first)
        with patch.object(time, "monotonic", return_value=first.expires):
            self.assertIsNone(self.cache.current())
        self.cache.install(wire(self.entries))
        response.status = 410
        await self.cache.refresh(client, "fixture")
        self.assertIsNone(self.cache.current())

    def test_unknown_incompatible_malformed_and_atomic_replacement(self):
        self.cache.install(wire(self.entries))
        first = self.cache.current()
        entries = [{**entry} for entry in self.entries]
        entries[0]["body"] = "Valid revision"
        self.cache.install(wire(entries))
        self.assertNotEqual(self.cache.current().revision, first.revision)
        self.assertNotEqual(first.entries[0].body, entries[0]["body"])
        entries[0]["id"] = "unknown-skill"
        for invalid in (wire(entries), {**wire(self.entries), "abi": 932},
                        {**wire(self.entries), "revision": "bad"},
                        {**wire(self.entries), "payload": "not base64"}):
            self.cache.install(wire(self.entries))
            with self.assertRaises(ValueError):
                self.cache.install(invalid)
            self.assertIsNone(self.cache.current())

    def test_progressive_disclosure_loads_relevant_cached_rules_only(self):
        self.cache.install(wire(self.entries))
        selected = self.cache.current().select({"tuition"})
        self.assertEqual(len([entry for entry in selected if entry.kind == "always"]), 6)
        self.assertEqual({entry.id for entry in selected if entry.kind != "always"},
                         {"tuition-advisor", "tuition-policy"})

    def test_skill_cannot_grant_unsupported_tool(self):
        entry = next(row for row in self.entries if row["id"] == "tuition-advisor")
        for operation in ("aau_manage_session_memory", "aau_lookup_admissions", "aau_query_course_knowledge"):
            entry["operations"] = [operation]
            with self.assertRaises(ValueError):
                self.cache.install(wire(self.entries))
            self.assertIsNone(self.cache.current())
