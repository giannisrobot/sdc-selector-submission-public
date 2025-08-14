
import os # Fetch GRPC_PORT from environment; default to 4545 
GRPC_PORT = os.environ.get("GRPC_PORT", "4545") 
GRPC_URL = "[::]:" + GRPC_PORT 
print(f"Starting selector on {GRPC_URL} ...")
from math import ceil
from collections import defaultdict

def _get_attr(obj, *candidates, default=None):
    """Safely get attribute or dict key among candidates."""
    for c in candidates:
        # dict-like
        if isinstance(obj, dict) and c in obj:
            return obj[c]
        # object-like
        if hasattr(obj, c):
            return getattr(obj, c)
    return default

def _get_test_id(test):
    return _get_attr(test, 'testId', 'TestId', 'id', 'test_id', default=None)

def _get_status(row):
    # handles dict, protobuf, pandas row
    s = _get_attr(row, 'status', 'Status', default=None)
    if s is None:
        return None
    return str(s).upper()

def _get_test_id_from_result(row):
    return _get_attr(row, 'testId', 'Test ID', 'TestId', 'test_id', default=None)

def _get_changed_files(changed_files):
    if changed_files is None:
        return []
    # normalize to list[str]
    out = []
    for f in changed_files:
        if isinstance(f, str):
            out.append(f)
        else:
            val = _get_attr(f, 'path', 'file', 'name', default=None)
            if val:
                out.append(val)
    return out

def _road_points(test):
    """Return list of (x,y) tuples if available, else []."""
    rp = _get_attr(test, 'roadPoints', 'road_points', 'RoadPoints', default=None)
    pts = []
    if rp:
        for p in rp:
            x = _get_attr(p, 'x', 'X', default=None)
            y = _get_attr(p, 'y', 'Y', default=None)
            if x is not None and y is not None:
                pts.append((float(x), float(y)))
    return pts

def _road_signature(test, bins=5):
    """
    Create a coarse feature vector for diversity:
    [minx, miny, maxx, maxy, npoints, dx_hist..., dy_hist...]
    Works even if only a few points; returns simple bbox when minimal.
    """
    pts = _road_points(test)
    if not pts:
        # fallback signature: just use testId hashed buckets
        tid = _get_test_id(test) or ""
        return [len(tid) % 7, len(tid) % 11, 0, 0, 0]

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)

    # simple deltas histogram
    dx = [xs[i+1]-xs[i] for i in range(len(xs)-1)]
    dy = [ys[i+1]-ys[i] for i in range(len(ys)-1)]
    if not dx or not dy:
        return [minx, miny, maxx, maxy, len(pts)]

    def _hist(vec, bins):
        if not vec:
            return [0]*bins
        vmin, vmax = min(vec), max(vec)
        if vmax == vmin:
            h = [0]*bins
            h[0] = len(vec)
            return h
        step = (vmax - vmin) / bins
        h = [0]*bins
        for v in vec:
            idx = int((v - vmin) / step)
            if idx == bins:  # edge case max
                idx -= 1
            h[idx] += 1
        return h

    sig = [minx, miny, maxx, maxy, len(pts)]
    sig.extend(_hist(dx, bins))
    sig.extend(_hist(dy, bins))
    return sig

def _dist(a, b):
    # simple L1 distance on signatures of same length
    m = min(len(a), len(b))
    return sum(abs(a[i]-b[i]) for i in range(m))

def _greedy_maxmin_diversity(candidates, k, preselected_ids=set()):
    """
    Greedy farthest-point sampling on road signatures to improve diversity.
    candidates: list of test objects
    k: number to pick
    preselected_ids: set of testIds already chosen
    """
    if k <= 0 or not candidates:
        return []
    # Build sigs
    sigs = {}
    for t in candidates:
        tid = _get_test_id(t)
        sigs[tid] = _road_signature(t)

    # Start with 1 seed: the test with largest bbox diagonal approx
    def bbox_span(sig):
        if len(sig) < 5:
            return 0.0
        minx, miny, maxx, maxy = sig[0], sig[1], sig[2], sig[3]
        return abs(maxx - minx) + abs(maxy - miny)

    seed_tid = max(sigs.keys(), key=lambda tid: bbox_span(sigs[tid]))
    selected = [seed_tid] if seed_tid not in preselected_ids else []
    selected_set = set(selected) | set(preselected_ids)

    # Greedy add farthest by min distance to current selected
    while len(selected) < k:
        best_tid = None
        best_score = -1
        for tid, sig in sigs.items():
            if tid in selected_set:
                continue
            # min dist to already chosen
            if selected:
                md = min(_dist(sig, sigs[st]) for st in selected)
            else:
                md = bbox_span(sig)
            if md > best_score:
                best_score = md
                best_tid = tid
        if best_tid is None:
            break
        selected.append(best_tid)
        selected_set.add(best_tid)

    return selected

class Selector:
    def __init__(self, budget_ratio=0.25, min_tests=20, max_tests=None):
        """
        budget_ratio: fraction of all tests to run (0.25 = 25%)
        min_tests: ensure at least this many (if possible)
        max_tests: optional hard cap (None = no cap)
        """
        self.budget_ratio = budget_ratio
        self.min_tests = min_tests
        self.max_tests = max_tests

    def select_tests(self, test_results, changed_files, all_tests):
        """
        Main entry point called by the gRPC server wrapper.

        Args:
            test_results: pd.DataFrame OR list of dict/objects with fields {testId, status}
            changed_files: list of strings or objects with {path|file|name}
            all_tests: list of SDCTestCase-like objects (must have testId; may have roadPoints)
        Returns:
            list[str]: selected testIds
        """
        # --- Normalize inputs ---
        tests_by_id = {}
        all_ids = []
        for t in (all_tests or []):
            tid = _get_test_id(t)
            if tid is not None:
                all_ids.append(tid)
                tests_by_id[tid] = t

        if not all_ids:
            return []

        # Budget
        target = max(self.min_tests, int(self.budget_ratio * len(all_ids)))
        if self.max_tests is not None:
            target = min(target, self.max_tests)
        target = min(target, len(all_ids))  # cannot exceed available

        # Failures from last run
        failed = set()
        if test_results is not None:
            try:
                # pandas DataFrame path
                import pandas as pd  # will work if available; otherwise fall back
                if isinstance(test_results, pd.DataFrame):
                    # common column names: 'Status'/'status' and 'Test ID'/'testId'
                    status_col = 'Status' if 'Status' in test_results.columns else ('status' if 'status' in test_results.columns else None)
                    id_col = 'Test ID' if 'Test ID' in test_results.columns else ('testId' if 'testId' in test_results.columns else None)
                    if status_col and id_col:
                        failed = set(test_results[test_results[status_col].str.upper() == 'FAIL'][id_col].tolist())
                else:
                    # list-like
                    for r in test_results:
                        if _get_status(r) == 'FAIL':
                            rid = _get_test_id_from_result(r)
                            if rid:
                                failed.add(rid)
            except Exception:
                # generic fallback for non-pandas inputs
                for r in (test_results if isinstance(test_results, (list, tuple)) else []):
                    if _get_status(r) == 'FAIL':
                        rid = _get_test_id_from_result(r)
                        if rid:
                            failed.add(rid)

        # Related to changed files (simple heuristic via substring)
        changed = set()
        cf = [c.lower() for c in _get_changed_files(changed_files)]
        if cf:
            for tid in all_ids:
                low = str(tid).lower()
                if any(x in low for x in cf):
                    changed.add(tid)

        # Seed selection
        selected = list((failed | changed) & set(all_ids))

        # If we already meet budget, trim to budget (keep fails first)
        if len(selected) > target:
            # prioritize failed
            prioritized = [t for t in selected if t in failed]
            if len(prioritized) < target:
                # fill with remaining
                rest = [t for t in selected if t not in failed]
                prioritized.extend(rest[:(target - len(prioritized))])
            selected = prioritized[:target]
            return selected

        # Fill up with diversity
        remaining_needed = target - len(selected)
        if remaining_needed > 0:
            # candidates excluding those already selected
            candidates = [tests_by_id[tid] for tid in all_ids if tid not in set(selected)]
            diverse_ids = _greedy_maxmin_diversity(candidates, remaining_needed, preselected_ids=set(selected))
            selected.extend(diverse_ids)

        # Safety fallback: if still empty, pick first few
        if not selected:
            k = max(1, target)
            selected = all_ids[:k]

        # Ensure uniqueness and order stability
        seen = set()
        out = []
        for tid in selected:
            if tid in tests_by_id and tid not in seen:
                out.append(tid)
                seen.add(tid)
        return out

# Optional top-level function if the server expects a function import
def select_tests(test_results, changed_files, all_tests):
    return Selector().select_tests(test_results, changed_files, all_tests)