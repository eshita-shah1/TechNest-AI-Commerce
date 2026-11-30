"""WS9 Phase 2: tests for backend/evidence.py and its manifest.

The real evidence files are only ever read. Altered copies exist only in memory or in temporary folders. Nothing here
runs a negotiation or the evaluator: the kit is used only to recreate scenarios, score records and summarise them.
"""
import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

from backend import evidence, seller_bridge      # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
COMBINED = "results/ws7_gateb_public_seeds0-4_frozen_B.txt"
EXPECTED = {
    "public-seed0": ("candidate", 0, "results/ws7_gateb_public_seed0.jsonl", 798148,
                     "1fc6b837d7f533aea385dc35c7606d6c00859f99f419de93072c122cb1fab641", "49.24873521651954"),
    "public-seed1": ("candidate", 1, "results/ws7_gateb_public_seed1.jsonl", 788963,
                     "34efa88f665d28b2071e46482bdbd4e14c824485636c5b304948d81c1749d993", "49.3398402337"),
    "public-seed2": ("candidate", 2, "results/ws7_gateb_public_seed2.jsonl", 803167,
                     "a8a855980b76aeee3415cedf0635a217c4f357eec70ab7570713a2363a256510", "43.9262402051"),
    "public-seed3": ("candidate", 3, "results/ws7_gateb_public_seed3.jsonl", 775371,
                     "060769d37fc9fb70a272e38fb7ef8fd859ea4edea5c5e38e74d4d95fdc36e179", "47.6202097889"),
    "public-seed4": ("candidate", 4, "results/ws7_gateb_public_seed4.jsonl", 772325,
                     "b2ee2fdd9ae14e4732c73414ca7f6251e8c5e9140b8f6e4634824347cedaa914", "45.6125762200"),
    "baseline-seed0": ("baseline", 0, "results/ws7_gateb_seed0_kit_baseline.jsonl", 644016,
                       "938d94c31af5e4eebe0e29f1b10ba957edae969ce8d9a1afa5c4e227a65868b8", "48.48999517099441"),
}
SUMMARY_HASHES = {
    COMBINED: "8b94bdb611bc335084a28f331f85bcfd3608b44df740829a8f2fdef77ba4bcfa",
    "results/ws7_gateb_seed0_kit_baseline.txt": "f4496338029587efa25d13d417819b582eea094ab382074140087f5afe80eb56",
}


def setUpModule():
    global RUNS, STORE, POLICY
    RUNS = {run.entry["id"]: run for run in evidence.load_verified_evidence()}
    STORE, POLICY = seller_bridge.load_store_and_policy()


def log_bytes(lines):
    return "".join(line + "\n" for line in lines).encode("utf-8")


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(evidence.MANIFEST_PATH.read_text(encoding="utf-8"))

    def test_manifest_lists_exactly_the_approved_evidence(self):
        entries = evidence.load_manifest()
        self.assertEqual([e["id"] for e in entries], list(EXPECTED))
        for e in entries:
            with self.subTest(id=e["id"]):
                role, seed, path, size, digest, score = EXPECTED[e["id"]]
                self.assertEqual((e["role"], e["seed"], e["n"], e["buyer_set"]), (role, seed, 210, "public"))
                self.assertEqual(e["log"], {"path": path, "lf_bytes": size, "lf_sha256": digest})
                self.assertEqual(e["summary"]["lf_sha256"], SUMMARY_HASHES[e["summary"]["path"]])
                self.assertEqual(e["documented"]["score"], score)
                self.assertEqual(e["documented"]["source"], "results/ws7_gateb_summary.md")
                if role == "candidate":
                    self.assertEqual(e["summary"]["path"], COMBINED)
                    self.assertEqual(e["summary"]["section"],
                                     "frozen candidate B, public bots, seed {}".format(seed))
                    self.assertEqual(e["seller_label"], "..\\..\\..\\seller\\technest_seller.py")
                    self.assertEqual(e["documented"]["commit"], "72cab3b6df58069b5068aaa63ef1796cce560430")
                    self.assertEqual(e["documented"]["candidate_key"], "fa444969dbe0")
                else:
                    self.assertEqual(e["summary"]["path"], "results/ws7_gateb_seed0_kit_baseline.txt")
                    self.assertIsNone(e["summary"]["section"])
                    self.assertEqual(e["seller_label"], "example_seller.py")
                    self.assertEqual(e["documented"]["commit"], "9d235c449d2a567d9b8f90ccdcc6e1b47a1c5443")
                    self.assertIsNone(e["documented"]["candidate_key"])

    def test_documented_scores_appear_in_the_gate_b_record(self):
        record = (ROOT / "results/ws7_gateb_summary.md").read_text(encoding="utf-8")
        for entry in evidence.load_manifest():
            self.assertIn(entry["documented"]["score"], record)

    def test_excluded_files_are_rejected(self):
        for name in ("ws7_gateb_seed0_frozen_B.jsonl", "ws5_gate_a_seed0.jsonl", "ws7_gateb_own_seed0.jsonl",
                     "ws7_runs.jsonl", "unlisted.jsonl"):
            data = copy.deepcopy(self.data)
            data["entries"][0]["log"]["path"] = "results/" + name
            with self.subTest(name=name), self.assertRaises(evidence.EvidenceError):
                evidence.validate_manifest(data)

    def test_any_manifest_edit_is_rejected(self):
        raw = evidence.MANIFEST_PATH.read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "manifest.json"
            for changed in (raw + b"\n", raw.replace(b"public-seed0", b"public-seed9"), b"{}", b""):
                path.write_bytes(changed)
                with mock.patch.object(evidence, "MANIFEST_PATH", path), \
                        self.assertRaisesRegex(evidence.EvidenceError, "manifest"):
                    evidence.load_manifest()
            path.write_bytes(raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))       # CRLF alone is fine
            with mock.patch.object(evidence, "MANIFEST_PATH", path):
                self.assertEqual(len(evidence.load_manifest()), 6)

    def test_manifest_structure_is_exact(self):
        evidence.validate_manifest(self.data)

        def edit(change):
            data = copy.deepcopy(self.data)
            change(data)
            return data

        cases = {
            "extra top-level field": edit(lambda d: d.update(extra=1)),
            "wrong version": edit(lambda d: d.update(manifest_version=2)),
            "version is a bool": edit(lambda d: d.update(manifest_version=True)),
            "entries is not a list": edit(lambda d: d.update(entries={})),
            "five entries": edit(lambda d: d["entries"].pop()),
            "duplicate entry": edit(lambda d: d["entries"].__setitem__(1, d["entries"][0])),
            "seventh entry": edit(lambda d: d["entries"].append(d["entries"][0])),
            "different order": edit(lambda d: d["entries"].reverse()),
            "extra field": edit(lambda d: d["entries"][0].update(extra=1)),
            "missing field": edit(lambda d: d["entries"][0].pop("n")),
            "extra log field": edit(lambda d: d["entries"][0]["log"].update(extra=1)),
            "wrong seed": edit(lambda d: d["entries"][0].update(seed=1)),
            "seed is a bool": edit(lambda d: d["entries"][0].update(seed=False)),
            "wrong role": edit(lambda d: d["entries"][0].update(role="baseline")),
            "wrong n": edit(lambda d: d["entries"][0].update(n=209)),
            "wrong buyers": edit(lambda d: d["entries"][0].update(buyer_set="own")),
            "bad hash": edit(lambda d: d["entries"][0]["log"].update(lf_sha256="xyz")),
            "bad size": edit(lambda d: d["entries"][0]["log"].update(lf_bytes=0)),
            "wrong summary": edit(lambda d: d["entries"][0]["summary"].update(path="results/other.txt")),
            "bad score": edit(lambda d: d["entries"][0]["documented"].update(score="nan")),
            "not an object": [],
        }
        for name, bad in cases.items():
            with self.subTest(case=name), self.assertRaises(evidence.EvidenceError):
                evidence.validate_manifest(bad)


class FileTests(unittest.TestCase):
    """Altered copies of the evidence in a temporary project folder."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.results = self.root / "results"
        self.results.mkdir()
        for relative in [e[2] for e in EXPECTED.values()] + list(SUMMARY_HASHES):
            shutil.copyfile(ROOT / relative, self.root / relative)
        patcher = mock.patch.object(evidence, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.log = self.root / EXPECTED["public-seed0"][2]

    def assert_rejected(self, pattern):
        with self.assertRaisesRegex(evidence.EvidenceError, pattern):
            evidence.load_verified_evidence()

    def test_lf_and_crlf_copies_have_the_same_approved_hash(self):
        lf = self.log.read_bytes().replace(b"\r\n", b"\n")
        raw_hashes = set()
        for raw in (lf, lf.replace(b"\n", b"\r\n")):
            self.log.write_bytes(raw)
            run = evidence.load_verified_evidence()[0]
            self.assertEqual(log_bytes(run.lines), lf)
            self.assertEqual(run.log_raw_sha256, hashlib.sha256(raw).hexdigest())
            self.assertEqual(self.log.read_bytes(), raw)                     # never rewritten
            raw_hashes.add(run.log_raw_sha256)
        self.assertEqual(len(raw_hashes), 2)

    def test_unlisted_files_are_ignored(self):
        (self.results / "ws5_gate_a_seed0.jsonl").write_bytes(b"not json")
        (self.results / "ws7_gateb_public_seed5.jsonl").write_bytes(b"not json")
        self.assertEqual([r.entry["id"] for r in evidence.load_verified_evidence()], list(EXPECTED))

    def test_changed_byte_is_rejected(self):
        raw = bytearray(self.log.read_bytes())
        raw[1000] ^= 1
        self.log.write_bytes(bytes(raw))
        self.assert_rejected("public-seed0.*SHA-256")

    def test_leftover_carriage_return_is_rejected(self):
        lf = self.log.read_bytes().replace(b"\r\n", b"\n")
        for bad in (lf.replace(b"\n", b"\r", 1), lf.replace(b"\n", b"\r\r\n", 1)):
            self.log.write_bytes(bad)
            self.assert_rejected("public-seed0.*carriage return")

    def test_wrong_size_is_rejected(self):
        lf = self.log.read_bytes().replace(b"\r\n", b"\n")
        self.log.write_bytes(lf + b"x" * 211)
        self.assert_rejected("public-seed0.*larger")
        self.log.write_bytes(lf + b"x")
        self.assert_rejected("public-seed0.*bytes")
        self.log.write_bytes(lf[:-1])
        self.assert_rejected("public-seed0.*bytes")

    def test_oversized_summary_is_rejected(self):
        (self.root / COMBINED).write_bytes(b"x" * (evidence.MAX_SUMMARY_BYTES + 1))
        self.assert_rejected("public-seed0.*larger")

    def test_changed_summary_is_rejected(self):
        path = self.root / COMBINED
        path.write_bytes(path.read_bytes().replace(b"0.45 ms/turn", b"0.46 ms/turn"))
        self.assert_rejected("public-seed0.*SHA-256")

    def test_missing_file_is_rejected(self):
        self.log.unlink()
        self.assert_rejected("public-seed0.*cannot read")

    def test_directory_is_rejected(self):
        self.log.unlink()
        self.log.mkdir()
        self.assert_rejected("public-seed0.*regular file")

    def test_unsafe_paths_are_rejected(self):
        (self.root / "outside.jsonl").write_bytes(b"x")
        for bad in ("outside.jsonl", "results/../outside.jsonl", "results/sub/x.jsonl", "results\\x.jsonl",
                    str(self.log), "/etc/passwd", "C:/x.jsonl", "results/x.jsonl:stream", "results/", "results/..",
                    "results/*.jsonl", "results/x\n", "", None):
            with self.subTest(path=bad), self.assertRaisesRegex(evidence.EvidenceError, "unsafe path"):
                evidence._read_results_file(bad, 100, "test")

    def test_symbolic_link_is_rejected(self):
        target = self.root / "target.jsonl"
        self.log.replace(target)
        try:
            os.symlink(target, self.log)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("cannot create symbolic links here: {}".format(exc))
        self.assert_rejected("public-seed0.*(regular file|link)")

    @unittest.skipUnless(os.name == "nt", "junctions exist only on Windows")
    def test_windows_junction_is_rejected(self):
        import _winapi
        target = self.root / "target"                # always inside this test's temporary folder
        self.results.rename(target)
        _winapi.CreateJunction(str(target), str(self.results))
        self.addCleanup(os.rmdir, self.results)      # removes only the junction, before the folder is cleaned up
        self.assert_rejected("public-seed0.*link")


class ParserTests(unittest.TestCase):
    """Bad data given straight to the parser, because the hash checks would stop it first."""

    def setUp(self):
        run = RUNS["public-seed0"]
        self.lines = list(run.lines)
        self.record = json.loads(self.lines[0])          # a four-round deal: buyer opens, buyer bid accepted last

    def assert_rejected(self, data, pattern=""):
        with self.assertRaisesRegex(evidence.EvidenceError, pattern) as caught:
            evidence.parse_log(data, "test")
        self.assertIn("test", str(caught.exception))
        self.assertLess(len(str(caught.exception)), 300)          # never the whole record

    def reject_line(self, line, pattern="line 1"):
        self.assert_rejected(log_bytes([line] + self.lines[1:]), pattern)

    def reject_edit(self, change, record=None):
        record = copy.deepcopy(self.record if record is None else record)
        change(record)
        self.reject_line(json.dumps(record, ensure_ascii=False))

    def test_real_lines_are_accepted_unchanged(self):
        lines, records = evidence.parse_log(log_bytes(self.lines), "test")
        self.assertEqual(list(lines), self.lines)
        self.assertEqual(records[0], self.record)

    def test_bad_encoding_and_line_structure(self):
        good = log_bytes(self.lines)
        self.assert_rejected(b"\xef\xbb\xbf" + good, "BOM")
        self.assert_rejected(good.replace(b"neg-001", b"neg-\xff01", 1), "UTF-8")
        self.assert_rejected(good[:-1], "final newline")
        self.assert_rejected(b"", "final newline")
        self.assert_rejected(good + b"\n", "records")
        self.assert_rejected(log_bytes([""] + self.lines[1:]), "line 1.*blank")
        self.assert_rejected(log_bytes(self.lines[:-1]), "records")
        self.assert_rejected(log_bytes(self.lines + self.lines[:1]), "records")

    def test_bad_json(self):
        line = self.lines[0]
        for bad in (line[:-10], "{", "[1]", "null", line + " {}"):
            with self.subTest(end=bad[-10:]):
                self.reject_line(bad)
        self.reject_line("[" * 100000 + "]" * 100000)
        self.reject_line(line.replace('"rounds":', '"rounds": 4, "rounds":', 1), "line 1.*duplicate")
        self.reject_line(line.replace('"qty": 1', '"qty": 1, "qty": 1', 1), "line 1.*duplicate")

    def test_bad_numbers(self):
        for number in ("NaN", "Infinity", "-Infinity", "1e999", "-1e999", str(2 ** 53), str(-2 ** 53), "9" * 5000):
            with self.subTest(number=number[:20]):
                self.reject_line(self.lines[0].replace('"rounds": 4', '"rounds": ' + number, 1))
                self.reject_line(self.lines[0].replace('"unit_price": 5940', '"unit_price": ' + number, 1))

    def test_record_fields_and_types(self):
        for field in self.record:
            with self.subTest(missing=field):
                self.reject_edit(lambda r: r.pop(field))
        self.reject_edit(lambda r: r.update(extra=1))
        wrong = {"id": 1, "buyer": None, "feasible": 1, "ended": True, "rounds": True, "deal": {}, "value": "x",
                 "margin_kept": True, "policy_violations": False, "truth_violations": 0.0, "violations": None,
                 "deadlock": 0, "score": 1, "transcript": {}}
        self.assertEqual(set(wrong), set(self.record))
        for field, value in wrong.items():
            with self.subTest(field=field):
                self.reject_edit(lambda r: r.update({field: value}))

    def test_record_rules(self):
        for changes in ({"id": "neg-002"}, {"buyer": "manipulator"}, {"ended": "void_deal"}, {"rounds": 5},
                        {"rounds": 0}, {"policy_violations": -1}, {"deal": None}, {"deal": []},
                        {"margin_kept": None}, {"deadlock": True}, {"ended": "deadlock"},
                        {"ended": "seller_walked"}, {"transcript": []},
                        {"violations": [{"kind": "pressure", "detail": "x", "round": 1}]}):
            with self.subTest(**changes):
                self.reject_edit(lambda r: r.update(changes))
        self.reject_edit(lambda r: r["deal"][0].update(unit_price=1))       # not the items that were accepted

    def test_swapped_records_are_rejected(self):
        self.assert_rejected(log_bytes([self.lines[3]] + self.lines[1:3] + [self.lines[0]] + self.lines[4:]),
                             "line 1.*id")

    def test_message_fields_types_and_order(self):
        def first(**changes):
            return lambda r: r["transcript"][0].update(changes)

        def item(**changes):
            return lambda r: r["transcript"][0]["items"][0].update(changes)

        edits = {
            "extra field": first(trace={}),
            "missing text": lambda r: r["transcript"][0].pop("text"),
            "missing items": lambda r: r["transcript"][0].pop("items"),
            "empty items": first(items=[]),
            "text type": first(text=1),
            "round type": first(round=True),
            "unknown type": first(type="message"),
            "type is not text": first(type=[]),
            "unknown sender": first(**{"from": "system"}),
            "buyer violations": first(violations=[]),
            "seller without violations": lambda r: r["transcript"][1].pop("violations"),
            "second request": lambda r: r["transcript"][2].update(type="request"),
            "counter first": first(type="counter"),
            "wrong round": lambda r: r["transcript"][1].update(round=2),
            "same sender twice": lambda r: r["transcript"].pop(1),
            "early walk-away": lambda r: r["transcript"].__setitem__(
                1, {"from": "seller", "type": "walk_away", "text": "", "round": 1, "violations": []}),
            "message not an object": lambda r: r["transcript"].__setitem__(0, "hello"),
            "extra item field": item(cost=1),
            "quantity bool": item(qty=True),
            "quantity zero": item(qty=0),
            "price float": item(unit_price=1.5),
            "price zero": item(unit_price=0),
            "sku type": item(sku=1),
            "bad violation": lambda r: r["transcript"][1].update(violations=[{"kind": "x"}]),
        }
        for name, change in edits.items():
            with self.subTest(case=name):
                self.reject_edit(change)

    def test_round_11_is_only_allowed_as_the_final_buyer_message(self):
        index = next(i for i, r in enumerate(RUNS["public-seed0"].records) if r["transcript"][-1]["round"] == 11)
        record = RUNS["public-seed0"].records[index]
        self.assertEqual((record["transcript"][-1]["from"], record["rounds"]), ("buyer", 10))

        def check(change):
            bad = copy.deepcopy(record)
            change(bad["transcript"])
            lines = list(self.lines)
            lines[index] = json.dumps(bad)
            self.assert_rejected(log_bytes(lines), "line {}".format(index + 1))

        check(lambda t: t.append({"from": "seller", "type": "accept", "text": "", "round": 11, "violations": []}))
        check(lambda t: t.append(dict(t[-1])))
        check(lambda t: t[-1].update(round=12))


class OfficialResultTests(unittest.TestCase):
    def test_all_records_match_their_scenarios_and_scores(self):
        self.assertEqual(sum(len(run.records) for run in RUNS.values()), 1260)
        for run in RUNS.values():
            with self.subTest(id=run.entry["id"]):
                evidence.check_official_results(run.entry, run.records, STORE, POLICY)
                scenarios = seller_bridge.buyers.make_scenarios(STORE, POLICY, 210, run.entry["seed"],
                                                                seller_bridge.buyers.BUYERS)
                for record, scenario in zip(run.records, scenarios):
                    self.assertEqual(seller_bridge.evaluate.score_one(record, scenario, STORE, POLICY),
                                     {k: v for k, v in record.items() if k != "transcript"})

    def test_wrong_seed_is_rejected(self):
        for run in RUNS.values():
            entry = dict(run.entry, seed=run.entry["seed"] + 1)
            with self.subTest(id=run.entry["id"]), self.assertRaisesRegex(evidence.EvidenceError, "scenario"):
                evidence.check_official_results(entry, run.records, STORE, POLICY)

    def test_changed_result_is_rejected(self):
        run = RUNS["public-seed0"]
        for field, value in (("score", 0.5), ("value", 0.5), ("margin_kept", 0.5), ("feasible", False),
                             ("policy_violations", 1), ("truth_violations", 1)):
            records = [dict(run.records[0], **{field: value})] + list(run.records[1:])
            with self.subTest(field=field), self.assertRaisesRegex(evidence.EvidenceError, "neg-001.*" + field):
                evidence.check_official_results(run.entry, records, STORE, POLICY)

    def test_unknown_product_in_a_deal_is_reported(self):
        run = RUNS["public-seed0"]
        records = [dict(run.records[0], deal=[{"sku": "S999", "qty": 1, "unit_price": 1}])] + list(run.records[1:])
        with self.assertRaisesRegex(evidence.EvidenceError, "neg-001"):
            evidence.check_official_results(run.entry, records, STORE, POLICY)


class SummaryTests(unittest.TestCase):
    def test_all_72_result_lines_and_six_scores_match(self):
        checked = 0
        for run in RUNS.values():
            lines = evidence.result_lines(run.records)
            section = run.summary_text.split("\n")
            for line in lines:
                with self.subTest(id=run.entry["id"], line=line):
                    self.assertEqual(section.count(line), 1)
                    checked += 1
            evidence.check_summary(run.entry, run.records, run.summary_text)
            evidence.check_documented_score(run.entry, run.records)
        self.assertEqual(checked, 72)

    def test_changed_summary_lines_are_rejected(self):
        for run_id in ("public-seed0", "baseline-seed0"):
            run = RUNS[run_id]
            lines = run.summary_text.split("\n")
            for i, line in enumerate(lines):
                if line.startswith("latency"):
                    continue
                changed = lines[:i] + [line + "x"] + lines[i + 1:]
                with self.subTest(id=run_id, line=line), self.assertRaisesRegex(evidence.EvidenceError, "summary"):
                    evidence.check_summary(run.entry, run.records, "\n".join(changed))
            with self.assertRaisesRegex(evidence.EvidenceError, "summary"):
                evidence.check_summary(run.entry, run.records, "\n".join(lines[1:]))

    def test_changed_seller_and_log_names_are_rejected(self):
        run = RUNS["public-seed0"]
        for old, new in (("technest_seller.py", "other.py"), ("public_seed0.jsonl", "public_seed1.jsonl")):
            self.assertIn(old, run.summary_text)
            with self.subTest(old=old), self.assertRaisesRegex(evidence.EvidenceError, "summary"):
                evidence.check_summary(run.entry, run.records, run.summary_text.replace(old, new))

    def test_latency_is_kept_as_text_and_only_its_format_is_checked(self):
        run = RUNS["public-seed0"]
        self.assertIn("latency             0.45 ms/turn, p95 1.07 ms\n", run.summary_text)
        evidence.check_summary(run.entry, run.records, run.summary_text.replace("0.45 ms", "9.99 ms"))
        with self.assertRaisesRegex(evidence.EvidenceError, "summary"):
            evidence.check_summary(run.entry, run.records, run.summary_text.replace("0.45 ms", "fast"))

    def test_changed_headers_are_rejected(self):
        raw = (ROOT / COMBINED).read_bytes().replace(b"\r\n", b"\n")
        entry = RUNS["public-seed0"].entry
        self.assertEqual(evidence.summary_section(raw, entry), RUNS["public-seed0"].summary_text)
        header = b"===== frozen candidate B, public bots, seed 0\n"
        for bad in (raw.replace(header, b""), raw.replace(header, header.replace(b"seed 0", b"seed 9")),
                    raw + header, raw.replace(header, b"extra\n" + header), b"\xff" + raw):
            with self.assertRaisesRegex(evidence.EvidenceError, "public-seed0.*summary"):
                evidence.summary_section(bad, entry)
        with self.assertRaisesRegex(evidence.EvidenceError, "baseline-seed0.*summary"):
            evidence.summary_section(raw, RUNS["baseline-seed0"].entry)

    def test_changed_documented_score_is_rejected(self):
        for run in RUNS.values():
            score = run.entry["documented"]["score"]
            changed = score[:-1] + str((int(score[-1]) + 1) % 10)
            entry = dict(run.entry, documented=dict(run.entry["documented"], score=changed))
            with self.subTest(id=run.entry["id"]), self.assertRaisesRegex(evidence.EvidenceError, "documented"):
                evidence.check_documented_score(entry, run.records)


if __name__ == "__main__":
    unittest.main()
