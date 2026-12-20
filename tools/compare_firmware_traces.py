#!/usr/bin/env python3
"""Compare ordered observed IEC line transitions, not wall or virtual timing.

Compare each endpoint separately: events sampled in a grant can be delivered
after a host boundary whose timestamp is slightly later. The electrical
logic sequence must agree; this does not assert identical transition times.
"""
import argparse
import csv
from pathlib import Path


def read_trace(path):
    endpoints = {"host": [], "firmware": []}
    with path.open(newline="", encoding="ascii") as f:
        reader = csv.DictReader(f, delimiter="\t")
        if reader.fieldnames != ["virtual_ns", "endpoint", "line", "level"]:
            raise ValueError(f"{path}: unexpected trace header")
        for row in reader:
            if row["endpoint"] not in endpoints or int(row["line"]) not in (4, 5, 6) or int(row["level"]) not in (0, 1):
                raise ValueError(f"{path}: invalid trace row {row}")
            int(row["virtual_ns"])
            endpoints[row["endpoint"]].append((int(row["line"]), int(row["level"])))
    if not all(endpoints.values()):
        raise ValueError(f"{path}: incomplete trace")
    return endpoints


def compare(paths):
    baseline = read_trace(paths[0])
    for candidate_path in paths[1:]:
        candidate = read_trace(candidate_path)
        for endpoint, reference in baseline.items():
            other = candidate[endpoint]
            if other != reference:
                index = next((i for i, (a, b) in enumerate(zip(reference, other)) if a != b),
                             min(len(reference), len(other)))
                raise AssertionError(f"{candidate_path}: {endpoint} first difference at transition {index}; "
                                     f"length {len(other)} != or differs from {len(reference)}")
            print(f"{candidate_path}: {endpoint} {len(reference)} ordered line transitions agree")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("reference", type=Path)
    p.add_argument("candidates", type=Path, nargs="+")
    a = p.parse_args()
    compare([a.reference, *a.candidates])
